"""Bounded, minute-sampled observations; never infer EOD from an arbitrary tick.

Call ``record`` from a background worker, not a ticker callback. Rows use canonical
instrument identities, aware exchange/receipt timestamps, and a separate mode key.
Repeated polling updates the last observation in its SOURCE minute; it cannot fill
a source-time gap. The archive is a sampled observation record, not an OHLC feed.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .feed import IST
from .market import number, percent
from .cold_archive import ColdArchive
from .session_phases import observation_session


def _time(value):
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    return stamp.astimezone(IST)


def _delta(current, baseline):
    return current - baseline if current is not None and baseline is not None else None


def _valid_identity(identity):
    if not isinstance(identity, str):
        return False
    parts = identity.split(":")
    if len(parts) == 3:
        return parts[0] == "NSE" and bool(parts[1]) and parts[2] == "EQ"
    if len(parts) != 5 or parts[0] != "NFO" or not parts[1] or parts[3] not in {"FUT", "CE", "PE"}:
        return False
    try:
        date.fromisoformat(parts[2])
        strike = Decimal(parts[4])
        return (strike.is_finite() and parts[4] == f"{strike.normalize():f}" and
                ((parts[3] == "FUT" and strike == 0) or (parts[3] != "FUT" and strike > 0)))
    except (ValueError, InvalidOperation):
        return False


class ObservationStore:
    """SQLite archive partitioned by mode and canonical contract identity.

    ``history`` returns at most 240 ascending observations, including exchange_time,
    received_at, session, identity, mode, scope_id and continuity_id. It never fills
    missing minutes. ``comparison`` returns stable keys even while warming up.
    """

    def __init__(self, path, mode="live", sample_seconds=60, retention_days=30,
                 max_rows=500_000, max_gap_seconds=120):
        if mode not in {"live", "demo"}:
            raise ValueError("Observation mode must be live or demo")
        if not 30 <= sample_seconds <= 60 or retention_days < 1 or max_rows < 1:
            raise ValueError("Invalid archive bounds")
        if max_gap_seconds < sample_seconds or max_gap_seconds > 300:
            raise ValueError("Invalid maximum observation gap")
        self.path, self.mode = Path(path), mode
        self.sample_seconds, self.retention_days = int(sample_seconds), int(retention_days)
        self.max_rows, self.max_gap_seconds = int(max_rows), int(max_gap_seconds)
        self.rejected = 0
        self.cold_archive = ColdArchive(self.path.parent / "recording_archive")
        self.cold_status = {"status": "Ready · archive before retention cleanup",
                            "directory": "data/recording_archive", "retention_blocked": False,
                            "retention_days": self.retention_days, "max_rows": self.max_rows,
                            "last_verified_at": None, "last_rows": 0, "last_session": None}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS observations (
                mode TEXT NOT NULL CHECK(mode IN ('live','demo')), identity TEXT NOT NULL,
                session TEXT NOT NULL, bucket INTEGER NOT NULL, source_epoch REAL NOT NULL,
                received_epoch REAL NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(mode,identity,session,bucket))""")
            db.execute("CREATE INDEX IF NOT EXISTS observations_time ON observations(mode,source_epoch)")
            db.execute("""CREATE TABLE IF NOT EXISTS observation_eod (
                mode TEXT NOT NULL, identity TEXT NOT NULL, session TEXT NOT NULL,
                known_epoch REAL NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(mode,identity,session))""")
            db.execute("""CREATE TABLE IF NOT EXISTS observation_archive_receipts (
                mode TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
                session TEXT NOT NULL, rows INTEGER NOT NULL, verified_at TEXT NOT NULL,
                PRIMARY KEY(mode,path))""")
            receipt = db.execute("""SELECT verified_at,rows,session FROM observation_archive_receipts
                WHERE mode=? ORDER BY verified_at DESC LIMIT 1""", (self.mode,)).fetchone()
            if receipt:
                self.cold_status.update(last_verified_at=receipt[0], last_rows=receipt[1], last_session=receipt[2])

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _normalize(self, record):
        if not isinstance(record, dict) or record.get("quality") != "fresh":
            raise ValueError("Only fresh observations can establish archive samples")
        if record.get("mode", self.mode) != self.mode:
            raise ValueError("Source mode mismatch")
        source, received = _time(record["exchange_time"]), _time(record["received_at"])
        if not -5 <= (received - source).total_seconds() <= 60:
            raise ValueError("Source timestamp is not fresh at receipt")
        symbol, kind = record["symbol"], record["kind"]
        if not isinstance(symbol, str) or not symbol or ":" in symbol:
            raise ValueError("Invalid underlying symbol")
        expiry = record.get("expiry") or None
        strike = Decimal(str(record.get("strike") or 0))
        if not strike.is_finite() or strike < 0:
            raise ValueError("Invalid strike")
        if kind == "EQ":
            identity = f"NSE:{symbol}:EQ"
            if expiry is not None or strike != 0:
                raise ValueError("Cash identity has derivative metadata")
        elif kind in {"FUT", "CE", "PE"}:
            expiry = date.fromisoformat(str(expiry)).isoformat()
            if (kind == "FUT" and strike != 0) or (kind != "FUT" and strike <= 0):
                raise ValueError("Strike does not match contract type")
            identity = f"NFO:{symbol}:{expiry}:{kind}:{strike.normalize():f}"
        else:
            raise ValueError("Unsupported instrument type")
        if record["identity"] != identity:
            raise ValueError("Canonical identity does not match instrument metadata")
        price = number(record.get("price"), positive=True)
        lot = record.get("lot_size", 1)
        if price is None or isinstance(lot, bool) or not isinstance(lot, int) or lot <= 0:
            raise ValueError("Invalid price or lot size")
        result = {"identity": identity, "symbol": symbol, "kind": kind, "expiry": expiry,
                  "strike": float(strike), "lot_size": lot, "mode": self.mode,
                  "price": price, "oi": number(record.get("oi")), "volume": number(record.get("volume")),
                  "bid": number(record.get("bid"), positive=True), "ask": number(record.get("ask"), positive=True),
                  "exchange_time": source.isoformat(), "received_at": received.isoformat(),
                  "session": source.date().isoformat(), "quality": "fresh",
                  "scope_id": record.get("scope_id"), "continuity_id": record.get("continuity_id")}
        if kind == "EQ":
            result["session_open"] = number(record.get("session_open"), positive=True)
            result["previous_close"] = number(record.get("previous_close"), positive=True)
        if "market_session" in record:
            metadata = record["market_session"]
            if not isinstance(metadata, dict):
                raise ValueError("Invalid market-session metadata")
            expected = observation_session(result, cash_cas_eligible=metadata.get("cash_cas_eligible"))
            if metadata != expected:
                raise ValueError("Market-session metadata differs from observation timestamps")
            result["market_session"] = expected
        for name in ("scope_id", "continuity_id"):
            if result[name] is not None and (not isinstance(result[name], str) or len(result[name]) > 200):
                raise ValueError("Invalid scope or continuity identifier")
        return result, source.timestamp(), received.timestamp()

    def record(self, records):
        """Persist latest sample per source minute, returning the number written.

        Invalid/stale rows are skipped and counted in ``rejected``; no exception
        message contains input data. A source timestamp never overwrites newer data.
        """
        values = []
        for record in records:
            try:
                row, source, received = self._normalize(record)
                values.append((self.mode, row["identity"], row["session"],
                               int(source // self.sample_seconds), source, received,
                               json.dumps(row, allow_nan=False, separators=(",", ":"))))
            except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
                self.rejected += 1
        if not values:
            return 0
        with self.connection() as db:
            before = db.total_changes
            db.executemany("""INSERT INTO observations VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(mode,identity,session,bucket) DO UPDATE SET
                source_epoch=excluded.source_epoch, received_epoch=excluded.received_epoch,
                payload=excluded.payload
                WHERE excluded.source_epoch > observations.source_epoch""", values)
            written = db.total_changes - before
            newest = db.execute("SELECT MAX(source_epoch) FROM observations WHERE mode=?", (self.mode,)).fetchone()[0]
            self._archive_before_prune(db, newest)
        return written

    def _archive_before_prune(self, db, newest):
        """Remove only exact rows verified in durable files in this transaction.

        Files may outlive a rolled-back deletion; content hashes make that safe to
        retry. A failed transfer keeps new samples and all unarchived rows locally.
        Limit each pass to 5,000 rows so catch-up does not monopolize the recorder.
        """
        cutoff = newest - self.retention_days * 86400
        count, aged = db.execute("""SELECT COUNT(*),COALESCE(SUM(source_epoch<?),0)
            FROM observations WHERE mode=?""", (cutoff, self.mode)).fetchone()
        remove = max(aged, count - self.max_rows)
        if remove <= 0:
            return
        candidates = db.execute("""SELECT rowid,mode,identity,session,bucket,source_epoch,
            received_epoch,payload FROM observations WHERE mode=?
            ORDER BY source_epoch,rowid LIMIT ?""", (self.mode, min(remove, 5000))).fetchall()
        try:
            receipts = self.cold_archive.preserve([tuple(row[1:]) for row in candidates])
        except Exception:
            # Disk-full/corruption/permissions: prefer exceeding hot limits to loss.
            # Do not expose filesystem error strings or stop forward capture.
            self.cold_status.update(status="Archive needs attention · cleanup paused; samples kept locally",
                                    retention_blocked=True)
            return
        verified = datetime.now(IST).isoformat()
        for item in receipts:
            db.execute("""INSERT INTO observation_archive_receipts VALUES(?,?,?,?,?,?)
                ON CONFLICT(mode,path) DO UPDATE SET verified_at=excluded.verified_at""",
                       (self.mode, item["path"], item["sha256"], item["session"], item["rows"], verified))
        db.executemany("DELETE FROM observations WHERE rowid=? AND mode=?",
                       [(row[0], self.mode) for row in candidates])
        self.cold_status.update(status="Verified archive · retention cleanup protected",
                                retention_blocked=False, last_verified_at=verified,
                                last_rows=len(candidates), last_session=candidates[-1][3])

    def history(self, identity, limit=240, session=None):
        """Newest session by default, oldest-to-newest samples; gaps stay absent."""
        limit = max(1, min(int(limit), 240))
        with self.connection() as db:
            if session is None:
                latest = db.execute("SELECT session FROM observations WHERE mode=? AND identity=? ORDER BY source_epoch DESC LIMIT 1",
                                    (self.mode, identity)).fetchone()
                if not latest:
                    return []
                session = latest[0]
            session = date.fromisoformat(str(session)).isoformat()
            rows = db.execute("""SELECT payload FROM observations WHERE mode=? AND identity=?
                AND session=? ORDER BY source_epoch DESC LIMIT ?""", (self.mode, identity, session, limit)).fetchall()
        return [json.loads(row[0]) for row in reversed(rows)]

    def _current(self, identity, as_of):
        with self.connection() as db:
            row = db.execute("""SELECT payload FROM observations WHERE mode=? AND identity=?
                AND session=? AND source_epoch<=? AND received_epoch<=? ORDER BY source_epoch DESC LIMIT 1""",
                             (self.mode, identity, as_of.date().isoformat(), as_of.timestamp(), as_of.timestamp())).fetchone()
        return json.loads(row[0]) if row else None

    def _empty(self, identity, minutes, as_of, current=None):
        return {"identity": identity, "mode": self.mode, "session": as_of.date().isoformat(),
                "window_minutes": minutes, "baseline_type": f"window_{minutes}m",
                "available": False, "status": "unavailable", "reason_code": None, "reason": None,
                "baseline_time": None, "baseline_price": None, "baseline_oi": None,
                "current_time": current["exchange_time"] if current else None,
                "current_price": current["price"] if current else None,
                "current_oi": current["oi"] if current else None,
                "current_volume": current["volume"] if current else None,
                "current": current, "elapsed_seconds": None, "sample_count": 0,
                "source_age_seconds": (as_of - _time(current["exchange_time"])).total_seconds() if current else None,
                "price_change": None, "price_change_pct": None,
                "oi_change": None, "oi_change_pct": None, "oi_available": False,
                "oi_reason_code": None, "volume_change": None, "volume_reason_code": None,
                "scope_id": current.get("scope_id") if current else None}

    @staticmethod
    def _unavailable(result, code, reason):
        result.update(reason_code=code, reason=reason)
        return result

    @staticmethod
    def _changes(result, current, baseline):
        oi_change = _delta(current["oi"], baseline["oi"])
        volume_change = _delta(current["volume"], baseline["volume"])
        result.update(available=True, status="available", baseline_time=baseline["exchange_time"],
                      baseline_price=baseline["price"], baseline_oi=baseline["oi"],
                      elapsed_seconds=(_time(current["exchange_time"]) - _time(baseline["exchange_time"])).total_seconds(),
                      price_change=_delta(current["price"], baseline["price"]),
                      price_change_pct=percent(current["price"], baseline["price"]),
                      oi_change=oi_change, oi_change_pct=percent(current["oi"], baseline["oi"]),
                      oi_available=oi_change is not None,
                      oi_reason_code="missing_oi" if oi_change is None else "zero_oi_baseline" if baseline["oi"] == 0 else None,
                      volume_change=volume_change if volume_change is not None and volume_change >= 0 else None,
                      volume_reason_code="missing_volume" if volume_change is None else "volume_counter_reset" if volume_change < 0 else None)
        return result

    def comparison(self, identity, minutes=5, as_of=None, scope_id=None):
        """Compare aligned same-session samples; never bridge gaps or scope resets.

        Baseline is the last source observation at/before current_time-minus-window,
        with at most one sample interval tolerance. ``elapsed_seconds`` is explicit.
        Missing OI keeps OI changes null; a zero baseline permits absolute change but
        not a percentage. ``available`` refers to valid temporal price comparison.
        """
        if minutes not in (5, 15, 30):
            raise ValueError("Supported windows are 5, 15 and 30 minutes")
        now = _time(as_of) if as_of is not None else datetime.now(IST)
        current = self._current(identity, now)
        result = self._empty(identity, minutes, now, current)
        if current is None:
            return self._unavailable(result, "no_current_session_data", "No observation for this contract and session.")
        if result["source_age_seconds"] > 60:
            return self._unavailable(result, "stale_current", "Latest stored source observation is older than 60 seconds.")
        current_time = _time(current["exchange_time"])
        target = current_time - timedelta(minutes=minutes)
        with self.connection() as db:
            base = db.execute("""SELECT payload FROM observations WHERE mode=? AND identity=?
                AND session=? AND source_epoch<=? AND received_epoch<=? ORDER BY source_epoch DESC LIMIT 1""",
                              (self.mode, identity, result["session"], target.timestamp(), now.timestamp())).fetchone()
            if base is None:
                return self._unavailable(result, "baseline_pending", f"Waiting for {minutes} minutes of same-session history.")
            baseline = json.loads(base[0])
            base_time = _time(baseline["exchange_time"])
            if (target - base_time).total_seconds() > self.sample_seconds:
                return self._unavailable(result, "baseline_gap", "No sufficiently aligned observation at the requested baseline.")
            payloads = db.execute("""SELECT payload FROM observations WHERE mode=? AND identity=?
                AND session=? AND source_epoch>=? AND source_epoch<=? AND received_epoch<=? ORDER BY source_epoch""",
                                  (self.mode, identity, result["session"], base_time.timestamp(), current_time.timestamp(), now.timestamp())).fetchall()
        rows = [json.loads(row[0]) for row in payloads]
        result["sample_count"] = len(rows)
        if any((_time(b["exchange_time"]) - _time(a["exchange_time"])).total_seconds() > self.max_gap_seconds
               for a, b in zip(rows, rows[1:])):
            return self._unavailable(result, "observation_gap", "The interval contains a source-observation gap.")
        if len({row.get("continuity_id") for row in rows}) != 1:
            return self._unavailable(result, "continuity_reset", "The interval crosses a connection or monitoring reset.")
        scopes = {row.get("scope_id") for row in rows}
        if len(scopes) != 1 or (scope_id is not None and scopes != {scope_id}):
            return self._unavailable(result, "scope_changed", "The selected contract scope changed during this interval.")
        if len({row["lot_size"] for row in rows}) != 1:
            return self._unavailable(result, "units_changed", "Contract lot size changed; units require reconciliation.")
        result = self._changes(result, current, baseline)
        if any(row["oi"] is None for row in rows):
            result.update(oi_change=None, oi_change_pct=None, oi_available=False,
                          oi_reason_code="missing_oi" if current["oi"] is None or baseline["oi"] is None else "oi_observation_gap")
        if any(row["volume"] is not None and prior["volume"] is not None and row["volume"] < prior["volume"]
               for prior, row in zip(rows, rows[1:])):
            result.update(volume_change=None, volume_reason_code="volume_counter_reset")
        return result

    def save_eod(self, identity, session, price, oi, *, source, known_at, verified=False):
        """Store an explicitly verified EOD baseline, never the last intraday sample.

        The caller owns exchange-calendar, finality and source-unit verification.
        ``known_at`` records availability for later point-in-time comparisons.
        """
        session = date.fromisoformat(str(session)).isoformat()
        known = _time(known_at)
        if verified is not True or not isinstance(source, str) or not source.strip():
            raise ValueError("A verified EOD source is required")
        if not _valid_identity(identity):
            raise ValueError("A canonical identity is required")
        price, oi = number(price, positive=True), number(oi)
        if price is None or known.date().isoformat() < session:
            raise ValueError("Invalid EOD observation")
        row = {"identity": identity, "session": session, "price": price, "oi": oi,
               "volume": None, "mode": self.mode, "source": source,
               "known_at": known.isoformat(), "verified": True}
        with self.connection() as db:
            existing = db.execute("SELECT payload FROM observation_eod WHERE mode=? AND identity=? AND session=?",
                                  (self.mode, identity, session)).fetchone()
            if existing and json.loads(existing[0]) != row:
                raise ValueError("EOD revisions need a separately versioned run; existing baseline is immutable")
            db.execute("INSERT OR IGNORE INTO observation_eod VALUES(?,?,?,?,?)",
                       (self.mode, identity, session, known.timestamp(), json.dumps(row, allow_nan=False)))
        return row

    def eod_comparison(self, identity, previous_session, as_of=None):
        """Caller must supply the verified previous trading session explicitly."""
        now = _time(as_of) if as_of is not None else datetime.now(IST)
        previous_session = date.fromisoformat(str(previous_session)).isoformat()
        current = self._current(identity, now)
        result = self._empty(identity, None, now, current)
        result.update(baseline_type="previous_session_eod", baseline_session=previous_session)
        if previous_session >= now.date().isoformat():
            return self._unavailable(result, "invalid_previous_session", "Previous session must precede the current session.")
        if current is None or result["source_age_seconds"] > 60:
            return self._unavailable(result, "no_fresh_current", "A fresh current observation is required.")
        with self.connection() as db:
            row = db.execute("""SELECT payload FROM observation_eod WHERE mode=? AND identity=?
                AND session=? AND known_epoch<=?""", (self.mode, identity, previous_session, now.timestamp())).fetchone()
        if row is None:
            return self._unavailable(result, "verified_eod_missing", "No verified same-contract EOD baseline for the specified session.")
        baseline = json.loads(row[0])
        result.update(available=True, status="available", baseline_time=None,
                      baseline_price=baseline["price"], baseline_oi=baseline["oi"],
                      baseline_known_at=baseline["known_at"], baseline_source=baseline["source"],
                      price_change=_delta(current["price"], baseline["price"]),
                      price_change_pct=percent(current["price"], baseline["price"]),
                      oi_change=_delta(current["oi"], baseline["oi"]),
                      oi_change_pct=percent(current["oi"], baseline["oi"]),
                      oi_available=current["oi"] is not None and baseline["oi"] is not None,
                      oi_reason_code="missing_oi" if current["oi"] is None or baseline["oi"] is None else "zero_oi_baseline" if baseline["oi"] == 0 else None)
        return result

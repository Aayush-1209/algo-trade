"""Forward outcomes from completed, recorded cash minutes and frozen decisions."""

import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime
from pathlib import Path

from .feed import IST
from .market import number, percent
from .sessions import SPECIAL_SESSIONS_2026, is_session


MAX_ANCHOR_DELAY = 120


def _stamp(value):
    value = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if value.utcoffset() is None:
        raise ValueError("Timezone required")
    return value.astimezone(IST)


def _iso(epoch):
    return datetime.fromtimestamp(epoch, IST).isoformat()


def _session_hours(session):
    if session in SPECIAL_SESSIONS_2026:
        return None, "special_hours_unverified"
    try:
        scheduled = is_session(session)
    except ValueError:
        return None, "calendar_unverified"
    if not scheduled:
        return None, "outside_trading_calendar"
    start = datetime.fromisoformat(session).replace(hour=9, minute=15, tzinfo=IST)
    end = start.replace(hour=15, minute=30)
    return (start.timestamp(), end.timestamp()), "regular_continuous"


def in_continuous_session(value):
    """True for an aware source timestamp inside verified regular NSE session hours."""
    try:
        stamp = _stamp(value)
    except (ValueError, TypeError, OverflowError):
        return False
    hours, _ = _session_hours(stamp.date().isoformat())
    return bool(hours and hours[0] <= stamp.timestamp() < hours[1])


@contextmanager
def _read(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        yield db


def _cash_minute(record, mode):
    if (record.get("kind") != "EQ" or record.get("quality") != "fresh"
            or record.get("mode", mode) != mode):
        return None
    symbol = record.get("symbol")
    if not symbol or record.get("identity") != f"NSE:{symbol}:EQ":
        return None
    price = number(record.get("price"), positive=True)
    try:
        source, received = _stamp(record["exchange_time"]), _stamp(record["received_at"])
    except (TypeError, ValueError, KeyError, OverflowError):
        return None
    if price is None or not -5 <= (received - source).total_seconds() <= 60:
        return None
    return (mode, source.date().isoformat(), symbol, int(source.timestamp() // 60),
            source.timestamp(), received.timestamp(), price, number(record.get("session_open"), positive=True),
            number(record.get("previous_close"), positive=True), record.get("continuity_id"))


def _path(samples, direction, baseline, baseline_time=None, status=None):
    """Signed peak and drawdown from the named baseline, restricted to these samples."""
    result = dict(baseline_price=baseline, baseline_time=baseline_time, latest_price=None, latest_time=None,
                  directional_pct=None, mfe_pct=None, mae_pct=None, mfe_at=None, mae_at=None,
                  mfe_price=None, mae_price=None, sample_count=len(samples), first_time=None, gap_count=0,
                  missing_minutes=0, continuity_breaks=0, status=status or "awaiting_samples")
    if not samples:
        return result
    result.update(first_time=_iso(samples[0]["source"]), latest_time=_iso(samples[-1]["source"]),
                  latest_price=samples[-1]["price"])
    for previous, current in zip(samples, samples[1:]):
        skipped = current["minute"] - previous["minute"] - 1
        if skipped > 0:
            result["gap_count"] += 1
            result["missing_minutes"] += skipped
        if previous["continuity"] and current["continuity"] and previous["continuity"] != current["continuity"]:
            result["continuity_breaks"] += 1
    if baseline is None or direction not in {"bullish", "bearish"}:
        result["status"] = status or "awaiting_baseline"
        return result
    sign = 1 if direction == "bullish" else -1
    high = max(samples, key=lambda row: row["price"])
    low = min(samples, key=lambda row: row["price"])
    best, worst = (high, low) if sign == 1 else (low, high)
    favorable = sign * percent(best["price"], baseline)
    adverse = sign * percent(worst["price"], baseline)
    result.update(status=status or "observed", directional_pct=sign * percent(samples[-1]["price"], baseline),
                  mfe_pct=max(0.0, favorable), mae_pct=min(0.0, adverse))
    if favorable > 0:
        result.update(mfe_at=_iso(best["source"]), mfe_price=best["price"])
    if adverse < 0:
        result.update(mae_at=_iso(worst["source"]), mae_price=worst["price"])
    return result


def _coverage(samples, start, end, now):
    """Count only completed minute buckets within the specified monitoring span."""
    first = int(start // 60) if start is not None else 0
    last = int(min(end, now.timestamp()) // 60) - 1 if end is not None else -1
    expected = max(0, last - first + 1)
    return dict(expected_minutes=expected, unobserved_minutes=max(0, expected - len(samples)),
                first_expected=_iso(first * 60) if expected else None, last_expected=_iso(last * 60) if expected else None,
                missing_before=max(0, samples[0]["minute"] - first) if samples and expected else None,
                missing_after=max(0, last - samples[-1]["minute"]) if samples and expected else None)


def _watched_cash_coverage(cash, hours, now):
    """Union of watched cash minutes. A quiet stock cannot create a feed-wide gap."""
    if hours is None:
        return None
    first = int(hours[0] // 60)
    stop = max(first, int(min(hours[1], now.timestamp()) // 60))
    observed = {row["minute"] for rows in cash.values() for row in rows}
    gaps = []
    start = None
    for minute in range(first, stop + 1):
        if minute < stop and minute not in observed:
            if start is None:
                start = minute
        elif start is not None:
            gaps.append({"first": datetime.fromtimestamp(start * 60, IST).strftime("%H:%M"),
                         "last": datetime.fromtimestamp((minute - 1) * 60, IST).strftime("%H:%M"),
                         "minutes": minute - start})
            start = None
    missing = sum(gap["minutes"] for gap in gaps)
    return {"scope": "all_watched_cash", "expected_minutes": stop - first,
            "observed_minutes": stop - first - missing, "missing_minutes": missing, "gaps": gaps}


class ForwardPaths:
    """Keep cash minute endpoints for forward research beyond the raw feed's retention."""

    def __init__(self, data_dir, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown feed mode")
        self.mode = mode
        self.directory = Path(data_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "forward_paths.sqlite3"
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS cash_minutes (
                mode TEXT NOT NULL, session TEXT NOT NULL, symbol TEXT NOT NULL, minute INTEGER NOT NULL,
                source REAL NOT NULL, received REAL NOT NULL, price REAL NOT NULL,
                session_open REAL, previous_close REAL, continuity TEXT,
                PRIMARY KEY(mode,session,symbol,minute))""")
        self._recover_retained()

    def _write(self, values):
        if not values:
            return 0
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.executemany("""INSERT INTO cash_minutes VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(mode,session,symbol,minute) DO UPDATE SET
                source=excluded.source, received=excluded.received, price=excluded.price,
                session_open=coalesce(excluded.session_open,cash_minutes.session_open),
                previous_close=coalesce(excluded.previous_close,cash_minutes.previous_close),
                continuity=excluded.continuity WHERE excluded.source > cash_minutes.source""", values)
            return db.total_changes

    def capture(self, records):
        return self._write([value for record in records if (value := _cash_minute(record, self.mode))])

    def _recover_retained(self):
        archive = self.directory / "observations.sqlite3"
        if not archive.exists():
            return
        with _read(archive) as source:
            rows = source.execute("""SELECT payload FROM observations
                WHERE mode=? AND identity >= 'NSE:' AND identity < 'NSE;'""", (self.mode,))
            while batch := rows.fetchmany(1500):
                self.capture(json.loads(payload) for (payload,) in batch)

    def sessions(self):
        with _read(self.path) as db:
            sessions = {day for day, in db.execute("SELECT DISTINCT session FROM cash_minutes WHERE mode=?", (self.mode,))}
        events = self.directory / "events.sqlite3"
        if events.exists():
            with _read(events) as db:
                sessions.update(day for day, in db.execute("SELECT DISTINCT substr(stamp,1,10) FROM events WHERE mode=?", (self.mode,)))
        return sorted(sessions, reverse=True)

    def _flags(self, session, now):
        path = self.directory / "events.sqlite3"
        if not path.exists():
            return []
        with _read(path) as db:
            # The source writers store stamps in ISO format in exchange time.
            rows = db.execute("""SELECT payload FROM events WHERE mode=? AND
                substr(stamp,1,10)=? ORDER BY stamp,symbol,window""", (self.mode, session))
            flags = []
            for (raw,) in rows:
                flag = json.loads(raw)
                known = _stamp(flag.get("confirmed_at") or flag["as_of"])
                if known <= now and _stamp(flag["as_of"]) <= now:
                    flags.append((flag, known))
            return flags

    def _observed_cash(self, session, now, hours):
        with _read(self.path) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT * FROM cash_minutes WHERE mode=? AND session=?
                AND source<=? AND received<=? ORDER BY symbol,minute""",
                (self.mode, session, now.timestamp(), now.timestamp()))
            values, references = defaultdict(list), defaultdict(dict)
            current_minute = int(now.timestamp() // 60)
            for row in rows:
                if not hours or row["source"] < hours[0]:
                    continue
                # Kite can report the real day's reference open on a later quote.
                # Keep it independently of whether the last trade is scorable.
                for field in ("session_open", "previous_close"):
                    if row[field] is not None:
                        references[row["symbol"]][field] = row[field]
                if row["source"] < hours[1] and row["minute"] < current_minute:
                    values[row["symbol"]].append(row)
            return values, references

    def _final_known(self, published, now):
        key = published.get("target_import_id")
        if key is None:
            return False
        path = self.directory / "research.sqlite3"
        if not path.exists():
            return False
        with _read(path) as db:
            row = db.execute("SELECT imported_at FROM eod_imports WHERE id=? AND session=?",
                             (key, published["target_session"])).fetchone()
        return bool(row and _stamp(row[0]) <= now)

    def report(self, session, published=None, as_of=None, late=None):
        from .oi_comparison import comparison_report
        from .late_paths import late_report

        session = date.fromisoformat(session).isoformat()
        now = _stamp(as_of or datetime.now(IST))
        hours, session_scope = _session_hours(session)
        cash, references = self._observed_cash(session, now, hours)
        eligible = bool(self.mode == "live" and published and published.get("target_session") == session
                        and _stamp(published["published_at"]).date().isoformat() < session
                        and _stamp(published["published_at"]) <= now)
        final_known = self._final_known(published, now) if eligible else False
        shortlist = [_shortlist(row, cash[row["symbol"]], references[row["symbol"]], final_known, hours, now)
                     for row in (published["rows"] if eligible else [])]
        flags = [_flag_path(flag, known, cash[flag["symbol"]], now, hours, session_scope)
                 for flag, known in self._flags(session, now)]
        selected = {row["symbol"] for row in shortlist}
        unranked = []
        for symbol, samples in sorted(cash.items()):
            if symbol in selected or not samples:
                continue
            session_open = references[symbol].get("session_open")
            unranked.append(dict(symbol=symbol, session_open=session_open, latest_price=samples[-1]["price"],
                                 latest_time=_iso(samples[-1]["source"]), sample_count=len(samples),
                                 from_open_pct=percent(samples[-1]["price"], session_open)))
        return {"version": "cash-minute-path-1", "session": session, "as_of": now.isoformat(), "mode": self.mode,
                "shortlist": shortlist, "flags": flags, "unranked": unranked, "sample_seconds": 60,
                "max_anchor_delay_seconds": MAX_ANCHOR_DELAY, "session_scope": session_scope,
                "cash_coverage": _watched_cash_coverage(cash, hours, now),
                "late_monitoring": late_report(late, self.mode, session, now, cash, hours, session_scope),
                "oi_comparison": comparison_report(self.directory / "events.sqlite3", self.mode, session,
                                                   now, cash, hours, session_scope),
                "capture_basis": "Last retained cash quote of each completed continuous-session minute (09:15 through 15:29 IST on regular days). Extrema cover recorded prices only."}


def _shortlist(row, samples, references, final_known, hours, now):
    bias, signal = row["bias"], number(row.get("signal_close"), positive=True)
    finalized = final_known and row.get("outcome_status") == "observed"
    latest_open = references.get("session_open")
    previous_close = references.get("previous_close")
    session_open = row["next_open"] if finalized else latest_open
    basis = "previous_close_unverified"
    if finalized:
        basis = "checked"
    elif final_known and row.get("outcome_status") == "previous_close_mismatch_or_missing":
        basis = "previous_close_mismatch_or_missing"
    elif signal and previous_close:
        basis = "checked" if math.isclose(signal, previous_close, rel_tol=1e-4, abs_tol=.01) else "previous_close_mismatch"
    mismatch = basis.startswith("previous_close_mismatch")
    path = _path(samples, bias, None if mismatch else signal, status=basis if mismatch else None)
    coverage = _coverage(samples, *(hours or (None, None)), now)
    path.update(coverage)
    from_open = _path(samples, bias, session_open)
    from_open.update(coverage)
    sign = 1 if bias == "bullish" else -1 if bias == "bearish" else None
    official = None
    if finalized:
        hi, lo = row["next_high"], row["next_low"]
        endpoints = [sign * percent(price, session_open) for price in (hi, lo)] if sign else []
        official = dict(open=session_open, high=hi, low=lo, close=row["next_close"], gap_pct=row["gap_pct"],
                        from_open_pct=sign * row["open_close_pct"] if sign else None,
                        mfe_pct=max([0.0] + endpoints) if sign else None,
                        mae_pct=min([0.0] + endpoints) if sign else None)
    return dict(symbol=row["symbol"], rank=row.get("rank"), bias=bias, signal_close=signal, session_open=session_open,
                opening_gap_pct=None if mismatch else percent(session_open, signal), basis_status=basis,
                open_source="official final" if finalized else "Kite day OHLC" if latest_open else None,
                path=path, from_open=from_open, official=official)


def _flag_path(flag, known, samples, now, hours, session_scope):
    observed = _stamp(flag["as_of"]).timestamp()
    threshold = max(known.timestamp(), observed)
    following = [r for r in samples if r["source"] >= threshold and r["received"] >= threshold]
    if not hours or not (hours[0] <= observed < hours[1] and hours[0] <= known.timestamp() < hours[1]):
        path = _path([], flag["direction"], None, status=session_scope if not hours else "outside_continuous_session")
    elif following and following[0]["source"] - threshold <= MAX_ANCHOR_DELAY:
        first = following[0]
        path = _path(following, flag["direction"], first["price"], _iso(first["source"]))
    else:
        expired = now.timestamp() >= threshold + MAX_ANCHOR_DELAY + 60
        path = _path([], flag["direction"], None, status="anchor_gap" if following or expired else "awaiting_post_flag_sample")
    scoreable = bool(hours and hours[0] <= observed < hours[1] and hours[0] <= known.timestamp() < hours[1])
    path.update(_coverage(following, threshold, hours[1], now) if scoreable else
                _coverage([], None, None, now))
    horizons = {}
    if path["baseline_price"] is not None:
        for minutes in (5, 15, 30):
            target = following[0]["source"] + minutes * 60
            endpoint = next((r for r in following if r["source"] >= target), None)
            value = dict(status="pending", target_time=_iso(target), observed_at=None, directional_pct=None)
            if target >= hours[1]:
                value["status"] = "outside_continuous_session"
            elif endpoint is not None and endpoint["source"] - target <= 60:
                sample = _path([r for r in following if r["source"] <= endpoint["source"]],
                               flag["direction"], path["baseline_price"])
                value.update(status="partial" if sample["missing_minutes"] or sample["continuity_breaks"] else "observed",
                             directional_pct=sample["directional_pct"], observed_at=sample["latest_time"],
                             missing_minutes=sample["missing_minutes"], continuity_breaks=sample["continuity_breaks"])
            elif endpoint is not None or now.timestamp() >= target + 120:
                value["status"] = "missing_endpoint"
            horizons[str(minutes)] = value
    return dict(symbol=flag["symbol"], direction=flag["direction"], window_minutes=flag.get("window_minutes"),
                rule_version=flag.get("rule_version"), rule_family=flag.get("rule_family") or
                ("option_oi" if str(flag.get("rule_version", "")).startswith("option") else "futures_price_oi"),
                signal_at=flag["as_of"], confirmed_at=known.isoformat(),
                confirmation_basis="recorded" if flag.get("confirmed_at") else "legacy_source_time",
                evidence=flag.get("evidence", []), price_change_pct=flag.get("price_change_pct"),
                oi_change=flag.get("oi_change"), oi_change_pct=flag.get("oi_change_pct"), path=path, horizons=horizons)

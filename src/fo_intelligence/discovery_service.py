"""Automatic local discovery preparation; reads never fetch or prepare reports.

The first report used after the regular open stays frozen. Before that open,
new immutable inputs may replace the pending binding, retaining both reports
and their actual preparation receipts. Live imports are never used in demo.
"""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import RLock

from .bhavcopy import HOST, _cached_zip, _manifest, archive_name, csv_from_zip
from .feed import IST
from .oi_discovery import (ASSESSMENT_VERSION, VERSION, aware, build_discovery,
                           dataset_hash, load_inputs, save_run)
from .session_phases import session_policy
from .sessions import is_session, next_session, previous_sessions

SERVICE_VERSION = "automatic-oi-discovery-1"
UNIT_REFERENCE = ("https://nsearchives.nseindia.com/web/sites/default/files/inline-files/"
                  "UDiFF%20guidance%20document_Ver1.0.pdf#page=5")


def _now():
    return datetime.now(IST)


def _target_open(session):
    return datetime.fromisoformat(session + "T09:15:00").replace(tzinfo=IST)


def _current_session(now):
    day = now.date()
    while not is_session(day):
        day += timedelta(days=1)
    return day.isoformat()


class DiscoveryService:
    """Prepare in a background worker or after import; ``status`` is read-only."""

    def __init__(self, root, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unsupported discovery mode")
        self.root = Path(root)
        self.path = self.root / "data" / "research.sqlite3"
        self.mode = mode
        self._lock = RLock()
        self._error = None
        self._last_checked_at = None
        self._checked_inputs = None

    def _read(self):
        db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        db.execute("PRAGMA query_only=ON")
        return db

    @staticmethod
    def _tables(db):
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def _latest_source(self, now):
        with closing(self._read()) as db:
            if "eod_imports" not in self._tables(db):
                return None
            rows = db.execute("SELECT session,imported_at,payload FROM eod_imports "
                              "ORDER BY session DESC,id DESC").fetchall()
        for session, received, payload in rows:
            if aware(received) > now or session > now.date().isoformat():
                continue
            policy = session_policy(session)
            if policy["status"] != "verified_regular":
                continue
            if aware(policy["continuous_end"]) > now:
                continue
            summary = json.loads(payload)
            if summary.get("cash_count", 1) <= 0 or summary.get("derivative_count", 1) <= 0:
                continue
            return session
        return None

    def _cash_assessment(self, imports, now):
        """Bind INR evidence to exact officially downloaded cached CSV bytes.

        The NSE catalogue does not explicitly resolve OI quantity units. An
        observed file is also not an independent expected-contract inventory.
        Neither is inferred here, even when every archive verifies.
        """
        try:
            days = sorted(row["session"] for row in imports)
            if (len(days) != 20 or days != previous_sessions(next_session(days[-1]), 20)
                    or any(aware(row["imported_at"]) > now for row in imports)):
                return None
            for imported in imports:
                folder = self.root / "data" / "bhavcopy" / imported["session"]
                pair = _manifest(folder / "latest.json")
                if set(pair) != {"CM", "FO"}:
                    return None
                for segment, key in (("CM", "cash_sha256"), ("FO", "fo_sha256")):
                    name = archive_name(segment, imported["session"])
                    if pair[segment].get("source") != f"{HOST}/{segment.lower()}/{name}":
                        return None
                    raw = _cached_zip(folder / segment, pair[segment], name)
                    csv = csv_from_zip(raw, name)
                    if hashlib.sha256(csv.encode()).hexdigest() != imported.get(key):
                        return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return dict(version=ASSESSMENT_VERSION, dataset_hash=dataset_hash(imports),
                    known_at=now.isoformat(), reference=UNIT_REFERENCE +
                    "; section 2.3.6; exact input CSV hashes matched retained official-URL ZIPs",
                    oi_unit="unknown", cash_turnover_unit="INR", expiry_inventory={})

    def _input_metadata(self, target, now):
        """Match load_inputs' revision selection without reading large row blobs."""
        required = previous_sessions(target, 20)
        with closing(self._read()) as db:
            rows = db.execute("SELECT id,session,imported_at,payload FROM eod_imports "
                              "WHERE session IN (" + ",".join("?" for _ in required) + ") ORDER BY id",
                              required).fetchall()
        selected = {}
        for identity, session, received, payload in rows:
            if aware(received) <= now:
                selected[session] = dict(json.loads(payload), import_id=identity,
                                         session=session, imported_at=received)
        return [selected[day] for day in sorted(selected)]

    def _archive_signature(self, imports):
        """Detect cache additions/repairs cheaply between full verifications.

        This is only a process-local optimization, never source evidence. A
        restart or forced refresh rehashes the retained ZIP and CSV bytes.
        """
        def stamp(path):
            try:
                value = path.stat()
                return value.st_size, value.st_mtime_ns, value.st_ctime_ns
            except OSError:
                return None
        result = []
        for imported in imports:
            folder = self.root / "data" / "bhavcopy" / imported["session"]
            pointer = folder / "latest.json"
            entry = [imported["session"], stamp(pointer)]
            try:
                pair = _manifest(pointer)
                for segment in ("CM", "FO"):
                    digest = pair[segment].get("sha256")
                    if isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest):
                        entry.append((segment, digest, stamp(folder / segment / (digest + ".zip"))))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
            result.append(entry)
        return result

    def _bindings(self):
        if not self.path.exists():
            return []
        with closing(self._read()) as db:
            if not {"oi_discovery_bindings", "oi_discovery_preparations", "oi_discovery_runs"} <= self._tables(db):
                return []
            rows = db.execute("SELECT b.target_session,b.run_id,b.fingerprint,p.prepared_at,r.payload "
                              "FROM oi_discovery_bindings b JOIN oi_discovery_preparations p "
                              "ON p.run_id=b.run_id JOIN oi_discovery_runs r ON r.id=b.run_id "
                              "WHERE r.version=? ORDER BY b.target_session DESC", (VERSION,)).fetchall()
        return [dict(target_session=r[0], run_id=r[1], fingerprint=r[2], prepared_at=r[3],
                     report=json.loads(r[4])) for r in rows]

    def _save(self, report, prepared_at, fingerprint):
        save_run(self.path, report)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS oi_discovery_preparations "
                       "(run_id TEXT PRIMARY KEY, target_session TEXT NOT NULL, prepared_at TEXT NOT NULL, "
                       "service_version TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS oi_discovery_bindings "
                       "(target_session TEXT PRIMARY KEY, run_id TEXT NOT NULL, fingerprint TEXT NOT NULL)")
            db.execute("BEGIN IMMEDIATE")
            # Record the receipt after acquiring the write transaction. A
            # busy database must not let a pre-open computation replace the
            # active binding after the open. Explicit clocks are test inputs.
            prepared_at = prepared_at or aware(_now())
            db.execute("INSERT OR IGNORE INTO oi_discovery_preparations VALUES(?,?,?,?)",
                       (report["id"], report["target_session"], prepared_at.isoformat(), SERVICE_VERSION))
            existing = db.execute("SELECT run_id FROM oi_discovery_bindings WHERE target_session=?",
                                  (report["target_session"],)).fetchone()
            if existing is None:
                db.execute("INSERT INTO oi_discovery_bindings VALUES(?,?,?)",
                           (report["target_session"], report["id"], fingerprint))
            elif prepared_at < _target_open(report["target_session"]):
                db.execute("UPDATE oi_discovery_bindings SET run_id=?,fingerprint=? WHERE target_session=?",
                           (report["id"], fingerprint, report["target_session"]))
        return prepared_at

    def refresh(self, now=None, force=False):
        """Prepare the latest completed import's next session, without network I/O.

        ``force`` requests a fresh source check; it never unfreezes an opened
        session or duplicates an unchanged report.
        """
        injected_now = aware(now) if now is not None else None
        now = injected_now or aware(_now())
        with self._lock:
            self._last_checked_at = now.isoformat()
            self._error = None
            if self.mode == "demo" or not self.path.exists():
                return self._status(now=now)
            try:
                source = self._latest_source(now)
                if source is None:
                    return self._status(now=now)
                target = next_session(source)
                bindings = self._bindings()
                previous = next((row for row in bindings if row["target_session"] == target), None)
                # Never backfill a report automatically for a target that has
                # already ended. Saved historical reports remain inspectable.
                if target < _current_session(now):
                    return self._status(now=now, latest_target=target)
                if previous and now >= _target_open(target):
                    return self._status(now=now, latest_target=target)
                metadata = self._input_metadata(target, now)
                input_hash = dataset_hash(metadata)
                checked_inputs = (target, input_hash, self._archive_signature(metadata))
                if previous and not force and self._checked_inputs == checked_inputs:
                    return self._status(now=now, latest_target=target)
                inputs = load_inputs(self.path, target, now.isoformat())
                assessment = self._cash_assessment(inputs, now)
                fingerprint = dataset_hash(inputs) + (":INR" if assessment else ":unknown")
                if previous is None or previous["fingerprint"] != fingerprint:
                    report = build_discovery(inputs, target, now.isoformat(), assessment=assessment)
                    # Receipt time is after computation, not the input cutoff.
                    # An explicit clock is used only by deterministic callers.
                    prepared_at = self._save(report, injected_now, fingerprint)
                    now = prepared_at
                # A concurrent import may have arrived between the two read
                # snapshots. It must be checked again on the next pass.
                self._checked_inputs = checked_inputs if dataset_hash(inputs) == input_hash else None
                return self._status(now=now, latest_target=target)
            except Exception:
                self._error = "Automatic discovery preparation is unavailable; saved reports remain unchanged."
                return self._status(now=now)

    def status(self, session=None):
        """Read saved discovery state only; never contact a feed or build history."""
        if session is not None and date.fromisoformat(session).isoformat() != session:
            raise ValueError("Use an ISO session date")
        with self._lock:
            return self._status(session=session, now=aware(_now()))

    def _status(self, session=None, *, now, latest_target=None):
        base = dict(mode=self.mode, service_version=SERVICE_VERSION, status="missing_imports",
                    message="Discovery is waiting for a completed prior-session CM/FO import.",
                    report=None, prepared_at=None, preparation_timing=None, active=False, stale=False,
                    frozen_for_session=False,
                    target_session=None, source_session=None, requested_session=session,
                    current_session=None, newest_target_session=None, pending_target_session=None,
                    missing_sessions=[], saved_sessions=[], last_checked_at=self._last_checked_at,
                    preparation_error=self._error)
        if self.mode == "demo":
            return dict(base, status="demo", message="Demo mode does not read or activate live discovery imports.")
        try:
            current = _current_session(now)
            base["current_session"] = current
            bindings = [row for row in self._bindings() if aware(row["prepared_at"]) <= now]
            base["saved_sessions"] = [dict(target_session=row["target_session"], prepared_at=row["prepared_at"],
                                           id=row["run_id"], counts=row["report"]["counts"]) for row in bindings]
            if latest_target is None and self.path.exists():
                source = self._latest_source(now)
                latest_target = next_session(source) if source else None
            newest = max([row["target_session"] for row in bindings] + ([latest_target] if latest_target else []), default=None)
            base["newest_target_session"] = newest
            base["pending_target_session"] = next((r["target_session"] for r in bindings
                                                    if r["target_session"] > now.date().isoformat()), None)
            selected = next((row for row in bindings if row["target_session"] == (session or current)), None)
            if selected is None and session is None and bindings:
                selected = bindings[0]
            if selected is None:
                if session:
                    return dict(base, status="missing_report", target_session=session,
                                message="No frozen discovery report was prepared for this session.")
                if latest_target and latest_target < current:
                    return dict(base, status="stale", stale=True, target_session=latest_target,
                                message="The newest completed import is too old for the current session; discovery is not active.")
                return dict(base, status="unavailable" if self._error else base["status"],
                            message=self._error or base["message"])
            report, target = selected["report"], selected["target_session"]
            stale = target < current
            prepared = aware(selected["prepared_at"])
            counts = report["counts"]
            quality = ("missing_history" if report["missing_sessions"] else "provisional" if counts["provisional"]
                       else "ready" if counts["eligible"] else "no_eligible")
            messages = {
                "missing_history": "Some required prior cash sessions are missing. Observed levels remain provisional.",
                "provisional": "Observed OI levels are ready; source units or independent expiry inventory remain unverified.",
                "ready": "The frozen discovery report passed its recorded eligibility checks.",
                "no_eligible": "No stocks passed the recorded discovery eligibility checks.",
            }
            status = "stale" if stale and session is None else "pending" if target > now.date().isoformat() else quality
            message = ("This report is stale and is not active for the current session." if status == "stale" else
                       "Next-session discovery is prepared. " + messages[quality] if status == "pending" else messages[quality])
            frozen = now >= _target_open(target)
            if frozen:
                message += " This session's report is frozen; later imports do not replace it."
            cash_end = session_policy(target, "cash", cas_eligible=True).get("continuous_end")
            return dict(base, status=status, quality_status=quality, message=message, report=report,
                        prepared_at=selected["prepared_at"], preparation_timing=("before_regular_open" if prepared < _target_open(target)
                                                                                else "late_or_retrospective"),
                        active=(target == current and target == now.date().isoformat()
                                and cash_end is not None and now < aware(cash_end)),
                        frozen_for_session=frozen, stale=stale, target_session=target,
                        source_session=report["source_session"], missing_sessions=report["missing_sessions"])
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return dict(base, status="unavailable", message="Discovery status is unavailable; saved reports remain unchanged.")

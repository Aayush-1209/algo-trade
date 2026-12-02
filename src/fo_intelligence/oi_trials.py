"""Immutable prospective candidates for the option OI-change filter comparison."""

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from .feed import IST


TRIAL_VERSION = "oi-change-comparison-1"


def _stamp(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    return result.astimezone(IST)


class OITrials:
    """Sample the first eligible candidate in each five-minute confirmation bucket."""

    def __init__(self, path, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown observation mode")
        self.path, self.mode = Path(path), mode
        self.status = "waiting for candidates"

    def record(self, candidate):
        try:
            confirmed = _stamp(candidate["confirmed_at"])
            session = date.fromisoformat(candidate["session"]).isoformat()
            minute = int(confirmed.timestamp() // 60)
            change = candidate["oi_change_pct"]
            if isinstance(change, bool) or not isinstance(change, (int, float)) or not math.isfinite(change):
                raise ValueError("Comparable finite OI change is required")
            # Reject stale backfills and cross-session/unfinished inputs. The live evaluator
            # supplies these six records from the last two completed source minutes.
            for pair in (candidate["input_snapshot"][name]
                         for name in ("cash", "selected_option", "opposite_option")):
                if len(pair) != 2:
                    raise ValueError("Two source endpoints are required")
                before, after = pair
                if (not before.get("continuity_id") or before["continuity_id"] != after.get("continuity_id")
                        or before.get("scope_id") != after.get("scope_id")
                        or before.get("identity") != after.get("identity")
                        or before.get("lot_size") != after.get("lot_size")):
                    raise ValueError("Candidate endpoints are not comparable")
                for offset, observation in enumerate(pair):
                    source = _stamp(observation["exchange_time"])
                    received = _stamp(observation["received_at"])
                    if (int(source.timestamp() // 60) != minute - 2 + offset
                            or source.date().isoformat() != session or received > confirmed
                            or not -5 <= (received - source).total_seconds() <= 60
                            or observation.get("quality") != "fresh"
                            or observation.get("mode", self.mode) != self.mode):
                        raise ValueError("Candidate observation is outside its prospective window")
            if (session != confirmed.date().isoformat()
                    or candidate["direction"] not in {"bullish", "bearish"}):
                raise ValueError("Candidate session or direction is invalid")
            bucket = minute // 5
            key = (self.mode, session, TRIAL_VERSION, candidate["symbol"], candidate["direction"], bucket)
            trial_id = hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()
            record = dict(candidate, id=trial_id, mode=self.mode, trial_version=TRIAL_VERSION,
                          rule_family="option_oi_comparison", sampling_bucket=bucket,
                          passes_oi_gate=change >= 2,
                          state="Recorded level candidate", confirmed_at=confirmed.isoformat())
            payload = json.dumps(record, allow_nan=False, separators=(",", ":"))
            with closing(sqlite3.connect(self.path, timeout=0.05)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS oi_trials (
                    mode TEXT NOT NULL, session TEXT NOT NULL, version TEXT NOT NULL,
                    symbol TEXT NOT NULL, direction TEXT NOT NULL, bucket INTEGER NOT NULL,
                    confirmed_at TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(mode,session,version,symbol,direction,bucket))""")
                inserted = db.execute("INSERT OR IGNORE INTO oi_trials VALUES(?,?,?,?,?,?,?,?)",
                                      (*key, confirmed.isoformat(), payload)).rowcount == 1
            self.status = "recording"
            return inserted
        except (sqlite3.Error, OSError, KeyError, ValueError, TypeError, OverflowError):
            self.status = "unavailable"
            return False

    @staticmethod
    def read_session(path, mode, session, as_of=None):
        """Read only. A pre-feature archive has no comparison candidates."""
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown observation mode")
        session = date.fromisoformat(session).isoformat()
        now = _stamp(as_of or datetime.now(IST))
        path = Path(path)
        if not path.exists():
            return []
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='oi_trials'").fetchone():
                return []
            rows = db.execute("""SELECT payload FROM oi_trials WHERE mode=? AND session=? AND version=?
                ORDER BY confirmed_at,symbol,direction""", (mode, session, TRIAL_VERSION))
            records = [json.loads(payload) for (payload,) in rows]
        try:
            return [record for record in records if _stamp(record["confirmed_at"]) <= now
                    and _stamp(record["as_of"]) <= now]
        except (KeyError, TypeError) as exc:
            raise ValueError("The stored candidate has invalid timestamps") from exc

    def for_session(self, session, as_of=None):
        try:
            return self.read_session(self.path, self.mode, session, as_of)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            self.status = "unavailable"
            return []

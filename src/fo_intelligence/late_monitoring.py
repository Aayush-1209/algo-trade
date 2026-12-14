"""Immutable same-day monitoring cohorts, separate from evening publications."""

import json
import math
import re
import uuid
from datetime import date, datetime

from .eod import VERSION
from .evening_oi import VERSION as OI_VERSION, DOMINANT_VERSION
from .feed import IST
from .forward_paths import _session_hours, _stamp
from .screening import canonical
from .sessions import next_session


class LateMonitoring:
    def __init__(self, store, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown monitoring mode.")
        self.store, self.mode = store, mode
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS late_monitoring (
                target_session TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE,
                run_id TEXT NOT NULL UNIQUE, activated_at TEXT NOT NULL,
                payload TEXT NOT NULL)""")

    def for_session(self, session):
        date.fromisoformat(session)
        if self.mode != "live":
            return None
        with self.store.connection() as db:
            row = db.execute("SELECT payload FROM late_monitoring WHERE target_session=?", (session,)).fetchone()
        return json.loads(row[0]) if row else None

    def sessions(self):
        if self.mode != "live":
            return []
        with self.store.connection() as db:
            return [row[0] for row in db.execute("SELECT target_session FROM late_monitoring ORDER BY target_session DESC")]

    def activate(self, run_id, now=None):
        if self.mode != "live":
            raise ValueError("Open the live workspace to start monitoring a real scan.")
        now = _stamp(now or datetime.now(IST))
        today = now.date().isoformat()
        hours, _ = _session_hours(today)
        if not hours:
            raise ValueError("Monitoring requires a verified regular trading session.")
        saved = self.store.get(run_id)
        if (not saved or saved.get("kind") != "real_eod" or saved.get("publication_eligible") is not True
                or saved.get("strategy_version") not in (VERSION, OI_VERSION, DOMINANT_VERSION)):
            raise ValueError("Choose a data-ready real scan using the current rules.")
        source = saved.get("session")
        if (saved.get("next_session") != today or not isinstance(source, str)
                or next_session(source) != today):
            raise ValueError("Choose a scan for today's trading session. Historical and future lists cannot start now.")
        try:
            created = _stamp(saved["created_at"])
            cutoff = _stamp(saved["cutoff"])
            imports = saved["input_dataset"]["imports"]
            if (created > now or cutoff > created or not imports
                    or any(_stamp(item["imported_at"]) > cutoff for item in imports)):
                raise ValueError("Input timing is not prospective.")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("The scan must have valid input and creation times before activation.") from exc

        rows = self._selected_rows(saved)
        # The date primary key and this write transaction serialize simultaneous
        # clicks. Never replace a cohort or move its original activation time.
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT run_id,payload FROM late_monitoring WHERE target_session=?", (today,)).fetchone()
            if old:
                if old[0] != run_id:
                    raise ValueError("A different late scan is already being monitored for today. Its start time and evidence are preserved.")
                cohort = json.loads(old[1])
                if _stamp(cohort["activated_at"]) > now:
                    raise ValueError("Monitoring cannot be backdated before its recorded start.")
                return cohort
            if now.timestamp() >= hours[1]:
                raise ValueError("Today's regular session has closed. Monitoring cannot start retrospectively.")
            stamp = now.isoformat()
            cohort = dict(id=uuid.uuid4().hex, run_id=run_id, source_session=source,
                          target_session=today, activated_at=stamp, created_at=stamp,
                          run_created_at=saved["created_at"], classification="late_monitoring",
                          strategy_version=saved["strategy_version"], input_hash=saved["input_hash"],
                          symbols=[row["symbol"] for row in rows], rows=rows)
            payload = canonical(cohort)
            db.execute("INSERT INTO late_monitoring VALUES(?,?,?,?,?)",
                       (today, cohort["id"], run_id, stamp, payload))
        return json.loads(payload)

    @staticmethod
    def _selected_rows(saved):
        try:
            selected = [row for row in saved["results"] if row["status"] == "selected"]
            if not 1 <= len(selected) <= 20 or len(selected) != saved["selected_count"]:
                raise ValueError("Expected between one and twenty selected stocks.")
            symbols, ranks, rows = set(), set(), []
            for candidate in selected:
                symbol, rank = candidate["symbol"], candidate["rank"]
                bias = candidate["analysis"]["bias"]
                close = candidate["input"]["close"]
                if (not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]{0,29}", symbol)
                        or symbol in symbols or type(rank) is not int or rank < 1 or rank in ranks
                        or bias not in {"bullish", "bearish"}
                        or isinstance(close, bool) or not isinstance(close, (int, float))
                        or not math.isfinite(close) or close <= 0):
                    raise ValueError("A selected stock has invalid evidence.")
                symbols.add(symbol)
                ranks.add(rank)
                rows.append(dict(symbol=symbol, rank=rank, bias=bias, signal_close=close,
                                 company_name=candidate.get("company_name", symbol),
                                 selection_evidence=candidate["analysis"]))
            if ranks != set(range(1, len(selected) + 1)):
                raise ValueError("Selected ranks are incomplete.")
            return sorted(rows, key=lambda row: row["rank"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("This scan's selected stocks or evidence are invalid. Run a fresh scan.") from exc

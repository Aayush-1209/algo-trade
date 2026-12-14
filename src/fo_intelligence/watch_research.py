"""Saved daily research boards and personal favourites, separate from monitoring."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from .eod import VERSION
from .evening_oi import VERSION as OI_VERSION, DOMINANT_VERSION
from .feed import IST


class WatchResearch:
    def __init__(self, path, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown workspace mode.")
        self.path, self.mode = Path(path), mode
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS research_favourites (
                    mode TEXT NOT NULL, symbol TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(mode,symbol));
                CREATE TABLE IF NOT EXISTS research_watch_snapshots (
                    mode TEXT NOT NULL, run_id TEXT NOT NULL, target_session TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(mode,run_id));
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            with db:
                yield db

    def favorites(self):
        with self.connection() as db:
            return [row[0] for row in db.execute("SELECT symbol FROM research_favourites WHERE mode=? ORDER BY symbol", (self.mode,))]

    def set_favorite(self, symbol, enabled):
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol) or type(enabled) is not bool:
            raise ValueError("Use an exchange symbol and a true/false favourite choice.")
        with self.connection() as db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO research_favourites VALUES(?,?,?)", (self.mode, symbol, datetime.now(IST).isoformat()))
            else:
                db.execute("DELETE FROM research_favourites WHERE mode=? AND symbol=?", (self.mode, symbol))
        return self.favorites()

    def board(self, research_store, now=None):
        # Existing scan payloads are immutable. Read all dates, not just the recent-50 page;
        # many same-day rescans must not hide the preceding three trading sessions.
        if self.mode == "live":
            with research_store.connection() as db:
                runs = db.execute("SELECT payload FROM eod_runs ORDER BY created_at,id").fetchall()
            with self.connection() as db:
                for record in runs:
                    run = json.loads(record[0])
                    selected = [row for row in run.get("results", []) if row.get("status") == "selected"]
                    if (run.get("kind") != "real_eod" or run.get("publication_eligible") is not True
                            or not selected or not run.get("next_session")
                            or len(selected) != run.get("selected_count")):
                        continue
                    rows = []
                    for row in selected:
                        a = row.get("analysis") or {}
                        m = a.get("metrics") or {}
                        rows.append(dict(symbol=row["symbol"], company=row.get("company_name", row["symbol"]),
                                         rank=row.get("rank"), bias=a.get("bias"), score=a.get("score"),
                                         close=m.get("close", row.get("input", {}).get("close")),
                                         day_pct=m.get("day_change_pct"), futures_oi=m.get("future_oi"),
                                         oi_change=m.get("future_oi_change"), oi_change_pct=m.get("future_oi_change_pct"),
                                         pcr=m.get("pcr"), pcr_scope=m.get("pcr_scope"), volume=m.get("volume"),
                                         call_level=m.get("call_oi_concentration"), put_level=m.get("put_oi_concentration"),
                                         reasons=a.get("evidence", []), conflicts=a.get("conflicts", []),
                                         setup=a.get("setup"), next_day=a.get("next_day")))
                    payload = dict(id=run["id"], run_id=run["id"], target_session=run["next_session"],
                                   signal_session=run["session"], created_at=run["created_at"],
                                   strategy_version=run["strategy_version"], rows=rows)
                    db.execute("INSERT OR IGNORE INTO research_watch_snapshots VALUES(?,?,?,?,?)",
                               (self.mode, run["id"], run["next_session"], run["created_at"], json.dumps(payload, allow_nan=False)))
        with self.connection() as db:
            records = db.execute("SELECT payload FROM research_watch_snapshots WHERE mode=? ORDER BY target_session DESC,created_at DESC,run_id DESC", (self.mode,)).fetchall()
        lists, seen = [], set()
        for record in records:
            item = json.loads(record[0])
            if item["target_session"] in seen:
                continue
            seen.add(item["target_session"])
            item["publication_state"] = research_store.publication_from_run(item["id"]) or "unpublished"
            item["current_rules"] = item["strategy_version"] in (VERSION, OI_VERSION, DOMINANT_VERSION)
            lists.append(item)
        return dict(mode=self.mode, favorites=self.favorites(), lists=lists,
                    default_list_id=lists[0]["id"] if lists else None,
                    saved_versions=len(records), storage="data/workspace.sqlite3",
                    message="Research lists retain all saved sessions. Hearts do not change scan ranks or live subscriptions.")

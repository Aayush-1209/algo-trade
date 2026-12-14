"""Local opt-in evening fetch and scan. NSE final file availability controls completion."""

import threading
from datetime import datetime, time, timedelta

from .feed import IST
from .sessions import is_session, next_session


def preserved_publication(store, session):
    """Keep a published, data-ready list for the same completed signal session."""
    target = next_session(session)
    publication = store.publication_for(target)
    if (not publication or publication.get("source_session") != session
            or publication.get("target_session") != target
            or publication.get("state") not in ("pending", "active")):
        return None
    saved = store.get(publication["run_id"])
    if (not saved or saved.get("kind") != "real_eod" or not saved.get("publication_eligible")
            or saved.get("session") != session or saved.get("next_session") != target):
        return None
    return dict(saved, publication=publication, retained_publication=True)


class EveningJob:
    def __init__(self, store, fetch_session, scan_session, live=True, record_retained=None):
        self.store = store
        self.fetch_session = fetch_session
        self.scan_session = scan_session
        self.record_retained = record_retained
        self.live = live
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS evening_schedule(
                id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER DEFAULT 0,
                last_session TEXT, last_run_id TEXT, next_retry_at TEXT,
                status TEXT DEFAULT 'idle', detail TEXT DEFAULT '')""")
            db.execute("INSERT OR IGNORE INTO evening_schedule(id) VALUES (1)")

    def state(self):
        with self.store.connection() as db:
            row = db.execute("SELECT enabled,last_session,last_run_id,next_retry_at,status,detail FROM evening_schedule WHERE id=1").fetchone()
        return {"enabled": bool(row[0]), "last_session": row[1], "last_run_id": row[2],
                "next_retry_at": row[3], "status": row[4], "detail": row[5],
                "run_after": "18:30", "timezone": "Asia/Kolkata", "available": self.live}

    def set_enabled(self, enabled):
        if not self.live:
            raise ValueError("Open the live workspace to configure scheduled research.")
        with self.store.connection() as db:
            db.execute("UPDATE evening_schedule SET enabled=? WHERE id=1", (int(enabled),))
        self.wake.set()
        return self.state()

    def step(self, now=None):
        now = (now or datetime.now(IST)).astimezone(IST)
        session = now.date().isoformat()
        state = self.state()
        if not self.live or not state["enabled"] or self.stop.is_set() or now.time() < time(18, 30):
            return
        if state["last_session"] == session:
            return
        try:
            if not is_session(session):
                return
            result = preserved_publication(self.store, session)
            if result is None:
                if state["next_retry_at"] and now < datetime.fromisoformat(state["next_retry_at"]):
                    return
                self.fetch_session(session)
                if self.stop.is_set() or not self.state()["enabled"]:
                    return
                result = preserved_publication(self.store, session) or self.scan_session(session)
            detail = (f"{result['selected_count']} selected for {result['next_session']}." if result.get("publication")
                      else "Scan saved. Review coverage and publication status in the evening shortlist.")
            if result.get("retained_publication"):
                detail = f"Existing {result['selected_count']}-stock shortlist retained for {result['next_session']}."
                if self.record_retained:
                    self.record_retained(result)
            if result.get("pair_message"):
                detail += " " + result["pair_message"]
            with self.store.connection() as db:
                db.execute("UPDATE evening_schedule SET last_session=?,last_run_id=?,next_retry_at=NULL,status='completed',detail=? WHERE id=1",
                           (session, result["id"], detail))
        except (ValueError, OSError) as exc:
            with self.store.connection() as db:
                db.execute("UPDATE evening_schedule SET next_retry_at=?,status='retry scheduled',detail=? WHERE id=1",
                           ((now + timedelta(minutes=20)).isoformat(), str(exc)[:260]))

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.step()
            except Exception:
                # Keep an archive or storage failure isolated from the live feed.
                import logging
                logging.getLogger(__name__).warning("Evening job interrupted; the scheduler will check again.")
            self.wake.wait(60)
            self.wake.clear()

    def start(self):
        if self.live:
            self.thread = threading.Thread(target=self._loop, name="evening-bhavcopy", daemon=True)
            self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=2)

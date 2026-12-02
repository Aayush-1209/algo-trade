"""Whole-stream activity checks and durable, credential-free lifecycle history."""

import sqlite3
import threading
from collections import deque
from contextlib import closing


class StreamRecovery:
    silence_seconds = 90
    max_attempts = 2

    def __init__(self):
        self.state = "idle"
        self.since = None
        self.last_tick = None
        self.last_tick_at = None
        self.healthy_since = None
        self.armed_since = None
        self.armed_day = None
        self.last_attempt = None
        self.attempts = 0
        self.sdk_retries = 0
        self.queued = False

    def transition(self, state, now):
        self.state, self.since = state, now
        self.healthy_since = None
        if state == "waiting for quotes":
            self.sdk_retries = 0

    def tick(self, now, stamp):
        if self.healthy_since is None or (self.last_tick is not None and now - self.last_tick > 30):
            self.healthy_since = now
        if now - self.healthy_since >= 60:
            self.attempts = 0
        self.last_tick = now
        self.last_tick_at = stamp.isoformat()
        self.state = "receiving"

    def arm(self, session, now):
        if session != self.armed_day:
            self.armed_day = session
            self.armed_since = now if session else None

    def due_action(self, now):
        if self.armed_since is None or self.since is None:
            return None
        baseline = max(self.armed_since, self.since)
        if self.last_attempt is not None:
            baseline = max(baseline, self.last_attempt)
        if self.state == "SDK retries exhausted":
            return "restart" if now - baseline >= self.silence_seconds else None
        if self.state in {"waiting for quotes", "receiving"}:
            if self.last_tick is not None:
                baseline = max(baseline, self.last_tick)
            return "drop" if now - baseline >= self.silence_seconds else None
        return None

    def action(self, now):
        return self.due_action(now) if self.attempts < self.max_attempts else None

    def snapshot(self, now):
        return {"state": self.state, "armed": self.armed_since is not None,
                "last_tick_at": self.last_tick_at,
                "seconds_since_tick": round(max(0, now - self.last_tick), 1) if self.last_tick is not None else None,
                "attempts": self.attempts, "max_attempts": self.max_attempts,
                "needs_attention": self.attempts >= self.max_attempts and self.due_action(now) is not None,
                "silence_seconds": self.silence_seconds, "sdk_retries": self.sdk_retries}


class StreamJournal:
    """Callbacks enqueue transitions; only the recorder writes them to SQLite."""

    def __init__(self, path, mode, session_id):
        self.path, self.mode, self.session_id = path, mode, session_id
        self.sequence = 0
        self.pending = deque(maxlen=512)
        self.lock = threading.Lock()
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS stream_events (
                mode TEXT, session_id TEXT, sequence INTEGER, stamp TEXT, title TEXT, detail TEXT,
                PRIMARY KEY(mode, session_id, sequence))""")
            db.execute("CREATE INDEX IF NOT EXISTS stream_event_time ON stream_events(mode, stamp)")

    def recent(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            return [dict(time=stamp, title=title, detail=detail) for stamp, title, detail in db.execute(
                "SELECT stamp,title,detail FROM stream_events WHERE mode=? ORDER BY stamp DESC,rowid DESC LIMIT 20",
                (self.mode,))]

    def add(self, event):
        with self.lock:
            self.sequence += 1
            self.pending.append((self.mode, self.session_id, self.sequence, event["time"], event["title"], event["detail"]))

    def flush(self):
        with self.lock:
            pending = list(self.pending)
        if not pending:
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
                db.executemany("INSERT OR IGNORE INTO stream_events VALUES(?,?,?,?,?,?)", pending)
        except sqlite3.Error:
            return  # Retry queued entries on the next recorder pass.
        with self.lock:
            while self.pending and self.pending[0][2] <= pending[-1][2]:
                self.pending.popleft()

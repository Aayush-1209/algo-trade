"""Read-only OI replay from verified cold files, separate from live storage.

The disposable cache is only a query index. It is never an observation source or
an operational database. A manifest proves which files were expected; neither a
manifest nor this cache proves that an entire market session was captured.
"""

import hashlib
import json
import sqlite3
import tempfile
import threading
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

from .cold_archive import ArchiveError, ColdArchive, SCHEMA, _mode, _session
from .observation_store import _valid_identity


SCOPE = (
    "Saved sampled observations only. File completeness does not establish full "
    "market-session capture. Missing minutes, timestamps and contract coverage "
    "remain missing; working recordings are not merged into this replay."
)


class _ReplayStore:
    """A session handle, not an unpinned reference to an evictable file."""

    max_gap_seconds = 120

    def __init__(self, owner, session):
        self._owner, self.session, self.mode = owner, session, owner.mode
        self.archive_metadata = None

    def connection(self):
        return self._owner._connection(self.session, self)


class ArchiveReplay:
    def __init__(self, directory, mode="live", *, cache_sessions=2):
        self.mode = _mode(mode)
        if type(cache_sessions) is not int or not 1 <= cache_sessions <= 4:
            raise ArchiveError("Archive replay cache must hold one to four sessions")
        self.archive = ColdArchive(directory)
        self._limit = cache_sessions
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._temporary = None
        self._closed = False

    @staticmethod
    def _description(session, inventory):
        files = [item for item in inventory["files"] if item["session"] == session]
        issues = sorted({item["error"] for item in inventory.get("errors", [])
                         if item.get("session") in (None, session)})
        manifested = sum(bool(item.get("manifested")) for item in files)
        completeness = ("incomplete" if issues else
                        "expected_files_present" if files and manifested == len(files) else
                        "mixed" if manifested else "inventory_only")
        counts = [item.get("rows") for item in files]
        return {"session": session, "files": len(files),
                "rows": sum(counts) if counts and all(type(n) is int for n in counts) else None,
                "completeness": completeness, "issues": issues, "verified": False, "scope": SCOPE}

    def catalog(self):
        """List expected/discovered sessions without decompressing quote files."""
        with self._lock:
            self._check_open()
            inventory = self.archive.inventory(self.mode)
            sessions = {item["session"] for item in inventory["files"]}
            sessions.update(item["session"] for item in inventory.get("errors", [])
                            if item.get("session"))
            return {"mode": self.mode,
                    "sessions": [self._description(day, inventory) for day in sorted(sessions, reverse=True)],
                    "issues": sorted({item["error"] for item in inventory.get("errors", [])
                                      if item.get("session") is None}), "scope": SCOPE}

    def _check_open(self):
        if self._closed:
            raise ArchiveError("Archive replay is closed")

    def _inventory(self, session):
        inventory = self.archive.inventory(self.mode, session=session)
        detail = self._description(session, inventory)
        if detail["issues"]:
            raise ArchiveError("Saved archive is incomplete or its manifest could not be verified")
        files = [item for item in inventory["files"] if item["session"] == session]
        if not files:
            raise ArchiveError("No saved archive files exist for this session")
        return inventory, files, detail

    def _fingerprint(self, inventory, files):
        # Inventory checks manifest hashes/content on every call. Chunk stat
        # changes invalidate the fully verified cache, without decompressing
        # tens of thousands of observations for every slider movement.
        signature = [inventory]
        for item in files:
            path, _, _, _, _ = self.archive._location(item["path"])
            try:
                info = path.stat()
            except OSError as exc:
                raise ArchiveError("A saved archive file is missing or unreadable") from exc
            signature.append((item["path"], str(path.resolve()), info.st_size,
                              info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino))
        return hashlib.sha256(json.dumps(signature, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _ensure(self, session):
        self._check_open()
        session = _session(session)
        inventory, files, detail = self._inventory(session)
        fingerprint = self._fingerprint(inventory, files)
        prior = self._cache.get(session)
        if prior and prior["fingerprint"] == fingerprint:
            self._cache.move_to_end(session)
            return prior
        if prior:
            prior["path"].unlink(missing_ok=True)
            del self._cache[session]
        path = None
        try:
            if self._temporary is None:
                self._temporary = tempfile.TemporaryDirectory(prefix="fo-archive-replay-")
            path = Path(self._temporary.name) / (uuid.uuid4().hex + ".sqlite3")
            db = sqlite3.connect(path)
            try:
                db.executescript(SCHEMA)
                db.execute("""CREATE TABLE replay_versions (
                    mode TEXT, identity TEXT, session TEXT, bucket INTEGER, source_epoch REAL,
                    received_epoch REAL, payload_hash TEXT,
                    PRIMARY KEY(mode,identity,session,bucket,source_epoch))""")
                with db:
                    for item in files:
                        count = 0
                        for row in self.archive.iter_rows(item["path"]):
                            if row[0] != self.mode or row[2] != session or not _valid_identity(row[1]):
                                raise ArchiveError("Archive observation identity or session is invalid")
                            count += 1
                            version = (row[5], hashlib.sha256(row[6].encode("utf-8")).hexdigest())
                            old = db.execute("""SELECT received_epoch,payload_hash FROM replay_versions
                                WHERE mode=? AND identity=? AND session=? AND bucket=? AND source_epoch=?""",
                                             row[:5]).fetchone()
                            if old is not None and tuple(old) != version:
                                raise ArchiveError("Conflicting archived observations share a source timestamp")
                            db.execute("INSERT OR IGNORE INTO replay_versions VALUES(?,?,?,?,?,?,?)",
                                       (*row[:5], *version))
                            db.execute("""INSERT INTO observations VALUES(?,?,?,?,?,?,?)
                                ON CONFLICT(mode,identity,session,bucket) DO UPDATE SET
                                source_epoch=excluded.source_epoch, received_epoch=excluded.received_epoch,
                                payload=excluded.payload WHERE excluded.source_epoch>observations.source_epoch""", row)
                        if item.get("rows") is not None and item["rows"] != count:
                            raise ArchiveError("Archive row count differs from its manifest")
                    detail["rows"] = db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
                    db.execute("DROP TABLE replay_versions")
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ArchiveError("Archive replay query cache could not be verified")
            finally:
                db.close()
            after, after_files, _ = self._inventory(session)
            if self._fingerprint(after, after_files) != fingerprint:
                raise ArchiveError("Saved archive changed while opening; refresh and try again")
            detail["verified"] = True
            entry = {"path": path, "fingerprint": fingerprint, "metadata": detail}
            self._cache[session] = entry
            while len(self._cache) > self._limit:
                _, expired = self._cache.popitem(last=False)
                expired["path"].unlink(missing_ok=True)
            return entry
        except (OSError, sqlite3.Error) as exc:
            if path is not None:
                path.unlink(missing_ok=True)
            raise ArchiveError("Could not prepare the saved recording for replay") from exc
        except Exception:
            if path is not None:
                path.unlink(missing_ok=True)
            raise

    def store_for(self, session):
        session = _session(session)
        with self._lock:
            self._ensure(session)
        return _ReplayStore(self, session)

    def metadata(self, session):
        with self._lock:
            return dict(self._ensure(_session(session))["metadata"])

    @contextmanager
    def _connection(self, session, handle=None):
        # Keep the lock through the query transaction: an LRU eviction, changed
        # archive or shutdown can never remove a file under an active reader.
        with self._lock:
            entry = self._ensure(session)
            db = sqlite3.connect(entry["path"].as_uri() + "?mode=ro", uri=True)
            try:
                db.execute("PRAGMA query_only=ON")
                if handle is not None:
                    handle.archive_metadata = dict(entry["metadata"])
                yield db
            finally:
                db.close()

    def close(self):
        with self._lock:
            self._closed = True
            self._cache.clear()
            if self._temporary is not None:
                self._temporary.cleanup()
                self._temporary = None

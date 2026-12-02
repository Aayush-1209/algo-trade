"""Verified, content-addressed cold storage for sampled observation rows.

Chunks are independent gzip JSONL files. Nothing here deletes source rows or
opens a broker connection. A successful preserve verifies the durable file before
returning, so callers can retain source rows if any archive operation fails.
"""

import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import zlib
from datetime import date, datetime
from pathlib import Path


COLUMNS = ("mode", "identity", "session", "bucket", "source_epoch", "received_epoch", "payload")
FORMAT = "fo-observations-cold"
VERSION = 1
MANIFEST_FORMAT = "fo-observations-manifest"
MANIFEST_SCOPE = ("Completeness covers only files listed by saved manifests, not every market minute. "
                  "Older files without manifests have unknown inventory completeness.")
CHUNK_ROWS = 5000
MAX_BYTES = 64 * 1024 * 1024
SCHEMA = """
CREATE TABLE observations (
    mode TEXT NOT NULL CHECK(mode IN ('live','demo')), identity TEXT NOT NULL,
    session TEXT NOT NULL, bucket INTEGER NOT NULL, source_epoch REAL NOT NULL,
    received_epoch REAL NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(mode,identity,session,bucket));
CREATE INDEX observations_time ON observations(mode,source_epoch);
CREATE TABLE observation_eod (
    mode TEXT NOT NULL, identity TEXT NOT NULL, session TEXT NOT NULL,
    known_epoch REAL NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(mode,identity,session));
"""


class ArchiveError(ValueError):
    """Safe archive failure; source rows must remain available."""


def _reject_constant(_value):
    raise ArchiveError("Archive contains non-finite numbers")


def _json(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _load(value):
    try:
        return json.loads(value, parse_constant=_reject_constant)
    except (TypeError, ValueError) as exc:
        raise ArchiveError("Invalid archive JSON") from exc


def _mode(mode):
    if mode not in ("live", "demo"):
        raise ArchiveError("Archive mode must be live or demo")
    return mode


def _session(value):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError()
        return value
    except (TypeError, ValueError) as exc:
        raise ArchiveError("Invalid archive session") from exc


def _row(value, mode=None, session=None):
    if not isinstance(value, (list, tuple)) or len(value) != len(COLUMNS):
        raise ArchiveError("Invalid observation row schema")
    own_mode, identity, own_session, bucket, source, received, payload = value
    _mode(own_mode)
    _session(own_session)
    if (mode is not None and own_mode != mode) or (session is not None and own_session != session):
        raise ArchiveError("Archive mixes modes or sessions")
    if not isinstance(identity, str) or len(identity) > 200 or not identity.startswith(("NSE:", "NFO:")):
        raise ArchiveError("Invalid observation identity")
    if isinstance(bucket, bool) or not isinstance(bucket, int) or bucket < 0:
        raise ArchiveError("Invalid observation bucket")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
           for v in (source, received)):
        raise ArchiveError("Invalid observation timestamps")
    if not isinstance(payload, str):
        raise ArchiveError("Observation payload must remain text")
    body = _load(payload)
    if not isinstance(body, dict) or any(body.get(key) != expected for key, expected in
                                       (("mode", own_mode), ("session", own_session), ("identity", identity))):
        raise ArchiveError("Observation metadata does not match its key")
    try:
        for key, epoch in (("exchange_time", source), ("received_at", received)):
            stamp = datetime.fromisoformat(body[key])
            if stamp.tzinfo is None or stamp.utcoffset() is None or abs(stamp.timestamp() - epoch) > 0.000001:
                raise ValueError()
        if datetime.fromisoformat(body["exchange_time"]).date().isoformat() != own_session:
            raise ValueError()
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
        raise ArchiveError("Observation timestamps do not match its payload") from exc
    return tuple(value)


def _sync_directory(directory):
    # Windows does not expose a directory fd suitable for fsync. The file itself
    # is fsynced before publication on every platform.
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _publish_new(temporary, target):
    """Publish a complete file atomically without replacing an existing target."""
    if os.name == "nt":
        # Windows rename refuses an existing destination; unlike hard links it
        # also works under ordinary restricted Windows accounts/filesystems.
        os.rename(temporary, target)
    else:
        os.link(temporary, target)


class ColdArchive:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def _location(self, file):
        path = Path(file)
        path = path if path.is_absolute() else self.directory / path
        try:
            relative = path.resolve().relative_to(self.directory)
        except (OSError, ValueError) as exc:
            raise ArchiveError("Archive file is outside its directory") from exc
        parts = relative.parts
        if len(parts) != 3 or not re.fullmatch(r"[0-9a-f]{64}\.jsonl\.gz", parts[-1]):
            raise ArchiveError("Invalid archive file path")
        _mode(parts[0])
        _session(parts[1])
        return path, relative, parts[-1].split(".")[0], parts[0], parts[1]

    def _manifest_location(self, file):
        path = Path(file)
        path = path if path.is_absolute() else self.directory / path
        try:
            relative = path.resolve().relative_to(self.directory)
        except (OSError, ValueError) as exc:
            raise ArchiveError("Manifest is outside its directory") from exc
        parts = relative.parts
        if (len(parts) != 3 or parts[0] != "manifests"
                or not re.fullmatch(r"[0-9a-f]{64}\.json", parts[-1])):
            raise ArchiveError("Invalid manifest path")
        _mode(parts[1])
        return path, relative, parts[-1][:-5], parts[1]

    def _manifest_body(self, body, mode):
        if (not isinstance(body, dict) or set(body) !=
                {"format", "version", "kind", "mode", "files", "rows", "boundary"}
                or body["format"] != MANIFEST_FORMAT or type(body["version"]) is not int
                or body["version"] != VERSION or body["mode"] != mode
                or body["kind"] not in {"batch", "snapshot"}
                or not isinstance(body["files"], list)):
            raise ArchiveError("Invalid archive manifest")
        previous = None
        for item in body["files"]:
            if not isinstance(item, dict) or set(item) != {"path", "sha256", "mode", "session", "rows"}:
                raise ArchiveError("Invalid manifest file entry")
            if not isinstance(item["path"], str):
                raise ArchiveError("Invalid manifest file path")
            _, relative, digest, own_mode, session = self._location(item["path"])
            if (relative.as_posix() != item["path"] or own_mode != mode or item["mode"] != mode
                    or item["sha256"] != digest or item["session"] != session
                    or type(item["rows"]) is not int or not 1 <= item["rows"] <= CHUNK_ROWS
                    or (previous is not None and item["path"] <= previous)):
                raise ArchiveError("Inconsistent manifest file entry")
            previous = item["path"]
        if type(body["rows"]) is not int or body["rows"] != sum(item["rows"] for item in body["files"]):
            raise ArchiveError("Manifest row count does not match its files")
        boundary = body["boundary"]
        if body["kind"] == "batch":
            if boundary is not None or not body["files"]:
                raise ArchiveError("Invalid batch manifest boundary")
        else:
            if not isinstance(boundary, dict) or set(boundary) != {
                    "first_epoch", "last_epoch", "first_session", "last_session"}:
                raise ArchiveError("Invalid snapshot boundary")
            if body["rows"] == 0:
                if any(value is not None for value in boundary.values()):
                    raise ArchiveError("Invalid empty snapshot boundary")
            else:
                for name in ("first_epoch", "last_epoch"):
                    value = boundary[name]
                    if type(value) not in (int, float) or not math.isfinite(value):
                        raise ArchiveError("Invalid snapshot timestamps")
                first, last = _session(boundary["first_session"]), _session(boundary["last_session"])
                if (boundary["first_epoch"] > boundary["last_epoch"] or first > last
                        or first != min(item["session"] for item in body["files"])
                        or last != max(item["session"] for item in body["files"])):
                    raise ArchiveError("Inconsistent snapshot boundary")
        return body

    def _read_manifest(self, file):
        path, relative, digest, mode = self._manifest_location(file)
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
                raise ArchiveError("Manifest checksum or size validation failed")
            body = self._manifest_body(_load(data.decode("ascii")), mode)
            if data != (_json(body) + "\n").encode("ascii"):
                raise ArchiveError("Manifest encoding is not canonical")
            return {"path": relative.as_posix(), "id": digest, **body}
        except ArchiveError:
            raise
        except (OSError, UnicodeError, ValueError, TypeError) as exc:
            raise ArchiveError("Manifest verification failed") from exc

    def write_manifest(self, files, mode, *, kind="batch", boundary=None):
        """Durably publish expected files; callers have already verified chunks.

        The manifest cannot establish that all market minutes were captured. A
        snapshot boundary describes only the rows retained in its read transaction.
        """
        mode = _mode(mode)
        unique = {}
        for item in files:
            if item["path"] in unique and unique[item["path"]] != item:
                raise ArchiveError("Conflicting manifest file declarations")
            unique[item["path"]] = dict(item)
        body = self._manifest_body({"format": MANIFEST_FORMAT, "version": VERSION,
                "kind": kind, "mode": mode, "files": sorted(unique.values(), key=lambda item: item["path"]),
                "rows": sum(item["rows"] for item in unique.values()), "boundary": boundary}, mode)
        data = (_json(body) + "\n").encode("ascii")
        if len(data) > MAX_BYTES:
            raise ArchiveError("Manifest exceeds size bound")
        digest = hashlib.sha256(data).hexdigest()
        relative = Path("manifests") / mode / (digest + ".json")
        path, *_ = self._manifest_location(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._manifest_location(relative)
        temporary = None
        try:
            if not path.exists():
                with tempfile.NamedTemporaryFile(prefix=".manifest-", suffix=".tmp", dir=path.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    _publish_new(temporary, path)
                except FileExistsError:
                    pass
                _sync_directory(path.parent)
            result = self._read_manifest(relative)
            if any(not self._location(item["path"])[0].is_file() for item in body["files"]):
                raise ArchiveError("A manifest chunk is missing")
            return result
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _read(self, path, digest, mode, session):
        try:
            with gzip.open(path, "rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
                raise ArchiveError("Archive checksum or size validation failed")
            lines = data.decode("ascii").splitlines()
            if not lines or not data.endswith(b"\n"):
                raise ArchiveError("Incomplete archive")
            header = _load(lines[0])
            expected = {"format": FORMAT, "version": VERSION, "columns": list(COLUMNS),
                        "mode": mode, "session": session, "rows": len(lines) - 1}
            if header != expected or not 1 <= len(lines) - 1 <= CHUNK_ROWS:
                raise ArchiveError("Unsupported or inconsistent archive header")
            rows = [_row(_load(line), mode, session) for line in lines[1:]]
            # Reject alternative JSON encodings even if a renamed file hashes;
            # deterministic bytes make repeated archive attempts idempotent.
            canonical = (_json(header) + "\n" + "".join(_json(row) + "\n" for row in rows)).encode("ascii")
            if canonical != data:
                raise ArchiveError("Archive encoding is not canonical")
            return rows
        except ArchiveError:
            raise
        except (OSError, EOFError, UnicodeError, ValueError, zlib.error) as exc:
            raise ArchiveError("Archive verification failed") from exc

    def _verified(self, file):
        path, relative, digest, mode, session = self._location(file)
        rows = self._read(path, digest, mode, session)
        manifest = {"path": relative.as_posix(), "sha256": digest, "mode": mode,
                    "session": session, "rows": len(rows)}
        return manifest, rows

    def verify_file(self, file):
        return self._verified(file)[0]

    def iter_rows(self, file):
        # Verify the entire gzip, digest, header and every row before exposing any.
        return iter(self._verified(file)[1])

    def _preserve_group(self, mode, session, rows):
        rows = sorted(rows, key=lambda row: (row[1], row[3], row[4], row[5], row[6]))
        header = {"format": FORMAT, "version": VERSION, "columns": list(COLUMNS),
                  "mode": mode, "session": session, "rows": len(rows)}
        data = (_json(header) + "\n" + "".join(_json(row) + "\n" for row in rows)).encode("ascii")
        if len(data) > MAX_BYTES:
            raise ArchiveError("Archive chunk exceeds size bound")
        digest = hashlib.sha256(data).hexdigest()
        relative = Path(mode) / session / (digest + ".jsonl.gz")
        path, _, _, _, _ = self._location(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Check again after mkdir, including existing redirected/symlink parents.
        self._location(relative)
        if path.exists():
            return self.verify_file(relative)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix=".archive-", suffix=".tmp", dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as zipped:
                    zipped.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            self._read(temporary, digest, mode, session)
            try:
                _publish_new(temporary, path)
            except FileExistsError:
                pass
            _sync_directory(path.parent)
            return self.verify_file(relative)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def preserve(self, rows):
        """Return verified manifests; a failure never changes source storage.

        Input may be an iterator. Groups are split into at most 5,000 rows. Files
        written before a later failure remain valid and can be retried safely.
        """
        groups, result = {}, []
        for value in rows:
            row = _row(tuple(value))
            key = row[0], row[2]
            group = groups.setdefault(key, [])
            group.append(row)
            if len(group) == CHUNK_ROWS:
                result.append(self._preserve_group(*key, group))
                groups[key] = []
        for key in sorted(groups):
            if groups[key]:
                result.append(self._preserve_group(*key, groups[key]))
        for mode in sorted({item["mode"] for item in result}):
            self.write_manifest([item for item in result if item["mode"] == mode], mode)
        return result

    def inventory(self, mode=None, session=None):
        """Inspect declared inventory without decompressing observations.

        Manifest hashes and schemas are verified. Listed chunks are checked for
        existence only; actual chunk integrity is checked before replay/recovery.
        Deleted manifests themselves cannot be detected without an external copy.
        """
        if mode is not None:
            _mode(mode)
        if session is not None:
            _session(session)
        modes = [mode] if mode else ["live", "demo"]
        files, manifests, errors = {}, [], []
        for own_mode in modes:
            search = self.directory / "manifests" / own_mode
            for path in sorted(search.rglob("*.json")) if search.exists() else []:
                relative = path.relative_to(self.directory).as_posix()
                try:
                    manifest = self._read_manifest(path)
                    selected = [item for item in manifest["files"] if session is None or item["session"] == session]
                    if selected or session is None:
                        manifests.append(manifest)
                    for item in selected:
                        prior = files.get(item["path"])
                        if prior is not None and prior["rows"] != item["rows"]:
                            errors.append({"path": item["path"], "error": "conflicting_declaration", "session": item["session"]})
                        files[item["path"]] = {**item, "manifested": True,
                                              "exists": self._location(item["path"])[0].is_file()}
                except (ArchiveError, OSError, TypeError):
                    errors.append({"path": relative, "error": "manifest_verification_failed", "session": None})
            search = self.directory / own_mode
            if session is not None:
                search /= session
            for path in sorted(search.rglob("*.jsonl.gz")) if search.exists() else []:
                relative = path.relative_to(self.directory).as_posix()
                try:
                    _, normalized, digest, file_mode, file_session = self._location(path)
                    if normalized.as_posix() != relative or file_mode != own_mode:
                        raise ArchiveError("Unexpected chunk location")
                    files.setdefault(relative, {"path": relative, "sha256": digest, "mode": file_mode,
                                      "session": file_session, "rows": None, "manifested": False, "exists": True})
                except (ArchiveError, OSError):
                    errors.append({"path": relative, "error": "invalid_chunk_path", "session": session})
        for item in files.values():
            if not item["exists"]:
                errors.append({"path": item["path"], "error": "missing_chunk", "session": item["session"]})
        declared = sum(item["manifested"] for item in files.values())
        completeness = ("incomplete" if errors else "inventory_only" if not declared
                        else "expected_files_present" if declared == len(files) else "mixed")
        return {"files": sorted(files.values(), key=lambda item: item["path"]), "manifests": manifests,
                "errors": errors, "valid": not errors, "completeness": completeness, "scope": MANIFEST_SCOPE}

    def catalog(self, mode=None):
        """Verify chunks and all saved expectations; missing files are failures."""
        inventory = self.inventory(mode)
        files, errors = [], list(inventory["errors"])
        for item in inventory["files"]:
            if not item["exists"]:
                continue
            try:
                verified = self.verify_file(item["path"])
                if item["rows"] is not None and verified["rows"] != item["rows"]:
                    raise ArchiveError("Manifest row count does not match its chunk")
                files.append(verified)
            except (ArchiveError, OSError):
                errors.append({"path": item["path"], "error": "verification_failed", "session": item["session"]})
        return {"files": files, "errors": errors, "rows": sum(item["rows"] for item in files),
                "total_files": len(inventory["files"]), "valid": not errors,
                "completeness": "incomplete" if errors else inventory["completeness"],
                "manifests": inventory["manifests"], "scope": MANIFEST_SCOPE}

    def verify(self, mode=None):
        return self.catalog(mode)

    def restore(self, target, mode=None):
        """Rebuild observations into a NEW SQLite file; EOD baselines stay empty.

        Overlapping chunks may contain older versions of a source-minute sample.
        Keep the latest source timestamp; equal-timestamp disagreement is rejected.
        No live database or existing destination can be replaced.
        """
        target = Path(target).resolve()
        if target.exists():
            raise ArchiveError("Restore requires a new destination file")
        catalog = self.catalog(mode)
        if not catalog["valid"]:
            raise ArchiveError("Restore stopped because archive verification failed")
        if not catalog["files"]:
            raise ArchiveError("No verified archive files to restore")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix=".restore-", suffix=".sqlite3", dir=target.parent, delete=False) as stream:
                temporary = Path(stream.name)
            db = sqlite3.connect(temporary)
            try:
                db.executescript(SCHEMA)
                db.execute("""CREATE TABLE restore_versions (
                    mode TEXT, identity TEXT, session TEXT, bucket INTEGER, source_epoch REAL,
                    received_epoch REAL, payload_hash TEXT,
                    PRIMARY KEY(mode,identity,session,bucket,source_epoch))""")
                with db:
                    for item in catalog["files"]:
                        for row in self.iter_rows(item["path"]):
                            version = (row[5], hashlib.sha256(row[6].encode("utf-8")).hexdigest())
                            prior = db.execute("""SELECT received_epoch,payload_hash FROM restore_versions
                                WHERE mode=? AND identity=? AND session=? AND bucket=? AND source_epoch=?""", row[:5]).fetchone()
                            if prior is not None and tuple(prior) != version:
                                raise ArchiveError("Conflicting observations share the same source timestamp")
                            db.execute("INSERT OR IGNORE INTO restore_versions VALUES(?,?,?,?,?,?,?)", (*row[:5], *version))
                            db.execute("""INSERT INTO observations VALUES(?,?,?,?,?,?,?)
                                ON CONFLICT(mode,identity,session,bucket) DO UPDATE SET
                                source_epoch=excluded.source_epoch, received_epoch=excluded.received_epoch,
                                payload=excluded.payload WHERE excluded.source_epoch > observations.source_epoch""", row)
                    count = db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
                    modes = [row[0] for row in db.execute("SELECT DISTINCT mode FROM observations ORDER BY mode")]
                    db.execute("DROP TABLE restore_versions")
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ArchiveError("Restored database integrity check failed")
            finally:
                db.close()
            with temporary.open("r+b") as stream:
                os.fsync(stream.fileno())
            try:
                _publish_new(temporary, target)
            except FileExistsError as exc:
                raise ArchiveError("Restore destination appeared during recovery") from exc
            _sync_directory(target.parent)
            return {"path": str(target), "rows": count, "files": len(catalog["files"]), "modes": modes}
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

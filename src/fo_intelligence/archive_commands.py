"""Offline recording preservation commands; never open a broker connection.

The live database is opened read-only. A snapshot preserves the rows visible in
one SQLite read transaction, even when the running recorder is adding samples.
Archive restore always creates a separate database and never merges into a live
workspace database.
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from .cold_archive import ColdArchive
from .feed import IST


SNAPSHOT_SCOPE = (
    "Currently retained sampled observations only; no reconstruction of already "
    "removed history. Research, events, verified EOD baselines, credentials and "
    "preferences are not included."
)


def _mode(mode):
    if mode not in {"live", "demo"}:
        raise ValueError("Recording mode must be live or demo")
    return mode


def snapshot(root, mode="live", *, batch_size=5000):
    """Preserve a consistent view without modifying the source database."""
    mode = _mode(mode)
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or not 1 <= batch_size <= 5000:
        raise ValueError("Snapshot batches must contain 1 to 5000 rows")
    root = Path(root).resolve()
    source = root / "data" / "observations.sqlite3"
    if not source.is_file():
        raise ValueError("No observation database exists to snapshot")
    archive = ColdArchive(root / "data" / "recording_archive")
    started = datetime.now(IST).isoformat()
    manifests, saved = [], 0
    db = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        count, first, last, first_session, last_session = db.execute(
            """SELECT COUNT(*),MIN(source_epoch),MAX(source_epoch),MIN(session),MAX(session)
               FROM observations WHERE mode=?""", (mode,)
        ).fetchone()
        cursor = db.execute(
            """SELECT mode,identity,session,bucket,source_epoch,received_epoch,payload
               FROM observations WHERE mode=? ORDER BY session,identity,bucket""", (mode,)
        )
        while rows := cursor.fetchmany(batch_size):
            manifests.extend(archive.preserve(rows))
            saved += len(rows)
        if saved != count:
            raise ValueError("Snapshot row count did not match its read boundary")
    finally:
        db.close()
    boundary = {"first_epoch": first, "last_epoch": last,
                "first_session": first_session, "last_session": last_session}
    manifest = archive.write_manifest(manifests, mode, kind="snapshot", boundary=boundary)
    if manifest["rows"] != saved:
        raise ValueError("Snapshot manifest count did not match its read boundary")
    return {
        "action": "snapshot", "mode": mode, "status": "complete", "rows": saved,
        "chunks": len(manifests), "archive_directory": "data/recording_archive",
        "started_at": started, "completed_at": datetime.now(IST).isoformat(),
        "source_boundary": boundary, "manifest": manifest["path"],
        "scope": SNAPSHOT_SCOPE,
    }


def verify(root, mode="live"):
    mode = _mode(mode)
    directory = Path(root).resolve() / "data" / "recording_archive"
    if not directory.is_dir():
        raise ValueError("No recording archive exists to verify")
    result = ColdArchive(directory).verify(mode=mode)
    return {"action": "verify", "mode": mode,
            "status": "verified" if result["valid"] else "needs attention",
            "valid": result["valid"], "chunks": result["total_files"],
            "archived_row_versions": result["rows"], "errors": result["errors"],
            "completeness": result["completeness"], "manifests": len(result["manifests"]),
            "scope": result["scope"] + " Overlapping snapshots can contain multiple versions of the same sample."}


def restore(root, output, mode="live"):
    mode = _mode(mode)
    root = Path(root).resolve()
    if output is None:
        raise ValueError("Restore requires a new output database path")
    output = Path(output)
    if not output.is_absolute():
        output = root / output
    output = output.resolve()
    directory = root / "data" / "recording_archive"
    protected = {root / "data" / name for name in
                 ("observations.sqlite3", "research.sqlite3", "events.sqlite3", "forward_paths.sqlite3")}
    if output in {p.resolve() for p in protected} or output == directory or directory in output.parents:
        raise ValueError("Restore must use a separate output path outside the recording archive")
    if not directory.is_dir():
        raise ValueError("No recording archive exists to restore")
    result = ColdArchive(directory).restore(output, mode=mode)
    return {"action": "restore", "mode": mode, "status": "complete",
            "output": str(output), "rows": result["rows"], "chunks": result["files"],
            "scope": "Separate observation database; live data was not replaced. " + SNAPSHOT_SCOPE}


def main(args, root):
    """Handle the archive-recordings parser namespace and return an exit code."""
    try:
        action, mode = args.action, _mode(args.mode)
        output = getattr(args, "output", None)
        if output is not None and action != "restore":
            raise ValueError("Output is only used for restore")
        if action == "snapshot":
            result = snapshot(root, mode)
        elif action == "verify":
            result = verify(root, mode)
        elif action == "restore":
            result = restore(root, output, mode)
        else:
            raise ValueError("Unknown archive action")
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result.get("valid", True) else 1
    except (ValueError, OSError, sqlite3.Error):
        # Never print supplied paths, observation payloads or exception strings.
        print("Recording archive operation failed. Check the archive and available disk space; "
              "restore requires a new, separate output path. Source recordings were not modified.",
              file=sys.stderr)
        return 1

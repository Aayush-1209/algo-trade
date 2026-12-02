"""Offline preservation must not alter or blur the source recording boundary."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fo_intelligence.archive_commands import main, restore, snapshot, verify
from fo_intelligence.cold_archive import ColdArchive
from fo_intelligence.feed import IST
from fo_intelligence.observation_store import ObservationStore


START = datetime(2026, 11, 6, 10, tzinfo=IST)


def sample(minute, mode="live"):
    stamp = (START + timedelta(minutes=minute)).isoformat()
    return {"identity": "NSE:TESTCO:EQ", "symbol": "TESTCO", "kind": "EQ",
            "price": 100 + minute, "oi": None, "volume": minute,
            "lot_size": 1, "exchange_time": stamp, "received_at": stamp,
            "quality": "fresh", "mode": mode, "scope_id": "test",
            "continuity_id": "same-connection"}


class ArchiveCommandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.source = self.root / "data" / "observations.sqlite3"
        self.store = ObservationStore(self.source)
        self.store.record([sample(i) for i in range(6)])

    def tearDown(self):
        self.folder.cleanup()

    def test_snapshot_preserves_selected_mode_and_leaves_source_intact(self):
        ObservationStore(self.source, mode="demo").record([sample(i, "demo") for i in range(3)])
        with self.store.connection() as db:
            original = db.execute("SELECT * FROM observations ORDER BY mode,identity,bucket").fetchall()
        report = snapshot(self.root, "live", batch_size=3)
        self.assertEqual(report["rows"], 6)
        self.assertEqual(report["chunks"], 2)
        self.assertEqual(report["source_boundary"]["first_session"], "2026-11-06")
        archive = ColdArchive(self.root / 'data' / 'recording_archive')
        manifests = archive.inventory('live')['manifests']
        completed = next(item for item in manifests if item['path'] == report['manifest'])
        self.assertEqual(completed['kind'], 'snapshot')
        self.assertEqual(completed['rows'], 6)
        self.assertEqual(completed['boundary'], report['source_boundary'])
        self.assertIn("no reconstruction", report["scope"])
        self.assertEqual(verify(self.root)["archived_row_versions"], 6)
        self.assertEqual(verify(self.root, "demo")["archived_row_versions"], 0)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT * FROM observations ORDER BY mode,identity,bucket").fetchall(), original)
        result = restore(self.root, "review.sqlite3")
        self.assertEqual(result["rows"], 6)
        with closing(sqlite3.connect(self.root / "review.sqlite3")) as db:
            restored = db.execute("SELECT payload FROM observations ORDER BY bucket").fetchall()
            self.assertEqual(json.loads(restored[0][0])["volume"], 0)
            self.assertIsNone(json.loads(restored[0][0])["oi"])

    def test_snapshot_uses_one_boundary_while_live_recorder_writes(self):
        preserve = ColdArchive.preserve
        injected = False

        def preserve_and_write(archive, rows):
            nonlocal injected
            result = preserve(archive, rows)
            if not injected:
                injected = True
                self.store.record([sample(6)])
            return result

        with patch.object(ColdArchive, "preserve", preserve_and_write):
            report = snapshot(self.root, batch_size=2)
        self.assertTrue(injected)
        self.assertEqual(report["rows"], 6)
        self.assertEqual(report["source_boundary"]["last_epoch"], (START + timedelta(minutes=5)).timestamp())
        self.assertEqual(len(self.store.history("NSE:TESTCO:EQ")), 7)
        self.assertEqual(restore(self.root, "boundary.sqlite3")["rows"], 6)

    def test_missing_source_is_not_created(self):
        missing = self.root / "empty-workspace"
        with self.assertRaises(ValueError):
            snapshot(missing)
        self.assertFalse(missing.exists())

    def test_restore_never_replaces_live_data_or_an_existing_file(self):
        snapshot(self.root)
        for name in ("observations.sqlite3", "events.sqlite3", "research.sqlite3", "forward_paths.sqlite3"):
            with self.assertRaises(ValueError):
                restore(self.root, self.root / "data" / name)
        target = self.root / "valuable.sqlite3"
        target.write_bytes(b"preserve this file")
        with self.assertRaises((ValueError, FileExistsError)):
            restore(self.root, target)
        self.assertEqual(target.read_bytes(), b"preserve this file")
        with self.assertRaises(ValueError):
            restore(self.root, self.root / "data" / "recording_archive" / "output.sqlite3")

    def test_verify_failure_returns_nonzero_without_raw_exception_text(self):
        snapshot(self.root)
        archive_file = next((self.root / "data" / "recording_archive").rglob("*.jsonl.gz"))
        archive_file.write_bytes(b"not a valid archive")
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(SimpleNamespace(action="verify", mode="live", output=None), self.root)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "needs attention")
        self.assertEqual(stderr.getvalue(), "")
        with patch("fo_intelligence.archive_commands.snapshot", side_effect=OSError("SECRET_ERROR_TEXT")):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(SimpleNamespace(action="snapshot", mode="live", output=None), self.root)
        self.assertEqual(code, 1)
        self.assertNotIn("SECRET_ERROR_TEXT", stderr.getvalue())

    def test_argument_errors_do_not_write_data(self):
        for action, mode, output in (("snapshot", "live", "unexpected.sqlite3"),
                                     ("restore", "live", None), ("snapshot", "bad", None)):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(SimpleNamespace(action=action, mode=mode, output=output), self.root), 1)
        self.assertFalse((self.root / "data" / "recording_archive").exists())
        with self.assertRaises(ValueError):
            snapshot(self.root, batch_size=5001)

    def test_missing_snapshot_chunk_remains_detectable_after_restart(self):
        snapshot(self.root, batch_size=3)
        archive = ColdArchive(self.root / 'data' / 'recording_archive')
        missing = archive.inventory('live')['files'][0]
        (archive.directory / missing['path']).unlink()
        result = verify(self.root)
        self.assertFalse(result['valid'])
        self.assertEqual(result['completeness'], 'incomplete')
        self.assertEqual(result['chunks'], 2)
        self.assertTrue(any(item['error'] == 'missing_chunk' for item in result['errors']))

    def test_empty_mode_snapshot_preserves_empty_boundary(self):
        report = snapshot(self.root, 'demo')
        self.assertEqual(report['rows'], 0)
        self.assertEqual(report['chunks'], 0)
        self.assertTrue(all(value is None for value in report['source_boundary'].values()))
        archive = ColdArchive(self.root / 'data' / 'recording_archive')
        self.assertEqual(archive.inventory('demo')['manifests'][0]['kind'], 'snapshot')


if __name__ == "__main__":
    unittest.main()

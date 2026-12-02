"""Archived replay must preserve evidence and never alter working recordings."""

import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.archive_replay import ArchiveReplay
from fo_intelligence.cold_archive import ArchiveError, ColdArchive
from fo_intelligence.feed import IST
from fo_intelligence.oi_range import recorded_catalog, strike_range


DAY = "2026-11-11"
EXPIRY = "2026-11-23"
START = datetime(2026, 11, 11, 9, 15, tzinfo=IST)


def sample(minute=0, side="CE", oi=100, *, mode="live", day=DAY, seconds=10, **changes):
    stamp = datetime.fromisoformat(day).replace(hour=9, minute=15, tzinfo=IST) + timedelta(minutes=minute, seconds=seconds)
    identity = "NSE:TESTCO:EQ" if side == "EQ" else f"NFO:TESTCO:{EXPIRY}:{side}:100"
    body = dict(identity=identity, symbol="TESTCO", kind=side,
                expiry=None if side == "EQ" else EXPIRY, strike=0 if side == "EQ" else 100,
                price=100 + minute, oi=oi, volume=0, lot_size=1 if side == "EQ" else 10,
                exchange_time=stamp.isoformat(), received_at=stamp.isoformat(),
                mode=mode, session=day, quality="fresh", scope_id=None, continuity_id="connection-1")
    body.update(changes)
    source = datetime.fromisoformat(body["exchange_time"]).timestamp()
    received = datetime.fromisoformat(body["received_at"]).timestamp()
    return (mode, identity, day, int(source // 60), source, received, json.dumps(body))


class ArchiveReplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.archive = ColdArchive(self.root / "archive")
        self.replay = ArchiveReplay(self.archive.directory)
        self.addCleanup(self.replay.close)

    def test_catalog_is_cheap_mode_isolated_and_does_not_create_an_empty_archive(self):
        self.assertEqual(self.replay.catalog()["sessions"], [])
        self.assertFalse(self.archive.directory.exists())
        self.archive.preserve([sample(), sample(mode="demo", day="2026-11-12")])
        with patch.object(self.replay.archive, "iter_rows", side_effect=AssertionError("Must not decompress")):
            catalog = self.replay.catalog()
        self.assertEqual([x["session"] for x in catalog["sessions"]], [DAY])
        self.assertEqual(catalog["sessions"][0]["completeness"], "expected_files_present")
        self.assertFalse(catalog["sessions"][0]["verified"])

    def test_replay_matches_original_payloads_and_preserves_zero_null_and_gaps(self):
        rows = [sample(0, "CE", 0), sample(4, "CE", 0), sample(0, "PE", None),
                sample(4, "PE", 20), sample(0, "EQ", None), sample(4, "EQ", None)]
        self.archive.preserve(rows)
        before = {path: path.read_bytes() for path in self.archive.directory.rglob("*") if path.is_file()}
        store = self.replay.store_for(DAY)
        self.assertEqual(recorded_catalog(store)["symbols"], ["TESTCO"])
        with store.connection() as db:
            actual = db.execute("SELECT * FROM observations ORDER BY identity,bucket").fetchall()
            self.assertEqual(actual, sorted(rows, key=lambda row: (row[1], row[3])))
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM observations")
        result = strike_range(store, "TESTCO", EXPIRY, DAY, int(START.timestamp() // 60), int(START.timestamp() // 60) + 4)
        self.assertEqual(result["rows"][0]["call"]["end_oi"], 0)
        self.assertIsNone(result["rows"][0]["call"]["change"])
        self.assertEqual(result["rows"][0]["call"]["endpoint_change"], 0)
        self.assertIsNone(result["rows"][0]["put"]["start_oi"])
        self.assertEqual(self.replay.metadata(DAY)["rows"], 6)
        self.assertTrue(self.replay.metadata(DAY)["verified"])
        self.assertEqual(before, {path: path.read_bytes() for path in self.archive.directory.rglob("*") if path.is_file()})
        self.assertFalse((self.root / "observations.sqlite3").exists())

    def test_query_metadata_describes_the_read_snapshot_after_archive_grows(self):
        self.archive.preserve([sample()])
        store = self.replay.store_for(DAY)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
        self.archive.preserve([sample(1)])
        self.assertEqual(self.replay.metadata(DAY)["rows"], 2)
        self.assertEqual(store.archive_metadata["rows"], 1)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 2)
        self.assertEqual(store.archive_metadata["rows"], 2)

    def test_legacy_inventory_is_replayable_without_claiming_completeness(self):
        self.archive._preserve_group("live", DAY, [sample()])
        self.assertEqual(self.replay.catalog()["sessions"][0]["completeness"], "inventory_only")
        self.assertIsNone(self.replay.catalog()["sessions"][0]["rows"])
        self.assertEqual(self.replay.metadata(DAY)["completeness"], "inventory_only")
        self.assertTrue(self.replay.metadata(DAY)["verified"])

    def test_latest_source_wins_and_duplicate_files_do_not_double_count(self):
        old, newer = sample(oi=100), sample(oi=120, seconds=30)
        self.archive.preserve([old])
        self.archive.preserve([old, newer])
        store = self.replay.store_for(DAY)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT * FROM observations").fetchall(), [newer])
        self.assertEqual(self.replay.metadata(DAY)["rows"], 1)

    def test_conflicting_older_source_is_rejected_even_when_newer_version_exists(self):
        for row in [sample(), sample(seconds=30), sample(price=999)]:
            self.archive.preserve([row])
        with self.assertRaisesRegex(ArchiveError, "Conflicting"):
            self.replay.store_for(DAY)
        self.assertEqual(self.replay._cache, {})
        self.assertEqual(list(Path(self.replay._temporary.name).glob("*.sqlite3")), [])

    def test_missing_declared_chunk_invalidates_previously_cached_session(self):
        item = self.archive.preserve([sample()])[0]
        store = self.replay.store_for(DAY)
        (self.archive.directory / item["path"]).unlink()
        self.assertEqual(self.replay.catalog()["sessions"][0]["completeness"], "incomplete")
        with self.assertRaises(ArchiveError):
            with store.connection():
                self.fail("Missing file must not reuse cached quotes")

    def test_corruption_is_verified_on_first_open_and_after_cache_changes(self):
        item = self.archive.preserve([sample()])[0]
        path = self.archive.directory / item["path"]
        original = path.read_bytes()
        path.write_bytes(b"bad")
        with self.assertRaises(ArchiveError):
            self.replay.store_for(DAY)
        path.write_bytes(original)
        store = self.replay.store_for(DAY)
        path.write_bytes(b"bad again")
        with self.assertRaises(ArchiveError):
            with store.connection():
                self.fail("Changed corrupt bytes must invalidate cache")

    def test_manifest_failure_is_never_hidden_by_cached_data(self):
        self.archive.preserve([sample()])
        store = self.replay.store_for(DAY)
        next((self.archive.directory / "manifests" / "live").glob("*.json")).write_text("{}")
        with self.assertRaises(ArchiveError):
            with store.connection():
                self.fail("Bad manifest cannot silently fall back to cached observations")

    def test_cache_reuses_verification_then_rebuilds_for_additional_chunks(self):
        self.archive.preserve([sample()])
        with patch.object(self.replay.archive, "iter_rows", wraps=self.replay.archive.iter_rows) as reads:
            store = self.replay.store_for(DAY)
            first = reads.call_count
            recorded_catalog(store)
            self.replay.metadata(DAY)
            self.assertEqual(reads.call_count, first)
            self.archive.preserve([sample(1)])
            self.assertEqual(self.replay.metadata(DAY)["rows"], 2)
            self.assertGreater(reads.call_count, first)

    def test_lru_handles_reopen_and_close_waits_for_active_reader(self):
        for day in [DAY, "2026-11-12", "2026-11-13"]:
            self.archive.preserve([sample(day=day)])
        old_handle = self.replay.store_for(DAY)
        self.replay.store_for("2026-11-12")
        self.replay.store_for("2026-11-13")
        self.assertEqual(len(self.replay._cache), 2)
        self.assertNotIn(DAY, self.replay._cache)
        self.assertEqual(recorded_catalog(old_handle)["symbols"], ["TESTCO"])
        entered, finished = threading.Event(), threading.Event()

        def shutdown():
            entered.set()
            self.replay.close()
            finished.set()

        with old_handle.connection() as db:
            worker = threading.Thread(target=shutdown)
            worker.start()
            self.assertTrue(entered.wait(2))
            self.assertFalse(finished.is_set())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
        worker.join(2)
        self.assertTrue(finished.is_set())
        with self.assertRaises(ArchiveError):
            old_handle.connection().__enter__()

    def test_rejects_invalid_selection_and_detects_archive_changing_during_build(self):
        for day in ["../outside", "2026-13-11", "20261111", None]:
            with self.assertRaises(ArchiveError):
                self.replay.store_for(day)
        with self.assertRaises(ArchiveError):
            self.replay.store_for(DAY)
        self.archive.preserve([sample()])
        original = self.replay.archive.iter_rows

        def changing(path):
            self.archive.preserve([sample(1)])
            return original(path)

        with patch.object(self.replay.archive, "iter_rows", side_effect=changing):
            with self.assertRaisesRegex(ArchiveError, "changed while opening"):
                self.replay.store_for(DAY)
        self.assertEqual(self.replay._cache, {})
        self.assertEqual(self.replay.metadata(DAY)["rows"], 2)


if __name__ == "__main__":
    unittest.main()

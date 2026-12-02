"""Saved archive selection must never silently substitute working observations."""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from fo_intelligence.archive_commands import snapshot
from fo_intelligence.feed import IST
from fo_intelligence.runtime import Runtime
from fo_intelligence.server import ORIGIN, create_app


START = datetime(2026, 11, 25, 9, 15, tzinfo=IST)
SESSION, EXPIRY = "2026-11-25", "2026-12-29"


class ArchiveAPITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.runtime = Runtime(self.root, "live")
        self.addCleanup(self.runtime.close)
        self.app = create_app(self.root, "live", self.runtime)
        self.addCleanup(self.app.state.archive_replay.close)
        # No lifespan: neither real broker nor recorder threads run in tests.
        self.client = TestClient(self.app, base_url=ORIGIN)
        self.addCleanup(self.client.close)
        for minute in (0, 5):
            stamp = START + timedelta(minutes=minute, seconds=12)
            for kind, oi in (("EQ", 0), ("CE", 100 + minute), ("PE", 200 - minute)):
                cash = kind == "EQ"
                self.runtime.observations.record([{
                    "identity": "NSE:TESTCO:EQ" if cash else f"NFO:TESTCO:{EXPIRY}:{kind}:100",
                    "symbol": "TESTCO", "kind": kind, "mode": "live", "strike": 0 if cash else 100,
                    "expiry": None if cash else EXPIRY, "lot_size": 1 if cash else 10,
                    "price": 100 + minute, "oi": oi, "volume": 0, "quality": "fresh",
                    "exchange_time": stamp, "received_at": stamp, "scope_id": None,
                    "continuity_id": "fixture-connection",
                }])
        self.query = {"symbol": "TESTCO", "expiry": EXPIRY, "session": SESSION, "window": "all"}

    def archive(self):
        return snapshot(self.root)

    def test_archived_replay_survives_working_deletion_without_refilling_it(self):
        original = self.client.get("/api/oi-range", params=self.query).json()
        self.archive()
        with self.runtime.observations.connection() as db:
            db.execute("DELETE FROM observations")
        inventory = self.client.get("/api/recording-archive/catalog")
        self.assertEqual(inventory.status_code, 200)
        self.assertEqual(inventory.json()["sessions"][0]["session"], SESSION)
        choices = self.client.get("/api/oi-range/catalog", params={"source": "archive", "session": SESSION})
        self.assertEqual(choices.status_code, 200)
        self.assertEqual(choices.json()["symbols"], ["TESTCO"])
        result = self.client.get("/api/oi-range", params={**self.query, "source": "archive"})
        self.assertEqual(result.status_code, 200)
        replay = result.json()
        self.assertEqual(replay["source"], "archive")
        self.assertTrue(replay["archive"]["verified"])
        for field in ("rows", "totals", "spot_start", "spot_end", "first_minute", "last_minute"):
            self.assertEqual(replay[field], original[field])
        self.assertEqual(self.client.get("/api/oi-range", params=self.query).json()["rows"], [])
        with self.runtime.observations.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)

    def test_missing_chunk_invalidates_warm_replay_and_does_not_use_working_data(self):
        self.archive()
        params = {**self.query, "source": "archive"}
        self.assertEqual(self.client.get("/api/oi-range", params=params).status_code, 200)
        next((self.root / "data" / "recording_archive").rglob("*.jsonl.gz")).unlink()
        response = self.client.get("/api/oi-range", params=params)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(str(self.root), response.text)
        self.assertNotIn('"rows":', response.text)
        self.assertTrue(self.client.get("/api/oi-range", params=self.query).json()["rows"])

    def test_selection_validation_and_missing_archive_are_explicit(self):
        self.assertEqual(self.client.get("/api/oi-range/catalog", params={"source": "archive"}).status_code, 400)
        for query in ({"source": "other"}, {"source": "archive", "session": "../data"}):
            self.assertEqual(self.client.get("/api/oi-range/catalog", params=query).status_code, 422)
        self.assertEqual(self.client.get("/api/oi-range", params={**self.query, "source": "archive"}).status_code, 409)
        self.assertEqual(self.client.get("/api/recording-archive/catalog").json()["sessions"], [])

    def test_demo_cannot_read_live_archive(self):
        self.archive()
        runtime = Runtime(self.root, "demo")
        self.addCleanup(runtime.close)
        app = create_app(self.root, "demo", runtime)
        self.addCleanup(app.state.archive_replay.close)
        client = TestClient(app, base_url=ORIGIN)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/api/recording-archive/catalog").json()["sessions"], [])
        response = client.get("/api/oi-range", params={**self.query, "source": "archive"})
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()

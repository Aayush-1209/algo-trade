import copy
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from fo_intelligence.research_store import ResearchStore
from fo_intelligence.screening import ScreenConfig, sample_dataset, screen
from fo_intelligence.server import ORIGIN, create_app


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.dataset = sample_dataset(date(2026, 11, 4))

    def candidate(self):
        result = screen(self.dataset)
        symbol = next(r["symbol"] for r in result["results"] if r["status"] == "selected")
        return next(r for r in self.dataset["rows"] if r["symbol"] == symbol)

    def rejected(self, symbol):
        result = screen(self.dataset)
        return next(r for r in result["results"] if r["symbol"] == symbol)

    def test_complete_universe_is_considered_with_limit_fifteen(self):
        result = screen(self.dataset)
        self.assertEqual(result["universe_count"], 36)
        self.assertEqual(len(result["results"]), 36)
        self.assertEqual(result["selected_count"], 15)
        selected = sorted((r for r in result["results"] if r["rank"]), key=lambda r:r["rank"])
        scores = [r["analysis"]["score"] for r in selected]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_no_forced_quota_when_quality_is_poor(self):
        for row in self.dataset["rows"]:
            row["chain_complete"] = False
        self.assertEqual(screen(self.dataset)["selected_count"], 0)

    def test_missing_universe_members_are_counted_and_rejected(self):
        row = self.dataset["rows"].pop()
        result = screen(self.dataset)
        self.assertEqual(result["received_count"], 35)
        self.assertEqual(result["universe_count"], 36)
        self.assertIn("Missing input", self.rejected(row["symbol"])["reasons"][0])

    def test_rollover_is_not_an_oi_baseline(self):
        row = self.candidate()
        row["previous_future_id"] = "OTHER-EXPIRY"
        self.assertEqual(self.rejected(row["symbol"])["status"], "rejected")

    def test_known_after_cutoff_is_rejected(self):
        row = self.candidate()
        row["known_at"] = "2026-11-04T17:00:00+05:30"
        self.assertEqual(self.rejected(row["symbol"])["status"], "rejected")

    def test_old_session_is_not_a_valid_eod_observation(self):
        row = self.candidate()
        row["session"] = "2026-11-03"
        self.assertEqual(self.rejected(row["symbol"])["status"], "rejected")

    def test_incomplete_inputs_and_unverified_units_are_rejected(self):
        original = copy.deepcopy(self.dataset)
        for field, value in [("units_verified", False), ("chain_complete", False), ("close", None),
                             ("previous_future_oi", 0), ("call_oi", 0), ("prior_sessions", 2),
                             ("option_spread_pct", 2), ("expiry", "2026-11-04")]:
            with self.subTest(field=field):
                self.dataset = copy.deepcopy(original)
                row = self.candidate()
                row[field] = value
                self.assertEqual(self.rejected(row["symbol"])["status"], "rejected")

    def test_duplicate_or_unknown_symbols_fail_closed(self):
        self.dataset["rows"].append(copy.deepcopy(self.dataset["rows"][0]))
        with self.assertRaises(ValueError):
            screen(self.dataset)

    def test_same_inputs_and_rules_reproduce_rankings(self):
        one = screen(self.dataset)
        two = screen(copy.deepcopy(self.dataset))
        self.assertEqual(one, two)
        changed = screen(self.dataset, replace(ScreenConfig(), limit=3))
        self.assertEqual(changed["selected_count"], 3)
        self.assertEqual(one["input_hash"], changed["input_hash"])
        self.assertNotEqual(one["config"], changed["config"])

    def test_pcr_does_not_add_an_extra_directional_vote(self):
        row = self.candidate()
        first = self.rejected(row["symbol"])["analysis"]["score"]
        row["put_oi"] *= 10
        after = self.rejected(row["symbol"])["analysis"]
        self.assertEqual(first, after["score"])

    def test_score_is_sum_of_independent_named_families(self):
        for row in screen(self.dataset)["results"]:
            if row["analysis"]:
                a = row["analysis"]
                self.assertAlmostEqual(sum(a["families"].values()), a["score"], delta=.02)
                self.assertLessEqual(a["score"], 100)

    def test_real_input_adapter_is_not_silently_assumed_ready(self):
        self.dataset["kind"] = "live"
        with self.assertRaises(ValueError):
            screen(self.dataset)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_saved_scan_survives_restart_and_reproduces(self):
        path = self.root / "research.sqlite3"
        original = screen(sample_dataset(date(2026, 11, 4)))
        saved = ResearchStore(path).save(original)
        restored = ResearchStore(path).get(saved["id"])
        self.assertEqual(restored, saved)
        replay = screen(restored["input_dataset"], ScreenConfig(**restored["config"]))
        self.assertEqual(replay["results"], restored["results"])

    def test_backup_is_a_readable_consistent_database(self):
        store = ResearchStore(self.root / "research.sqlite3")
        saved = store.save(screen(sample_dataset()))
        backup = store.backup()
        self.assertEqual(ResearchStore(backup).get(saved["id"]), saved)

    def test_real_persistence_is_disabled(self):
        store = ResearchStore(self.root / "research.sqlite3")
        result = screen(sample_dataset())
        result["kind"] = "live"
        with self.assertRaises(ValueError):
            store.save(result)
        self.assertEqual(store.recent(), [])

    def test_api_run_history_and_csrf(self):
        with TestClient(create_app(self.root, "live"), base_url=ORIGIN) as client:
            initial = client.get("/api/research").json()
            self.assertFalse(initial["live_scanning"])
            self.assertEqual(initial["runs"], [])
            self.assertEqual(client.post("/api/research/demo", json={}).status_code, 403)
            token = client.get("/api/bootstrap").json()["csrf"]
            headers = {"Origin":ORIGIN, "X-CSRF-Token":token}
            response = client.post("/api/research/demo", headers=headers, json={})
            self.assertEqual(response.status_code, 200)
            saved = response.json()
            self.assertEqual(saved["kind"], "synthetic")
            self.assertEqual(client.get(f"/api/research/runs/{saved['id']}").json(), saved)
            self.assertEqual(len(client.get("/api/research").json()["runs"]), 1)
            self.assertEqual(client.get("/api/research/runs/missing").status_code, 404)
            self.assertEqual(client.get("/data/research.sqlite3").status_code, 404)
            backup = client.post("/api/research/backup", headers=headers, json={})
            self.assertEqual(backup.status_code, 200)
            self.assertTrue((self.root / backup.json()["file"]).is_file())
            snapshot = client.get("/api/snapshot").json()
            self.assertFalse(snapshot["authenticated"])
            self.assertEqual(snapshot["health"]["observed"], 0)


if __name__ == "__main__":
    unittest.main()

import copy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.eod import VERSION
from fo_intelligence.feed import IST
from fo_intelligence.late_monitoring import LateMonitoring
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import previous_sessions
from test_backtest import SIGNAL, TARGET, files


def at(value="2026-11-23T10:15:20"):
    return datetime.fromisoformat(value).replace(tzinfo=IST)


class LateMonitoringTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = ResearchStore(Path(folder.name) / "research.sqlite3")
        self.monitor = LateMonitoring(self.store)
        self.sequence = 0

    def run_fixture(self, *, created="2026-11-23T09:18:03", **changes):
        self.sequence += 1
        run = dict(kind="real_eod", session="2026-11-20", next_session="2026-11-23",
                   strategy_version=VERSION, input_hash=str(self.sequence), config={"limit": 15},
                   selected_count=1, publication_eligible=True, cutoff=at(created).isoformat(),
                   input_dataset={"imports": [{"imported_at": at("2026-11-20T18:30:00").isoformat()}]},
                   results=[dict(symbol="TESTCO", rank=1, status="selected", company_name="Test company",
                                 analysis={"bias": "bullish", "score": 80}, input={"close": 100})])
        run.update(changes)
        with patch("fo_intelligence.research_store.datetime", wraps=datetime) as clock:
            clock.now.return_value = at(created)
            return self.store._save(run, "eod_runs" if run["kind"] == "real_eod" else "scan_runs")

    def test_activation_is_distinct_frozen_and_persistent(self):
        run = self.run_fixture()
        cohort = self.monitor.activate(run["id"], at())
        self.assertEqual(cohort["activated_at"], at().isoformat())
        self.assertEqual(cohort["created_at"], cohort["activated_at"])
        self.assertEqual(cohort["run_created_at"], run["created_at"])
        self.assertEqual(cohort["classification"], "late_monitoring")
        self.assertEqual(cohort["symbols"], ["TESTCO"])
        self.assertEqual(cohort["rows"][0]["bias"], "bullish")
        self.assertEqual(cohort["rows"][0]["signal_close"], 100)
        original = copy.deepcopy(cohort)
        cohort["rows"][0]["bias"] = "bearish"
        reopened = LateMonitoring(ResearchStore(self.store.path))
        self.assertEqual(reopened.for_session("2026-11-23"), original)
        self.assertEqual(reopened.sessions(), ["2026-11-23"])
        self.assertEqual(reopened.activate(run["id"], at("2026-11-23T16:00:00")), original)
        self.assertIsNone(self.store.publication_for("2026-11-23"))
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM forward_results").fetchone()[0], 0)

    def test_preopen_allowed_but_first_activation_at_close_is_not(self):
        run = self.run_fixture(created="2026-11-23T08:00:00")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.monitor.activate(run["id"], at("2026-11-23T15:30:00"))
        self.assertEqual(self.monitor.sessions(), [])
        cohort = self.monitor.activate(run["id"], at("2026-11-23T09:00:00"))
        self.assertEqual(cohort["activated_at"], at("2026-11-23T09:00:00").isoformat())

    def test_different_run_cannot_replace_and_existing_cannot_be_backdated(self):
        first, second = self.run_fixture(), self.run_fixture()
        original = self.monitor.activate(first["id"], at())
        with self.assertRaisesRegex(ValueError, "different late scan"):
            self.monitor.activate(second["id"], at("2026-11-23T11:00:00"))
        with self.assertRaisesRegex(ValueError, "backdated"):
            self.monitor.activate(first["id"], at("2026-11-23T10:00:00"))
        self.assertEqual(self.monitor.for_session("2026-11-23"), original)

    def test_rejects_future_historical_stale_synthetic_and_ineligible_runs(self):
        cases = [dict(next_session="2026-11-25"), dict(next_session="2026-11-19"),
                 dict(session="2026-11-18"), dict(kind="synthetic"),
                 dict(publication_eligible=False), dict(strategy_version="old-rules")]
        for changes in cases:
            with self.subTest(changes=changes):
                run = self.run_fixture(**changes)
                with self.assertRaises(ValueError):
                    self.monitor.activate(run["id"], at())
        with self.assertRaises(ValueError):
            self.monitor.activate("does-not-exist", at())
        self.assertEqual(self.monitor.sessions(), [])

    def test_rejects_future_created_cutoff_and_import_timestamps(self):
        runs = [self.run_fixture(created="2026-11-23T11:00:00"),
                self.run_fixture(cutoff=at("2026-11-23T10:00:00").isoformat()),
                self.run_fixture(input_dataset={"imports": [{"imported_at": at("2026-11-23T11:00:00").isoformat()}]}),
                self.run_fixture(cutoff="2026-11-23T09:00:00")]
        for run in runs:
            with self.subTest(run=run["id"]), self.assertRaises(ValueError):
                self.monitor.activate(run["id"], at())
        self.assertEqual(self.monitor.sessions(), [])

    def test_closed_and_unverified_calendar_and_naive_clock_rejected(self):
        run = self.run_fixture()
        for when in ("2026-11-22T10:00:00", "2026-11-24T10:00:00",
                     "2026-11-08T10:00:00", "2027-01-04T10:00:00"):
            with self.subTest(when=when), self.assertRaises(ValueError):
                self.monitor.activate(run["id"], at(when))
        with self.assertRaises(ValueError):
            self.monitor.activate(run["id"], datetime(2026, 11, 23, 10))

    def test_selected_stocks_must_be_valid_bounded_and_have_evidence(self):
        base = self.run_fixture()["results"][0]
        cases = [[], [base] * 21, [base, base], [dict(base, symbol="bad symbol")],
                 [dict(base, rank=2)], [dict(base, rank=True)],
                 [dict(base, analysis={"bias": "unknown"})], [dict(base, input={"close": 0})]]
        for rows in cases:
            run = self.run_fixture(results=rows, selected_count=len(rows))
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.monitor.activate(run["id"], at())
        run = self.run_fixture(selected_count=2)
        with self.assertRaises(ValueError):
            self.monitor.activate(run["id"], at())
        self.assertEqual(self.monitor.sessions(), [])

    def test_concurrent_activations_keep_one_cohort(self):
        runs = [self.run_fixture(), self.run_fixture()]
        def activate(run):
            try:
                return self.monitor.activate(run["id"], at())
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(activate, runs))
        kept = [cohort for cohort in results if cohort]
        self.assertEqual(len(kept), 1)
        self.assertEqual(self.monitor.for_session("2026-11-23"), kept[0])

    def test_demo_never_activates_or_exposes_live_cohorts(self):
        run = self.run_fixture()
        self.monitor.activate(run["id"], at())
        demo = LateMonitoring(self.store, mode="demo")
        with self.assertRaises(ValueError):
            demo.activate(run["id"], at())
        self.assertEqual(demo.sessions(), [])
        self.assertIsNone(demo.for_session("2026-11-23"))

    def test_real_scanner_shape_is_accepted_without_an_evening_publication(self):
        for day in previous_sessions(SIGNAL, 20) + [SIGNAL]:
            with patch("fo_intelligence.research_store.datetime", wraps=datetime) as clock:
                clock.now.return_value = at(day + "T18:30:00")
                self.store.import_eod(*files(day), day)
        with patch("fo_intelligence.research_store.datetime", wraps=datetime) as store_clock, \
             patch("fo_intelligence.eod.datetime", wraps=datetime) as scan_clock:
            store_clock.now.return_value = scan_clock.now.return_value = at(TARGET + "T09:18:00")
            run = self.store.scan_eod(SIGNAL)
        cohort = self.monitor.activate(run["id"], at(TARGET + "T09:20:00"))
        self.assertEqual(len(cohort["symbols"]), run["selected_count"])
        self.assertEqual(set(cohort["symbols"]), {"BULL", "BEAR"})
        self.assertEqual(cohort["target_session"], TARGET)
        self.assertIsNone(self.store.publication_for(TARGET))

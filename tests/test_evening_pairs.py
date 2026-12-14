"""Paired research uses only local synthetic inputs in a disposable workspace."""
import csv
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fo_intelligence import evening_pairs as pairs
from fo_intelligence.feed import IST
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import previous_sessions
from test_eod import SESSION, TARGET, fixture_files, csv_text
from test_evening_oi import context


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ResearchStore(Path(temp.name) / "data" / "research.sqlite3")
        for day in previous_sessions(SESSION, 20) + [SESSION]:
            self.store.import_eod(*fixture_files(day, final_close=104.8), day)
        self.primary = self.store.scan_eod(SESSION, strategy="oi_reversal", evening_context=context())

    def freeze(self):
        with patch.object(pairs, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(SESSION + "T20:00:00+05:30")
            return pairs.record_scan(self.store, self.primary)

    def settle(self, close=102, previous=104.8):
        cash, fo = fixture_files(TARGET)
        row = next(csv.DictReader(io.StringIO(cash)))
        row.update(PrvsClsgPric=previous, ClsPric=close, HghPric=106, LwPric=90)
        return self.store.import_eod(csv_text([row]), fo, TARGET)["import_id"]

    def test_first_target_import_and_frozen_opposing_lists(self):
        saved = self.freeze()
        self.assertEqual(saved, self.freeze())
        self.assertEqual(len(self.store.recent()), 1)
        self.assertIsNone(self.store.publication_for(TARGET))
        before = pairs.report(self.store, "forward", 15)
        self.assertEqual(before["matched"], 0)
        self.assertEqual(before["days"][0]["reason"], "Awaiting target Bhavcopy")
        first = self.settle()
        self.settle(94)
        report = pairs.report(ResearchStore(self.store.path), "forward", 15, 10)
        self.assertEqual(report["matched"], 1)
        entry = report["days"][0]
        alternate = pairs.report(self.store, "forward", 15, dominant=True)["days"][0]
        self.assertEqual(alternate["reason"], "Empty shortlist")
        self.assertEqual(alternate["target_import_id"], first)
        self.assertEqual(alternate["momentum"]["input_hash"],entry["momentum"]["input_hash"])
        self.assertEqual(entry["target_import_id"], first)
        self.assertAlmostEqual(entry["momentum"]["net_pct"], 1.9)
        self.assertAlmostEqual(entry["oi_reversal"]["net_pct"], -2.1)
        self.assertAlmostEqual(entry["difference_pp"], -4)
        self.assertAlmostEqual(report["summary"]["momentum"]["compounded_pct"], 1.9)
        self.assertEqual(pairs.report(self.store, "forward", 20)["matched"], 0)
        self.assertEqual(pairs.report(self.store, "forward", 15, start=TARGET)["matched"], 0)
        self.assertEqual(pairs.report(self.store, "replay", 15)["days"], [])

    def test_missing_bar_never_scores_and_cost_validation(self):
        self.freeze()
        self.settle(previous=100)
        report = pairs.report(self.store, "forward", 15)
        self.assertEqual(report["matched"], 0)
        self.assertEqual(report["days"][0]["reason"], "Incomplete stock outcomes")
        self.assertIsNone(report["summary"]["momentum"])
        for cost in (float("nan"), -1, 1001):
            with self.assertRaises(ValueError):
                pairs.report(self.store, "forward", 15, cost)

    def test_late_replay_uses_first_revisions_without_publishing_or_mutating_forward(self):
        self.settle()
        self.store.import_eod(*fixture_files(SESSION, final_close=110), SESSION)
        with patch("fo_intelligence.discovery_service.DiscoveryService._cash_assessment", return_value={"ok": True}), \
                patch("fo_intelligence.evening_evidence.load_evidence", return_value=context()["recording"]) as load:
            replayed = pairs.record_scan(self.store, self.primary)
            self.assertEqual(replayed, pairs.replay(self.store, SESSION, 15))
            self.assertEqual(load.call_count, 1)
            self.assertEqual(load.call_args.args[-1].date().isoformat(), SESSION)
            self.assertEqual(pairs.replay(self.store, SESSION, 20)["study"], "replay")
            self.assertEqual(load.call_count, 1)
        self.assertEqual(pairs.report(self.store, "forward", 15)["days"], [])
        self.assertEqual(pairs.report(self.store, "replay", 15)["matched"], 1)
        self.assertIsNone(self.store.publication_for(TARGET))
        self.assertIn(SESSION, pairs.replay_dates(self.store)["dates"])

    def test_momentum_primary_missing_oi_repair_before_cutoff(self):
        momentum = self.store.scan_eod(SESSION)
        with patch.object(pairs, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(SESSION + "T20:00:00+05:30")
            failed = pairs.record_scan(self.store, momentum)
            self.assertIn("reason", failed)
            self.assertTrue(failed["momentum"]["ready"])
        self.freeze()
        self.assertEqual(len(pairs.report(self.store, "forward", 15)["days"]), 1)
        self.assertEqual(pairs.report(self.store, "forward", 15)["days"][0]["reason"], "Awaiting target Bhavcopy")
        self.settle()
        with self.assertRaisesRegex(ValueError, "cutoff"):
            pairs._save_pair(self.store, "forward", self.store.scan_eod(SESSION, limit=20),
                             self.store.scan_eod(SESSION, strategy="oi_reversal", limit=20, evening_context=context()))

    def test_refuse_mismatched_pair(self):
        with self.assertRaisesRegex(ValueError, "identical"):
            pairs._save_pair(self.store, "replay", self.store.scan_eod(SESSION, limit=20), self.primary)
        self.store.import_eod(*fixture_files(SESSION, final_close=103), SESSION)
        with self.assertRaisesRegex(ValueError, "identical"):
            pairs._save_pair(self.store, "replay", self.store.scan_eod(SESSION), self.primary)

    def test_symmetric_weights_and_drawdown(self):
        pair = {side: dict(ready=True, picks=[dict(bias="bullish"), dict(bias="bearish")])
                for side in pairs.SIDES}
        pairs._measure(pair, {side: [dict(open_close_pct=0), dict(open_close_pct=-4)] for side in pairs.SIDES}, 0)
        self.assertEqual(pair["momentum"]["net_pct"], 2)
        self.assertEqual(pair["difference_pp"], 0)
        result = pairs._summary([{"momentum": dict(net_pct=n, gross_pct=n)} for n in (10, -10)], "momentum")
        self.assertAlmostEqual(result["compounded_pct"], -1)
        self.assertAlmostEqual(result["drawdown_pct"], -10)
        self.assertEqual(result["positive_days"], 1)

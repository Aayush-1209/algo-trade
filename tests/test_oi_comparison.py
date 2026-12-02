import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.forward_paths import ForwardPaths
from test_forward_paths import DAY, tick, time_at


def candidate(symbol, passes):
    return dict(symbol=symbol, direction="bullish", confirmed_at=time_at("10:02:08"),
                as_of=time_at("10:01:48"), passes_oi_gate=passes, strike=100,
                expiry="2026-11-23", side="PE", baseline_oi=1000,
                end_oi=1050 if passes else 1000, oi_change=50 if passes else 0,
                oi_change_pct=5 if passes else 0, rule_version="option-level-1")


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ForwardPaths(Path(temp.name))

    def test_counts_flat_but_excludes_partial_and_missing_paths(self):
        anchor = datetime.fromisoformat(time_at("10:02:10"))
        for minute in range(31):
            when = (anchor + timedelta(minutes=minute)).strftime("%H:%M:%S")
            self.store.capture([tick("UP", when, 100 + minute / 10), tick("FLAT", when, 100)])
            if minute != 3:
                self.store.capture([tick("GAP", when, 100 + minute)])
        candidates = [candidate("UP", True), candidate("GAP", True),
                      candidate("MISSING", True), candidate("FLAT", False)]
        with patch("fo_intelligence.oi_trials.OITrials.read_session", return_value=candidates):
            report = self.store.report(DAY, as_of=time_at("10:33:00"))["oi_comparison"]
        self.assertEqual((report["count"], report["symbols"]), (4, 4))
        passed, lower = report["groups"]
        for horizon in (5, 15, 30):
            h = passed["horizons"][str(horizon)]
            self.assertEqual((h["measured"], h["favourable"], h["unmeasured"]), (1, 1, 2))
            self.assertAlmostEqual(h["mean_pct"], horizon / 10)
            flat = lower["horizons"][str(horizon)]
            self.assertEqual((flat["measured"], flat["flat"], flat["favourable"], flat["mean_pct"]), (1, 1, 0, 0))

    def test_pending_outcomes_are_not_losses_or_zero_returns(self):
        self.store.capture([tick("UP", "10:02:10", 100)])
        with patch("fo_intelligence.oi_trials.OITrials.read_session", return_value=[candidate("UP", True)]):
            report = self.store.report(DAY, as_of=time_at("10:03:00"))["oi_comparison"]
        for h in report["groups"][0]["horizons"].values():
            self.assertEqual((h["measured"], h["unmeasured"], h["mean_pct"]), (0, 1, None))

    def test_old_archive_is_empty_without_creating_trial_database(self):
        self.assertEqual(self.store.report(DAY, as_of=time_at("15:30:00"))["oi_comparison"]["status"], "empty")
        self.assertFalse((self.store.directory / "events.sqlite3").exists())

    def test_malformed_trial_does_not_break_other_forward_records(self):
        with patch("fo_intelligence.oi_trials.OITrials.read_session", return_value=[{}]):
            report = self.store.report(DAY, as_of=time_at("15:30:00"))
        self.assertEqual(report["oi_comparison"]["status"], "unavailable")
        self.assertIn("cash_coverage", report)

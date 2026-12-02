import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fo_intelligence.forward_paths import ForwardPaths, _session_hours, _stamp
from fo_intelligence.late_paths import late_report


DAY = "2026-11-23"


def stamp(time):
    return f"{DAY}T{time}+05:30"


def cohort(time="10:00:30", bias="bullish"):
    return dict(id="late-one", run_id="run-one", source_session="2026-11-20",
                target_session=DAY, activated_at=stamp(time), symbols=["ABC"],
                rows=[dict(symbol="ABC", rank=1, bias=bias)])


class LatePathTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ForwardPaths(Path(temp.name))
        self.hours, self.scope = _session_hours(DAY)

    def record(self, time, price, *, received=None, continuity="one"):
        self.store.capture([dict(symbol="ABC", identity="NSE:ABC:EQ", kind="EQ",
            quality="fresh", mode="live", price=price, exchange_time=stamp(time),
            received_at=stamp(received or time), lot_size=1, continuity_id=continuity,
            session_open=10, previous_close=5)])

    def report(self, value=None, time="10:40:00", mode="live"):
        now = _stamp(stamp(time))
        cash, _ = self.store._observed_cash(DAY, now, self.hours)
        return late_report(value or cohort(), mode, DAY, now, cash, self.hours, self.scope)

    def test_reference_and_extremes_ignore_pre_activation_prices(self):
        self.record("09:16:10", 500)
        self.record("09:59:50", 1)
        self.record("10:00:20", 60, received="10:00:40")
        for minute in range(31):
            at = datetime.fromisoformat(stamp("10:01:10")) + timedelta(minutes=minute)
            self.record(at.strftime("%H:%M:%S"), 100 + minute)
        result = self.report()
        row, = result["rows"]
        path = row["path"]
        self.assertEqual((path["baseline_price"], path["baseline_time"]), (100, stamp("10:01:10")))
        self.assertAlmostEqual(path["mfe_pct"], 30)
        self.assertEqual(path["mae_pct"], 0)
        self.assertNotIn("official", row)
        self.assertNotIn("opening_gap_pct", row)
        for minute in (5, 15, 30):
            h = row["horizons"][str(minute)]
            self.assertEqual(h["status"], "observed")
            self.assertAlmostEqual(h["directional_pct"], minute)

    def test_preopen_activation_starts_at_regular_open(self):
        self.record("09:15:25", 100)
        self.record("09:16:25", 99)
        before = self.report(cohort("08:40:00"), "09:00:00")
        self.assertEqual(before["rows"][0]["path"]["status"], "awaiting_session_open")
        result = self.report(cohort("08:40:00", "bearish"), "09:17:00")
        self.assertEqual(result["activated_at"], stamp("08:40:00"))
        self.assertEqual(result["monitoring_from"], stamp("09:15:00"))
        self.assertEqual(result["rows"][0]["path"]["expected_minutes"], 2)
        self.assertAlmostEqual(result["rows"][0]["path"]["directional_pct"], 1)

    def test_missing_timely_anchor_does_not_use_a_late_price(self):
        self.record("10:03:01", 100)
        row, = self.report()["rows"]
        self.assertEqual(row["path"]["status"], "anchor_gap")
        self.assertIsNone(row["path"]["baseline_price"])
        self.assertEqual(row["horizons"], {})

    def test_receipt_before_activation_and_forming_minutes_excluded(self):
        self.record("10:00:31", 30, received="10:00:29")
        self.record("10:01:10", 100)
        self.record("10:02:10", 200)
        row, = self.report(time="10:02:20")["rows"]
        self.assertEqual((row["path"]["baseline_price"], row["path"]["latest_price"]), (100, 100))
        self.assertEqual(row["path"]["sample_count"], 1)
        self.assertEqual(row["horizons"]["5"]["status"], "pending")

    def test_gaps_and_reconnects_remain_partial(self):
        self.record("10:01:10", 100)
        self.record("10:02:10", 101)
        self.record("10:04:10", 104, continuity="two")
        self.record("10:05:10", 105, continuity="two")
        self.record("10:06:10", 106, continuity="two")
        row, = self.report()["rows"]
        self.assertEqual(row["horizons"]["5"]["status"], "partial")
        self.assertEqual((row["path"]["missing_minutes"], row["path"]["continuity_breaks"]), (1, 1))

    def test_future_wrong_session_demo_and_after_close_cohorts_rejected(self):
        self.assertIsNone(self.report(time="09:59:00"))
        self.assertIsNone(self.report(mode="demo"))
        self.assertIsNone(self.report(cohort("15:30:00"), "18:00:00"))
        wrong = cohort()
        wrong["target_session"] = "2026-11-20"
        self.assertIsNone(self.report(wrong))
        wrong = cohort()
        wrong["activated_at"] = "2026-11-20T10:00:30+05:30"
        self.assertIsNone(self.report(wrong))

    def test_asof_before_later_receipt_cannot_score_that_sample(self):
        self.record("10:01:59", 100, received="10:02:30")
        row, = self.report(time="10:02:10")["rows"]
        self.assertEqual(row["path"]["status"], "awaiting_post_activation_sample")
        self.assertIsNone(row["path"]["baseline_price"])

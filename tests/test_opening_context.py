import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.opening_context import OpeningContext, VERSION
from fo_intelligence.session_phases import VERSION as PHASE_VERSION


DAY = "2026-12-03"


def quote(clock="09:15:00", *, day=DAY, symbol="TESTCO", **changes):
    stamp = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=IST)
    result = dict(identity=f"NSE:{symbol}:EQ", symbol=symbol, kind="EQ", price=100,
                  session_open=99, previous_close=98, quality="fresh",
                  exchange_time=stamp.isoformat(), received_at=stamp.isoformat(),
                  continuity_id="connection-1")
    result.update(changes)
    return result


class OpeningContextTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "opening.sqlite3"
        self.store = OpeningContext(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def context(self, day=DAY, symbol="TESTCO", store=None):
        return (store or self.store).summary(day, [symbol])[symbol]

    def test_provider_reference_and_observed_price_have_separate_gaps_and_times(self):
        self.assertEqual(self.store.capture([quote("09:15:10", price=105, session_open=100,
                                                  previous_close=100,
                                                  received_at=DAY + "T09:15:12+05:30")]), 1)
        result = self.context()
        self.assertEqual(result["status"], "captured")
        self.assertEqual(result["provider_session_open"], 100)
        self.assertEqual(result["opening_gap"], 0)
        self.assertEqual(result["opening_gap_pct"], 0)
        self.assertEqual(result["first_observed_price"], 105)
        self.assertEqual(result["first_observed_gap"], 5)
        self.assertAlmostEqual(result["first_observed_gap_pct"], 5)
        self.assertEqual(result["provider_open_source_at"], DAY + "T09:15:10+05:30")
        self.assertEqual(result["provider_open_known_at"], DAY + "T09:15:12+05:30")
        self.assertEqual(result["first_observed_continuity_id"], "connection-1")
        self.assertEqual(result["source_delay_seconds"], 10)
        self.assertEqual(result["delay_seconds"], 12)
        self.assertEqual(result["coverage"], "opening_minute_observed")
        self.assertTrue(result["opening_minute_observed"])
        self.assertFalse(result["opening_path_observed"])
        self.assertFalse(result["true_first_tick_observed"])
        self.assertFalse(result["provider_open_verified"])

    def test_preopen_stays_indicative_then_freezes_separately(self):
        self.assertEqual(self.store.capture([quote("09:01:00", price=95, session_open=94),
                                              quote("09:10:00", price=96, session_open=95)]), 2)
        result = self.context()
        self.assertEqual(result["status"], "preopen_only")
        self.assertEqual(result["preopen_first"]["price"], 95)
        self.assertEqual(result["preopen_last"]["provider_indicative_open"], 95)
        self.assertIsNone(result["provider_session_open"])
        self.assertIsNone(result["opening_gap"])
        self.assertIsNone(result["first_observed_price"])
        self.store = OpeningContext(self.path)
        self.assertEqual(self.store.capture([quote("09:15:00", session_open=99)]), 1)
        frozen = self.context()
        self.assertEqual(frozen["provider_session_open"], 99)
        self.assertEqual(frozen["preopen_first"]["provider_indicative_open"], 94)
        self.assertEqual(frozen["preopen_last"]["price"], 96)
        # Reordered delivery must not attach new pre-open evidence after freeze.
        self.assertEqual(self.store.capture([quote("09:14:59", price=90,
                                                  received_at=DAY + "T09:15:01+05:30")]), 0)
        self.assertEqual(self.context(), frozen)

    def test_preopen_duplicate_and_out_of_order_records_do_not_rewrite_first_or_last(self):
        first = quote("09:05:00")
        self.store.capture([first])
        initial = self.context()
        self.assertEqual(self.store.capture([first, quote("09:04:59", price=77),
                                             quote("09:05:00", price=78,
                                                   received_at=DAY + "T09:05:01+05:30")]), 0)
        self.assertEqual(self.context(), initial)
        self.assertEqual(self.store.capture([quote("09:05:01", price=101)]), 1)
        result = self.context()
        self.assertEqual(result["preopen_first"], initial["preopen_first"])
        self.assertEqual(result["preopen_last"]["price"], 101)
        # A newer exchange time cannot move receipt evidence backwards.
        self.assertEqual(self.store.capture([quote("09:05:02", price=102,
                                                  received_at=DAY + "T09:05:00+05:30")]), 0)

    def test_late_first_observation_survives_restart_sleep_and_earlier_replay(self):
        self.store.capture([quote("09:32:00", price=110, session_open=100)])
        frozen = self.context()
        self.assertEqual(frozen["coverage"], "late_start")
        self.assertEqual(frozen["delay_seconds"], 17 * 60)
        self.assertFalse(frozen["opening_minute_observed"])
        self.store = OpeningContext(self.path)
        self.assertEqual(self.store.capture([
            quote("09:15:00", price=97),  # Replayed earlier source cannot rewrite capture.
            quote("12:00:00", price=120, session_open=101, continuity_id="reconnected"),
            quote("12:00:00", received_at=DAY + "T13:00:00+05:30")]), 0)
        self.assertEqual(self.context(), frozen)
        self.assertEqual(self.store.rejected, 1)

    def test_first_continuous_receipt_cannot_precede_retained_indicative_evidence(self):
        self.store.capture([quote("09:14:59", received_at=DAY + "T09:15:20+05:30")])
        self.assertEqual(self.store.capture([quote("09:15:00")]), 0)
        self.assertEqual(self.context()["status"], "preopen_only")
        self.assertEqual(self.store.capture([quote("09:15:21")]), 1)
        result = self.context()
        self.assertEqual(result["first_observed_received_at"], DAY + "T09:15:21+05:30")
        self.assertEqual(result["preopen_last"]["received_at"], DAY + "T09:15:20+05:30")

    def test_sleep_before_first_capture_rejects_stale_queue_then_records_late_start(self):
        self.assertEqual(self.store.capture([quote("09:15:00",
                                                  received_at=DAY + "T09:32:00+05:30")]), 0)
        self.assertEqual(self.store.summary(DAY, ["TESTCO"]), {})
        self.store.capture([quote("09:32:00", session_open=99)])
        self.assertEqual(self.context()["coverage"], "late_start")
        self.assertEqual(self.context()["first_observed_source_at"], DAY + "T09:32:00+05:30")

    def test_missing_open_is_frozen_and_zero_observed_gap_remains_zero(self):
        self.store.capture([quote(price=100, session_open=None, previous_close=100)])
        before = self.context()
        self.assertIsNone(before["provider_session_open"])
        self.assertIsNone(before["provider_open_known_at"])
        self.assertIsNone(before["opening_gap"])
        self.assertIsNone(before["opening_gap_pct"])
        self.assertEqual(before["first_observed_gap"], 0)
        self.assertEqual(before["first_observed_gap_pct"], 0)
        self.assertIn("provider_open_unavailable", before["flags"])
        self.store.capture([quote("09:16:00", session_open=101)])
        self.assertEqual(self.context(), before)

    def test_invalid_optional_reference_values_are_unavailable_not_zero(self):
        for index, value in enumerate((None, 0, -1, True, float("nan"), float("inf"), "100")):
            symbol = f"TEST{index}"
            with self.subTest(value=value):
                self.assertEqual(self.store.capture([quote(symbol=symbol, session_open=value,
                                                          previous_close=value)]), 1)
                result = self.context(symbol=symbol)
                self.assertIsNone(result["provider_session_open"])
                self.assertIsNone(result["previous_close"])
                self.assertIsNone(result["opening_gap_pct"])
                self.assertIsNone(result["first_observed_gap"])

    def test_malformed_quotes_fail_closed_without_aborting_valid_batch(self):
        bad = [None, [], {}, quote(quality="stale"), quote(mode="demo"), quote(kind="FUT"),
               quote(identity="NSE:OTHER:EQ"), quote(symbol="TEST:CO"), quote(symbol=""),
               quote(price=None), quote(price=0), quote(price=True), quote(price=-1),
               quote(price="100"), quote(price=float("nan")), quote(price=float("inf")),
               quote(exchange_time="bad"), quote(exchange_time="2026-12-03T09:15:00"),
               quote(received_at=None), quote(received_at="2026-12-03T09:15:00"),
               quote(continuity_id=123), quote(continuity_id="x" * 201),
               quote(expiry="2026-12-29"), quote(strike=100), quote(strike=False),
               quote(session="2026-12-02")]
        self.assertEqual(self.store.capture([*bad, quote()]), 1)
        self.assertEqual(self.store.rejected, len(bad))
        self.assertEqual(self.context()["first_observed_price"], 100)

    def test_freshness_tolerance_boundaries_are_inclusive(self):
        for index, age in enumerate((-6, -5, 60, 61)):
            symbol = f"AGE{index}"
            source = datetime(2026, 12, 3, 10, 0, tzinfo=IST)
            received = source + timedelta(seconds=age)
            with self.subTest(age=age):
                expected = int(-5 <= age <= 60)
                self.assertEqual(self.store.capture([quote("10:00:00", symbol=symbol,
                                                          received_at=received.isoformat())]), expected)
                self.assertEqual(symbol in self.store.summary(DAY, [symbol]), bool(expected))

    def test_opening_minute_requires_both_source_and_receipt_inside_minute(self):
        cases = [("09:15:00", "09:15:00", "opening_minute_observed"),
                 ("09:15:59", "09:15:59", "opening_minute_observed"),
                 ("09:15:59", "09:16:00", "late_start"),
                 ("09:16:00", "09:15:59", "late_start")]
        for index, (source, received, coverage) in enumerate(cases):
            symbol = f"MINUTE{index}"
            self.store.capture([quote(source, symbol=symbol,
                                      received_at=DAY + "T" + received + "+05:30")])
            self.assertEqual(self.context(symbol=symbol)["coverage"], coverage)
        # Allowed small future skew cannot establish a pre-09:15 continuous record.
        self.assertEqual(self.store.capture([quote("09:15:00", symbol="EARLY_RECEIPT",
                                                  received_at=DAY + "T09:14:59+05:30")]), 0)
        # An indicative source received after 09:15 stays indicative.
        self.store.capture([quote("09:14:59", symbol="LATE_PREOPEN",
                                  received_at=DAY + "T09:15:01+05:30")])
        self.assertEqual(self.context(symbol="LATE_PREOPEN")["status"], "preopen_only")

    def test_effective_cash_closes_and_receipt_boundaries(self):
        for day, end in (("2026-07-31", "15:30"), ("2026-08-03", "15:15"),
                         ("2026-12-04", "15:15"), ("2026-12-07", "15:30")):
            with self.subTest(day=day):
                boundary = datetime.fromisoformat(f"{day}T{end}:00").replace(tzinfo=IST)
                before = boundary - timedelta(seconds=1)
                self.assertEqual(self.store.capture([quote(before.strftime("%H:%M:%S"), day=day)]), 1)
                result = self.context(day)
                self.assertEqual(result["continuous_end"], boundary.isoformat())
                self.assertEqual(result["version"], VERSION)
                self.assertEqual(result["phase_policy_version"], PHASE_VERSION)
                self.assertEqual(self.store.capture([
                    quote(end + ":00", day=day, symbol="AT_CLOSE"),
                    quote(before.strftime("%H:%M:%S"), day=day, symbol="LATE_RECEIPT",
                          received_at=boundary.isoformat())]), 0)
                self.assertEqual(self.store.summary(day, ["AT_CLOSE", "LATE_RECEIPT"]), {})

    def test_previous_day_ticks_and_unverified_sessions_never_seed_context(self):
        invalid = [quote(day="2026-12-02", received_at=DAY + "T09:15:00+05:30"),
                   quote("08:59:59"), quote("15:40:00"),
                   quote(day="2026-12-06"), quote(day="2026-11-08"),
                   quote(day="2027-01-04"), quote(day="2026-12-25")]
        self.assertEqual(self.store.capture(invalid), 0)
        self.assertEqual(self.store.rejected, len(invalid))
        self.assertEqual(self.store.summary(DAY, ["TESTCO"]), {})

    def test_modes_and_sessions_are_isolated_and_timestamps_normalized(self):
        demo = OpeningContext(self.path, mode="demo")
        self.store.capture([quote(price=101, exchange_time=DAY + "T03:45:00+00:00")])
        self.assertEqual(demo.summary(DAY, ["TESTCO"]), {})
        demo.capture([quote(price=202, mode="demo")])
        self.store.capture([quote(day="2026-12-04", price=303)])
        self.assertEqual(self.context()["first_observed_price"], 101)
        self.assertEqual(self.context()["first_observed_source_at"], DAY + "T09:15:00+05:30")
        self.assertEqual(self.context(store=demo)["first_observed_price"], 202)
        self.assertEqual(self.context("2026-12-04")["first_observed_price"], 303)
        with self.assertRaises(ValueError):
            OpeningContext(self.path, "replay")

    def test_summary_is_read_only_and_does_not_recompute_frozen_policy(self):
        self.store.capture([quote()])
        expected = self.context()
        with self.store.connection(readonly=True) as db:
            before = db.execute("SELECT * FROM opening_context").fetchall()
        with patch("fo_intelligence.opening_context.phase_at", side_effect=AssertionError("recompute")):
            self.assertEqual(self.store.summary(DAY, ["TESTCO", "MISSING"]), {"TESTCO": expected})
            self.assertEqual(self.store.summary(DAY, []), {})
            self.assertEqual(self.store.summary("2026-12-04", ["TESTCO"]), {})
        with self.store.connection(readonly=True) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM opening_context")
        with self.store.connection(readonly=True) as db:
            self.assertEqual(db.execute("SELECT * FROM opening_context").fetchall(), before)
        expected["preopen_first"] = {"price": 999}
        self.assertIsNone(self.context()["preopen_first"])

    def test_concurrent_instances_freeze_exactly_one_coherent_observation(self):
        other = OpeningContext(self.path)
        records = [quote("09:15:01", price=101, session_open=91, continuity_id="one"),
                   quote("09:15:02", price=102, session_open=92, continuity_id="two")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda pair: pair[0].capture([pair[1]]),
                                    [(self.store, records[0]), (other, records[1])]))
        self.assertEqual(sum(results), 1)
        result = self.context()
        winning = records[int(result["first_observed_price"] == 102)]
        self.assertEqual(result["provider_session_open"], winning["session_open"])
        self.assertEqual(result["first_observed_received_at"], winning["received_at"])
        self.assertEqual(result["first_observed_continuity_id"], winning["continuity_id"])
        self.assertEqual(OpeningContext(self.path).summary(DAY, ["TESTCO"]), {"TESTCO": result})


if __name__ == "__main__":
    unittest.main()

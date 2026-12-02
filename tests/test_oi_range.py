import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fo_intelligence.feed import IST
from fo_intelligence.observation_store import ObservationStore
from fo_intelligence.oi_range import recorded_catalog, strike_range


START = datetime(2026, 11, 11, 10, 26, tzinfo=IST)
EXPIRY = "2026-11-23"
MINUTE = int(START.timestamp() // 60)


class StrikeRangeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ObservationStore(Path(temp.name) / "observations.sqlite3")

    def tick(self, side, minute, oi, strike=100, symbol="TESTCO", seconds=11, **changes):
        stamp = START + timedelta(minutes=minute, seconds=seconds)
        cash = side == "EQ"
        sample = dict(identity=f"NSE:{symbol}:EQ" if cash else f"NFO:{symbol}:{EXPIRY}:{side}:{strike}",
                      kind=side, symbol=symbol, strike=0 if cash else strike,
                      expiry=None if cash else EXPIRY, price=100 + minute, lot_size=1 if cash else 10,
                      oi=oi, quality="fresh", exchange_time=stamp, received_at=stamp,
                      scope_id=None, continuity_id="connection-1")
        sample.update(changes)
        self.assertGreater(self.store.record([sample]), 0)

    def result(self, start=None, end=None, **options):
        return strike_range(self.store, "TESTCO", EXPIRY,
                            start_minute=None if start is None else MINUTE + start,
                            end_minute=None if end is None else MINUTE + end, **options)

    def test_two_minute_endpoints_and_totals_share_same_minute_even_if_seconds_differ(self):
        for minute in range(3):
            self.tick("EQ", minute, None)
            self.tick("CE", minute, 50 - minute * 5)
            self.tick("PE", minute, 20 + minute * 5, seconds=53)
        result = self.result(0, 2)
        self.assertEqual(result["session"], "2026-11-11")
        self.assertEqual(result["start_minute"], MINUTE)
        self.assertEqual(result["end_minute"], MINUTE + 2)
        self.assertEqual((result["spot_start"], result["spot_end"]), (100, 102))
        ce, pe = result["rows"][0]["call"], result["rows"][0]["put"]
        self.assertEqual((ce["start_oi"], ce["end_oi"], ce["change"]), (50, 40, -10))
        self.assertAlmostEqual(ce["change_pct"], -20)
        self.assertEqual(pe["change"], 10)
        self.assertEqual(pe["start_time"], "2026-11-11T10:26:53+05:30")
        totals = result["totals"]
        self.assertEqual((totals["call_oi"], totals["put_oi"], totals["pcr"]), (40, 30, 0.75))
        self.assertEqual((totals["call_change"], totals["put_change"]), (-10, 10))

    def test_missing_endpoint_and_zero_oi_are_distinct(self):
        self.tick("CE", 0, 0)
        self.tick("CE", 1, 0)
        self.tick("PE", 0, 10)
        self.tick("PE", 2, 11)
        result = self.result(0, 1)
        ce = result["rows"][0]["call"]
        self.assertEqual(ce["change"], 0)
        self.assertIsNone(ce["change_pct"])
        self.assertEqual(ce["endpoint_change"], 0)
        self.assertIsNone(ce["endpoint_change_pct"])
        call = result["totals"]["call_range"]
        self.assertEqual((call["strikes"], call["change"]), (1, 0))
        self.assertIsNone(call["change_pct"])
        put = result["totals"]["put_range"]
        self.assertEqual(put["strikes"], 0)
        self.assertIsNone(put["change"])
        self.assertTrue(put["reason"])
        self.assertEqual(result["totals"]["call_oi"], 0)
        self.assertIsNone(result["totals"]["put_oi"])
        self.assertEqual(result["totals"]["covered_puts"], 0)
        self.assertIsNone(result["totals"]["pcr"])
        result = self.result(0, 0)
        self.assertEqual(result["totals"]["pcr_reason"], "Total call OI is zero.")

    def test_gaps_and_resets_keep_endpoint_levels_available_but_disable_delta(self):
        for side in ("CE", "PE"):
            self.tick(side, 0, 100)
            self.tick(side, 4, 140)
        gap = self.result(0, 4)
        self.assertIn("gap", gap["rows"][0]["call"]["reason"])
        self.assertIsNone(gap["rows"][0]["call"]["change"])
        self.assertEqual(gap["rows"][0]["call"]["endpoint_change"], 40)
        self.assertEqual(gap["totals"]["call_range"]["interrupted_strikes"], 1)
        self.tick("CE", 5, 150, continuity_id="connection-2")
        self.tick("PE", 5, 125, lot_size=5)
        result = self.result(4, 5)
        self.assertEqual(result["rows"][0]["call"]["end_oi"], 150)
        self.assertIsNone(result["rows"][0]["call"]["change"])
        self.assertIsNone(result["rows"][0]["put"]["change"])
        self.assertIsNone(result["totals"]["pcr"])
        call = result["totals"]["call_range"]
        self.assertEqual((call["change"], call["strikes"], call["interrupted_strikes"]), (10, 1, 1))
        self.assertAlmostEqual(result["rows"][0]["call"]["endpoint_change_pct"], 100 * 10 / 140)
        self.assertIsNone(result["rows"][0]["put"]["endpoint_change"])
        self.assertIsNone(result["totals"]["put_range"]["change"])

    def test_range_uses_same_contracts_per_side_and_weights_percent_by_start_oi(self):
        # End-only calls count in ending OI. The two put endpoints at strike
        # 120 still contribute to the put change without a comparable call.
        for strike, call_start, call_end, put_start, put_end in (
                (100, 1, 2, 80, 60), (110, 99, 99, 900, None),
                (120, None, 1_000, 20, 10)):
            for side, start, end in (("CE", call_start, call_end), ("PE", put_start, put_end)):
                if start is not None:
                    self.tick(side, 0, start, strike=strike)
                if end is not None:
                    self.tick(side, 1, end, strike=strike)
        totals = self.result(0, 1)["totals"]
        self.assertEqual((totals["reported_call_oi"], totals["reported_put_oi"]), (1_101, 70))
        for side, start, end, delta, pct in (
                ("call", 100, 101, 1, 1), ("put", 100, 70, -30, -30)):
            with self.subTest(side=side):
                report = totals[side + "_range"]
                self.assertEqual((report["strikes"], report["interrupted_strikes"]), (2, 0))
                self.assertEqual((report["start_oi"], report["end_oi"], report["change"]), (start, end, delta))
                self.assertAlmostEqual(report["change_pct"], pct)

    def test_mixed_units_and_intervening_lot_change(self):
        for minute in range(3):
            self.tick("CE", minute, 10 + minute, strike=100, lot_size=10)
            self.tick("CE", minute, 20 + minute, strike=110, lot_size=20)
            self.tick("PE", minute, 30 + minute, strike=100, lot_size=(10, 20, 10)[minute])
        result = self.result(0, 2)
        for side in ("call", "put"):
            summary = result["totals"][side + "_range"]
            self.assertEqual(summary["strikes"], 0)
            self.assertIsNone(summary["change"])
            self.assertTrue(summary["reason"])
        self.assertIsNone(result["rows"][0]["put"]["endpoint_change"])
        self.assertEqual(result["rows"][0]["call"]["endpoint_change"], 2)

    def test_full_range_trims_all_late_or_null_edge_minutes(self):
        self.tick("CE", 0, 500, seconds=58, received_at=START + timedelta(minutes=1))
        self.tick("PE", 0, None)
        self.tick("CE", 1, 0)
        self.tick("CE", 2, 10)
        self.tick("CE", 3, 700, seconds=58, received_at=START + timedelta(minutes=4))
        self.tick("PE", 3, None)
        result = self.result(window="all")
        self.assertEqual((result["first_minute"], result["last_minute"]), (MINUTE + 1, MINUTE + 2))
        self.assertEqual((result["start_minute"], result["end_minute"]), (MINUTE + 1, MINUTE + 2))
        self.assertEqual(result["totals"]["call_range"]["change"], 10)
        self.assertIsNone(result["totals"]["call_range"]["change_pct"])
        for start, end in ((0, 2), (1, 3)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                self.result(start, end)

    def test_replay_omits_future_strikes_and_late_receipts(self):
        for side in ("CE", "PE"):
            self.tick(side, 0, 100)
            self.tick(side, 2, 105, strike=150)
        self.tick("CE", 1, 107, seconds=57,
                  received_at=START + timedelta(minutes=2, seconds=1))
        self.tick("PE", 1, 125, seconds=52)
        result = self.result(0, 1)
        self.assertEqual([r["strike"] for r in result["rows"]], [100])
        self.assertIsNone(result["rows"][0]["call"]["end_oi"])
        self.assertEqual(result["rows"][0]["put"]["change"], 25)

    def test_incomplete_side_and_matched_ratio_use_different_explicit_scopes(self):
        # At the ending minute, one extra call and one extra put are at
        # *different* strikes: including either in the matched PCR is invalid.
        for side in ("CE", "PE"):
            for strike in (100, 110, 120):
                self.tick(side, 0, 50, strike=strike)
        self.tick("CE", 1, 80)
        self.tick("PE", 1, 40)
        self.tick("CE", 1, 90, strike=110)
        self.tick("PE", 1, 600, strike=120)
        totals = self.result(0, 1)["totals"]
        self.assertIsNone(totals["pcr"])
        self.assertIsNone(totals["call_oi"])
        self.assertIsNone(totals["put_oi"])
        self.assertEqual((totals["reported_call_oi"], totals["reported_put_oi"]), (170, 640))
        self.assertEqual((totals["paired_strikes"], totals["paired_call_oi"], totals["paired_put_oi"]), (1, 80, 40))
        self.assertEqual(totals["paired_pcr"], 0.5)

    def test_archived_catalog_session_isolation_cash_scope_and_validation(self):
        self.tick("CE", 0, 50)
        self.tick("CE", 0, 55, symbol="TESTCO2")
        self.tick("EQ", 0, None, symbol="SOMEOTHER")
        self.assertEqual(recorded_catalog(self.store)["symbols"], ["TESTCO", "TESTCO2"])
        demo = ObservationStore(self.store.path, mode="demo")
        self.assertEqual(recorded_catalog(demo)["symbols"], [])
        result = self.result(session="2026-11-12")
        self.assertEqual(result["sessions"], ["2026-11-11"])
        self.assertFalse(result["rows"])
        self.assertTrue(result["reason"])
        with self.assertRaises(ValueError):
            self.result(5, 1)
        with self.assertRaises(ValueError):
            self.result(-1, 0)
        with self.assertRaises(ValueError):
            strike_range(self.store, "TEST:CO", EXPIRY)

    def test_relative_window_and_full_recording_follow_archive_bounds(self):
        for minute in range(8):
            self.tick("CE", minute, 5)
        self.assertEqual(self.result(window="2")["start_minute"], MINUTE + 5)
        self.assertEqual(self.result(end=4, window=2)["start_minute"], MINUTE + 2)
        self.assertEqual(self.result(window="all")["start_minute"], MINUTE)
        self.assertEqual(self.result(window=120)["start_minute"], MINUTE)
        with self.assertRaises(ValueError):
            self.result(start=1, window=2)
        with self.assertRaises(ValueError):
            self.result(window="nonsense")

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fo_intelligence.forward_paths import ForwardPaths
from fo_intelligence.observation_store import ObservationStore


DAY = "2026-11-11"


def time_at(hour_minute):
    return f"{DAY}T{hour_minute}+05:30"


def tick(symbol, when, price, day_open=None, prior=None, continuity="one", received=None):
    return dict(symbol=symbol, identity=f"NSE:{symbol}:EQ", kind="EQ", quality="fresh", mode="live",
                price=price, exchange_time=time_at(when), received_at=time_at(received or when), lot_size=1,
                continuity_id=continuity, session_open=day_open, previous_close=prior)


def publication(direction="bullish"):
    return {"target_session": DAY, "published_at": "2026-11-10T17:45:12+05:30",
            "rows": [dict(symbol="ABC", rank=1, bias=direction, signal_close=100, outcome_status="awaiting_final")]}


class ForwardPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.store = ForwardPaths(self.data)

    def flag(self, when, confirmed=None, symbol="ABC", direction="bearish", window=5):
        with closing(sqlite3.connect(self.data / "events.sqlite3")) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS events(mode TEXT,symbol TEXT,window INTEGER,stamp TEXT,payload TEXT)""")
            event = dict(symbol=symbol, direction=direction, as_of=time_at(when), window_minutes=window,
                         rule_version="option-level-1" if window == 1 else "observed-change-0.1", evidence=["sample"])
            if confirmed:
                event["confirmed_at"] = time_at(confirmed)
            db.execute("INSERT INTO events VALUES(?,?,?,?,?)", ("live", symbol, window, time_at(when), json.dumps(event)))

    def test_watchlist_coverage_combines_stocks_and_excludes_forming_minutes(self):
        self.store.capture([tick("ABC", "09:16:02", 101), tick("DEF", "09:16:15", 200),
                            tick("DEF", "09:17:10", 201), tick("ABC", "09:20:02", 105)])
        coverage = self.store.report(DAY, as_of=time_at("09:20:15"))["cash_coverage"]
        self.assertEqual((coverage["observed_minutes"], coverage["expected_minutes"]), (2, 5))
        self.assertEqual(coverage["gaps"], [{"first": "09:15", "last": "09:15", "minutes": 1},
                                            {"first": "09:18", "last": "09:19", "minutes": 2}])
        before = self.store.report(DAY, as_of=time_at("08:30:00"))["cash_coverage"]
        self.assertEqual((before["expected_minutes"], before["gaps"]), (0, []))

    def test_separates_original_level_gap_open_and_full_day_official(self):
        p = publication("bearish")
        self.store.capture([tick("ABC", "11:00:25", 107, 110, 100), tick("ABC", "11:01:30", 97),
                            tick("ABC", "11:04:30", 104, continuity="two")])
        r = self.store.report(DAY, p, time_at("11:05:10"))["shortlist"][0]
        self.assertAlmostEqual(r["opening_gap_pct"], 10)
        self.assertEqual(r["open_source"], "Kite day OHLC")
        self.assertAlmostEqual(r["path"]["mfe_pct"], 3)
        self.assertAlmostEqual(r["path"]["mae_pct"], -7)
        self.assertAlmostEqual(r["path"]["directional_pct"], -4)
        self.assertEqual(r["path"]["mfe_at"], time_at("11:01:30"))
        self.assertEqual((r["path"]["gap_count"], r["path"]["missing_minutes"], r["path"]["continuity_breaks"]), (1, 2, 1))
        self.assertAlmostEqual(r["from_open"]["mfe_pct"], (110-97)*100/110)
        self.assertIsNone(r["official"])
        p["rows"][0].update(outcome_status="observed", next_open=110, next_high=115, next_low=80,
                            next_close=105, gap_pct=10, open_close_pct=-100*5/110)
        p["target_import_id"] = 1
        with closing(sqlite3.connect(self.data / "research.sqlite3")) as db, db:
            db.execute("CREATE TABLE eod_imports(id INTEGER,session TEXT,imported_at TEXT)")
            db.execute("INSERT INTO eod_imports VALUES(1,?,?)", (DAY, time_at("17:00:00")))
        self.assertIsNone(self.store.report(DAY, p, time_at("16:40:00"))["shortlist"][0]["official"])
        after = self.store.report(DAY, p, time_at("18:00:00"))["shortlist"][0]
        self.assertAlmostEqual(after["official"]["mfe_pct"], 30*100/110)
        self.assertEqual(after["official"]["high"], 115)
        self.assertEqual(after["path"]["mfe_price"], 97)

    def test_legacy_open_missing_and_explicit_previous_close_conflict(self):
        p = publication()
        self.store.capture([tick("ABC", "11:10:00", 110)])
        before = self.store.report(DAY, p, time_at("11:11:04"))["shortlist"][0]
        self.assertEqual(before["basis_status"], "previous_close_unverified")
        self.assertIsNone(before["session_open"])
        self.assertIsNone(before["opening_gap_pct"])
        self.assertIsNone(before["from_open"]["directional_pct"])
        self.store.capture([tick("ABC", "11:12:00", 111, 110, 50)])
        after = self.store.report(DAY, p, time_at("11:13:00"))["shortlist"][0]
        self.assertEqual(after["basis_status"], "previous_close_mismatch")
        self.assertIsNone(after["path"]["mfe_pct"])
        self.assertIsNone(after["opening_gap_pct"])
        self.assertIsNotNone(after["from_open"]["mfe_pct"])

    def test_only_emitted_flags_fresh_cash_after_actual_confirmation_and_equal_horizons(self):
        self.flag("11:10:10", "11:10:35", window=1)
        self.store.capture([tick("ABC", "11:09:50", 80), tick("ABC", "11:10:25", 90),
                            tick("ABC", "11:11:01", 100), tick("ABC", "11:12:20", 99),
                            tick("ABC", "11:14:10", 98), tick("ABC", "11:16:20", 95),
                            tick("DEF", "11:11:05", 77, 78, 70)])
        self.assertEqual(self.store.report(DAY, as_of=time_at("11:10:20"))["flags"], [])
        report = self.store.report(DAY, as_of=time_at("11:17:00"))
        r = report["flags"][0]
        self.assertEqual((r["rule_family"], r["confirmation_basis"]), ("option_oi", "recorded"))
        self.assertEqual(r["path"]["baseline_price"], 100)
        self.assertEqual(r["path"]["baseline_time"], time_at("11:11:01"))
        self.assertAlmostEqual(r["path"]["mfe_pct"], 5)
        self.assertAlmostEqual(r["horizons"]["5"]["directional_pct"], 5)
        self.assertEqual(r["horizons"]["5"]["status"], "partial")
        self.assertEqual(r["horizons"]["15"]["status"], "pending")
        self.assertEqual(report["shortlist"], [])
        self.assertEqual([s["symbol"] for s in report["unranked"]], ["ABC", "DEF"])
        self.assertEqual(self.store.sessions(), [DAY])
        self.assertEqual(self.store.report(DAY, as_of=time_at("12:00:00"))["flags"][0]["horizons"]["30"]["status"],
                         "missing_endpoint")

    def test_anchor_timeouts_never_use_early_or_far_later_cash(self):
        self.flag("11:05:30")
        self.flag("11:06:00", "11:06:02", symbol="DEF")
        self.store.capture([tick("ABC", "11:05:25", 120), tick("ABC", "12:00:00", 97)])
        flags = self.store.report(DAY, as_of=time_at("12:01:05"))["flags"]
        self.assertEqual([f["path"]["status"] for f in flags], ["anchor_gap", "anchor_gap"])
        self.assertEqual(flags[0]["confirmation_basis"], "legacy_source_time")
        self.assertIsNone(flags[0]["path"]["mfe_pct"])
        self.assertEqual(flags[1]["horizons"], {})

    def test_recovery_retries_and_latest_within_completed_minute(self):
        archive = ObservationStore(self.data / "observations.sqlite3")
        a, b = tick("ABC", "11:05:02", 111), tick("ABC", "11:05:52", 112)
        archive.record([a, b])
        self.store = ForwardPaths(self.data)
        self.assertEqual(self.store.capture([a, b]), 0)
        p = publication()
        self.assertEqual(self.store.report(DAY, p, time_at("11:05:59"))["shortlist"][0]["path"]["sample_count"], 0)
        latest = self.store.report(DAY, p, time_at("11:06:00"))["shortlist"][0]["path"]
        self.assertEqual((latest["sample_count"], latest["latest_price"]), (1, 112))
        (self.data / "observations.sqlite3").unlink()
        self.store = ForwardPaths(self.data)
        self.assertEqual(latest, self.store.report(DAY, p, time_at("11:06:00"))["shortlist"][0]["path"])
        self.assertEqual(self.store.capture([dict(a, mode="demo")]), 0)
        self.assertEqual(ForwardPaths(self.data, mode="demo").report(DAY, p)["shortlist"], [])
        self.assertEqual(self.store.report(DAY, dict(p, published_at=time_at("09:30:00")))["shortlist"], [])

    def test_post_close_marks_and_gaps_cover_start_and_end_of_cash_session(self):
        p = publication()
        self.store.capture([tick("ABC", "09:14:59", 150, 140, 120), tick("ABC", "10:36:10", 101),
                            tick("ABC", "10:37:45", 102), tick("ABC", "15:48:59", 125, 103, 100)])
        self.flag("15:48:59", "15:49:05")
        late = self.store.report(DAY, p, time_at("16:00:00"))
        r = late["shortlist"][0]
        self.assertEqual((r["session_open"], r["open_source"]), (103, "Kite day OHLC"))
        self.assertEqual(r["path"]["mfe_price"], 102)
        self.assertEqual(r["path"]["latest_time"], time_at("10:37:45"))
        self.assertEqual(r["path"]["sample_count"], 2)
        self.assertEqual(r["path"]["missing_before"], 81)
        self.assertEqual(r["path"]["missing_after"], 292)
        self.assertEqual(r["path"]["missing_minutes"], 0)
        self.assertEqual(r["path"]["unobserved_minutes"], 373)
        self.assertEqual(r["path"]["expected_minutes"], 375)
        self.assertEqual(late["flags"][0]["path"]["status"], "outside_continuous_session")
        self.assertEqual(late["flags"][0]["path"]["expected_minutes"], 0)
        before_open = self.store.report(DAY, p, time_at("09:14:59"))["shortlist"][0]
        self.assertIsNone(before_open["session_open"])
        self.assertEqual(before_open["path"]["expected_minutes"], 0)
        midday = self.store.report(DAY, p, time_at("10:00:00"))["shortlist"][0]["path"]
        self.assertEqual((midday["sample_count"], midday["unobserved_minutes"]), (0, 45))
        self.assertIsNone(midday["missing_before"])

    def test_equal_horizon_cannot_reach_after_close_and_special_dates_need_verified_hours(self):
        self.flag("15:26:01", "15:26:02")
        self.store.capture([tick("ABC", "15:26:45", 100), tick("ABC", "15:29:59", 102),
                            tick("ABC", "15:31:45", 130)])
        r = self.store.report(DAY, as_of=time_at("16:00:10"))["flags"][0]
        self.assertEqual(r["path"]["sample_count"], 2)
        self.assertEqual(r["horizons"]["5"]["status"], "outside_continuous_session")
        special = self.store.report("2026-11-08", as_of=time_at("15:32:00"))
        self.assertEqual(special["session_scope"], "special_hours_unverified")


if __name__ == "__main__":
    unittest.main()

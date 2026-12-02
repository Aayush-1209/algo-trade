import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.demo import demo_ticks, demo_universe
from fo_intelligence.feed import IST
from fo_intelligence.monitoring import Radar
from fo_intelligence.runtime import Runtime, clean_watchlist


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "events.sqlite3"
        self.radar = Radar(self.path, persistence_seconds=20)
        self.stamp = datetime(2026, 11, 6, 10, 0, tzinfo=IST)

    def tearDown(self):
        self.temp.cleanup()

    def values(self, seconds=0, **changes):
        comparison = dict(available=True, identity="NFO:TESTCO:2026-11-24:FUT:0",
                          session="2026-11-06", price_change_pct=.6, oi_change_pct=2,
                          oi_change=2000, volume_change=5000,
                          current_time=(self.stamp + timedelta(seconds=seconds)).isoformat(),
                          baseline_time=(self.stamp - timedelta(minutes=5)).isoformat())
        comparison.update(changes)
        return {"TESTCO": {"5": comparison}}

    def test_persistence_evidence_and_no_repeat(self):
        self.assertEqual(self.radar.evaluate(self.values())[0]["state"], "Confirming persistence")
        self.assertEqual(self.radar.recent(), [])
        event = self.radar.evaluate(self.values(20))[0]
        self.assertEqual(event["direction"], "bullish")
        self.assertEqual(len(self.radar.recent()), 1)
        self.assertEqual(self.radar.recent()[0]["comparison"]["oi_change"], 2000)
        self.radar.evaluate(self.values(60))
        self.assertEqual(len(self.radar.recent()), 1)

    def test_invalid_history_and_missing_oi_do_not_trigger(self):
        self.radar.evaluate(self.values())
        self.assertEqual(self.radar.evaluate(self.values(20, available=False)), [])
        self.assertEqual(self.radar.evaluate(self.values(40, oi_change_pct=None)), [])
        self.assertEqual(self.radar.recent(), [])

    def test_down_price_and_falling_oi_is_descriptive_bearish(self):
        self.radar.evaluate(self.values(price_change_pct=-.5, oi_change_pct=-2))
        event = self.radar.evaluate(self.values(20, price_change_pct=-.5, oi_change_pct=-2))[0]
        self.assertEqual(event["direction"], "bearish")
        self.assertIn("OI reduction", event["evidence"][1])
        self.assertIn("Does not identify writers", event["limitations"])

    def test_mode_isolation_and_persistent_cooldown(self):
        self.radar.evaluate(self.values())
        self.radar.evaluate(self.values(20))
        restarted = Radar(self.path, persistence_seconds=0)
        restarted.evaluate(self.values(60))
        self.assertEqual(len(restarted.recent()), 1)
        self.assertEqual(Radar(self.path, mode="demo").recent(), [])


class MonitoringIntegrationTests(unittest.TestCase):
    def test_capture_keeps_callback_receipt_time_across_polls(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder), mode="demo")
            runtime._install_universe(demo_universe(datetime.now(IST).date()))
            runtime.set_watchlist(["ALPHA"])
            runtime.book.connection(True)
            future = next(c for c in runtime.by_stock["ALPHA"] if c.kind == "FUT" and c.token in runtime.tokens)
            receipt = datetime.now(IST) - timedelta(seconds=12)
            source = receipt - timedelta(seconds=2)
            runtime.book.update([{"instrument_token": future.token, "last_price": 100, "oi": 3000,
                                  "exchange_timestamp": source}], now=time.monotonic()-12, wall=receipt)
            runtime.capture_observations()
            self.assertEqual(runtime.archive_status["written"], 1)
            first_write = runtime.archive_status["last_write"]
            runtime.capture_observations()
            self.assertEqual(runtime.archive_status["written"], 0)
            self.assertEqual(runtime.archive_status["last_write"], first_write)
            rows = runtime.observations.history(future.identity)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["received_at"], receipt.isoformat())
            self.assertEqual(rows[0]["exchange_time"], source.isoformat())
            runtime.close()

    def test_reconnect_staleness_and_subscription_change_hide_rolling_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder), mode="demo")
            runtime._install_universe(demo_universe(datetime.now(IST).date()))
            runtime.set_watchlist(["ALPHA"])
            runtime.book.connection(True)
            future = next(c for c in runtime.by_stock["ALPHA"] if c.kind == "FUT" and c.token in runtime.tokens)
            stamp = datetime.now(IST)
            tick = {"instrument_token": future.token, "last_price": 101, "oi": 3100, "exchange_timestamp": stamp}
            runtime.book.update([tick])
            quote = runtime.book.snapshot()["quotes"][future.token]
            comparison = {"available": True, "identity": future.identity, "session": stamp.date().isoformat(),
                          "current_time": stamp.isoformat(), "price_change_pct": 1.0, "oi_change_pct": 2.0,
                          "current": {"identity": future.identity, "continuity_id": runtime._continuity_id(quote),
                                      "exchange_time": stamp.isoformat()}}
            with patch.object(runtime.observations, "comparison", return_value=comparison):
                runtime.capture_observations()
                self.assertTrue(runtime.snapshot()["radar"])
                self.assertTrue(runtime.snapshot()["rows"][0]["windows"]["5"]["available"])
                runtime.book.update([tick], now=time.monotonic()-35)
                self.assertEqual(runtime.snapshot()["radar"], [])
                self.assertEqual(runtime.snapshot()["rows"][0]["windows"], {})
                self.assertFalse(runtime.history("ALPHA", 5)["comparison"]["available"])
                runtime.book.connection(False)
                self.assertEqual(runtime.snapshot()["radar"], [])
                runtime.book.connection(True)
                runtime.book.update([tick])
                self.assertEqual(runtime.snapshot()["radar"], [])
                runtime.capture_observations()
                self.assertEqual(runtime.snapshot()["radar"], [])
                quote = runtime.book.snapshot()["quotes"][future.token]
                comparison["current"]["continuity_id"] = runtime._continuity_id(quote)
                runtime.capture_observations()
                self.assertTrue(runtime.snapshot()["radar"])
                runtime.set_watchlist([])
                runtime.set_watchlist(["ALPHA"])
                runtime.book.update([tick])
                self.assertEqual(runtime.snapshot()["radar"], [])
                self.assertFalse(runtime.history("ALPHA", 5)["comparison"]["available"])
            runtime.close()

    def test_all_watchlist_options_stay_subscribed_when_detail_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder), mode="demo")
            universe = demo_universe(datetime.now(IST).date())
            runtime._install_universe(universe)
            runtime.selected = "ALPHA"
            runtime._configure_selection()
            runtime.book.connection(True)
            runtime.book.update(demo_ticks(universe, runtime.tokens, 0))
            runtime._configure_selection()
            self.assertEqual(len(runtime.monitoring_contracts), 5)
            beta = {c.token for c in runtime.monitoring_contracts["BETA"]}
            self.assertEqual(len(beta), 22)
            later_expiry = max(c.expiry for c in universe.contracts).isoformat()
            runtime.select("ALPHA", later_expiry)
            self.assertTrue(beta <= runtime.tokens)
            self.assertTrue(all(c.expiry.isoformat() == later_expiry for c in runtime.chain_contracts))
            self.assertEqual(len(runtime.tokens), 142)
            runtime.close()

    def test_publication_does_not_overwrite_manual_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder), mode="live")
            runtime.set_watchlist(["PINNED"])
            runtime.use_publication({"run_id": "run-one", "target_session": "2026-11-06", "symbols": ["PICKED"]})
            self.assertEqual(runtime.watchlist, ["PICKED", "PINNED"])
            runtime.set_watchlist(["SECOND"])
            self.assertEqual(runtime.watchlist, ["PICKED", "SECOND"])
            self.assertEqual(Runtime(Path(folder), mode="live").manual_watchlist, ["SECOND"])
            runtime.use_publication(None)
            self.assertEqual(runtime.watchlist, ["SECOND"])
            runtime.close()

    def test_manual_limit_twenty(self):
        self.assertEqual(len(clean_watchlist([f"STOCK{i}" for i in range(20)])), 20)


if __name__ == "__main__":
    unittest.main()

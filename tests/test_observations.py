import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from fo_intelligence.demo import demo_universe
from fo_intelligence.feed import IST
from fo_intelligence.market import QuoteBook, summarize_chain
from fo_intelligence.observation_store import ObservationStore


START = datetime(2026, 11, 6, 10, 0, tzinfo=IST)
IDENTITY = "NFO:TESTCO:2026-11-24:FUT:0"


def record(minute=0, **changes):
    stamp = START + timedelta(minutes=minute)
    result = {"identity": IDENTITY, "symbol": "TESTCO", "kind": "FUT",
              "expiry": "2026-11-24", "strike": 0, "lot_size": 100,
              "price": 100 + minute, "oi": 1000 + minute * 10,
              "volume": 2000 + minute * 100, "bid": 99, "ask": 101,
              "exchange_time": stamp.isoformat(), "received_at": stamp.isoformat(),
              "quality": "fresh", "continuity_id": "connection-1"}
    result.update(changes)
    return result


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "observations.sqlite3"
        self.store = ObservationStore(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def result(self, minutes=5, current=5, **kwargs):
        return self.store.comparison(IDENTITY, minutes, START + timedelta(minutes=current), **kwargs)

    def test_optional_phase_tag_survives_storage_and_cannot_mislabel_source(self):
        from fo_intelligence.session_phases import observation_session
        tagged=record(exchange_time="2026-12-07T15:35:00+05:30",received_at="2026-12-07T15:35:01+05:30")
        tagged["market_session"]=observation_session(tagged)
        self.assertEqual(self.store.record([tagged]),1)
        saved=self.store.history(IDENTITY,session="2026-12-07")[0]
        self.assertEqual(saved["market_session"]["source_phase"],"continuous")
        invalid=dict(tagged,market_session=dict(tagged["market_session"],source_phase="closing_process"))
        self.assertEqual(self.store.record([invalid]),0)
        legacy=record(exchange_time="2026-12-07T10:00:00+05:30",received_at="2026-12-07T10:00:01+05:30")
        self.assertEqual(self.store.record([legacy]),1)
        self.assertNotIn("market_session",self.store.history(IDENTITY,session="2026-12-07")[0])

    def test_roundtrip_window_changes_survive_restart(self):
        self.store.record([record(i) for i in range(31)])
        self.store = ObservationStore(self.path)
        for interval in (5, 15, 30):
            result = self.result(interval, 30)
            self.assertTrue(result["available"])
            self.assertEqual(result["oi_change"], interval * 10)
            self.assertEqual(result["price_change"], interval)
            self.assertEqual(result["volume_change"], interval * 100)
            self.assertEqual(result["elapsed_seconds"], interval * 60)
            self.assertEqual(result["baseline_type"], f"window_{interval}m")
            self.assertAlmostEqual(result["oi_change_pct"], interval * 10 / (1000 + (30-interval)*10) * 100)
        self.assertEqual(self.store.history(IDENTITY, 2)[0]["exchange_time"], record(29)["exchange_time"])

    def test_modes_do_not_share_observations_or_eod(self):
        self.store.record([record(i) for i in range(6)])
        demo = ObservationStore(self.path, "demo")
        self.assertEqual(demo.history(IDENTITY), [])
        demo.record([record(i, oi=0) for i in range(6)])
        self.assertEqual(demo.history(IDENTITY)[-1]["oi"], 0)
        self.assertEqual(self.store.history(IDENTITY)[-1]["oi"], 1050)
        self.assertEqual(self.store.record([record(7, mode="demo")]), 0)

    def test_duplicate_polling_cannot_invent_source_minutes(self):
        self.store.record([record()])
        self.store.record([record(received_at=(START+timedelta(seconds=30)).isoformat())])
        self.assertEqual(len(self.store.history(IDENTITY)), 1)
        self.assertEqual(self.result()["reason_code"], "stale_current")

    def test_newest_source_in_minute_wins_and_old_update_cannot_replace(self):
        later = START + timedelta(seconds=30)
        self.store.record([record(exchange_time=later.isoformat(), received_at=later.isoformat(), price=105)])
        self.store.record([record(price=90)])
        self.assertEqual(self.store.history(IDENTITY)[0]["price"], 105)

    def test_zero_oi_keeps_absolute_change_missing_oi_does_not_become_zero(self):
        self.store.record([record(i, oi=i * 10) for i in range(6)])
        result = self.result()
        self.assertEqual(result["oi_change"], 50)
        self.assertIsNone(result["oi_change_pct"])
        self.assertEqual(result["oi_reason_code"], "zero_oi_baseline")
        self.store.record([record(6, oi=None)])
        result = self.result(current=6)
        self.assertTrue(result["available"])
        self.assertIsNone(result["oi_change"])
        self.assertFalse(result["oi_available"])
        self.assertEqual(result["oi_reason_code"], "missing_oi")

    def test_gap_is_not_interpolated_or_bridged(self):
        self.store.record([record(i) for i in (0, 1, 4, 5)])
        result = self.result()
        self.assertFalse(result["available"])
        self.assertEqual(result["reason_code"], "observation_gap")
        self.assertEqual(len(self.store.history(IDENTITY)), 4)

    def test_connection_scope_and_unit_changes_block_comparison(self):
        for field, value, reason in (("continuity_id", "connection-2", "continuity_reset"),
                                     ("scope_id", "other-strikes", "scope_changed"),
                                     ("lot_size", 200, "units_changed")):
            path = self.path.with_name(field + ".sqlite3")
            store = ObservationStore(path)
            store.record([record(i, **({field: value} if i >= 3 else {})) for i in range(6)])
            result = store.comparison(IDENTITY, as_of=START+timedelta(minutes=5))
            self.assertEqual(result["reason_code"], reason)

    def test_expiry_roll_and_next_session_have_no_inherited_baseline(self):
        self.store.record([record(i) for i in range(6)])
        other = "NFO:TESTCO:2026-12-29:FUT:0"
        self.store.record([record(6, identity=other, expiry="2026-12-29")])
        result = self.store.comparison(other, as_of=START+timedelta(minutes=6))
        self.assertEqual(result["reason_code"], "baseline_pending")
        tomorrow = START + timedelta(days=1)
        self.store.record([record(exchange_time=tomorrow.isoformat(), received_at=tomorrow.isoformat())])
        self.assertEqual(self.store.comparison(IDENTITY, as_of=tomorrow)["reason_code"], "baseline_pending")

    def test_invalid_identity_and_source_timestamps_are_skipped(self):
        self.assertEqual(self.store.record([
            record(identity="token:123"), record(expiry="2026-12-29"),
            record(exchange_time=START.replace(tzinfo=None).isoformat()),
            record(received_at=(START+timedelta(minutes=5)).isoformat()),
            record(price=float("nan")), record(quality="stale"),
        ]), 0)
        self.assertEqual(self.store.rejected, 6)

    def test_intermediate_volume_counter_reset_is_not_a_volume_bar(self):
        volumes = [2000, 2100, 100, 500, 1000, 2500]
        self.store.record([record(i, volume=volume) for i, volume in enumerate(volumes)])
        result = self.result()
        self.assertTrue(result["available"])
        self.assertIsNone(result["volume_change"])
        self.assertEqual(result["volume_reason_code"], "volume_counter_reset")

    def test_missing_intermediate_oi_preserves_gap_and_price_comparison(self):
        self.store.record([record(i, oi=None if i == 3 else 1000+i*10) for i in range(6)])
        result = self.result()
        self.assertTrue(result["available"])
        self.assertEqual(result["price_change"], 5)
        self.assertIsNone(result["oi_change"])
        self.assertEqual(result["oi_reason_code"], "oi_observation_gap")

    def test_replay_cannot_use_observation_before_receipt(self):
        self.store.record([record(i) for i in range(5)])
        self.store.record([record(5, received_at=(START+timedelta(minutes=5, seconds=20)).isoformat())])
        result = self.result()
        self.assertNotEqual(result["current_time"], record(5)["exchange_time"])
        self.assertFalse(result["available"])

    def test_bounded_storage_and_history_limit(self):
        store = ObservationStore(self.path, max_rows=250)
        store.record([record(i) for i in range(300)])
        self.assertEqual(len(store.history(IDENTITY, 9999)), 240)
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 250)

    def test_previous_day_comparison_requires_explicit_verified_eod(self):
        self.store.record([record(0), record(5)])
        previous = "2026-11-05"
        now = START + timedelta(minutes=5)
        self.assertEqual(self.store.eod_comparison(IDENTITY, previous, now)["reason_code"], "verified_eod_missing")
        known = datetime(2026, 11, 5, 17, tzinfo=IST)
        with self.assertRaises(ValueError):
            self.store.save_eod(IDENTITY, previous, 100, 1000, source="test", known_at=known)
        self.store.save_eod(IDENTITY, previous, 95, 0, source="verified-test", known_at=known, verified=True)
        result = self.store.eod_comparison(IDENTITY, previous, now)
        self.assertTrue(result["available"])
        self.assertEqual(result["oi_change"], 1050)
        self.assertIsNone(result["oi_change_pct"])
        self.assertEqual(result["baseline_type"], "previous_session_eod")
        self.assertIsNone(result["baseline_time"])
        with self.assertRaises(ValueError):
            self.store.save_eod(IDENTITY, previous, 96, 1000, source="changed", known_at=known, verified=True)
        self.assertFalse(ObservationStore(self.path, "demo").eod_comparison(IDENTITY, previous, now)["available"])


class ChainDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.contracts = [c for c in demo_universe(START.date()).contracts if c.kind != "FUT"][:22]
        self.quotes = {c.token: {"quality": "fresh", "oi": 100,
                               "exchange_time": START.isoformat()} for c in self.contracts}

    def test_fully_fresh_chain_explains_timestamp_skew(self):
        self.quotes[self.contracts[-1].token]["exchange_time"] = (START-timedelta(seconds=10)).isoformat()
        result = summarize_chain(self.contracts, self.quotes, 50)
        self.assertEqual(result["fresh_oi"], 22)
        self.assertIsNone(result["pcr"])
        self.assertEqual(result["pcr_reason_code"], "source_timestamp_skew")
        self.assertIn("10.0s", result["pcr_reason"])

    def test_scope_is_token_independent_and_changes_when_strikes_change(self):
        first = summarize_chain(self.contracts, self.quotes, 50)
        replaced = [replace(c, token=c.token+999999) for c in self.contracts]
        self.assertEqual(first["scope_id"], summarize_chain(replaced, {}, 50)["scope_id"])
        self.assertNotEqual(first["scope_id"], summarize_chain(self.contracts[:2], self.quotes, 50)["scope_id"])

    def test_mixed_expiries_and_missing_timestamps_do_not_produce_pcr(self):
        mixed = self.contracts[:1] + [replace(self.contracts[1], expiry=START.date()+timedelta(days=50))]
        self.assertIn("mixed_underlying_or_expiry", summarize_chain(mixed, self.quotes, 2)["pcr_reason_codes"])
        self.quotes[self.contracts[0].token]["exchange_time"] = None
        self.assertIn("missing_source_timestamp", summarize_chain(self.contracts, self.quotes, 50)["pcr_reason_codes"])

    def test_zero_put_oi_is_valid_zero_pcr(self):
        for contract in self.contracts:
            if contract.kind == "PE":
                self.quotes[contract.token]["oi"] = 0
        self.assertEqual(summarize_chain(self.contracts, self.quotes, 50)["pcr"], 0)


class ConnectionBaselineTests(unittest.TestCase):
    def test_untimestamped_observation_cannot_anchor_a_fresh_connection_change(self):
        book = QuoteBook()
        book.subscriptions([1])
        book.connection(True)
        book.update([{"instrument_token": 1, "last_price": 100, "oi": 1000}])
        book.update([{"instrument_token": 1, "last_price": 110, "oi": 2000, "exchange_timestamp": START}])
        result = book.snapshot(wall=START)["quotes"][1]
        self.assertEqual(result["oi_change"], 0)
        self.assertEqual(result["baseline_time"], START.isoformat())
        self.assertEqual(result["baseline_reset_reason"], "source_timestamp_available")

    def test_connection_aliases_and_resets_are_explicit(self):
        book = QuoteBook()
        book.subscriptions([1])
        book.connection(True)
        def tick(stamp, oi, price=100):
            return {"instrument_token": 1, "last_price": price, "oi": oi, "exchange_timestamp": stamp}
        book.update([tick(START, 1000)])
        book.update([tick(START+timedelta(seconds=10), 900, 99)])
        result = book.snapshot(wall=START+timedelta(seconds=10))["quotes"][1]
        self.assertEqual(result["oi_change"], -100)
        self.assertAlmostEqual(result["oi_change_pct"], -10)
        self.assertEqual(result["baseline_time"], START.isoformat())
        self.assertEqual(result["baseline_type"], "connection")
        book.update([tick(START+timedelta(minutes=5), 2000)])
        result = book.snapshot(wall=START+timedelta(minutes=5))["quotes"][1]
        self.assertEqual(result["oi_change"], 0)
        self.assertEqual(result["baseline_reset_reason"], "source_gap")
        book.update([tick(START+timedelta(days=1), 3000)])
        result = book.snapshot(wall=START+timedelta(days=1))["quotes"][1]
        self.assertEqual(result["baseline_reset_reason"], "new_session")


if __name__ == "__main__":
    unittest.main()

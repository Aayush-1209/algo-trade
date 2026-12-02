import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlencode

from fo_intelligence.auth import parse_callback
from fo_intelligence.feed import FeedHealth, IST
from fo_intelligence.universe import build_universe


TODAY = date(2026, 11, 3)
EQUITY = {"exchange": "NSE", "instrument_type": "EQ", "tradingsymbol": "TESTCO", "instrument_token": 1}


def derivative(**changes):
    row = {"exchange": "NFO", "instrument_type": "FUT", "name": "TESTCO",
           "tradingsymbol": "TESTCO26NOVFUT", "instrument_token": 2,
           "expiry": "2026-11-24", "strike": 0, "lot_size": 100, "tick_size": 0.05}
    return dict(row, **changes)


class UniverseTests(unittest.TestCase):
    def test_expired_and_unmatched_are_not_stock_candidates(self):
        u = build_universe([EQUITY], [derivative(), derivative(expiry="2026-10-27"),
                                     derivative(name="UNMAPPED")], TODAY)
        self.assertEqual(u.stocks, ["TESTCO"])
        self.assertEqual((u.expired_count, u.unmatched_count), (1, 1))

    def test_tokens_are_not_contract_identity(self):
        one = build_universe([EQUITY], [derivative()], TODAY).contracts[0]
        two = build_universe([EQUITY], [derivative(instrument_token=999)], TODAY).contracts[0]
        self.assertEqual(one.identity, two.identity)
        self.assertEqual(one.tick_size, Decimal("0.05"))

    def test_contract_expiries_are_separate_and_nearest_selected(self):
        u = build_universe([EQUITY], [derivative(), derivative(instrument_token=3, expiry="2026-12-29")], TODAY)
        self.assertNotEqual(u.contracts[0].identity, u.contracts[1].identity)
        self.assertEqual(u.diagnostic_tokens(["TESTCO"], TODAY), [1, 2])

    def test_duplicate_rows_deduplicate(self):
        self.assertEqual(len(build_universe([EQUITY], [derivative(), derivative()], TODAY).contracts), 1)

    def test_conflicting_token_rejected(self):
        with self.assertRaises(ValueError):
            build_universe([EQUITY], [derivative(), derivative(expiry="2026-12-29")], TODAY)

    def test_invalid_lot_and_option_strike_rejected(self):
        u = build_universe([EQUITY], [derivative(lot_size=0), derivative(instrument_type="CE", strike=0)], TODAY)
        self.assertEqual(u.invalid_count, 2)

    def test_date_objects_and_options_supported(self):
        c = build_universe([EQUITY], [derivative(expiry=date(2026, 11, 24), instrument_type="PE", strike=1000)], TODAY).contracts[0]
        self.assertEqual(c.kind, "PE")
        self.assertEqual(c.strike, Decimal("1000"))

    def test_unknown_watch_symbol_rejected(self):
        with self.assertRaises(ValueError):
            build_universe([EQUITY], [derivative()], TODAY).diagnostic_tokens(["OTHER"], TODAY)


class AuthTests(unittest.TestCase):
    def callback(self, **changes):
        return "/kite/callback?" + urlencode(dict({"state": "expected", "status": "success", "request_token": "test-only"}, **changes))

    def test_valid_callback(self):
        self.assertEqual(parse_callback(self.callback(), "expected"), "test-only")

    def test_wrong_state_rejected(self):
        with self.assertRaises(ValueError):
            parse_callback(self.callback(state="wrong"), "expected")

    def test_non_ascii_state_is_rejected_cleanly(self):
        with self.assertRaises(ValueError):
            parse_callback(self.callback(state="\u00e9"), "expected")

    def test_duplicate_tokens_rejected(self):
        with self.assertRaises(ValueError):
            parse_callback(self.callback() + "&request_token=another", "expected")

    def test_failed_login_and_wrong_path_rejected(self):
        for path in [self.callback(status="failure"), self.callback().replace("/kite/callback", "/wrong")]:
            with self.assertRaises(ValueError):
                parse_callback(path, "expected")


class FeedTests(unittest.TestCase):
    def test_missing_oi_is_not_zero(self):
        h = FeedHealth([2])
        h.receive([{"instrument_token": 2, "last_price": 100}], now=10)
        self.assertIsNone(h.snapshot(now=12)["rows"][0]["oi"])

    def test_unchanged_oi_can_receive_fresh_observation(self):
        h = FeedHealth([2])
        tick = {"instrument_token": 2, "last_price": 100, "oi": 1000}
        h.receive([tick], now=10)
        h.receive([tick], now=20)
        self.assertEqual(h.snapshot(now=21)["rows"][0]["seconds_since_message"], 1)

    def test_reconnect_requires_new_data(self):
        h = FeedHealth([2])
        h.connection(True)
        h.receive([{"instrument_token": 2, "last_price": 100}], now=10)
        h.connection(False)
        h.connection(True)
        self.assertEqual(h.snapshot()["observed"], 0)
        self.assertEqual(h.snapshot()["connections"], 2)

    def test_out_of_order_timestamp_rejected(self):
        h = FeedHealth([2])
        now = datetime(2026, 11, 3, 10, 0)
        h.receive([{"instrument_token": 2, "last_price": 100, "exchange_timestamp": now}])
        h.receive([{"instrument_token": 2, "last_price": 99, "exchange_timestamp": now - timedelta(seconds=1)}])
        snap = h.snapshot()
        self.assertEqual(snap["out_of_order"], 1)
        self.assertEqual(snap["rows"][0]["ltp"], 100)
        self.assertEqual(snap["rows"][0]["exchange_time"].tzinfo, IST)

    def test_nonfinite_or_unknown_tick_rejected(self):
        h = FeedHealth([2])
        h.receive([{"instrument_token": 2, "last_price": float("nan")}, {"instrument_token": 9, "last_price": 100}])
        self.assertEqual(h.snapshot()["invalid"], 2)

    def test_sdk_local_timestamp_preserves_the_source_instant(self):
        h = FeedHealth([2])
        source = datetime(2026, 11, 3, 10, 0, tzinfo=IST)
        sdk_stamp = datetime.fromtimestamp(source.timestamp())
        h.receive([{"instrument_token": 2, "last_price": 100, "exchange_timestamp": sdk_stamp}])
        self.assertEqual(h.snapshot()["rows"][0]["exchange_time"], source)

    def test_bad_exchange_timestamps_do_not_abort_diagnostics_or_refresh_old_quotes(self):
        h = FeedHealth([2, 3])
        source = datetime(2026, 11, 12, 10, 0, tzinfo=IST)
        h.receive([{"instrument_token": 2, "last_price": 100, "exchange_timestamp": source}], now=1)
        for stamp in (datetime.fromtimestamp(0), datetime(1970, 1, 1, tzinfo=timezone.utc),
                      "malformed", None):
            h.receive([{"instrument_token": 2, "last_price": 50, "exchange_timestamp": stamp},
                       {"instrument_token": 3, "last_price": 101, "exchange_timestamp": source}], now=5)
        snap = h.snapshot(now=6)
        self.assertEqual((snap["invalid"], snap["invalid_timestamps"]), (4, 4))
        self.assertEqual(snap["observed"], 2)
        self.assertEqual(snap["rows"][0]["ltp"], 100)
        self.assertEqual(snap["rows"][0]["seconds_since_message"], 5)
        self.assertEqual(snap["rows"][1]["seconds_since_message"], 1)


if __name__ == "__main__":
    unittest.main()

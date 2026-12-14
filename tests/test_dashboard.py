import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi.testclient import TestClient

from fo_intelligence.config import read_settings
from fo_intelligence.demo import demo_ticks, demo_universe
from fo_intelligence.feed import IST
from fo_intelligence.market import QuoteBook, quadrant, summarize_chain
from fo_intelligence.runtime import Runtime, UserError, clean_watchlist
from fo_intelligence.server import ORIGIN, create_app


def tick(**changes):
    return dict({"instrument_token": 1, "last_price": 100, "oi": 1000,
                 "exchange_timestamp": datetime.now(IST), "ohlc": {"close": 99},
                 "depth": {"buy": [{"price": 99}], "sell": [{"price": 101}]}}, **changes)


class MarketTests(unittest.TestCase):
    def book(self):
        book = QuoteBook()
        book.subscriptions([1])
        book.connection(True)
        return book

    def test_source_timestamp_can_be_stale_despite_new_message(self):
        book = self.book()
        book.update([tick(exchange_timestamp=datetime.now(IST) - timedelta(minutes=2))])
        self.assertEqual(book.snapshot()["quotes"][1]["quality"], "stale")

    def test_missing_source_timestamp_is_not_fresh(self):
        book = self.book()
        book.update([tick(exchange_timestamp=None)])
        snap = book.snapshot()
        self.assertEqual(snap["fresh"], 0)
        self.assertEqual(snap["quotes"][1]["quality"], "timestamp unavailable")
        self.assertEqual(snap["invalid_timestamps"], 0)

    def test_epoch_packet_does_not_drop_other_instruments_or_replace_a_good_quote(self):
        book = self.book()
        book.subscriptions([1, 2])
        now = datetime.now(IST)
        book.update([tick(exchange_timestamp=now)], now=1, wall=now)
        book.update([tick(exchange_timestamp=datetime.fromtimestamp(0), last_price=30),
                     tick(instrument_token=2, exchange_timestamp=now, last_price=200)],
                    now=10, wall=now + timedelta(seconds=9))
        snap = book.snapshot(now=11, wall=now + timedelta(seconds=10))
        self.assertEqual(snap["invalid_timestamps"], 1)
        self.assertEqual(snap["updates"], 2)
        self.assertEqual(snap["quotes"][1]["price"], 100)
        self.assertEqual(snap["quotes"][1]["message_age"], 10)
        self.assertEqual(snap["quotes"][2]["price"], 200)

    def test_bad_or_undated_ticks_cannot_erase_an_exchange_timestamp(self):
        book = self.book()
        now = datetime.now(IST)
        book.update([tick(exchange_timestamp=now)], now=1, wall=now)
        overflowing = datetime.max.replace(tzinfo=timezone(timedelta(hours=-12)))
        for malformed in ("invalid", overflowing, None):
            book.update([tick(exchange_timestamp=malformed, last_price=20)], now=39, wall=now)
        snap = book.snapshot(now=40, wall=now)
        self.assertEqual((snap["invalid"], snap["invalid_timestamps"]), (3, 3))
        self.assertEqual(snap["quotes"][1]["exchange_time"], now.isoformat())
        self.assertEqual(snap["quotes"][1]["quality"], "stale")

    def test_future_timestamp_is_flagged(self):
        book = self.book()
        book.update([tick(exchange_timestamp=datetime.now(IST) + timedelta(minutes=1))])
        self.assertEqual(book.snapshot()["quotes"][1]["quality"], "clock mismatch")

    def test_price_and_oi_baseline_start_at_same_observation(self):
        book = self.book()
        book.update([tick(oi=None)])
        book.update([tick(last_price=120, oi=2000)])
        book.update([tick(last_price=132, oi=2200)])
        result = book.snapshot()["quotes"][1]
        self.assertAlmostEqual(result["session_price_pct"], 10)
        self.assertAlmostEqual(result["session_oi_pct"], 10)

    def test_reconnect_discards_old_quote_and_baseline(self):
        book = self.book()
        book.update([tick()])
        book.connection(False)
        self.assertEqual(book.snapshot()["observed"], 0)
        book.connection(True)
        book.update([tick(last_price=200, oi=5000)])
        self.assertEqual(book.snapshot()["quotes"][1]["session_oi_pct"], 0)

    def test_crossed_book_is_not_an_executable_spread(self):
        book = self.book()
        book.update([tick(depth={"buy": [{"price": 102}], "sell": [{"price": 101}]})])
        result = book.snapshot()["quotes"][1]
        self.assertFalse(result["book_valid"])
        self.assertIsNone(result["spread"])

    def test_removed_subscriptions_remove_quotes_and_baselines(self):
        book = self.book()
        book.update([tick()])
        book.subscriptions([])
        self.assertEqual(book.snapshot()["observed"], 0)
        self.assertEqual(book.baselines, {})

    def test_out_of_order_tick_cannot_replace_fresh_value(self):
        book = self.book()
        now = datetime.now(IST)
        book.update([tick(exchange_timestamp=now)])
        book.update([tick(last_price=1, exchange_timestamp=now-timedelta(seconds=1))])
        self.assertEqual(book.snapshot()["quotes"][1]["price"], 100)
        self.assertEqual(book.snapshot()["out_of_order"], 1)

    def test_zero_baseline_oi_has_no_percent_change(self):
        book = self.book()
        book.update([tick(oi=0)])
        book.update([tick(oi=100)])
        self.assertIsNone(book.snapshot()["quotes"][1]["session_oi_pct"])

    def test_malformed_optional_fields_do_not_break_the_feed(self):
        book = self.book()
        book.update([None, tick(instrument_token=[]), tick(depth={"buy": "bad", "sell": [None]}, ohlc="bad")])
        self.assertEqual(book.snapshot()["observed"], 1)
        self.assertEqual(book.snapshot()["invalid"], 2)
        self.assertIsNone(book.snapshot()["quotes"][1]["spread"])

    def test_quadrants_and_noise_band(self):
        self.assertEqual(quadrant(1, 1), "Long buildup")
        self.assertEqual(quadrant(-1, 1), "Short buildup")
        self.assertEqual(quadrant(1, -1), "Short covering")
        self.assertEqual(quadrant(-1, -1), "Long unwinding")
        self.assertEqual(quadrant(.01, 1), "Neutral")
        self.assertEqual(quadrant(None, 1), "Unavailable")


class ChainTests(unittest.TestCase):
    def setUp(self):
        universe = demo_universe(datetime.now(IST).date())
        options = [c for c in universe.contracts if c.kind != "FUT"]
        self.contracts = options[:2]
        stamp = datetime.now(IST).isoformat()
        self.quotes = {c.token: {"quality": "fresh", "oi": 100 if c.kind == "CE" else 150,
                                  "exchange_time": stamp} for c in self.contracts}

    def test_ratio_of_sums_for_complete_selected_chain(self):
        result = summarize_chain(self.contracts, self.quotes, 34)
        self.assertEqual(result["pcr"], 1.5)
        self.assertTrue(result["partial"])

    def test_missing_or_stale_side_suppresses_pcr(self):
        for quotes in ({self.contracts[0].token: self.quotes[self.contracts[0].token]},
                       {k: dict(v, quality="stale") for k, v in self.quotes.items()}):
            self.assertIsNone(summarize_chain(self.contracts, quotes, 2)["pcr"])

    def test_unpaired_master_contract_suppresses_pcr(self):
        self.assertIsNone(summarize_chain(self.contracts[:1], self.quotes, 1)["pcr"])

    def test_noncomparable_source_times_suppress_pcr(self):
        self.quotes[self.contracts[0].token]["exchange_time"] = (datetime.now(IST)-timedelta(seconds=10)).isoformat()
        self.assertIsNone(summarize_chain(self.contracts, self.quotes, 2)["pcr"])

    def test_zero_call_oi_is_not_infinite_pcr(self):
        self.quotes[self.contracts[0].token]["oi"] = 0
        self.assertIsNone(summarize_chain(self.contracts, self.quotes, 2)["pcr"])


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        # Keep Windows system variables needed by the SDK's TLS/entropy stack.
        # Isolate only application configuration from the real user environment.
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for name in ("KITE_API_KEY", "KITE_API_SECRET", "APP_MODE"):
            os.environ.pop(name, None)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def client(self, mode="live", runtime=None):
        return TestClient(create_app(self.root, mode, runtime), base_url=ORIGIN)

    def headers(self, client):
        return {"Origin": ORIGIN, "X-CSRF-Token": client.get("/api/bootstrap").json()["csrf"]}

    def test_environment_file_and_environment_precedence(self):
        (self.root/".env").write_text("KITE_API_KEY=file-key\nKITE_API_SECRET=private-secret\n", encoding="utf-8")
        os.environ["KITE_API_KEY"] = "environment-key"
        settings = read_settings(self.root)
        self.assertEqual(settings.api_key, "environment-key")
        self.assertEqual(settings.api_secret, "private-secret")
        self.assertNotIn("private-secret", repr(settings))

    def test_demo_real_scan_can_be_read_without_publishing(self):
        result = {"id": "verified", "next_session": "2099-01-01", "publication_eligible": True}
        with self.client(mode="demo") as client:
            with patch("fo_intelligence.research_store.ResearchStore.scan_eod",return_value=result),                  patch("fo_intelligence.research_store.ResearchStore.publish") as publish:
                response = client.post("/api/research/scan",json={"session":"2026-06-15"},
                                       headers=self.headers(client))
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.json()["publication_eligible"])
                publish.assert_not_called()

    def test_evening_oi_default_and_explicit_momentum_routing(self):
        result = {"id":"fixture", "next_session":"2026-11-08", "publication_eligible":False}
        with self.client(mode="demo") as client:
            self.assertTrue(client.get("/api/research").json()["evening_oi_ranking"])
            headers=self.headers(client)
            with patch("fo_intelligence.research_store.ResearchStore.scan_eod",return_value=result) as scan:
                response=client.post("/api/research/scan",json={"session":"2026-11-06"},headers=headers)
                self.assertEqual(response.status_code,200)
                scan.assert_called_with("2026-11-06",limit=15,strategy="oi_reversal")
                response=client.post("/api/research/scan",json={"session":"2026-11-06","strategy":"momentum"},headers=headers)
                self.assertEqual(response.status_code,200)
                scan.assert_called_with("2026-11-06",limit=15,strategy="momentum")
                response=client.post("/api/research/scan",json={"session":"2026-11-06","strategy":"unverified"},headers=headers)
                self.assertEqual(response.status_code,422)

    def test_dominance_preview_keeps_saved_run_and_chain(self):
        from fo_intelligence.research_store import ResearchStore
        from fo_intelligence.sessions import previous_sessions
        from test_eod import SESSION, fixture_files
        from test_evening_oi import context
        store = ResearchStore(self.root/"data"/"research.sqlite3")
        for day in previous_sessions(SESSION,20)+[SESSION]:
            cash,fo = fixture_files(day,final_close=104.8,call_oi=15000)
            store.import_eod(cash,fo.replace(",95,",",105,"),day)
        saved=store.scan_eod(SESSION,strategy="oi_reversal",evening_context=context())
        with self.client() as client:
            path = "/api/research/runs/"+saved["id"]
            original=client.get(path).json()
            self.assertEqual(original["strike_audit"]["EXAMPLE"]["put_oi"],6000)
            preview=client.get(path+"?preview=true").json()
            self.assertEqual(preview["preview_of"],saved["id"])
            self.assertFalse(preview["publication_eligible"])
            self.assertEqual(preview["results"][0]["analysis"]["metrics"]["oi_reversal"]["dominance"]["ratio"],2.5)
            self.assertEqual(client.get(path+"/options/EXAMPLE?preview=true").status_code,200)
        self.assertEqual(len(store.recent()),1)
        self.assertEqual(store.get(saved["id"]),saved)

    def test_evening_comparison_boundaries_and_limit_checks(self):
        with self.client(mode="demo") as client:
            self.assertFalse(client.get("/api/bootstrap").json()["features"]["evening_pairs"])
            self.assertEqual(client.get("/api/evening-pairs").status_code,400)
        with self.client() as client:
            self.assertTrue(client.get("/api/bootstrap").json()["features"]["evening_pairs"])
            self.assertEqual(client.get("/api/evening-pairs").json()["matched"], 0)
            self.assertEqual(client.get("/api/evening-pairs/dates").json()["dates"], [])
            self.assertEqual(client.get("/api/evening-pairs?cost_bps=-5").status_code,400)
            url = "/api/evening-pairs/replay"
            self.assertEqual(client.post(url, json={}).status_code,403)
            self.assertEqual(client.post(url, json={"session":"2026-12-03","limit":21},
                                         headers=self.headers(client)).status_code,422)
            self.assertEqual(client.post(url, json={"session":"2026-12-03","limit":15},
                                         headers=self.headers(client)).status_code,400)

    def test_new_workspace_has_no_synthetic_market_values(self):
        with self.client() as client:
            data = client.get("/api/snapshot").json()
            self.assertEqual(data["mode"], "live")
            self.assertFalse(data["authenticated"])
            self.assertEqual(data["rows"], [])
            self.assertEqual(data["contract_count"], 0)

    def test_oi_review_is_local_read_only_and_validates_period(self):
        with self.client() as client:
            self.assertTrue(client.get("/api/bootstrap").json()["features"]["oi_review"])
            self.assertEqual(client.get("/api/oi-review?count=5").json()["days"], [])
            self.assertTrue(client.get("/api/bootstrap").json()["features"]["oi_review_minute"])
            self.assertEqual(client.get("/api/oi-review").json()["timing"], "strict")
            self.assertEqual(client.get("/api/oi-review?timing=minute").json()["timing"], "minute")
            self.assertEqual(client.get("/api/oi-review?timing=invalid").status_code, 422)
            self.assertEqual(client.get("/api/oi-review?count=2").status_code, 400)
            self.assertEqual(client.get("/api/oi-review?session=bad").status_code, 422)
            self.assertEqual(client.get("/api/oi-review/path?event=bad").status_code, 400)
            self.assertEqual(client.get("/api/oi-review/path?event="+"1"*64).json()["status"],"unknown_event")
            self.assertIn("oi-review.js", client.get("/").text)
            self.assertEqual(client.get("/assets/oi-review.js").status_code, 200)
            self.assertEqual(client.get("/assets/oi-review.css").status_code, 200)

    def test_discovery_is_a_dashboard_feature_and_refresh_needs_csrf(self):
        with self.client() as client:
            self.assertTrue(client.get("/api/bootstrap").json()["features"]["oi_discovery"])
            response=client.get("/api/oi-discovery")
            self.assertEqual(response.status_code,200)
            self.assertIsNone(response.json()["report"])
            self.assertIn("encounters",response.json())
            self.assertEqual(client.post("/api/oi-discovery/refresh",json={}).status_code,403)
            self.assertEqual(client.post("/api/oi-discovery/refresh",json={},headers=self.headers(client)).status_code,200)
            self.assertEqual(client.get("/api/oi-discovery?session=invalid").status_code,400)
            self.assertEqual(client.get("/api/oi-discovery?offset=-1").status_code,400)
            filtered=client.get("/api/oi-discovery?pattern_only=true").json()['encounters']
            self.assertTrue(filtered['pattern_only'])
            self.assertEqual(filtered['total_event_count'],0)
            self.assertEqual(client.get("/api/oi-discovery?pattern_only=invalid").status_code,422)

    def test_demo_discovery_does_not_qualify_or_activate_live_imports(self):
        with self.client(mode="demo") as client:
            result=client.get("/api/oi-discovery").json()
            self.assertEqual(result["status"],"demo")
            self.assertIsNone(result["report"])
            self.assertIsNone(result["monitoring"].get("active_report_id"))

    def test_credentials_never_appear_in_status_or_assets(self):
        (self.root/".env").write_text("KITE_API_KEY=test-key-only\nKITE_API_SECRET=test-secret-only\n", encoding="utf-8")
        with self.client() as client:
            response = client.get("/api/snapshot")
            self.assertTrue(response.json()["configured"])
            self.assertNotIn("test-key-only", response.text)
            self.assertNotIn("test-secret-only", response.text)
            self.assertEqual(client.get("/.env").status_code, 404)

    def test_wrong_host_and_external_origin_are_rejected(self):
        with self.client() as client:
            self.assertEqual(client.get("/", headers={"Host":"attacker.example"}).status_code, 403)
            headers = self.headers(client)
            headers["Origin"] = "https://attacker.example"
            self.assertEqual(client.put("/api/watchlist", headers=headers, json={"symbols":[]}).status_code, 403)

    def test_mutations_require_csrf_and_same_origin(self):
        with self.client() as client:
            self.assertEqual(client.put("/api/watchlist", json={"symbols":[]}).status_code, 403)
            self.assertEqual(client.put("/api/watchlist", headers=self.headers(client), json={"symbols":["TESTCO"]}).status_code, 200)

    def test_watchlist_survives_restart_without_market_data(self):
        with self.client() as client:
            client.put("/api/watchlist", headers=self.headers(client), json={"symbols":["TESTCO","TESTCO"]})
        with self.client() as client:
            self.assertEqual(client.get("/api/snapshot").json()["watchlist"], ["TESTCO"])
        files = list((self.root/"runtime").iterdir())
        self.assertEqual([file.name for file in files], ["watchlist.json"])
        self.assertEqual(json.loads(files[0].read_text()), ["TESTCO"])

    def test_invalid_watchlist_cannot_overwrite_preferences(self):
        with self.client() as client:
            headers = self.headers(client)
            client.put("/api/watchlist", headers=headers, json={"symbols":["TESTCO"]})
            self.assertEqual(client.put("/api/watchlist", headers=headers, json={"symbols":["<script>"]}).status_code, 400)
            self.assertEqual(client.get("/api/snapshot").json()["watchlist"], ["TESTCO"])
        with self.assertRaises(UserError):
            clean_watchlist(["X"] * 21)

    def test_missing_keys_return_actionable_error_without_network(self):
        with self.client() as client:
            result = client.post("/api/auth/login", headers=self.headers(client), json={})
            self.assertEqual(result.status_code, 400)
            self.assertIn("KITE_API_SECRET", result.json()["detail"])

    def test_login_state_is_bound_to_browser_and_expires(self):
        (self.root/".env").write_text("KITE_API_KEY=fake-key\nKITE_API_SECRET=fake-secret\n", encoding="utf-8")
        runtime = Runtime(self.root)
        url, state = runtime.begin_login()
        values = parse_qs(urlsplit(url).query)
        self.assertEqual(parse_qs(values["redirect_params"][0])["state"], [state])
        path = "/kite/callback?" + urlencode({"state":state,"status":"success","request_token":"fake-request"})
        with self.assertRaises(UserError):
            runtime.complete_login(path, "other-browser")
        runtime.pending = (state, time.monotonic()-1, runtime.pending[2])
        with self.assertRaises(UserError):
            runtime.complete_login(path, state)
        self.assertIsNone(runtime.pending)

    def test_callback_is_one_use_and_redirect_removes_query(self):
        (self.root/".env").write_text("KITE_API_KEY=fake-key\nKITE_API_SECRET=fake-secret\n", encoding="utf-8")
        runtime = Runtime(self.root)
        with self.client(runtime=runtime) as client, patch.object(runtime, "_connect") as connect:
            client.post("/api/auth/login", headers=self.headers(client), json={})
            state = runtime.pending[0]
            path = "/kite/callback?" + urlencode({"state":state,"status":"success","request_token":"fake-request"})
            response = client.get(path, follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers["location"], "/")
            self.assertEqual(connect.call_count, 1)
            client.get(path, follow_redirects=False)
            self.assertEqual(connect.call_count, 1)

    def test_demo_is_explicit_and_never_uses_kite_credentials(self):
        with self.client("demo") as client:
            data = client.get("/api/snapshot").json()
            self.assertEqual(data["mode"], "demo")
            self.assertIn("ALPHA", data["watchlist"])
            self.assertFalse(data["authenticated"])
            self.assertGreater(data["contract_count"], 0)
            self.assertEqual(client.post("/api/auth/login", headers=self.headers(client), json={}).status_code, 400)
        self.assertFalse((self.root/"runtime").exists())

    def test_demo_selection_separates_expiries(self):
        runtime = Runtime(self.root, "demo")
        with self.client("demo", runtime) as client:
            data = client.get("/api/snapshot").json()
            expiry = data["expiries"][-1]
            result = client.post("/api/selection", headers=self.headers(client), json={"symbol":"ALPHA","expiry":expiry})
            self.assertEqual(result.status_code, 200)
            self.assertTrue(all(c.expiry.isoformat() == expiry for c in runtime.chain_contracts))
            self.assertLessEqual(len(runtime.chain_contracts), 22)
            self.assertEqual(client.post("/api/selection", headers=self.headers(client), json={"symbol":"ALPHA","expiry":"1900-01-01"}).status_code, 400)

    def test_no_execution_endpoint_exists(self):
        with self.client() as client:
            self.assertEqual(client.post("/api/orders", headers=self.headers(client), json={}).status_code, 404)

    def test_fake_kite_login_master_stream_and_disconnect_end_to_end(self):
        fixture = demo_universe(datetime.now(IST).date())

        class FakeClient:
            def __init__(self, **kwargs): pass
            def generate_session(self, token, api_secret): return {"access_token":"test-access-only"}
            def set_access_token(self, token): pass
            def profile(self): return {"exchanges":["NSE","NFO"]}
            def instruments(self, exchange):
                if exchange == "NSE":
                    return [{"exchange":"NSE","instrument_type":"EQ","tradingsymbol":name,"instrument_token":token} for name,token in fixture.equities.items()]
                return [{"exchange":"NFO","instrument_type":c.kind,"tradingsymbol":c.symbol,"name":c.underlying,"instrument_token":c.token,"expiry":c.expiry,"strike":c.strike,"lot_size":c.lot_size,"tick_size":c.tick_size} for c in fixture.contracts]

        class FakeTicker:
            MODE_FULL = "full"
            def __init__(self, *args, **kwargs): self.tokens=set(); self.subscribed_tokens=self.tokens; self.active=False
            def connect(self, threaded): self.active=True; self.on_connect(self,{})
            def is_connected(self): return self.active
            def subscribe(self, tokens): self.tokens.update(tokens)
            def unsubscribe(self, tokens): self.tokens.difference_update(tokens)
            def set_mode(self, mode, tokens): pass
            def close(self): self.active=False

        (self.root/".env").write_text("KITE_API_KEY=fake-key\nKITE_API_SECRET=fake-secret\n", encoding="utf-8")
        runtime = Runtime(self.root, client_factory=FakeClient, ticker_factory=FakeTicker)
        runtime.set_watchlist(["ALPHA"])
        with patch("twisted.internet.reactor.callFromThread", side_effect=lambda fn: fn()):
            _, state = runtime.begin_login()
            runtime.complete_login("/kite/callback?"+urlencode({"state":state,"status":"success","request_token":"test-request"}),state)
            self.assertTrue(runtime.authenticated)
            ticker = runtime.ticker
            ticker.on_ticks(ticker, demo_ticks(fixture, ticker.tokens, 0))
            ticker.on_ticks(ticker, demo_ticks(fixture, ticker.tokens, 10))
            snap = runtime.snapshot()
            self.assertEqual(snap["chain"]["selected"], 22)
            self.assertEqual(snap["health"]["fresh"], 24)
            self.assertEqual(snap["chain"]["pcr"], 1.0)
            self.assertTrue(snap["nfo_enabled"])
            ticker.active = False
            ticker.on_close(ticker, 1006, "test-disconnect")
            runtime.set_watchlist(["BETA"])
            ticker.active = True
            ticker.on_connect(ticker, {})
            self.assertEqual(ticker.tokens, runtime.tokens)
            self.assertEqual(runtime.snapshot()["health"]["observed"], 0)
            old_ticks = demo_ticks(fixture, ticker.tokens, 20)
            runtime.disconnect()
            ticker.on_ticks(ticker, old_ticks)
            self.assertEqual(runtime.snapshot()["health"]["observed"], 0)
            self.assertFalse(ticker.active)

    def test_broker_error_details_are_redacted(self):
        class FailingClient:
            def __init__(self, **kwargs): pass
            def generate_session(self, token, api_secret): raise RuntimeError("sensitive-url-and-token")
        runtime = Runtime(self.root, client_factory=FailingClient)
        runtime._connect("test-only", read_settings(self.root), runtime.generation)
        self.assertNotIn("sensitive-url-and-token", json.dumps(runtime.snapshot()))
        self.assertIn("RuntimeError", runtime.error)


if __name__ == "__main__":
    unittest.main()

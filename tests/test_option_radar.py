import tempfile
import unittest
import copy
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.market import QuoteBook
from fo_intelligence.monitoring import Radar
from fo_intelligence.observation_store import ObservationStore
from fo_intelligence.option_radar import OptionRadar
from fo_intelligence.oi_trials import OITrials, TRIAL_VERSION


class OptionLevelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ObservationStore(Path(tmp.name)/"obs.sqlite3")
        self.events = Radar(Path(tmp.name)/"events.sqlite3")
        self.detector = OptionRadar(self.store, self.events)
        self.start = datetime(2026, 11, 11, 10, 0, 48, tzinfo=IST)
        self.contracts = []
        for strike in (99, 100, 101):
            for side in ("CE", "PE"):
                self.contracts.append(SimpleNamespace(kind=side, strike=strike,
                    identity=f"NFO:STOCK:2026-11-23:{side}:{strike}"))

    def record(self, direction, broken=False, micro=False, addition=100):
        for minute in range(2):
            stamp = self.start + timedelta(minutes=minute)
            shared = dict(symbol="STOCK", mode="live", quality="fresh", received_at=stamp,
                          exchange_time=stamp, continuity_id="live-1", lot_size=1)
            rows = [dict(shared, kind="EQ", identity="NSE:STOCK:EQ", price=100 + minute*direction, strike=0)]
            for c in self.contracts:
                signal_side = c.kind == ("PE" if direction > 0 else "CE")
                oi = 1000
                if c.strike == 100 and signal_side:
                    oi = (1 if micro else 2000) + addition*minute
                row = dict(shared, kind=c.kind, strike=c.strike, identity=c.identity, oi=oi,
                           expiry="2026-11-23", price=4)
                if broken and minute and c.strike == 100:
                    row["continuity_id"] = "new"
                rows.append(row)
            self.store.record(rows)

    def evaluate(self, now=None):
        return self.detector.evaluate({"STOCK":self.contracts}, {"STOCK":"live-1"},
                                      now or self.start + timedelta(seconds=80))

    def test_bullish_put_level_event_records_evidence_and_is_idempotent(self):
        self.record(1)
        event, = self.evaluate()
        self.assertEqual((event["direction"],event["side"],event["strike"]), ("bullish","PE",100))
        self.assertEqual(event["oi_change"], 100)
        self.assertAlmostEqual(event["oi_change_pct"],5)
        self.assertGreater(event["confirmed_at"],event["as_of"])
        self.evaluate()
        self.detector = OptionRadar(self.store,self.events)
        self.assertEqual(self.evaluate(), [])
        self.assertEqual(len(self.events.recent()),1)

    def test_bearish_call_rejection(self):
        self.record(-1)
        event, = self.evaluate()
        self.assertEqual((event["direction"],event["side"]), ("bearish","CE"))

    def test_broken_continuity_cannot_trigger(self):
        self.record(1,broken=True)
        self.assertEqual(self.evaluate(), [])

    def test_tiny_initial_oi_does_not_trigger(self):
        self.record(1,micro=True)
        self.assertEqual(self.evaluate(), [])

    def test_end_minute_must_complete(self):
        self.record(1)
        self.assertEqual(self.evaluate(self.start+timedelta(minutes=1)),[])
        self.assertEqual(len(self.evaluate()),1)

    def test_distinguish_reported_day_open_from_mid_session_first_price(self):
        book = QuoteBook()
        book.subscriptions([1])
        book.connection(True)
        book.update([dict(instrument_token=1,last_price=108,exchange_timestamp=self.start,
                          ohlc={"open":103,"close":100})], wall=self.start)
        quote = book.snapshot(wall=self.start)["quotes"][1]
        self.store.record([dict(quote, symbol="STOCK", identity="NSE:STOCK:EQ",kind="EQ")])
        sample, = self.store.history("NSE:STOCK:EQ")
        self.assertEqual((sample["price"],sample["session_open"],sample["previous_close"]), (108,103,100))

    def test_trials_capture_both_filter_outcomes_before_primary_cooldown(self):
        self.record(1, addition=0)
        self.assertEqual(self.evaluate(), [])
        original, = self.detector.trials.for_session("2026-11-11")
        self.assertIs(original["passes_oi_gate"], False)
        self.assertEqual(original["oi_change_pct"], 0)
        self.assertEqual(original["input_snapshot"]["selected_option"][0]["oi"], 2000)
        self.start += timedelta(minutes=1, seconds=1)
        self.record(1)
        event, = self.evaluate()
        self.assertEqual(event["oi_change"], 100)
        self.assertNotIn("input_snapshot", event)
        self.assertNotIn("passes_oi_gate", event)
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [original])
        self.assertEqual(len(self.events.recent()), 1)
        self.detector = OptionRadar(self.store, self.events)
        self.assertEqual(self.evaluate(), [])
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [original])
        self.start += timedelta(minutes=5)
        self.record(1)
        # The primary alert is still cooling down; the next comparison bucket can record.
        self.assertEqual(self.evaluate(), [])
        first, second = self.detector.trials.for_session("2026-11-11")
        self.assertEqual(first, original)
        self.assertIs(second["passes_oi_gate"], True)

    def test_trial_failure_cannot_suppress_alert_or_primary_cooldown(self):
        self.record(1)
        with patch.object(self.detector.trials, "record", side_effect=RuntimeError("failed")):
            event, = self.evaluate()
        self.assertEqual(event["rule_version"], "option-level-1")
        self.assertEqual(self.detector.trials.status, "unavailable")
        self.assertEqual(len(self.events.recent()), 1)
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [])

    def test_trials_reject_unfinished_cross_session_stale_and_discontinuous_inputs(self):
        self.record(1)
        self.evaluate()
        saved, = self.detector.trials.for_session("2026-11-11")
        cases = []
        for field, value in (("mode", "demo"), ("continuity_id", "new"),
                             ("quality", "stale"), ("lot_size", 2),
                             ("exchange_time", "2026-11-10T10:01:48+05:30"),
                             ("received_at", "2026-11-11T10:03:00+05:30")):
            candidate = copy.deepcopy(saved)
            candidate["input_snapshot"]["selected_option"][1][field] = value
            cases.append(candidate)
        for value in (None, float("nan"), float("inf"), True):
            candidate = copy.deepcopy(saved)
            candidate["oi_change_pct"] = value
            cases.append(candidate)
        candidate = copy.deepcopy(saved)
        candidate["confirmed_at"] = "2026-11-11T10:01:59+05:30"
        cases.append(candidate)
        for candidate in cases:
            with self.subTest(candidate=candidate):
                self.assertFalse(self.detector.trials.record(candidate))
                self.assertEqual(self.detector.trials.status, "unavailable")
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [saved])

    def test_trial_reads_are_mode_version_and_as_of_scoped(self):
        self.record(1)
        self.evaluate()
        saved, = self.detector.trials.for_session("2026-11-11")
        self.assertEqual(saved["trial_version"], TRIAL_VERSION)
        self.assertIs(saved["passes_oi_gate"], True)
        self.assertEqual(self.detector.trials.for_session("2026-11-11", self.start), [])
        demo = OITrials(self.events.path, "demo")
        self.assertEqual(demo.for_session("2026-11-11"), [])
        self.assertEqual(self.detector.trials.for_session("2026-11-12"), [])
        with closing(sqlite3.connect(self.events.path)) as db, db:
            db.execute("""INSERT INTO oi_trials SELECT mode,session,'future-version',symbol,direction,
                bucket,confirmed_at,payload FROM oi_trials WHERE version=?""", (TRIAL_VERSION,))
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [saved])

    def test_trial_read_rejects_malformed_timestamp_payload(self):
        self.record(1)
        self.evaluate()
        with closing(sqlite3.connect(self.events.path)) as db, db:
            db.execute("UPDATE oi_trials SET payload=?", (json.dumps({"symbol": "STOCK"}),))
        with self.assertRaises(ValueError):
            OITrials.read_session(self.events.path, "live", "2026-11-11")

    def test_trial_payload_is_frozen_when_caller_input_changes(self):
        self.record(1)
        self.evaluate()
        saved, = self.detector.trials.for_session("2026-11-11")
        mutated = copy.deepcopy(saved)
        mutated["input_snapshot"]["selected_option"][0]["oi"] = 1000000
        mutated["oi_change_pct"] = -50
        self.assertFalse(self.detector.trials.record(mutated))
        self.assertEqual(self.detector.trials.for_session("2026-11-11"), [saved])

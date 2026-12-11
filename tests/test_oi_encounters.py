import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.observation_store import ObservationStore
from fo_intelligence.oi_discovery import digest
from fo_intelligence.oi_encounters import OIEncounters, _quote, _minute


class OIEncounterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = ObservationStore(self.root / "observations.sqlite3")
        self.path = self.root / "encounters.sqlite3"
        self.tracker = OIEncounters(self.store, self.path, run_id="capture-one")
        self.start = datetime(2026, 12, 2, 10, 0, 45, tzinfo=IST)
        self.known = self.start.replace(hour=9, minute=0, second=0)
        self.discovery = self.make_report()
        self.tracker.install(self.discovery, self.known)

    def make_report(self, *, status="eligible", strikes=(100,), side="CE"):
        result = dict(version="oi-discovery-2", target_session="2026-12-02",
                      as_of="2026-12-01T19:00:00+05:30", results=[dict(symbol="TESTCO",
                      expiry="2026-12-29", status=status, issues=[], oi_unit="underlying_units",
                      previous_close=99.5, levels=[dict(identity=f"NFO:TESTCO:2026-12-29:{side}:{k:g}",
                      side=side, strike=k, raw_oi=2000, lot_size=10, rank=i+1,
                      reference_reasons=["global_top_oi"]) for i, k in enumerate(strikes)])])
        return dict(result, id=digest(result))

    def now(self, minute):
        return (self.start+timedelta(minutes=minute+1)).replace(second=5)

    def record(self, minute, price, *, oi=2000, cash_continuity="run:1:connection:cash",
               option_continuity="run:1:connection:option", option_skew=0, lot=10,
               missing=None, receipt_delay=1):
        stamp = self.start+timedelta(minutes=minute)
        shared = dict(symbol="TESTCO", mode="live", quality="fresh", scope_id="scope")
        cash = dict(shared, identity="NSE:TESTCO:EQ", kind="EQ", strike=0, price=price,
                    lot_size=1, continuity_id=cash_continuity, exchange_time=stamp,
                    received_at=stamp+timedelta(seconds=receipt_delay))
        option_stamp = stamp+timedelta(seconds=option_skew)
        option = dict(shared, identity="NFO:TESTCO:2026-12-29:CE:100", kind="CE", strike=100,
                      expiry="2026-12-29", price=2, lot_size=lot, oi=oi,
                      continuity_id=option_continuity, exchange_time=option_stamp,
                      received_at=option_stamp+timedelta(seconds=receipt_delay))
        rows = [r for r in (cash, option) if r["kind"] != missing]
        self.store.record(rows)
        return rows

    def step(self, minute, price, **kwargs):
        self.record(minute, price, **kwargs)
        return self.tracker.evaluate(self.now(minute))

    def events(self):
        return self.tracker.report()["events"]

    def states(self):
        return [e["state"] for e in self.events()]

    def parent(self):
        return self.tracker.report()["parents"][0]

    def test_frozen_parent_rejection_requires_two_closes_and_no_oi_rise(self):
        for minute, price in enumerate((99.5, 99.7, 99.9, 99.65, 99.6)):
            self.step(minute, price, oi=2000-minute*10)
        self.assertEqual(self.states(), ["watching", "approaching", "touch", "rejection"])
        event = self.events()[-1]
        self.assertEqual(event["direction"], "bearish")
        self.assertEqual(event["confirmed_at"], self.now(4).isoformat())
        self.assertEqual(self.parent()["level"], 100)
        self.assertFalse(self.parent()["closed"])
        self.assertEqual(self.parent()["opening_relation"], "unavailable")

    def test_one_close_away_is_not_rejection(self):
        for minute, price in enumerate((99.5, 99.9, 99.6, 99.85, 99.6)):
            self.step(minute, price)
        self.assertNotIn("rejection", self.states())

    def test_rejection_strategy_context_is_frozen_with_comparable_oi_addition(self):
        for minute, price in enumerate((99.5, 99.5, 99.5, 99.7, 99.9, 99.65, 99.6)):
            self.step(minute, price, oi=2000+100*minute)
        reaction = next(event for event in self.events() if event["state"] == "rejection")
        match = copy.deepcopy(reaction["strategy_match"])
        self.assertEqual(match["status"], "observed_match")
        self.assertEqual(match["direction"], "bearish")
        self.assertEqual(match["side"], "CE")
        self.assertEqual(match["evaluated_at"], reaction["confirmed_at"])
        self.assertAlmostEqual(match["oi_change_pct"], 100*500/2100)
        # Later unwinding and a recorder restart cannot relabel prior evidence.
        self.step(7, 99.4, oi=1000)
        restarted = OIEncounters(self.store, self.path)
        saved = next(event for event in restarted.report()["events"] if event["id"] == reaction["id"])
        self.assertEqual(saved["strategy_match"], match)

    def test_cross_retest_continuation_retains_original_parent(self):
        parent_id = self.parent()["id"]
        for minute, price in enumerate((99.5, 99.8, 100.2, 100.3, 100.1, 100.4, 100.5)):
            self.step(minute, price)
        self.assertEqual(self.states(), ["watching", "approaching", "overshoot", "accepted_break", "retest", "continuation"])
        self.assertEqual(self.parent()["id"], parent_id)
        self.assertTrue(all(e["parent_id"] == parent_id for e in self.events()))
        self.assertEqual(self.events()[-1]["direction"], "bullish")
        self.assertFalse(self.parent()["closed"])

    def test_failed_retest_keeps_break_and_failure_history(self):
        for minute, price in enumerate((99.5, 100.2, 100.3, 100.05, 99.8, 99.7)):
            self.step(minute, price)
        self.assertIn("accepted_break", self.states())
        self.assertIn("retest", self.states())
        self.assertEqual(self.states()[-1], "rejection")
        self.assertEqual(self.events()[-1]["direction"], "bearish")

    def test_started_near_level_does_not_invent_prior_approach(self):
        for minute, price in enumerate((99.95, 99.7, 99.6, 99.5)):
            self.step(minute, price)
        self.assertEqual(self.states(), ["watching"])

    def test_observed_above_level_rejection_is_symmetric(self):
        for minute, price in enumerate((100.5, 100.3, 100.1, 100.4, 100.5)):
            self.step(minute, price)
        self.assertEqual(self.states()[-1], "rejection")
        self.assertEqual(self.events()[-1]["direction"], "bullish")

    def test_missing_oi_does_not_disable_price_events(self):
        for minute, price in enumerate((99.5, 99.7, 99.9, 99.6, 99.5)):
            self.step(minute, price, oi=None)
        self.assertEqual(self.states()[-1], "rejection")
        self.assertEqual(self.parent()["latest"]["oi_quality"], "unavailable")
        self.assertIsNone(self.events()[-1]["oi"])
        self.assertNotIn("oi_burst", self.states())

    def test_windows_are_cumulative_completed_5_10_15_minutes(self):
        for minute in range(16):
            self.step(minute, 99.5, oi=2000+100*minute)
        windows = self.parent()["latest"]["oi_windows"]
        for length in (5, 10, 15):
            self.assertEqual(windows[str(length)]["change"], 100*length)
            self.assertEqual(windows[str(length)]["elapsed_seconds"], 60*length)
        self.assertEqual(self.states().count("oi_burst"), 1)
        self.assertIsNone(next(e for e in self.events() if e["state"] == "oi_burst")["direction"])

    def test_burst_requires_percentage_and_absolute_lots(self):
        for minute in range(6):
            self.step(minute, 99.5, oi=2000+30*minute)
        self.assertGreater(self.parent()["latest"]["oi_windows"]["5"]["change_pct"], 5)
        self.assertNotIn("oi_burst", self.states())

    def test_zero_oi_and_zero_baseline_are_preserved(self):
        for minute in range(6):
            self.step(minute, 99.5, oi=0)
        window = self.parent()["latest"]["oi_windows"]["5"]
        self.assertTrue(window["available"])
        self.assertEqual(window["change"], 0)
        self.assertIsNone(window["change_pct"])
        self.assertEqual(self.parent()["latest"]["oi"], 0)

    def test_gap_interrupts_encounter_but_keeps_parent_and_no_catchup(self):
        self.step(0, 99.5)
        parent_id = self.parent()["id"]
        self.record(1, 99.7)
        self.record(2, 99.9)
        self.step(3, 99.6)
        self.assertEqual(self.states(), ["watching", "interrupted", "watching"])
        self.assertEqual(self.parent()["id"], parent_id)
        self.assertEqual(self.parent()["encounter"], 1)

    def test_source_gap_makes_oi_window_unavailable(self):
        for minute in (0, 1, 3, 4, 5):
            self.step(minute, 99.5, oi=2000+minute*100)
        self.assertFalse(self.parent()["latest"]["oi_windows"]["5"]["available"])
        self.assertNotIn("oi_burst", self.states())

    def test_restart_marks_interruption_without_replacing_parent(self):
        self.step(0, 99.5)
        parent_id = self.parent()["id"]
        self.tracker = OIEncounters(self.store, self.path, run_id="capture-two")
        self.step(1, 99.9)
        self.assertEqual(self.states(), ["watching", "interrupted", "watching"])
        self.assertEqual(self.parent()["id"], parent_id)

    def test_independent_subscription_suffixes_match_but_reconnect_interrupts(self):
        self.step(0, 99.5)
        self.step(1, 99.7)
        self.assertEqual(self.states(), ["watching", "approaching"])
        self.step(2, 99.9, cash_continuity="run:2:next:cash", option_continuity="run:2:next:option")
        self.assertEqual(self.states()[-2:], ["interrupted", "watching"])

    def test_mismatched_connection_and_source_skew_cannot_advance(self):
        self.step(0, 99.5)
        self.step(1, 99.9, option_continuity="run:2:other:option")
        self.assertEqual(self.states()[-1], "interrupted")
        self.step(2, 99.9, option_skew=-35)
        self.assertEqual(self.states()[-1], "interrupted")

    def test_only_current_completed_minute_and_receipts_known_now(self):
        self.record(0, 99.5)
        self.tracker.evaluate(self.start)
        self.assertEqual(self.events(), [])
        self.tracker.evaluate(self.now(2))
        self.assertEqual(self.events(), [])
        raw = self.record(3, 99.5)[0]
        raw = dict(raw, exchange_time=raw["exchange_time"].isoformat(), received_at=self.now(4).isoformat())
        self.assertIsNone(_quote(raw, "live", self.now(3)))
        self.assertIsNone(_quote(dict(raw, mode="demo"), "live", self.now(4)))

    def test_install_known_time_idempotence_immutability_and_session_gate(self):
        result = self.tracker.install(self.discovery, self.known+timedelta(minutes=3))
        self.assertTrue(result["existing"])
        self.assertEqual(result["known_at"], self.known.isoformat())
        for known in (self.known-timedelta(days=1), self.known.replace(hour=16)):
            with self.assertRaises(ValueError):
                self.tracker.install(self.discovery, known)
        tampered = copy.deepcopy(self.discovery)
        tampered["results"][0]["levels"][0]["raw_oi"] = 999999
        with self.assertRaises(ValueError):
            self.tracker.install(tampered, self.known)
        changed = {k: v for k, v in tampered.items() if k != "id"}
        self.tracker.install(dict(changed, id=digest(changed)), self.known+timedelta(minutes=1))
        self.assertEqual(self.parent()["frozen_oi"], 2000)
        self.assertEqual(self.parent()["report_id"], self.discovery["id"])

    def test_future_cutoff_rejected_and_late_install_no_morning_events(self):
        report = self.make_report()
        report["as_of"] = self.now(5).isoformat()
        report["id"] = digest({k: v for k, v in report.items() if k != "id"})
        with self.assertRaises(ValueError):
            self.tracker.install(report, self.now(4))
        late = OIEncounters(self.store, self.root/"late.sqlite3")
        self.record(0, 99.5)
        late.install(self.discovery, self.now(0))
        self.assertEqual(late.evaluate(self.now(0))["events"], [])
        self.record(1, 99.9)
        self.assertEqual(late.evaluate(self.now(1))["events"][0]["state"], "watching")
        self.assertEqual(late.report()["parents"][0]["opening_relation"], "unavailable")

    def test_opening_relation_only_from_observed_first_regular_minute(self):
        self.start = self.start.replace(hour=9, minute=15)
        self.step(0, 100.4)
        self.assertEqual(self.parent()["opening_relation"], "above")
        self.assertIn("sample", self.parent()["opening_reason"])

    def test_provisional_excluded_reference_selection_and_parent_cap(self):
        tracker = OIEncounters(self.store, self.root/"selection.sqlite3")
        report = self.make_report(status="provisional", strikes=tuple(range(98, 106)))
        tracker.install(report, self.known)
        self.assertLessEqual(len(tracker.report()["parents"]), 6)
        self.assertTrue(all(p["eligibility"] == "provisional" for p in tracker.report()["parents"]))
        excluded = OIEncounters(self.store, self.root/"excluded.sqlite3")
        excluded.install(self.make_report(status="excluded"), self.known)
        self.assertEqual(excluded.report()["parents"], [])

    def test_outcomes_do_not_read_future_and_start_after_alert_receipt(self):
        for minute, price in enumerate((99.5, 99.7, 99.9, 99.6, 99.5)):
            self.step(minute, price)
        event = next(e for e in self.events() if e["state"] == "rejection")
        for minute in range(5, 12):
            self.record(minute, 99.5-(minute-4)*.1)
        self.tracker.evaluate(self.now(5))
        self.assertEqual(next(e for e in self.events() if e["id"] == event["id"])["outcomes"]["5"]["status"], "pending")
        self.tracker.evaluate(self.now(10))
        self.assertEqual(next(e for e in self.events() if e["id"] == event["id"])["outcomes"]["5"]["status"], "pending")
        self.tracker.evaluate(self.now(11))
        outcome = next(e for e in self.events() if e["id"] == event["id"])["outcomes"]["5"]
        self.assertEqual(outcome["status"], "available")
        self.assertGreater(outcome["directional_pct"], 0)
        self.assertGreater(outcome["mfe_pct"], 0)
        self.assertEqual(outcome["mae_pct"], 0)
        self.assertEqual(outcome["anchor_time"], (self.start+timedelta(minutes=5)).isoformat())
        self.assertGreater(outcome["anchor_time"], event["confirmed_at"])
        self.assertGreater(outcome["anchor_received_at"], event["confirmed_at"])
        self.assertEqual(outcome["endpoint_time"], (self.start+timedelta(minutes=11)).isoformat())
        self.assertEqual(outcome["actual_elapsed_seconds"], 360)
        self.assertEqual(outcome["endpoint_delay_seconds"], 60)

    def test_missing_bounded_endpoint_is_unavailable_not_nearest_substitute(self):
        for minute, price in enumerate((99.5, 99.7, 99.9)):
            self.step(minute, price)
        touch = next(e for e in self.events() if e["state"] == "touch")
        for minute in (3, 4, 5, 6, 7, 8, 10):
            self.record(minute, 99.6)
        self.tracker.evaluate(self.now(10))
        outcome = next(e for e in self.events() if e["id"] == touch["id"])["outcomes"]["5"]
        self.assertEqual(outcome["status"], "unavailable")
        self.assertIsNone(outcome["directional_pct"])
        self.assertGreater(outcome["sample_count"], 0)

    def test_regular_cash_close_uses_effective_policy_and_preserves_history(self):
        self.start = self.start.replace(hour=15, minute=13)
        self.step(0, 99.5)
        self.step(1, 99.7)
        self.assertEqual(self.states()[-1], "session_closed")
        self.assertTrue(self.parent()["closed"])
        self.assertEqual(self.parent()["level"], 100)
        self.tracker.evaluate(self.now(2))
        self.assertEqual(self.states().count("session_closed"), 1)

    def test_storage_failure_rolls_back_without_stopping_capture(self):
        self.record(0, 99.5)
        with patch.object(self.tracker, "_save_parent", side_effect=sqlite3.OperationalError("locked")):
            result = self.tracker.evaluate(self.now(0))
        self.assertIn("unavailable", result["status"])
        self.assertEqual(self.events(), [])
        self.tracker.evaluate(self.now(0))
        self.assertEqual(self.states(), ["watching"])

    def test_minute_guard_mode_separation_and_chronological_persistence(self):
        self.step(0, 99.5)
        with patch.object(self.tracker, "_history", side_effect=AssertionError("duplicate read")):
            self.tracker.evaluate(self.now(0))
        demo = OIEncounters(self.store, self.path, mode="demo")
        self.assertEqual(demo.report()["parents"], [])
        self.step(1, 99.7)
        restarted = OIEncounters(self.store, self.path)
        self.assertEqual(restarted.report()["events"], self.events())
        times = [e["confirmed_at"] for e in self.events()]
        self.assertEqual(times, sorted(times))

    def test_opening_zone_reaction_is_observed_without_inventing_approach(self):
        self.start = self.start.replace(hour=9, minute=15)
        for minute, price in enumerate((100, 100.2, 100.3)):
            self.step(minute, price)
        self.assertEqual(self.states(), ["opening_zone", "opening_reaction"])
        self.assertEqual(self.events()[-1]["direction"], "bullish")
        self.assertTrue(self.events()[-1]["observed_contact"])
        self.assertEqual(len(self.events()[-1]["confirmation_observations"]), 2)

    def test_flat_or_reversing_closes_reset_reaction_confirmation(self):
        for minute, price in enumerate((99.5, 99.9, 99.6, 99.6, 99.55, 99.7, 99.55)):
            self.step(minute, price)
        self.assertNotIn("rejection", self.states())
        self.step(7, 99.5)
        self.assertEqual(self.states()[-1], "rejection")
        self.assertEqual([r["price"] for r in self.events()[-1]["confirmation_observations"]], [99.55, 99.5])

    def test_missing_option_keeps_cash_reaction_and_unavailable_oi(self):
        for minute, price in enumerate((99.5, 99.7, 99.9, 99.6, 99.5)):
            self.step(minute, price, missing="CE")
        self.assertEqual(self.states()[-1], "rejection")
        self.assertEqual(self.events()[-1]["oi_quality"], "unavailable")
        self.assertIsNone(self.events()[-1]["option"])
        self.assertTrue(all(not w["available"] for w in self.parent()["latest"]["oi_windows"].values()))

    def test_own_instrument_subscription_change_interrupts_contact(self):
        self.step(0, 99.5)
        self.step(1, 99.9)
        self.step(2, 99.6, option_continuity="run:1:connection:replacement")
        self.assertEqual(self.states()[-2:], ["interrupted", "watching"])
        self.assertFalse(self.events()[-1]["observed_contact"])
        self.assertNotIn("rejection", self.states())

    def test_reverse_crossing_records_second_break_without_new_parent(self):
        parent_id = self.parent()["id"]
        for minute, price in enumerate((99.5, 100.2, 100.3, 99.8, 99.7)):
            self.step(minute, price)
        breaks = [e for e in self.events() if e["state"] == "accepted_break"]
        self.assertEqual([e["direction"] for e in breaks], ["bullish", "bearish"])
        self.assertTrue(all(e["parent_id"] == parent_id for e in breaks))
        self.assertNotIn("retest", self.states())

    def test_reference_caps_remain_balanced_across_later_cohorts(self):
        self.tracker.install(self.make_report(strikes=(98, 99, 100, 101)), self.known)
        self.tracker.install(self.make_report(strikes=(102, 103, 104)), self.known)
        self.tracker.install(self.make_report(strikes=(98, 99, 100, 101), side="PE"), self.known)
        parents = self.tracker.report()["parents"]
        self.assertEqual(len(parents), 6)
        self.assertEqual(sum(p["side"] == "CE" for p in parents), 3)
        self.assertEqual(sum(p["side"] == "PE" for p in parents), 3)

    def test_pagination_keeps_all_events_and_same_time_insertion_order(self):
        parent = self.parent()
        with self.tracker.connection() as db:
            for index in range(205):
                self.tracker._event(db, parent, f"fixture-{index}", self.now(0))
        pages = [self.tracker.report(offset=offset, limit=100) for offset in (0, 100, 200)]
        self.assertEqual([p["event_count"] for p in pages], [205, 205, 205])
        self.assertEqual([p["has_more"] for p in pages], [True, True, False])
        self.assertEqual([p["total_pages"] for p in pages], [3, 3, 3])
        self.assertEqual([e["state"] for p in reversed(pages) for e in p["events"]],
                         [f"fixture-{index}" for index in range(205)])
        for invalid in (-1, True, 100001):
            with self.assertRaises(ValueError):
                self.tracker.report(offset=invalid)

    def test_pattern_search_includes_older_matches_before_pagination(self):
        parent = self.parent()
        with self.tracker.connection() as db:
            with patch('fo_intelligence.oi_encounters.classify_reaction', return_value={'status':'observed_match'}):
                for i in range(3):
                    self.tracker._event(db, parent, f'match-{i}', self.now(0))
            for i in range(205):
                self.tracker._event(db, parent, f'noise-{i}', self.now(1))
        page = self.tracker.report(pattern_only=True, limit=2)
        self.assertEqual((page['event_count'], page['total_event_count']), (3, 208))
        self.assertTrue(page['pattern_only'])
        self.assertEqual([e['state'] for e in page['events']], ['match-1', 'match-2'])
        self.assertTrue(page['has_more'])
        last = self.tracker.report(pattern_only=True, limit=2, offset=2)
        self.assertEqual([e['state'] for e in last['events']], ['match-0'])
        self.assertFalse(last['has_more'])
        self.assertEqual(self.tracker.report()['event_count'], 208)
        with self.assertRaises(ValueError):
            self.tracker.report(pattern_only='true')

    def test_candidate_screen_is_frozen_with_event(self):
        self.record(0, 99.5)
        screen = {'TESTCO': {'status':'passed', 'checked_at':self.now(0).isoformat(), 'observed_combined_oi':1200000}}
        self.tracker.evaluate(self.now(0), candidate_filters=screen)
        saved = copy.deepcopy(self.events()[0]['candidate_filter'])
        screen['TESTCO']['status'] = 'not_passed'
        self.record(1, 99.6)
        self.tracker.evaluate(self.now(1), candidate_filters=screen)
        self.assertEqual(self.events()[0]['candidate_filter'], saved)

    def test_missing_post_alert_anchor_does_not_use_pre_alert_source(self):
        self.step(0, 99.5)
        watching = self.events()[0]
        self.record(0, 99.5, receipt_delay=21)
        self.tracker.evaluate(self.now(2))
        outcomes = next(e for e in self.events() if e["id"] == watching["id"])["outcomes"]
        self.assertTrue(all(o["status"] == "missing_anchor" for o in outcomes.values()))
        self.assertTrue(all(o["anchor_price"] is None for o in outcomes.values()))

    def test_outcome_continuity_change_is_interrupted_and_never_available(self):
        self.step(0, 99.5)
        event_id = self.events()[0]["id"]
        for minute in range(1, 8):
            self.record(minute, 99.5+minute*.1,
                        cash_continuity="run:1:connection:cash" if minute < 4 else "run:2:connection:cash")
        self.tracker.evaluate(self.now(7))
        outcome = next(e for e in self.events() if e["id"] == event_id)["outcomes"]["5"]
        self.assertEqual(outcome["status"], "interrupted")
        self.assertIsNone(outcome["cash_change_pct"])
        self.assertIsNone(outcome["endpoint_time"])

    def test_completed_history_is_retained_without_daily_reprocessing(self):
        self.step(0, 99.5)
        for minute in range(1, 34):
            self.record(minute, 99.5)
        self.tracker.evaluate(self.start.replace(hour=16, minute=0))
        old_events = self.events()
        with self.tracker.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM oi_encounter_pending").fetchone()[0], 0)
        tomorrow = self.start+timedelta(days=1)
        with patch.object(self.tracker, "_history", wraps=self.tracker._history) as reads:
            self.tracker.evaluate(tomorrow)
        self.assertTrue(all(call.args[3] == tomorrow.date().isoformat() for call in reads.call_args_list))
        self.assertEqual(self.tracker.report(session="2026-12-02")["events"], old_events)

    def test_close_finalizes_horizons_scheduled_after_regular_cash_session(self):
        self.start = self.start.replace(hour=15, minute=10)
        self.step(0, 99.5)
        event_id = self.events()[0]["id"]
        self.step(1, 99.5)
        self.tracker.evaluate(self.start.replace(minute=15, second=5))
        outcomes = next(e for e in self.events() if e["id"] == event_id)["outcomes"]
        self.assertTrue(all(o["status"] == "phase_boundary" for o in outcomes.values()))
        with self.tracker.connection() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM oi_encounter_pending WHERE event_id=?", (event_id,)).fetchone())

    def test_future_thirty_minute_work_does_not_block_new_five_minute_outcome(self):
        self.record(0, 99.5)
        for minute in range(1, 8):
            self.record(minute, 99.5+minute*.1)
        now = self.now(7)
        history = self.tracker._history(now, _minute(self.start), _minute(now)-1,
                                        "2026-12-02", ["NSE:TESTCO:EQ"])
        cash = history["NSE:TESTCO:EQ"][_minute(self.start)]
        anchor = history["NSE:TESTCO:EQ"][_minute(self.start)+1]
        old_cash = dict(cash, minute=cash["minute"]-20,
                        exchange_time=(datetime.fromisoformat(cash["exchange_time"])-timedelta(minutes=20)).isoformat(),
                        received_at=(datetime.fromisoformat(cash["received_at"])-timedelta(minutes=20)).isoformat())
        old_anchor = dict(anchor, minute=anchor["minute"]-20,
                          exchange_time=(datetime.fromisoformat(anchor["exchange_time"])-timedelta(minutes=20)).isoformat(),
                          received_at=(datetime.fromisoformat(anchor["received_at"])-timedelta(minutes=20)).isoformat())
        parent = self.parent()
        with self.tracker.connection() as db:
            for index in range(500):
                event = self.tracker._event(db, parent, f"pending-{index}", self.now(0)-timedelta(minutes=20), cash=old_cash)
                db.execute("INSERT INTO oi_encounter_anchors VALUES(?,?,?)", ("live", event["id"], json.dumps(old_anchor)))
                for horizon in (5, 15):
                    db.execute("INSERT INTO oi_encounter_outcomes VALUES(?,?,?,?)", ("live", event["id"], horizon, json.dumps({"status": "available"})))
                db.execute("UPDATE oi_encounter_pending SET next_check_minute=? WHERE event_id=?",
                           (_minute(datetime.fromisoformat(old_anchor["received_at"])+timedelta(minutes=30)), event["id"]))
            latest = self.tracker._event(db, parent, "new-five-minute", self.now(0), cash=cash)
            self.tracker._outcomes(db, now, _minute(now)-1, history, "2026-12-02")
            result = db.execute("SELECT payload FROM oi_encounter_outcomes WHERE event_id=? AND horizon=5", (latest["id"],)).fetchone()
        self.assertIsNotNone(result)
        self.assertEqual(json.loads(result[0])["status"], "available")


if __name__ == "__main__":
    unittest.main()

"""Cross-module regressions for the report shape produced by daily imports."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.observation_store import ObservationStore
from fo_intelligence.oi_discovery import build_discovery, digest, save_run
from fo_intelligence.oi_encounters import OIEncounters, _reference_strike
from fo_intelligence.runtime import Runtime
from fo_intelligence.sessions import previous_sessions
from fo_intelligence.universe import Contract, Universe


TARGET = "2026-12-10"


def built_report(option_spec=None):
    # Synthetic daily inputs use the actual importer contract shape: strikes
    # are canonical decimal strings, not the numeric encounter-unit fixtures.
    inputs = []
    for identity, session in enumerate(previous_sessions(TARGET, 20), 1):
        options = [dict(identity=f"NFO:EXAMPLE:2026-12-29:{side}:{strike}",
                        symbol="EXAMPLE", expiry="2026-12-29", kind=side,
                        strike=strike, lot_size=100, oi=oi)
                   for side, strike, oi in (option_spec or (("CE", "500.5", 800_000), ("PE", "460.25", 400_000)))]
        inputs.append(dict(import_id=identity, session=session,
                           imported_at=session+"T18:00:00+05:30",
                           content_hash="synthetic-"+session,
                           cash_sha256="synthetic-cash-"+session,
                           fo_sha256="synthetic-fo-"+session,
                           cash_count=1, derivative_count=2,
                           cash=[dict(symbol="EXAMPLE", close=480, turnover=120_000_000)],
                           derivatives=options))
    return build_discovery(inputs, TARGET, "2026-12-09T20:00:00+05:30")


class DiscoveryActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.report = built_report()
        self.now = datetime(2026, 12, 10, 10, 0, tzinfo=IST)

    def test_saved_real_builder_shape_installs_without_rewriting_the_report(self):
        original = copy.deepcopy(self.report)
        database = self.root / "research.sqlite3"
        save_run(database, self.report)
        with closing(sqlite3.connect(database)) as db:
            saved = json.loads(db.execute("SELECT payload FROM oi_discovery_runs").fetchone()[0])
        self.assertIsInstance(saved["results"][0]["levels"][0]["strike"], str)
        tracker = OIEncounters(ObservationStore(self.root / "observations.sqlite3"),
                               self.root / "encounters.sqlite3")
        installed = tracker.install(saved, self.now)
        self.assertEqual(installed["parents_installed"], 2)
        parents = tracker.report(TARGET)["parents"]
        self.assertEqual({p["level"] for p in parents}, {500.5, 460.25})
        self.assertEqual({p["eligibility"] for p in parents}, {"provisional"})
        self.assertEqual(saved, original)
        self.assertEqual(saved["id"], digest({k: v for k, v in saved.items() if k != "id"}))

    def runtime(self):
        runtime = Runtime(self.root, mode="live")
        contracts = (
            Contract("EXAMPLE", "SYNTHETIC-CE", 101, "CE", date(2026, 12, 29), Decimal("500.5"), 100, Decimal(".05")),
            Contract("EXAMPLE", "SYNTHETIC-PE", 102, "PE", date(2026, 12, 29), Decimal("460.25"), 100, Decimal(".05")),
            Contract("PIN", "SYNTHETIC-FUT", 901, "FUT", date(2026, 12, 29), Decimal("0"), 100, Decimal(".05")),
        )
        runtime.universe = Universe({"EXAMPLE": 1, "PIN": 900}, contracts, 0, 0, 0)
        runtime.by_stock = {symbol: [c for c in contracts if c.underlying == symbol]
                            for symbol in ("EXAMPLE", "PIN")}
        runtime.stock_set = {"EXAMPLE", "PIN"}
        runtime.watchlist = ["PIN"]
        runtime.manual_watchlist = ["PIN"]
        return runtime

    def test_runtime_installs_builder_report_and_subscribes_without_replacing_manual_stock(self):
        runtime = self.runtime()
        with patch("fo_intelligence.runtime.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            self.assertTrue(runtime.use_discovery(self.report))
            self.assertTrue(runtime.use_discovery(self.report))  # idempotent
        coverage = runtime.discovery_coverage()
        self.assertEqual(coverage["active_session"], TARGET)
        self.assertEqual(coverage["active_report_id"], self.report["id"])
        self.assertEqual(coverage["cash_symbols"], ["EXAMPLE"])
        self.assertEqual(coverage["option_symbols"], ["EXAMPLE"])
        self.assertEqual(runtime.tokens, {1, 101, 102, 900, 901})
        self.assertEqual(runtime.watchlist, ["PIN"])
        self.assertEqual(runtime.oi_encounters.report(TARGET)["parent_count"], 2)

    def test_runtime_install_failure_remains_visible_until_successful_retry(self):
        runtime = self.runtime()
        with patch("fo_intelligence.runtime.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            runtime._configure_selection()
            self.assertEqual(runtime.tokens, {900, 901})
            with patch.object(runtime.oi_encounters, "install", side_effect=ValueError("private internal detail")):
                self.assertFalse(runtime.use_discovery(self.report))
            failed = runtime.discovery_coverage()
            self.assertEqual(failed["activation"]["state"], "failed")
            self.assertNotIn("private internal detail", json.dumps(failed))
            self.assertIsNone(failed["active_session"])
            self.assertEqual(runtime.tokens, {900, 901})
            runtime.oi_encounter_status = "Observing prospective completed minutes"
            self.assertEqual(runtime.discovery_coverage()["activation"]["state"], "failed")
            self.assertTrue(runtime.use_discovery(self.report))
        coverage = runtime.discovery_coverage()
        self.assertEqual(coverage["activation"]["state"], "active")
        self.assertEqual(coverage["active_session"], TARGET)
        self.assertEqual(runtime.tokens, {1, 101, 102, 900, 901})
        self.assertEqual(runtime.watchlist, ["PIN"])

    def test_preopen_replacement_and_restart_subscribe_retained_parents_not_new_ranks(self):
        first = built_report([(side, str(strike), 800_000-rank*10_000)
                              for side, strikes in (("CE", (500, 520, 540)), ("PE", (460, 440, 420)))
                              for rank, strike in enumerate(strikes)])
        replacement = built_report([(side, str(strike), 800_000-rank*10_000)
                                    for side, strikes in (("CE", (510, 530, 550)), ("PE", (450, 430, 410)))
                                    for rank, strike in enumerate(strikes)])
        originals = copy.deepcopy((first, replacement))
        runtime = self.runtime()
        contracts = list(runtime.universe.contracts)
        installed_tokens = set()
        for report in (first, replacement):
            for level in report["results"][0]["levels"]:
                token = 200+len(contracts)
                contracts.append(Contract("EXAMPLE", "SYNTHETIC", token, level["side"],
                    date(2026, 12, 29), Decimal(level["strike"]), 100, Decimal(".05")))
                if report is first:
                    installed_tokens.add(token)
        universe = Universe({"EXAMPLE": 1, "PIN": 900}, tuple(contracts), 0, 0, 0)
        runtime._install_universe(universe)
        with patch("fo_intelligence.runtime.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now.replace(hour=9, minute=0)
            self.assertTrue(runtime.use_discovery(first))
            parents = runtime.oi_encounters.report(TARGET)["parents"]
            self.assertEqual(len(parents), 6)
            expected = {1, 900, 901} | installed_tokens
            self.assertEqual(runtime.tokens, expected)
            clock.now.return_value = self.now.replace(hour=9, minute=5)
            self.assertTrue(runtime.use_discovery(replacement))
            self.assertEqual(runtime.tokens, expected)
            self.assertEqual(runtime.oi_encounters.report(TARGET)["parents"], parents)
            self.assertEqual(runtime.discovery_coverage()["option_symbols"], ["EXAMPLE"])
            self.assertEqual(runtime.discovery_coverage()["active_report_id"], replacement["id"])
            restarted = self.runtime()
            restarted._install_universe(universe)
            self.assertTrue(restarted.use_discovery(replacement))
            self.assertEqual(restarted.tokens, expected)
            self.assertEqual(restarted.watchlist, ["PIN"])
        self.assertEqual((first, replacement), originals)

    def test_failed_reference_read_preserves_existing_subscriptions_and_retries(self):
        runtime = self.runtime()
        with patch("fo_intelligence.runtime.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            runtime._configure_selection()
            with patch.object(runtime.oi_encounters, "report", return_value={"parents": []}):
                self.assertFalse(runtime.use_discovery(self.report))
            self.assertEqual(runtime.tokens, {900, 901})
            self.assertEqual(runtime.discovery_coverage()["activation"]["state"], "failed")
            self.assertTrue(runtime.use_discovery(self.report))
            self.assertEqual(runtime.tokens, {1, 101, 102, 900, 901})

    def test_strike_decoder_rejects_malformed_nonfinite_and_identity_mismatch(self):
        identity = "NFO:EXAMPLE:2026-12-29:CE:500.5"
        for invalid in (None, True, False, "500.50", " 500.5", "5.005e2", "NaN", "Infinity",
                        "500.25", "0", "-1", 500.25, float("inf"), float("nan")):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                _reference_strike(invalid, identity)
        self.assertEqual(_reference_strike("500.5", identity), 500.5)
        self.assertEqual(_reference_strike(500.5, identity), 500.5)

    def test_mismatched_report_strike_rolls_back_all_parent_installation(self):
        report = copy.deepcopy(self.report)
        report["results"][0]["levels"][1]["strike"] = "461"
        report["id"] = digest({k: v for k, v in report.items() if k != "id"})
        tracker = OIEncounters(ObservationStore(self.root / "observations.sqlite3"),
                               self.root / "encounters.sqlite3")
        with self.assertRaises(ValueError):
            tracker.install(report, self.now)
        self.assertEqual(tracker.report(TARGET)["parent_count"], 0)

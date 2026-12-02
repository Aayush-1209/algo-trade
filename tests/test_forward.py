"""Prospective shortlist outcomes spanning a shutdown and immutable daily revisions."""
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.forward import study
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import previous_sessions
from test_backtest import LATER, SIGNAL, SYMBOLS, TARGET, files


@contextmanager
def at_close(day):
    stamp = datetime.fromisoformat(day + "T18:35:00").replace(tzinfo=IST)
    with patch("fo_intelligence.research_store.datetime", wraps=datetime) as store_clock, \
         patch("fo_intelligence.eod.datetime", wraps=datetime) as scan_clock:
        store_clock.now.return_value = stamp
        scan_clock.now.return_value = stamp
        yield


class ForwardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "research.sqlite3"
        self.store = ResearchStore(self.path)
        for day in previous_sessions(SIGNAL, 20):
            self.add(day)
        self.add(SIGNAL)

    def add(self, day, **kwargs):
        with at_close(day):
            return self.store.import_eod(*files(day, **kwargs), day)

    def queue(self, limit=15):
        with at_close(SIGNAL):
            run = self.store.scan_eod(SIGNAL, limit=limit)
            self.store.publish(run["id"])
        return run

    def test_pending_preview_does_not_activate_or_include_superseded_lists(self):
        old = self.queue(limit=2)
        current = self.queue(limit=1)
        preview = self.store.next_publication(SIGNAL)
        self.assertEqual((preview["run_id"], preview["state"]), (current["id"], "pending"))
        self.assertEqual(self.store.publication_from_run(old["id"]), "superseded")
        self.assertIsNone(self.store.publication_for(SIGNAL))
        self.assertIsNone(self.store.next_publication(TARGET))
        self.assertEqual(self.store.publication_for(TARGET)["state"], "pending")

    def test_exact_target_and_first_revision_survive_reopen(self):
        run = self.queue()
        self.add(LATER)
        pending, = study(self.store)["sessions"]
        self.assertEqual((pending["run_id"], pending["target_session"], pending["status"]),
                         (run["id"], TARGET, "awaiting_final"))
        self.assertIsNone(pending["target_import_id"])

        with at_close(TARGET):
            self.store.activate_publication(TARGET)
        target = self.add(TARGET, new_member=True)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT target_import_id FROM forward_results WHERE run_id=?",
                                        (run["id"],)).fetchone(), (target["import_id"],))
        self.add(TARGET, overrides={"BULL": {"ClsPric": 98}})
        self.store = ResearchStore(self.path)
        observed, = study(self.store)["sessions"]
        self.assertEqual((observed["status"], observed["target_import_id"]), ("observed", target["import_id"]))
        rows = {row["symbol"]: row for row in observed["rows"]}
        self.assertEqual(set(rows), {"BULL", "BEAR"})
        self.assertEqual(len(observed["rows"]), len(rows))
        self.assertEqual(sorted(row["rank"] for row in rows.values()), [1, 2])
        self.assertEqual((rows["BULL"]["bias"], rows["BEAR"]["bias"]), ("bullish", "bearish"))
        self.assertAlmostEqual(rows["BULL"]["gap_pct"], (100/103 - 1)*100)
        self.assertAlmostEqual(rows["BULL"]["gross_directional_pct"], 2)
        self.assertAlmostEqual(rows["BEAR"]["open_close_pct"], -4)
        self.assertAlmostEqual(rows["BEAR"]["gross_directional_pct"], 4)
        self.assertTrue(all(row["outcome_status"] == "observed" for row in rows.values()))
        reopened, = study(ResearchStore(self.path))["sessions"]
        self.assertEqual(observed["rows"], reopened["rows"])
        self.assertEqual(observed["target_import_id"], reopened["target_import_id"])

    def test_v2_database_reconciles_historical_publication_to_first_target(self):
        run = self.queue()
        first = self.add(TARGET)
        self.add(TARGET, overrides={"BULL": {"ClsPric": 98}})
        # Recreate the previous schema in this disposable database. Version 2
        # retained both imports and publications, but no forward-results table.
        with self.store.connection() as db:
            db.execute("DROP TABLE forward_results")
            db.execute("PRAGMA user_version=2")
        migrated = ResearchStore(self.path)
        session, = study(migrated)["sessions"]
        self.assertEqual((session["run_id"], session["target_import_id"]), (run["id"], first["import_id"]))
        self.assertAlmostEqual(next(r for r in session["rows"] if r["symbol"] == "BULL")["gross_directional_pct"], 2)
        with migrated.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM forward_results").fetchone()[0], 1)

    def test_unqueued_and_superseded_lists_do_not_enter_research(self):
        self.store.scan_eod(SIGNAL, limit=3)
        self.assertEqual(study(self.store)["sessions"], [])
        superseded = self.queue(limit=2)
        kept = self.queue(limit=1)
        self.assertEqual(self.store.publication_from_run(superseded["id"]), "superseded")
        self.add(TARGET)
        observed, = study(self.store)["sessions"]
        self.assertEqual(observed["run_id"], kept["id"])
        self.assertEqual([row["symbol"] for row in observed["rows"]],
                         [row["symbol"] for row in kept["results"] if row["status"] == "selected"])

    def test_missing_target_stock_is_retained_and_not_scored(self):
        self.queue()
        self.add(TARGET, cash_omit=["BEAR"])
        result, = study(self.store)["sessions"]
        self.assertEqual(result["status"], "partial")
        rows = {row["symbol"]: row for row in result["rows"]}
        self.assertEqual(rows["BEAR"]["outcome_status"], "missing_target_stock")
        self.assertIsNone(rows["BEAR"]["gross_directional_pct"])
        self.assertEqual(rows["BULL"]["outcome_status"], "observed")

    def test_empty_published_session_keeps_an_explicit_no_candidates_outcome(self):
        self.add(SIGNAL, overrides={symbol: {"TtlTradgVol": 1} for symbol in SYMBOLS})
        run = self.queue()
        self.assertEqual(run["selected_count"], 0)
        self.add(TARGET)
        result, = study(self.store)["sessions"]
        self.assertEqual((result["run_id"], result["status"], result["rows"]),
                         (run["id"], "no_candidates", []))

    def test_actual_publication_timestamp_excludes_a_backdated_target(self):
        # A legacy caller could pass a historical override while the persisted
        # publication timestamp still shows it was created after the session began.
        run = self.store.scan_eod(SIGNAL)
        with at_close(TARGET):
            self.store.publish(run["id"], today=SIGNAL)
        self.add(TARGET)
        self.assertEqual(study(self.store)["sessions"], [])

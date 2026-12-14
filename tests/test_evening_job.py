"""Offline checks for the local opt-in evening scheduler and its persisted state."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, call

from fo_intelligence.evening_job import EveningJob, preserved_publication
from fo_intelligence.eod import VERSION
from fo_intelligence.feed import IST
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import next_session


def evening(day, hour=18, minute=30):
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=IST)


def scan_result(day):
    return {"id": f"run-{day}", "selected_count": 2, "next_session": next_session(day),
            "publication": {"state": "pending"}}


class EveningJobTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "research.sqlite3"
        self.fetch = Mock()
        self.scan = Mock(side_effect=scan_result)

    def open_job(self, *, live=True):
        job = EveningJob(ResearchStore(self.database), self.fetch, self.scan, live=live)
        self.addCleanup(job.close)
        return job

    def save_run(self, job, day, count=20, eligible=True):
        return job.store._save({
            "kind": "real_eod", "session": day, "next_session": next_session(day),
            "strategy_version": VERSION, "input_hash": "fixture-" + day,
            "config": {"limit": count}, "selected_count": count,
            "publication_eligible": eligible,
            "results": [{"symbol": "TEST" + str(i), "rank": i + 1, "status": "selected"}
                        for i in range(count)]}, "eod_runs")

    def test_manual_twenty_stock_publication_completes_pending_retry(self):
        job = self.open_job()
        job.set_enabled(True)
        day = "2026-11-18"
        self.fetch.side_effect = OSError("Reports pending")
        job.step(evening(day))
        run = self.save_run(job, day)
        published = job.store.publish(run["id"], today=day)
        job.step(evening(day, 18, 31))
        self.fetch.assert_called_once_with(day)
        self.scan.assert_not_called()
        state = job.state()
        self.assertEqual((state["status"], state["last_run_id"], state["next_retry_at"]),
                         ("completed", run["id"], None))
        self.assertIn("20-stock", state["detail"])
        self.assertEqual(job.store.publication_for(next_session(day))["id"], published["id"])

    def test_record_both_when_an_existing_list_is_retained(self):
        day = "2026-11-18"
        job = self.open_job()
        job.record_retained = Mock()
        job.set_enabled(True)
        run = self.save_run(job, day)
        job.store.publish(run["id"], today=day)
        job.step(evening(day))
        job.step(evening(day, 19))
        job.record_retained.assert_called_once()
        self.assertEqual(job.record_retained.call_args.args[0]["id"], run["id"])
        self.scan.assert_not_called()

    def test_publication_appearing_during_fetch_skips_scheduled_scan(self):
        job = self.open_job()
        job.set_enabled(True)
        day = "2026-11-18"
        run = self.save_run(job, day)
        self.fetch.side_effect = lambda _: job.store.publish(run["id"], today=day)
        job.step(evening(day))
        self.scan.assert_not_called()
        self.assertEqual(job.state()["last_run_id"], run["id"])

    def test_older_publication_and_diagnostic_run_do_not_skip_current_scan(self):
        job = self.open_job()
        job.set_enabled(True)
        older = self.save_run(job, "2026-11-17")
        job.store.publish(older["id"], today="2026-11-17")
        self.save_run(job, "2026-11-18", eligible=False)
        job.step(evening("2026-11-18"))
        self.fetch.assert_called_once_with("2026-11-18")
        self.scan.assert_called_once_with("2026-11-18")

    def test_retention_validates_publication_source_and_saved_run(self):
        day = "2026-11-18"
        store = Mock()
        publication = {"source_session": day, "target_session": next_session(day),
                       "state": "pending", "run_id": "test-run"}
        run = {"id": "test-run", "session": day, "next_session": next_session(day),
               "kind": "real_eod", "publication_eligible": True}
        store.publication_for.return_value = publication
        store.get.return_value = run
        self.assertTrue(preserved_publication(store, day)["retained_publication"])
        for changes in ({"source_session": "2026-11-17"}, {"target_session": "2026-11-20"},
                        {"state": "superseded"}):
            store.publication_for.return_value = {**publication, **changes}
            self.assertIsNone(preserved_publication(store, day))
        store.publication_for.return_value = publication
        for changes in ({"kind": "synthetic"}, {"session": "2026-11-17"},
                        {"publication_eligible": False}, {"next_session": "2026-11-20"}):
            store.get.return_value = {**run, **changes}
            self.assertIsNone(preserved_publication(store, day))

    def test_off_and_india_cutoff(self):
        job = self.open_job()
        day = "2026-11-06"
        cutoff = evening(day).astimezone(timezone.utc)
        self.assertFalse(job.state()["enabled"])
        job.step(cutoff)
        job.set_enabled(True)
        job.step(cutoff - timedelta(seconds=1))
        job.set_enabled(False)
        job.step(cutoff + timedelta(hours=1))
        self.fetch.assert_not_called()
        self.scan.assert_not_called()
        job.set_enabled(True)
        job.step(cutoff)
        self.fetch.assert_called_once_with(day)
        self.scan.assert_called_once_with(day)

    def test_completed_session_is_idempotent_through_restart(self):
        job = self.open_job()
        job.set_enabled(True)
        day = "2026-11-05"
        job.step(evening(day))
        job.step(evening(day, 23))
        saved = job.state()
        self.assertEqual((saved["status"], saved["last_session"], saved["last_run_id"]),
                         ("completed", day, f"run-{day}"))
        job.close()
        restarted = self.open_job()
        self.assertEqual(restarted.state(), saved)
        restarted.step(evening(day, 23, 59))
        self.fetch.assert_called_once_with(day)
        self.scan.assert_called_once_with(day)
        following = "2026-11-06"
        restarted.step(evening(following))
        self.assertEqual(self.fetch.call_args_list, [call(day), call(following)])
        self.assertEqual(self.scan.call_args_list, [call(day), call(following)])
        self.assertEqual(restarted.state()["last_run_id"], f"run-{following}")

    def test_exchange_special_session_and_closed_days(self):
        job = self.open_job()
        job.set_enabled(True)
        job.step(evening("2026-11-07"))  # Ordinary Saturday.
        self.fetch.assert_not_called()
        job.step(evening("2026-11-08"))  # Configured Sunday Muhurat session.
        job.step(evening("2026-11-10"))  # Configured Tuesday holiday.
        self.fetch.assert_called_once_with("2026-11-08")
        self.scan.assert_called_once_with("2026-11-08")

    def test_failed_fetch_persists_retry_deadline_across_restart(self):
        job = self.open_job()
        job.set_enabled(True)
        day = "2026-11-06"
        self.fetch.side_effect = [OSError("Final archive unavailable"), None]
        now = evening(day)
        job.step(now)
        state = job.state()
        deadline = now + timedelta(minutes=20)
        self.assertEqual(state["status"], "retry scheduled")
        self.assertEqual(datetime.fromisoformat(state["next_retry_at"]), deadline)
        self.assertIsNone(state["last_session"])
        self.assertIsNone(state["last_run_id"])
        self.scan.assert_not_called()
        job.close()
        restarted = self.open_job()
        restarted.step(deadline - timedelta(seconds=1))
        self.fetch.assert_called_once_with(day)
        self.scan.assert_not_called()
        restarted.step(deadline)
        restarted.step(deadline + timedelta(minutes=1))
        self.assertEqual(self.fetch.call_args_list, [call(day), call(day)])
        self.scan.assert_called_once_with(day)
        completed = restarted.state()
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["last_session"], day)
        self.assertIsNone(completed["next_retry_at"])

    def test_demo_mode_skips_even_when_live_schedule_was_enabled(self):
        self.open_job().set_enabled(True)
        demo = self.open_job(live=False)
        with self.assertRaises(ValueError):
            demo.set_enabled(True)
        demo.step(evening("2026-11-06"))
        self.fetch.assert_not_called()
        self.scan.assert_not_called()


if __name__ == "__main__":
    unittest.main()

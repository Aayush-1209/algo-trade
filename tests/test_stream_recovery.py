import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from fo_intelligence.feed import IST
from fo_intelligence.runtime import Runtime
from fo_intelligence.stream_recovery import StreamJournal, StreamRecovery


class StreamRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Runtime(Path(self.tmp.name), mode="live")
        self.app.power_guard = Mock(status="idle")
        self.app.tokens = {1, 2}
        self.app.book.subscriptions(self.app.tokens)
        self.app.authenticated = True
        self.ws = Mock(subscribed_tokens={}, MODE_FULL="full")
        self.ws.is_connected.return_value = True
        self.app.ticker = self.ws
        self.app._wire_ticker(self.ws, self.app.generation)
        self.app.chain_contracts = [object()]
        self.start = datetime(2026, 11, 12, 9, 30, tzinfo=IST)
        clock = patch("fo_intelligence.runtime.datetime", wraps=datetime)
        self.wall = clock.start()
        self.addCleanup(clock.stop)
        clock = patch("fo_intelligence.runtime.time.monotonic")
        self.monotonic = clock.start()
        self.addCleanup(clock.stop)
        self.queue = []
        reactor = patch("twisted.internet.reactor", Mock(callFromThread=self.queue.append), create=True)
        reactor.start()
        self.addCleanup(reactor.stop)
        self.advance(0)
        self.ws.on_connect(self.ws, None)
        self.app._check_stream()

    def advance(self, seconds):
        self.monotonic.return_value = 1000 + seconds
        self.wall.now.return_value = self.start + timedelta(seconds=seconds)

    def poll(self, seconds):
        self.advance(seconds)
        self.app._check_stream()

    def tick(self, seconds, delay=0, token=1):
        self.advance(seconds)
        self.ws.on_ticks(self.ws, [{"instrument_token": token, "last_price": 100,
                                     "exchange_timestamp": self.start + timedelta(seconds=seconds-delay)}])

    def test_no_recycle_for_quiet_single_contract_or_closed_market(self):
        self.tick(1)
        for seconds in (60, 110, 160):
            self.tick(seconds, token=2)
            self.poll(seconds)
        self.assertEqual(self.queue, [])
        self.app.tokens = {1}
        self.poll(220)
        self.poll(280)
        self.assertFalse(self.app.stream_recovery.snapshot(1280)["armed"])
        self.app.tokens = {1, 2}
        self.poll(8 * 3600)
        self.app.power_guard.update.assert_called_with(False)
        self.assertEqual(self.queue, [])

    def test_stale_source_ticks_do_not_suppress_single_queued_recovery(self):
        self.tick(1)
        self.poll(60)
        self.tick(90, delay=80)
        self.poll(92)
        self.poll(96)
        self.assertEqual(len(self.queue), 1)
        self.queue.pop()()
        self.ws.ws.dropConnection.assert_called_once_with(abort=True)
        self.ws.close.assert_not_called()
        self.ws.on_close(self.ws, 1006, "private broker close reason")
        self.ws.on_reconnect(self.ws, 2)
        self.poll(150)
        self.poll(240)
        self.assertEqual(self.queue, [])
        self.ws.on_connect(self.ws, None)
        self.tick(241)
        self.assertEqual(self.app.book.connections, 2)
        self.assertEqual(self.app.stream_recovery.state, "receiving")
        self.ws.set_mode.assert_called_with("full", [1, 2])

    def test_pending_action_discarded_if_flow_returns_or_login_changes(self):
        self.poll(60)
        self.poll(91)
        self.tick(92)
        self.queue.pop()()
        self.ws.ws.dropConnection.assert_not_called()
        self.poll(160)
        self.poll(185)
        self.app.generation += 1
        self.queue.pop()()
        self.ws.ws.dropConnection.assert_not_called()
        self.assertFalse(self.app.stream_recovery.queued)

    def test_only_restart_after_native_retry_exhaustion(self):
        self.ws.on_error(self.ws, 1006, "private broker error text")
        self.ws.is_connected.return_value = False
        self.poll(60)
        self.poll(119)
        self.assertFalse(self.queue)
        self.ws.on_noreconnect(self.ws)
        self.poll(170)
        self.poll(210)
        self.queue.pop()()
        self.ws.stop_retry.assert_called_once()
        self.ws.connect.assert_called_once_with(threaded=True)
        self.ws.ws.dropConnection.assert_not_called()
        self.app.stream_journal.flush()
        previous = StreamJournal(self.app.stream_journal.path, "live", "later").recent()
        self.assertIn("Kite retries exhausted", [e["title"] for e in previous])
        self.assertNotIn("private broker", str(previous))
        self.assertFalse(StreamJournal(self.app.stream_journal.path, "demo", "another").recent())

    def test_recorder_wake_has_grace_and_records_pause(self):
        self.poll(600)
        self.assertFalse(self.queue)
        self.poll(614)
        self.assertFalse(self.queue)
        self.poll(615)
        self.assertEqual(len(self.queue), 1)
        self.assertIn("Recorder pause observed", [e["title"] for e in self.app.events])

    def test_recovery_budget_resets_only_after_sustained_data(self):
        guard = StreamRecovery()
        guard.arm("today", 0)
        guard.transition("waiting for quotes", 0)
        guard.attempts = guard.max_attempts
        self.assertTrue(guard.snapshot(100)["needs_attention"])
        self.assertIsNone(guard.action(100))
        for t in (101, 145, 175, 200):
            guard.tick(t, self.start)
            self.assertEqual(guard.attempts, guard.max_attempts)
        guard.tick(205, self.start)
        self.assertEqual(guard.attempts, 0)
        self.assertEqual(guard.action(295), "drop")

    def test_writer_releases_power_request_on_shutdown(self):
        def stop_after_first_pass():
            self.app.stopped.set()

        self.app.capture_observations = stop_after_first_pass
        self.app._observation_loop()
        self.assertEqual([c.args[0] for c in self.app.power_guard.update.call_args_list][-2:], [True, False])

    def test_recovery_stays_armed_through_derivative_close_and_rechecks_boundary(self):
        for day,end in [(4,40),(7,45)]:
            with self.subTest(day=day):
                self.app.stream_recovery=StreamRecovery()
                self.app.last_guard_poll=None
                self.queue.clear()
                self.start=datetime(2026,12,day,15,end-2,tzinfo=IST)
                self.advance(0)
                self.ws.on_connect(self.ws,None)
                self.poll(0)
                self.poll(60)
                self.poll(91)
                self.assertEqual(len(self.queue),1)
                self.app.power_guard.update.assert_called_with(True)
                # A queued reconnect must not run after the segment closes.
                self.advance(120)
                self.queue.pop()()
                self.ws.ws.dropConnection.assert_not_called()
                self.app._check_stream()
                self.assertIsNone(self.app.stream_recovery.armed_day)
                self.app.power_guard.update.assert_called_with(False)

    def test_preopen_keeps_recorder_awake_without_recycling_a_quiet_auction(self):
        self.start=datetime(2026,12,7,9,0,tzinfo=IST)
        self.poll(0)
        self.poll(120)
        self.assertEqual(self.queue,[])
        self.assertIsNone(self.app.stream_recovery.armed_day)
        self.app.power_guard.update.assert_called_with(True)

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fo_intelligence.demo import demo_universe
from fo_intelligence.feed import IST
from fo_intelligence.runtime import Runtime


class LiveSessionCaptureTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app=Runtime(Path(folder.name),mode="live")
        self.wall=datetime(2026,12,7,9,32,tzinfo=IST)
        self.app._install_universe(demo_universe(self.wall.date()))
        self.app.watchlist=["ALPHA"]
        self.app.selected="ALPHA"
        self.app._configure_selection=Mock()
        self.app.level_research.evaluate=Mock()
        self.app.option_radar.evaluate=Mock(return_value=[])
        token=self.app.universe.equities["ALPHA"]
        self.app.book.snapshot=Mock(return_value={"quotes":{token:dict(
            quality="fresh",price=1450,session_open=1440,previous_close=1440,
            exchange_time=self.wall.isoformat(),received_at=self.wall.isoformat(),
            connection_id=1,subscription_id=1)}})
        clock=patch("fo_intelligence.runtime.datetime",wraps=datetime)
        self.clock=clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value=self.wall

    def test_capture_persists_phase_and_opening_and_exposes_to_snapshot(self):
        self.app.capture_observations()
        saved=self.app.observations.history("NSE:ALPHA:EQ",session="2026-12-07")
        self.assertEqual(saved[0]["market_session"]["source_phase"],"continuous")
        snapshot=self.app.snapshot()
        opening=snapshot["rows"][0]["opening_context"]
        self.assertEqual(opening["coverage"],"late_start")
        self.assertEqual(opening["opening_gap_pct"],0)
        self.assertEqual(opening["provider_session_open"],1440)
        self.assertEqual(opening["first_observed_price"],1450)
        self.assertTrue(snapshot["session_context"]["recovery_expected"])

    def test_optional_opening_storage_failure_keeps_capture_and_snapshot_available(self):
        self.app.opening_context.capture=Mock(side_effect=OSError("private storage details"))
        self.app.opening_context.summary=Mock(side_effect=OSError("private storage details"))
        self.app.capture_observations()
        self.assertEqual(len(self.app.observations.history("NSE:ALPHA:EQ",session="2026-12-07")),1)
        snapshot=self.app.snapshot()
        self.assertEqual(snapshot["opening_context_storage"],"Opening recorder unavailable")
        self.assertIsNone(snapshot["rows"][0]["opening_context"])
        self.assertNotIn("private storage",str(snapshot))

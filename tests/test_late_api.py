"""Exercise real HTTP routes and persisted monitoring ownership without Kite calls."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from fo_intelligence.late_monitoring import LateMonitoring
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.runtime import Runtime
from fo_intelligence.server import ORIGIN, create_app
import test_late_monitoring as fixtures


class LateAPITests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = ResearchStore(self.root / 'data' / 'research.sqlite3')
        self.sequence = 0
        self.clocks = []
        for name in ('fo_intelligence.server.datetime', 'fo_intelligence.late_monitoring.datetime'):
            clock = patch(name, wraps=datetime)
            self.clocks.append(clock.start())
            self.addCleanup(clock.stop)
        self.set_time('2026-11-23T10:15:20')

    def set_time(self, value):
        for clock in self.clocks:
            clock.now.return_value = fixtures.at(value)

    def run_fixture(self, **kwargs):
        return fixtures.LateMonitoringTests.run_fixture(self, **kwargs)

    def client(self, *, mode='live', connected=False):
        runtime = Runtime(self.root, mode)
        runtime.authenticated = connected
        runtime.book.connection(connected)
        # No lifespan: endpoints and restore callback are exercised synchronously;
        # the recorder and broker threads must not start in these integration tests.
        client = TestClient(create_app(self.root, mode, runtime), base_url=ORIGIN)
        self.addCleanup(runtime.close)
        self.addCleanup(client.close)
        return client, runtime

    @staticmethod
    def headers(client):
        return {'Origin': ORIGIN, 'X-CSRF-Token': client.get('/api/bootstrap').json()['csrf']}

    def test_requires_csrf_and_connected_live_feed_before_first_activation(self):
        run = self.run_fixture()
        client, runtime = self.client()
        route = '/api/research/runs/' + run['id'] + '/monitor'
        self.assertEqual(client.post(route).status_code, 403)
        headers = self.headers(client)
        self.assertEqual(client.post(route, headers=headers).status_code, 400)
        runtime.authenticated = True
        self.assertEqual(client.post(route, headers=headers).status_code, 400)
        self.assertIsNone(LateMonitoring(self.store).for_session('2026-11-23'))
        runtime.book.connection(True)
        response = client.post(route, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(runtime.late_symbols, ['TESTCO'])
        self.assertEqual(response.json()['activated_at'], fixtures.at().isoformat())

    def test_demo_cannot_activate_or_expose_live_cohort(self):
        run = self.run_fixture()
        LateMonitoring(self.store).activate(run['id'], fixtures.at())
        client, runtime = self.client(mode='demo', connected=True)
        response = client.post('/api/research/runs/' + run['id'] + '/monitor', headers=self.headers(client))
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(runtime.late_monitoring)
        self.assertEqual(client.get('/api/forward').json()['recorded_sessions'], [])

    def test_already_active_evening_run_cannot_be_duplicated_as_late(self):
        run = self.run_fixture()
        client, runtime = self.client(connected=True)
        runtime.use_publication(dict(run_id=run['id'], target_session='2026-11-23', symbols=['TESTCO']))
        response = client.post('/api/research/runs/' + run['id'] + '/monitor', headers=self.headers(client))
        self.assertEqual(response.status_code, 400)
        self.assertIn('already active', response.json()['detail'])
        self.assertIsNone(LateMonitoring(self.store).for_session('2026-11-23'))

    def test_runtime_union_preserves_manual_pins_and_evening_selection(self):
        client, runtime = self.client()
        runtime.set_watchlist(['PIN', 'OVERLAP'])
        runtime.use_publication(dict(run_id='evening', symbols=['EVENING', 'OVERLAP']))
        runtime.use_late_monitoring(dict(id='late', symbols=['LATE', 'OVERLAP']))
        self.assertEqual(runtime.watchlist, ['EVENING', 'OVERLAP', 'LATE', 'PIN'])
        runtime.set_watchlist(['NEWPIN'])
        self.assertEqual(runtime.watchlist, ['EVENING', 'OVERLAP', 'LATE', 'NEWPIN'])
        runtime.use_publication(None)
        self.assertEqual(runtime.watchlist, ['LATE', 'OVERLAP', 'NEWPIN'])
        runtime.use_late_monitoring(None)
        self.assertEqual(runtime.watchlist, ['NEWPIN'])
        self.assertEqual(client.get('/api/snapshot').json()['manual_watchlist'], ['NEWPIN'])

    def test_restart_restores_cohort_and_repeat_preserves_start_even_disconnected(self):
        run = self.run_fixture()
        client, runtime = self.client(connected=True)
        runtime.set_watchlist(['PIN'])
        route = '/api/research/runs/' + run['id'] + '/monitor'
        original = client.post(route, headers=self.headers(client)).json()
        client.close()
        runtime.close()
        self.set_time('2026-11-23T11:00:00')
        reopened, restored = self.client()
        restored.publication_callback()
        self.assertEqual(restored.watchlist, ['TESTCO', 'PIN'])
        repeated = reopened.post(route, headers=self.headers(reopened))
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json(), original)
        self.assertEqual(restored.late_monitoring['activated_at'], original['activated_at'])
        self.set_time('2026-11-25T09:00:00')
        restored.publication_callback()
        self.assertEqual(restored.watchlist, ['PIN'])
        self.assertIsNone(restored.late_monitoring)
        self.assertEqual(LateMonitoring(self.store).for_session('2026-11-23'), original)

    def test_late_cohort_is_reported_separately_without_evening_publication(self):
        run = self.run_fixture()
        client, runtime = self.client(connected=True)
        response = client.post('/api/research/runs/' + run['id'] + '/monitor', headers=self.headers(client))
        self.assertEqual(response.status_code, 200)
        forward = client.get('/api/forward').json()
        self.assertEqual(forward['sessions'], [])
        self.assertIn('2026-11-23', forward['recorded_sessions'])
        report = client.get('/api/forward/paths?session=2026-11-23')
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()['shortlist'], [])
        late = report.json()['late_monitoring']
        self.assertEqual(late['activated_at'], fixtures.at().isoformat())
        self.assertEqual(late['rows'][0]['symbol'], 'TESTCO')
        self.assertIsNone(late['rows'][0]['path']['baseline_price'])

    def test_future_target_rejected_without_altering_manual_watchlist(self):
        run = self.run_fixture(next_session='2026-11-25')
        client, runtime = self.client(connected=True)
        runtime.set_watchlist(['PIN'])
        response = client.post('/api/research/runs/' + run['id'] + '/monitor', headers=self.headers(client))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(runtime.watchlist, ['PIN'])
        self.assertIsNone(runtime.late_monitoring)

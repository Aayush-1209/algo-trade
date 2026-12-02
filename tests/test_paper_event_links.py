"""Event-linked plans preserve what was known; no broker or live data access."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from fo_intelligence.feed import IST
from fo_intelligence.paper_journal import JournalStore, validate_plan
from fo_intelligence.runtime import Runtime
from fo_intelligence.server import ORIGIN, create_app


def at(hour=10, minute=0):
    return datetime(2026, 11, 27, hour, minute, tzinfo=IST)


def plan(**extra):
    return dict(symbol="TESTCO", setup="call_resistance_rejection", bias="bearish", quantity=225,
                contract="NFO:TESTCO:2026-12-29:PE:2500", trigger="Retest and rejection",
                invalidation="Sustained above my level", target="Planned pullback", **extra)


def event():
    return dict(symbol="TESTCO", direction="bullish", window_minutes=5, as_of=at(9, 58).isoformat(),
                confirmed_at=at(9, 59).isoformat(), baseline_time=at(9, 53).isoformat(),
                rule_version="observed-change-0.1", state="Observed change", price_change_pct=.2,
                oi_change_pct=.7, oi_change=0, evidence=["An observation, not a trade."],
                comparison={"identity":"NFO:TESTCO:2026-12-29:FUT:0", "oi_change":0,
                            "volume_change":None, "price_change_pct":.2, "oi_change_pct":.7})


class EventLinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.runtime = Runtime(self.root, "live")
        self.addCleanup(self.runtime.close)
        self.client = TestClient(create_app(self.root, "live", self.runtime), base_url=ORIGIN)
        self.addCleanup(self.client.close)
        self.headers = {"Origin":ORIGIN, "X-CSRF-Token":self.client.get("/api/bootstrap").json()["csrf"]}
        clock = patch("fo_intelligence.paper_journal.datetime", wraps=datetime)
        clock.start().now.return_value = at()
        self.addCleanup(clock.stop)
        self.assertTrue(self.runtime.radar_engine.save_confirmed(event()))
        response = self.client.get("/api/journal/sources?symbol=TESTCO&session=2026-11-27")
        self.assertEqual(response.status_code, 200, response.text)
        self.source = response.json()["sources"][0]

    def create(self, candidate=None):
        return self.client.post("/api/journal", json={"plan":candidate or plan(source_event_id=self.source["id"])},
                                headers=self.headers)

    def action(self, identity, kind, details, revision):
        return self.client.post(f"/api/journal/{identity}/events", headers=self.headers,
                                json=dict(kind=kind, details=details, expected_revision=revision))

    def test_opposing_manual_bias_and_original_event_survive_restart_and_source_removal(self):
        before = copy.deepcopy(self.runtime.watchlist)
        response = self.create()
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        discovery = item["evidence"]["discovery"]
        self.assertEqual(discovery["direction"], "bullish")
        self.assertEqual(item["current_plan"]["bias"], "bearish")
        self.assertEqual(discovery["event"]["oi_change"], 0)
        self.assertIsNone(discovery["event"]["comparison"]["volume_change"])
        with closing(sqlite3.connect(self.runtime.radar_engine.path)) as db, db:
            db.execute("DELETE FROM events WHERE mode='live'")
        response = self.action(item["id"], "entry", {"price":40.25}, 0)
        self.assertEqual(response.status_code, 200, response.text)
        response = self.action(item["id"], "exit", {"price":42.75,"costs":10,"adherence":"followed"}, 1)
        self.assertEqual(response.status_code, 200, response.text)
        saved = JournalStore(self.root / "data" / "workspace.sqlite3").get(item["id"])
        self.assertEqual(saved["evidence"]["discovery"], discovery)
        self.assertEqual(saved["events"][-1]["evidence"]["discovery"], discovery)
        self.assertEqual(saved["plan_at_entry"]["source_event_id"], self.source["id"])
        self.assertEqual(saved["pnl"], dict(gross=562.5,costs=10,net=552.5))
        self.assertEqual(self.runtime.watchlist, before)

    def test_client_cannot_inject_or_reassign_discovery(self):
        self.assertEqual(self.client.post("/api/journal", json={"plan":plan(),"evidence":{"discovery":self.source}},
                                         headers=self.headers).status_code, 422)
        wrong = plan(source_event_id=self.source["id"])
        wrong.update(symbol="OTHER",contract=None)
        self.assertEqual(self.create(wrong).status_code, 400)
        self.assertEqual(self.create(plan(source_event_id="0"*64)).status_code, 400)
        item = self.create().json()
        response = self.action(item["id"], "amend", {"changes":{"source_event_id":self.source["id"]},"reason":"Reassign"}, 0)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(f"/api/journal/{item['id']}").json()["revision"], 0)
        unlinked = self.create(plan()).json()
        response = self.action(unlinked["id"], "amend", {"changes":{"source_event_id":self.source["id"]},"reason":"Add later"}, 0)
        self.assertEqual(response.status_code, 400)

    def test_catalog_filters_route_order_and_mode_isolation(self):
        bootstrap = self.client.get("/api/bootstrap").json()
        self.assertTrue(bootstrap["features"]["paper_event_links"])
        response = self.client.get(f"/api/journal/sources/{self.source['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.source)
        self.assertEqual(self.client.get("/api/journal/sources?session=2026-11-26").json()["sources"], [])
        self.assertEqual(self.client.get("/api/journal/sources?session=broken").status_code, 400)
        demo = Runtime(self.root,"demo")
        self.addCleanup(demo.close)
        client = TestClient(create_app(self.root,"demo",demo),base_url=ORIGIN)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/api/journal/sources").json()["sources"], [])
        headers = {"Origin":ORIGIN,"X-CSRF-Token":client.get("/api/bootstrap").json()["csrf"]}
        response = client.post("/api/journal",json={"plan":plan(source_event_id=self.source["id"])},headers=headers)
        self.assertEqual(response.status_code,400)

    def test_link_requires_evidence_available_at_plan_time_and_strict_identity(self):
        store = JournalStore(self.root / "data" / "workspace.sqlite3")
        candidate = plan(source_event_id=self.source["id"])
        with self.assertRaises(ValueError):
            store.create(candidate, now=at())
        with self.assertRaises(ValueError):
            store.create(candidate, evidence=["invalid"], now=at())
        with self.assertRaises(ValueError):
            store.create(candidate, evidence={"discovery":self.source}, now=at(9, 58))
        for invalid in (None,"",3,False,[],"x"*64):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_plan(plan(source_event_id=invalid))

    def test_snapshot_only_annotates_persisted_identical_cards_without_mutation(self):
        saved = event()
        del saved["confirmed_at"]
        provisional = dict(saved, state="Confirming persistence")
        later = dict(saved, as_of=at(10,1).isoformat())
        data = dict(now=at().isoformat(),radar=[saved,provisional,later],option_radar=[])
        before = copy.deepcopy(data)
        with patch.object(self.runtime,"snapshot",return_value=data):
            response = self.client.get("/api/snapshot")
        self.assertEqual(response.status_code,200,response.text)
        cards = response.json()["radar"]
        self.assertEqual(cards[0]["source_event_id"],self.source["id"])
        self.assertNotIn("source_event_id",cards[1])
        self.assertNotIn("source_event_id",cards[2])
        self.assertEqual(saved,before["radar"][0])

    def test_discovery_lookup_failure_does_not_interrupt_snapshot(self):
        data = dict(now=at().isoformat(),radar=[event()],option_radar=[],rows=[{"symbol":"TESTCO"}])
        with patch.object(self.runtime,"snapshot",return_value=data), patch(
                "fo_intelligence.server.EventSources.annotate",side_effect=ValueError("Saved events unavailable")):
            response = self.client.get("/api/snapshot")
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()["rows"],data["rows"])
        self.assertEqual(response.json()["radar"],data["radar"])
        self.assertIn("unavailable",response.json()["paper_event_link_status"])

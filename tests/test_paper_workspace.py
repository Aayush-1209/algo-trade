import copy
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from fo_intelligence.feed import IST
from fo_intelligence.paper_evidence import capture_paper_evidence
from fo_intelligence.paper_journal import JournalStore, JournalConflict, JournalNotFound
from fo_intelligence.watch_research import WatchResearch
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.runtime import Runtime
from fo_intelligence.server import create_app, ORIGIN
from fo_intelligence.universe import Contract, Universe
from fo_intelligence.eod import VERSION


def at(hour=10, minute=0):
    return datetime(2026, 11, 27, hour, minute, tzinfo=IST)


def plan():
    return dict(symbol="TESTCO", setup="call_resistance_rejection", bias="bearish", quantity=225,
                contract="NFO:TESTCO:2026-12-29:PE:2500", trigger="Retest then rejection",
                invalidation="Sustained above call level", target="Quick pullback then exit")


class PaperWorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "data" / "workspace.sqlite3"
        self.store = JournalStore(self.path)
        clock = patch("fo_intelligence.paper_journal.datetime", wraps=datetime)
        clock.start().now.return_value = at()
        self.addCleanup(clock.stop)

    def test_frozen_plan_manual_pnl_zero_and_restart(self):
        original = plan()
        saved = self.store.create(original, now=at())
        saved = self.store.append(saved["id"], "entry", dict(price=80.55, costs=20), 0, now=at(10, 1))
        saved = self.store.append(saved["id"], "amend", dict(changes={"target": "Changed after entry"}, reason="Recorded deviation"), 1, now=at(10, 2))
        saved = self.store.append(saved["id"], "exit", dict(price=85.50, costs=30, adherence="deviated"), 2, now=at(10, 3))
        reopened = JournalStore(self.path).get(saved["id"])
        self.assertEqual(reopened["pnl"], dict(gross=1113.75, costs=50, net=1063.75))
        self.assertEqual(reopened["original_plan"]["target"], original["target"])
        self.assertEqual(reopened["plan_at_entry"]["target"], original["target"])
        self.assertEqual(reopened["current_plan"]["target"], "Changed after entry")
        self.assertEqual(reopened["entry"]["details"]["fill_basis"], "manual_paper_assumption")
        with self.assertRaises(JournalConflict):
            self.store.append(saved["id"], "exit", dict(price=0), 3, now=at(10, 4))

    def test_concurrent_revision_only_one_wins(self):
        saved = self.store.create(plan(), now=at())
        def save(_):
            try:
                self.store.append(saved["id"], "entry", dict(price=10), 0, now=at(10, 1))
                return "ok"
            except JournalConflict:
                return "conflict"
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(save, range(2))), ["conflict", "ok"])
        self.assertEqual(self.store.get(saved["id"])["revision"], 1)

    def test_contract_identity_preserves_decimal_precision(self):
        item=self.store.create(dict(plan(),contract="NFO:TESTCO:2026-12-29:PE:12345.6250"),now=at())
        self.assertEqual(item["current_plan"]["contract"],"NFO:TESTCO:2026-12-29:PE:12345.625")

    def test_contract_state_validation_and_mode_isolation(self):
        saved = self.store.create(plan(), now=at())
        with self.assertRaises(JournalNotFound):
            JournalStore(self.path, "demo").get(saved["id"])
        self.assertEqual(JournalStore(self.path, "demo").list(), [])
        with self.assertRaises(ValueError):
            self.store.append(saved["id"], "entry", dict(price=10, contract="NFO:OTHER:2026-12-29:PE:2500"), 0, now=at())
        with self.assertRaises(ValueError):
            self.store.append(saved["id"], "entry", dict(price=float("nan")), 0, now=at())
        with self.assertRaises(ValueError):
            self.store.append(saved["id"], "amend", dict(changes={"record_type":"retrospective"}, reason="No"), 0, now=at())
        saved = self.store.append(saved["id"], "entry", dict(price=10), 0, now=at())
        with self.assertRaises(ValueError):
            self.store.append(saved["id"], "amend", dict(changes={"quantity": 1}, reason="No"), 1, now=at())
        saved = self.store.append(saved["id"], "exit", dict(price=0), 1, now=at())
        self.assertEqual(saved["pnl"]["gross"], -2250)

    def fixture(self, session, target, sequence, eligible=True):
        run=dict(kind="real_eod",session=session,next_session=target,strategy_version=VERSION,
                 input_hash=str(sequence),config={"limit":15},selected_count=1,publication_eligible=eligible,
                 results=[dict(symbol="TESTCO",status="selected",rank=1,input={"close":100},
                               analysis={"bias":"bearish","score":80,"metrics":{"future_oi":0,"pcr":0}})])
        with patch("fo_intelligence.research_store.datetime", wraps=datetime) as clock:
            clock.now.return_value=at(10, sequence)
            return self.research._save(run,"eod_runs")

    def test_latest_research_retains_three_dates_and_favourites_dont_publish(self):
        self.research=ResearchStore(self.root / "data" / "research.sqlite3")
        first=self.fixture("2026-11-23","2026-11-25",1)
        self.fixture("2026-11-25","2026-11-26",2)
        last=self.fixture("2026-11-26","2026-11-27",3)
        self.fixture("2026-11-26","2026-11-27",4,eligible=False)
        watch=WatchResearch(self.path)
        watch.set_favorite("TESTCO",True)
        board=watch.board(self.research)
        self.assertEqual(len(board["lists"]),3)
        self.assertEqual(board["default_list_id"],last["id"])
        self.assertEqual(board["lists"][0]["rows"][0]["futures_oi"],0)
        self.assertEqual(board["lists"][0]["rows"][0]["pcr"],0)
        self.assertEqual(WatchResearch(self.path).favorites(),["TESTCO"])
        self.assertEqual(WatchResearch(self.path,"demo").favorites(),[])
        self.assertEqual(WatchResearch(self.path,"demo").board(self.research)["lists"],[])
        self.assertIsNone(self.research.publication_for("2026-11-27"))
        self.assertEqual(self.research.get(first["id"])["results"][0]["rank"],1)
        self.fixture("2026-11-26","2026-11-27",5)
        board=watch.board(self.research)
        self.assertEqual(board["saved_versions"],4)
        self.assertEqual(len(board["lists"]),3)
        with self.assertRaises(ValueError):
            watch.set_favorite("TESTCO", "false")

    def test_evidence_exact_contract_and_whitelist(self):
        contract=Contract("TESTCO","TOKEN_SYMBOL",2,"PE",date(2026,12,29),Decimal(2500),225,Decimal("0.05"))
        quote=dict(price=0,bid=0,ask=1,quality="stale",book_valid=True,subscription_id="do-not-copy",access_token="never-copy")
        runtime=SimpleNamespace(lock=threading.RLock(),mode="live",authenticated=True,
            universe=Universe({"TESTCO":1},(contract,),0,0,0),
            book=SimpleNamespace(snapshot=lambda **kw: {"connected":True,"quotes":{1:quote,2:quote}}))
        evidence=capture_paper_evidence(runtime,plan(),now=at())
        self.assertEqual(evidence["contract"]["quote"]["price"],0)
        self.assertEqual(evidence["contract"]["identity"],contract.identity)
        self.assertNotIn("access_token",str(evidence))
        self.assertNotIn("subscription_id",str(evidence))
        wrong=dict(plan(),contract="NFO:TESTCO:2027-01-26:PE:2500")
        self.assertIsNone(capture_paper_evidence(runtime,wrong,now=at())["contract"])

    def test_expiry_and_target_date_cannot_fake_a_prospective_entry(self):
        saved=self.store.create(dict(plan(),target_session="2026-11-30"),now=at())
        with self.assertRaisesRegex(ValueError,"target date"):
            self.store.append(saved["id"],"entry",dict(price=10),0,now=at())
        old=dict(plan(),contract="NFO:TESTCO:2026-11-23:PE:2500")
        saved=self.store.create(old,now=at())
        with self.assertRaisesRegex(ValueError,"expired"):
            self.store.append(saved["id"],"entry",dict(price=10),0,now=at())
        old["record_type"]="retrospective"
        saved=self.store.create(old,now=at())
        saved=self.store.append(saved["id"],"entry",dict(price=10),0,now=at())
        self.assertEqual(saved["record_type"],"retrospective")
        self.assertEqual(saved["created_at"],at().isoformat())

    def test_linked_scan_membership_is_checked_and_frozen_as_evidence(self):
        self.research=ResearchStore(self.root / "data" / "research.sqlite3")
        run=self.fixture("2026-11-26","2026-11-27",1)
        runtime=Runtime(self.root,"live")
        client=TestClient(create_app(self.root,"live",runtime),base_url=ORIGIN)
        self.addCleanup(runtime.close)
        self.addCleanup(client.close)
        headers={"Origin":ORIGIN,"X-CSRF-Token":client.get('/api/bootstrap').json()['csrf']}
        candidate=dict(plan(),source_run_id=run["id"],target_session="2026-11-27")
        response=client.post('/api/journal',json={"plan":candidate},headers=headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()["evidence"]["scan"]["id"],run["id"])
        wrong=dict(candidate,symbol="OTHER",contract=None)
        self.assertEqual(client.post('/api/journal',json={"plan":wrong},headers=headers).status_code,400)
        wrong=dict(candidate,target_session="2026-11-30")
        self.assertEqual(client.post('/api/journal',json={"plan":wrong},headers=headers).status_code,400)

    def test_routes_csrf_source_validation_revision_and_no_subscriptions(self):
        runtime=Runtime(self.root,"live")
        client=TestClient(create_app(self.root,"live",runtime),base_url=ORIGIN)
        self.addCleanup(runtime.close)
        self.addCleanup(client.close)
        bootstrap=client.get("/api/bootstrap").json()
        self.assertTrue(bootstrap["features"]["paper_journal"])
        headers={"Origin":ORIGIN,"X-CSRF-Token":bootstrap["csrf"]}
        before=copy.deepcopy(runtime.watchlist)
        self.assertEqual(client.post("/api/journal",json={"plan":plan()}).status_code,403)
        response=client.post("/api/journal",json={"plan":plan(),"evidence":{"price":1}},headers=headers)
        self.assertEqual(response.status_code,422)
        response=client.post("/api/journal",json={"plan":dict(plan(),source_run_id="0"*64)},headers=headers)
        self.assertEqual(response.status_code,400)
        response=client.post("/api/journal",json={"plan":plan()},headers=headers)
        self.assertEqual(response.status_code,200,response.text)
        saved=response.json()
        self.assertFalse(saved["evidence"]["connected"])
        route=f'/api/journal/{saved["id"]}/events'
        body=dict(kind="entry",details={"price":10},expected_revision=0)
        self.assertEqual(client.post(route,json=body,headers=headers).status_code,200)
        self.assertEqual(client.post(route,json=body,headers=headers).status_code,409)
        self.assertEqual(client.get('/api/journal/missing').status_code,404)
        self.assertEqual(client.put('/api/favourites/TESTCO',json={"enabled":True},headers=headers).status_code,200)
        self.assertEqual(client.get('/api/watch-research').json()["favorites"],["TESTCO"])
        self.assertEqual(runtime.watchlist,before)
        self.assertFalse(runtime.tokens)


if __name__ == "__main__":
    unittest.main()

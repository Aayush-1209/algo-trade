import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fo_intelligence.eod import parse_pair
from fo_intelligence.evening_oi import rank_evening, VERSION
from fo_intelligence.evening_evidence import summarize, load_evidence
from fo_intelligence.feed import IST
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import previous_sessions
from test_eod import fixture_files, SESSION


EXPIRY = "2026-11-23"
CE = f"NFO:EXAMPLE:{EXPIRY}:CE:105"


def inputs():
    return [dict(parse_pair(*fixture_files(day,final_close=104.8),day),import_id=i+1,
                 imported_at=day+"T18:30:00+05:30")
            for i,day in enumerate(previous_sessions(SESSION,20)+[SESSION])]


def context():
    return dict(session=SESSION,cash_unit="INR",recording=dict(contracts={CE:{"windows":{}}},
        expiries={f"EXAMPLE:{EXPIRY}":dict(unit="underlying_quantity",threshold_pass=True,
            observed_combined_oi=1_200_000,observed_contracts=2,oldest_source_at=SESSION+"T15:39:00+05:30",
            newest_source_at=SESSION+"T15:39:00+05:30")}))


class EveningRankingTests(unittest.TestCase):
    def test_reversal_is_independent_of_momentum_and_explained(self):
        data=inputs()
        data[-1]["cash"][0]["volume"]=1  # A momentum relative-volume gate must not suppress this.
        result=rank_evening(data,SESSION,context())
        row=result["results"][0]
        self.assertEqual(row["status"],"selected")
        self.assertEqual(row["analysis"]["bias"],"bearish")
        self.assertEqual(row["analysis"]["metrics"]["oi_reversal"]["strike"],105)
        self.assertAlmostEqual(sum(row["analysis"]["families"].values()),row["analysis"]["score"])
        self.assertIn("unavailable",row["analysis"]["conflicts"][-1])

    def test_gate_is_strict_one_expiry_and_known_cash_units(self):
        for field,value in [("quantity",1_000_000),("expiry","2026-12-29"),("cash_unit","unknown")]:
            with self.subTest(field=field):
                ctx=context()
                if field=="quantity": ctx["recording"]["expiries"][f"EXAMPLE:{EXPIRY}"]["observed_combined_oi"]=value
                elif field=="expiry": ctx["recording"]["expiries"][f"EXAMPLE:{value}"]=ctx["recording"]["expiries"].pop(f"EXAMPLE:{EXPIRY}")
                else:ctx[field]=value
                self.assertEqual(rank_evening(inputs(),SESSION,ctx)["selected_count"],0)

    def test_wrong_side_or_distant_level_is_not_called_reversal(self):
        for close in (106,110,102):
            data=inputs(); data[-1]["cash"][0].update(close=close,high=max(107,close))
            self.assertEqual(rank_evening(data,SESSION,context())["selected_count"],0)

    def test_put_bounce_and_two_sided_conflict(self):
        data=inputs()
        put=next(r for r in data[-1]["derivatives"] if r["kind"]=="PE")
        put.update(strike="104.5",identity=f"NFO:EXAMPLE:{EXPIRY}:PE:104.5")
        row=rank_evening(data,SESSION,context())["results"][0]
        self.assertTrue(any("Both call" in s for s in row["analysis"]["conflicts"]))
        call=next(r for r in data[-1]["derivatives"] if r["kind"]=="CE")
        call.update(strike="120",identity=f"NFO:EXAMPLE:{EXPIRY}:CE:120")
        self.assertEqual(rank_evening(data,SESSION,context())["results"][0]["analysis"]["bias"],"bullish")

    def test_late_additions_boost_unwinding_penalizes_no_triple_count(self):
        values=[]
        for sign in (-1,0,1):
            ctx=context()
            ctx["recording"]["contracts"][CE]["windows"]={str(m):dict(status="available",change=sign*10000,
                change_pct=sign*10,start_at=SESSION+"T15:00:00+05:30",end_at=SESSION+"T15:39:00+05:30") for m in (15,30,60)}
            a=rank_evening(inputs(),SESSION,ctx)["results"][0]["analysis"]
            values.append(a["score"])
            self.assertEqual(a["families"]["late_oi"],sign*20)
        self.assertLess(values[0],values[1]);self.assertLess(values[1],values[2])

    def test_second_highest_level_is_shown_and_fourth_is_not_selected(self):
        data=inputs();chain=data[-1]["derivatives"];original=next(r for r in chain if r["kind"]=="CE")
        chain.append(dict(original,strike="120",identity=f"NFO:EXAMPLE:{EXPIRY}:CE:120",oi=5000))
        row=rank_evening(data,SESSION,context())["results"][0]
        self.assertEqual(row["analysis"]["metrics"]["oi_reversal"]["rank"],2)
        self.assertEqual(row["analysis"]["metrics"]["call_oi_concentration"],105)
        for strike in (125,130):chain.append(dict(original,strike=str(strike),identity=f"NFO:EXAMPLE:{EXPIRY}:CE:{strike}",oi=6000))
        self.assertEqual(rank_evening(data,SESSION,context())["selected_count"],0)

    def test_saved_replay_and_publication_preserve_old_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            store=ResearchStore(Path(folder)/"research.sqlite3")
            for day in previous_sessions(SESSION,20)+[SESSION]:
                store.import_eod(*fixture_files(day,final_close=104.8),day)
            old=store.scan_eod(SESSION)
            saved=store.scan_eod(SESSION,strategy="oi_reversal",evening_context=context())
            self.assertEqual(saved["strategy_version"],VERSION)
            self.assertNotEqual(old["id"],saved["id"])
            replay=store.replay_eod(saved["id"])
            for key in ("input_hash","results","config","strategy_version"):
                self.assertEqual(replay[key],saved[key])
            self.assertEqual(store.publish(saved["id"],today=SESSION)["symbols"],["EXAMPLE"])


class DominanceTests(unittest.TestCase):
    def rank(self, close, call, put, changes=()):
        data = inputs()
        data[-1]["cash"][0]["close"] = close
        evidence = context()
        for item in data[-1]["derivatives"]:
            if item["kind"] not in ("CE", "PE"):
                continue
            ce = item["kind"] == "CE"
            item.update(oi=call if ce else put, strike="105",
                        identity=CE if ce else CE.replace(":CE:", ":PE:"))
            evidence["recording"]["contracts"][item["identity"]] = {
                "windows": {str(m):dict(status="available",change=n,change_pct=n/100)
                            for m,n in zip((15,30,60),changes)}}
        return rank_evening(data,SESSION,evidence,dominant=True)["results"][0]

    def test_dominance_on_both_sides_and_approach(self):
        self.assertEqual(self.rank(105,6000,4000)["analysis"]["bias"],"bearish")
        self.assertEqual(self.rank(105,4000,6000)["analysis"]["bias"],"bullish")
        for close,ce,pe in [(105,5999,4000),(105,4000,4000),(105.4,8000,4000),(104.6,4000,8000)]:
            self.assertEqual(self.rank(close,ce,pe)["status"],"rejected")

    def test_missing_and_zero_are_distinct(self):
        data = inputs()
        self.assertEqual(rank_evening(data,SESSION,context(),dominant=True)["selected_count"],0)
        row = self.rank(105,6000,0)
        dom = row["analysis"]["metrics"]["oi_reversal"]["dominance"]
        self.assertIsNone(dom["ratio"])
        self.assertTrue(dom["opposite_zero"])
        self.assertEqual(dom["trend"],"unavailable")
        self.assertEqual(self.rank(105,6000,None)["status"],"rejected")

    def test_late_change_weight_and_support(self):
        for changes,trend,support in [([100,200,400],"rising",True),([100],"rising",False),
                                     ([0,0,0],"flat",False),([-100,-100,50],"mixed",False),
                                     ([-100,-200,-400],"falling",False)]:
            a=self.rank(105,9000,3000,changes)["analysis"]
            d=a["metrics"]["oi_reversal"]["dominance"]
            self.assertEqual((d["trend"],d["supported"]),(trend,support))
            self.assertAlmostEqual(sum(a["families"].values()),a["score"])
        self.assertGreater(self.rank(105,9000,3000,[100,0,0])["analysis"]["score"],
                           self.rank(105,9000,3000,[0,0,100])["analysis"]["score"])

    def test_audit_and_replay_keep_original_and_new_separate(self):
        from fo_intelligence.evening_oi import original_strikes, DOMINANT_VERSION
        with tempfile.TemporaryDirectory() as folder:
            store = ResearchStore(Path(folder)/"research.sqlite3")
            for day in previous_sessions(SESSION,20)+[SESSION]:
                store.import_eod(*fixture_files(day,final_close=104.8),day)
            old=store.scan_eod(SESSION,strategy="oi_reversal",evening_context=context())
            self.assertEqual(original_strikes(store,old),{})
            new=store.scan_eod(SESSION,strategy="oi_dominance",evening_context=context())
            self.assertEqual(new["strategy_version"],DOMINANT_VERSION)
            self.assertNotEqual(old["id"],new["id"])
            for run in [new,old]:
                replay = store.replay_eod(run["id"])
                self.assertEqual(run["results"],replay["results"])
                self.assertEqual(run["input_hash"],replay["input_hash"])


class LateEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.contracts=inputs()[-1]["derivatives"]
        self.end=datetime.fromisoformat(SESSION+"T15:39:00+05:30")
        self.rows=[]
        for kind,strike in (("CE",105),("PE",95)):
            for minute in range(61):
                at=(self.end-timedelta(minutes=60-minute)).isoformat()
                self.rows.append(dict(identity=f"NFO:EXAMPLE:{EXPIRY}:{kind}:{strike}",session=SESSION,
                    mode="live",quality="fresh",lot_size=100,oi=600_000+minute*100,
                    exchange_time=at,received_at=at,continuity_id="one",scope_id="a"))

    def report(self,rows=None):
        return summarize(self.rows if rows is None else rows,self.contracts,SESSION,SESSION+"T18:30:00+05:30")

    def test_late_windows_and_absolute_quantity_gate(self):
        r=self.report()
        self.assertTrue(r["expiries"][f"EXAMPLE:{EXPIRY}"]["threshold_pass"])
        self.assertEqual(r["contracts"][CE]["windows"]["15"]["change"],1500)
        self.assertEqual(r["contracts"][CE]["windows"]["60"]["change"],6000)

    def test_reconnect_or_gap_cannot_establish_late_change(self):
        rows=copy.deepcopy(self.rows)
        for r in rows:
            if r["exchange_time"]>=(self.end-timedelta(minutes=10)).isoformat():r["continuity_id"]="two"
        self.assertEqual(self.report(rows)["contracts"][CE]["windows"]["15"]["status"],"unavailable")
        rows=[r for r in self.rows if r["exchange_time"][:16] not in {(self.end-timedelta(minutes=m)).isoformat()[:16] for m in range(5,9)}]
        self.assertEqual(self.report(rows)["contracts"][CE]["windows"]["15"]["status"],"unavailable")

    def test_future_receipts_demo_lot_changes_and_stale_end_are_excluded(self):
        for key,value in (("received_at",SESSION+"T20:00:00+05:30"),("mode","demo"),("lot_size",101),("oi",float("nan"))):
            rows=[dict(r,**{key:value}) for r in self.rows]
            self.assertFalse(self.report(rows)["contracts"])
        self.assertFalse(self.report([r for r in self.rows if r["exchange_time"]<(self.end-timedelta(minutes=4)).isoformat()])["contracts"])

    def test_zero_baseline_is_not_fabricated_percentage(self):
        rows=copy.deepcopy(self.rows)
        for r in rows:
            if r["exchange_time"]==(self.end-timedelta(minutes=15)).isoformat():r["oi"]=0
        w=self.report(rows)["contracts"][CE]["windows"]["15"]
        self.assertEqual(w["status"],"available");self.assertIsNone(w["change_pct"])

    def test_cold_chunks_are_verified_and_do_not_claim_full_inventory(self):
        from fo_intelligence.cold_archive import ColdArchive
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); archive=ColdArchive(root/"data"/"recording_archive")
            stored=[]
            for r in self.rows:
                epoch=datetime.fromisoformat(r["exchange_time"]).timestamp()
                stored.append(("live",r["identity"],SESSION,int(epoch//60),epoch,epoch,json.dumps(r)))
            files=archive.preserve(stored)
            result=load_evidence(root,SESSION,self.contracts,SESSION+"T18:30:00+05:30")
            self.assertEqual(result["contracts"][CE]["windows"]["15"]["change"],1500)
            self.assertIn("not_assessed",result["archive_inventory_completeness"])
            import os
            if root.resolve().drive == Path.cwd().drive:
                relative = load_evidence(os.path.relpath(root),SESSION,self.contracts,SESSION+"T18:30:00+05:30")
                self.assertEqual(relative["contracts"],result["contracts"])
            (root/"data"/"recording_archive"/files[0]["path"]).write_bytes(b"corrupt")
            result=load_evidence(root,SESSION,self.contracts,SESSION+"T18:30:00+05:30")
            self.assertEqual(result["recording_source"],"archive_integrity_failure")
            self.assertFalse(result["contracts"])


if __name__=="__main__":unittest.main()

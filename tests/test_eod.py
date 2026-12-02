"""Research pipeline checks using invented rows with the supported UDiFF layout."""
import csv
import io
import tempfile
import unittest
from pathlib import Path

from fo_intelligence.eod import COMMON, FO_COLUMNS, LEGACY_VERSION, VERSION, parse_pair, scan_imports
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import next_session, previous_sessions


SESSION = "2026-11-06"
TARGET = "2026-11-08"


def csv_text(rows):
    fields = sorted(COMMON | FO_COLUMNS | {"TradDt", "FinInstrmNm", "SctySrs"})
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue()


def fixture_files(session, *, final_close=103, add_oi=10000, call_oi=4000, expiry="2026-11-23"):
    is_signal_day = session == SESSION
    close = final_close if is_signal_day else 100
    volume = 4_000_000 if is_signal_day else 2_000_000
    cash = dict(BizDt=session, TradDt=session, Sgmt="CM", Src="NSE", FinInstrmTp="STK",
                TckrSymb="EXAMPLE", SctySrs="EQ", FinInstrmNm="Fixture company", SsnId="F1",
                OpnPric=100, HghPric=close+1, LwPric=99, ClsPric=close, PrvsClsgPric=100,
                TtlTradgVol=volume, TtlTrfVal=volume*100)
    change = add_oi if is_signal_day else 0
    fut = dict(cash, Sgmt="FO", FinInstrmTp="STF", SctySrs="", XpryDt=expiry,
               OpnIntrst=100_000+change, ChngInOpnIntrst=change, NewBrdLotQty=100)
    call = dict(fut, FinInstrmTp="STO", OptnTp="CE", StrkPric=105, OpnIntrst=call_oi)
    put = dict(call, OptnTp="PE", StrkPric=95, OpnIntrst=6000)
    return csv_text([cash]), csv_text([fut, call, put])


class EodTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "research.sqlite3"
        self.store = ResearchStore(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def populate(self):
        for session in previous_sessions(SESSION, 20)+[SESSION]:
            self.store.import_eod(*fixture_files(session), session)

    def populate_pair(self, change_rows):
        for day in previous_sessions(SESSION, 20) + [SESSION]:
            files = []
            for segment, text in zip(("CM", "FO"), fixture_files(day)):
                first = list(csv.DictReader(io.StringIO(text)))
                second = [dict(row, TckrSymb="SECOND") for row in first]
                files.append(csv_text(change_rows(day, segment, first, second)))
            self.store.import_eod(*files, day)

    def test_wrong_date_and_duplicate_canonical_identity_reject_pair(self):
        cash, fo = fixture_files(SESSION)
        with self.assertRaisesRegex(ValueError, "Session mismatch"):
            self.store.import_eod(cash, fo.replace(SESSION, "2026-11-05"), SESSION)
        with self.assertRaisesRegex(ValueError, "Duplicate canonical"):
            self.store.import_eod(cash, fo + fo.splitlines()[-1] + "\r\n", SESSION)
        self.assertEqual(self.store.eod_status()["sessions"], [])

    def test_zero_and_missing_oi_remain_distinct(self):
        cash, fo = fixture_files(SESSION, call_oi=0)
        fields = list(csv.DictReader(io.StringIO(fo)))
        fields[-1]["OpnIntrst"] = ""
        parsed = parse_pair(cash, csv_text(fields), SESSION)
        derivative = {r["kind"]: r["oi"] for r in parsed["derivatives"]}
        self.assertEqual(derivative, {"CE": 0, "PE": None, "FUT": 110_000})

    def test_first_session_documents_warmup_and_real_calendar(self):
        self.store.import_eod(*fixture_files(SESSION), SESSION)
        run = self.store.scan_eod(SESSION)
        self.assertEqual(run["next_session"], TARGET)
        self.assertEqual(run["selected_count"], 0)
        self.assertFalse(run["publication_eligible"])
        self.assertEqual(run["results"][0]["stage"], "insufficient_history")
        with self.assertRaises(ValueError):
            self.store.publish(run["id"], today=SESSION)
        self.assertEqual(next_session("2026-01-30"), "2026-02-01")
        self.assertEqual(next_session("2026-11-09"), "2026-11-11")

    def test_closing_chain_pins_both_revisions_and_preserves_delta_quality(self):
        from fo_intelligence.eod_chain import saved_chain
        prior = previous_sessions(SESSION, 1)[0]
        for day in previous_sessions(SESSION, 20) + [SESSION]:
            cash, fo = fixture_files(day)
            rows = list(csv.DictReader(io.StringIO(fo)))
            call, put = rows[1:3]
            call["OpnIntrst"] = 0 if day == prior else 250
            call["ChngInOpnIntrst"] = 250
            put["OpnIntrst"] = 4000 if day == SESSION else 5000
            put["ChngInOpnIntrst"] = -1000
            self.store.import_eod(cash,csv_text(rows),day)
        run = self.store.scan_eod(SESSION)
        chain = saved_chain(self.store,run["id"],"EXAMPLE")
        self.assertEqual([r["strike"] for r in chain["rows"]], [95,105])
        put, call = chain["rows"][0]["put"], chain["rows"][1]["call"]
        self.assertEqual((put["oi_change"],put["oi_change_pct"]), (-1000,-20))
        self.assertEqual((call["oi_change"],call["oi_change_pct"]), (250,None))
        self.assertIsNone(chain["rows"][0]["call"])
        self.assertEqual(chain["baseline_session"],prior)
        for day in [prior,SESSION]:
            self.store.import_eod(*fixture_files(day,call_oi=999),day)
        self.assertEqual(chain,saved_chain(self.store, run["id"],"EXAMPLE"))

    def test_closing_chain_omits_unusable_changes(self):
        from fo_intelligence.eod_chain import _option
        row = {"identity":"same","oi":100,"volume":0,"lot_size":10,"close":20,"reported_oi_change":5}
        for baseline in ({}, {"same":dict(row,lot_size=20)}, {"same":dict(row,oi=50)}):
            value = _option(row,baseline)
            self.assertEqual((value["oi"],value["volume"]),(100,0))
            self.assertIsNone(value["oi_change"])
            self.assertIsNone(value["oi_change_pct"])
            self.assertTrue(value["baseline_reason"])

    def test_rank_features_and_replay_pinned_revisions(self):
        self.populate()
        run = self.store.scan_eod(SESSION)
        pick = run["results"][0]
        self.assertTrue(run["publication_eligible"])
        self.assertEqual(pick["status"], "selected")
        self.assertEqual(pick["analysis"]["setup"], "breakout_watch")
        metrics = pick["analysis"]["metrics"]
        self.assertEqual(metrics["oi_baseline_session"], "2026-11-05")
        self.assertEqual(metrics["future_oi_change"], 10000)
        self.assertAlmostEqual(metrics["future_oi_change_pct"], 10)
        self.assertEqual(metrics["relative_volume"], 2)
        self.assertEqual(metrics["pcr"], 1.5)
        self.assertEqual(metrics["resistance"], 101)
        self.assertTrue(self.store.import_eod(*fixture_files(SESSION), SESSION)["already_imported"])
        self.assertEqual(self.store.scan_eod(SESSION)["id"], run["id"])
        self.store.import_eod(*fixture_files(SESSION, final_close=104), SESSION)
        new = self.store.scan_eod(SESSION)
        self.assertNotEqual(new["input_hash"], run["input_hash"])
        restarted = ResearchStore(self.path)
        self.assertEqual(restarted.replay_eod(run["id"])["results"], run["results"])
        self.assertEqual(restarted.replay_eod(run["id"])["input_hash"], run["input_hash"])
        frozen_id = run["input_dataset"]["imports"][-1]["import_id"]
        self.assertEqual(restarted.import_for(SESSION, frozen_id)["cash"][0]["close"], 103)
        self.assertEqual(restarted.import_for(SESSION)["cash"][0]["close"], 104)
        self.assertIsNone(restarted.import_for("2026-11-05", frozen_id))

    def test_mismatched_future_and_missing_previous_session_block_publication(self):
        self.populate()
        self.store.import_eod(*fixture_files(SESSION, expiry="2026-12-29"), SESSION)
        run = self.store.scan_eod(SESSION)
        self.assertFalse(run["publication_eligible"])
        self.assertIn("exact future", run["results"][0]["reasons"][0])

    def test_unexplained_roster_shrink_blocks_new_publication_and_preserves_legacy_replay(self):
        self.populate_pair(lambda day, seg, first, second: first if (day, seg) == (SESSION, "FO") else first + second)
        # A v0.1 record pins the same revisions and retains its original roster and results.
        old_result = scan_imports(self.store._inputs(SESSION), SESSION, strategy_version=LEGACY_VERSION)
        old = self.store._save(old_result, "eod_runs")
        self.assertTrue(old["publication_eligible"])
        self.assertEqual(old["universe_count"], 1)
        replay = ResearchStore(self.path).replay_eod(old["id"])
        self.assertEqual(replay, {k: v for k, v in old.items() if k not in {"id", "created_at"}})
        with self.assertRaisesRegex(ValueError, "Rescan"):
            self.store.publish(old["id"], today=SESSION)
        run = self.store.scan_eod(SESSION)
        self.assertEqual(run["strategy_version"], VERSION)
        self.assertNotEqual(run["id"], old["id"])
        self.assertNotEqual(run["input_hash"], old["input_hash"])
        self.assertEqual((run["universe_count"], run["received_count"]), (2, 1))
        self.assertEqual(run["input_dataset"]["coverage"]["missing_prior_fo_members"], ["SECOND"])
        self.assertEqual(run["missing_symbols"], ["SECOND"])
        self.assertFalse(run["publication_eligible"])
        with self.assertRaises(ValueError):
            self.store.publish(run["id"], today=SESSION)
        self.assertEqual(self.store.replay_eod(run["id"])["input_hash"], run["input_hash"])

    def test_departure_after_last_future_expiry_does_not_invent_missing_member(self):
        yesterday = previous_sessions(SESSION, 1)[0]
        def expire(day, segment, first, second):
            if segment == "FO":
                if day == SESSION:
                    return first
                for row in second:
                    row["XpryDt"] = yesterday
            return first + second
        self.populate_pair(expire)
        run = self.store.scan_eod(SESSION)
        self.assertTrue(run["publication_eligible"])
        self.assertEqual(run["input_dataset"]["universe"], ["EXAMPLE"])

    def test_member_history_exclusion_requires_complete_files_and_usable_baseline(self):
        oldest = previous_sessions(SESSION, 20)[0]
        self.populate_pair(lambda day, seg, first, second: first if (day, seg) == (oldest, "CM") else first + second)
        run = self.store.scan_eod(SESSION)
        self.assertTrue(run["publication_eligible"])
        self.assertEqual(run["selected_count"], 1)
        self.assertEqual(run["input_dataset"]["coverage"]["insufficient_member_history"], ["SECOND"])
        self.assertEqual(run["results"][1]["stage"], "insufficient_member_history")
        self.assertIsNone(run["results"][1]["analysis"])
        yesterday = previous_sessions(SESSION, 1)[0]
        cash, fo = fixture_files(yesterday)
        saved_cash = list(csv.DictReader(io.StringIO(cash)))
        self.store.import_eod(csv_text(saved_cash + [dict(r, TckrSymb="SECOND") for r in saved_cash]), fo, yesterday)
        blocked = self.store.scan_eod(SESSION)
        self.assertFalse(blocked["publication_eligible"])
        self.assertIn("exact future", blocked["results"][1]["reasons"][0])

    def test_file_gaps_and_missing_core_fields_block_publication(self):
        prior = previous_sessions(SESSION, 20)
        for day in prior[1:] + [SESSION]:
            self.store.import_eod(*fixture_files(day), day)
        run = self.store.scan_eod(SESSION)
        self.assertFalse(run["publication_eligible"])
        self.assertEqual(run["input_dataset"]["coverage"]["absent_prior_sessions"], [prior[0]])
        cash, fo = fixture_files(prior[0])
        row = list(csv.DictReader(io.StringIO(cash)))[0]
        self.store.import_eod(csv_text([dict(row, HghPric="")]), fo, prior[0])
        blocked = self.store.scan_eod(SESSION)
        self.assertFalse(blocked["publication_eligible"])
        self.assertEqual(blocked["results"][0]["stage"], "missing_data")

    def test_empty_publishable_result_requires_at_least_one_fully_evaluable_member(self):
        oldest = previous_sessions(SESSION, 20)[0]
        for day in previous_sessions(SESSION, 20) + [SESSION]:
            cash, fo = fixture_files(day, final_close=100)
            if day == oldest:
                cash = cash.replace("EXAMPLE", "OTHER")
            self.store.import_eod(cash, fo, day)
        blocked = self.store.scan_eod(SESSION)
        self.assertEqual(blocked["selected_count"], 0)
        self.assertEqual(blocked["input_dataset"]["coverage"]["evaluated_members"], 0)
        self.assertFalse(blocked["publication_eligible"])
        self.store.import_eod(*fixture_files(oldest), oldest)
        ready = self.store.scan_eod(SESSION)
        self.assertTrue(ready["publication_eligible"])
        self.assertEqual(ready["selected_count"], 0)
        self.assertEqual(self.store.publish(ready["id"], today=SESSION)["symbols"], [])

    def test_publication_rerun_retry_and_activation(self):
        self.populate()
        first = self.store.scan_eod(SESSION)
        pending = self.store.publish(first["id"], today=SESSION)
        self.assertEqual(pending["symbols"], ["EXAMPLE"])
        self.assertEqual(self.store.publish(first["id"], today=SESSION)["id"], pending["id"])
        self.store.import_eod(*fixture_files(SESSION, final_close=104), SESSION)
        second = self.store.scan_eod(SESSION)
        replacement = self.store.publish(second["id"], today=SESSION)
        self.assertNotEqual(replacement["id"], pending["id"])
        with self.assertRaises(ValueError):
            self.store.activate_publication(TARGET, today=SESSION)
        activated = self.store.activate_publication(TARGET, today=TARGET)
        self.assertEqual(activated["run_id"], second["id"])
        self.assertEqual(self.store.activate_publication(TARGET, today=TARGET), activated)
        self.assertEqual(ResearchStore(self.path).publication_for(TARGET), activated)
        self.store.import_eod(*fixture_files(SESSION, final_close=105), SESSION)
        with self.assertRaisesRegex(ValueError, "already active"):
            self.store.publish(self.store.scan_eod(SESSION)["id"], today=TARGET)

    def test_previous_close_revision_does_not_generate_price_signal(self):
        self.populate()
        cash, fo = fixture_files(SESSION)
        fields = list(csv.DictReader(io.StringIO(cash)))
        fields[0]["PrvsClsgPric"] = "50"
        self.store.import_eod(csv_text(fields), fo, SESSION)
        run = self.store.scan_eod(SESSION)
        self.assertFalse(run["publication_ready"])
        self.assertIn("corporate action", run["results"][0]["reasons"][0])


if __name__ == "__main__":
    unittest.main()

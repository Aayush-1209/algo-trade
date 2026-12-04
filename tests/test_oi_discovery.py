import copy
import json
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from fo_intelligence.oi_discovery import (ASSESSMENT_VERSION, LEGACY_VERSION, VERSION, _build_v1,
                                         build_discovery, dataset_hash, load_inputs, main, replay_run, save_run)
from fo_intelligence.sessions import previous_sessions

TARGET = "2026-12-03"
CUTOFF = "2026-12-03T08:50:00+05:30"


def fixture(total=1_000_001):
    rows = []
    for identity, day in enumerate(previous_sessions(TARGET, 20), 1):
        rows.append(dict(import_id=identity, session=day, imported_at=day+"T18:00:00+05:30",
                         content_hash="fixture-"+day, cash_sha256="cash-"+day, fo_sha256="fo-"+day,
                         cash=[dict(symbol="EXAMPLE", close=480, turnover=120_000_000, volume=1000)], derivatives=[]))
    def option(side, strike, oi, expiry="2026-12-29"):
        return dict(identity=f"NFO:EXAMPLE:{expiry}:{side}:{strike}", symbol="EXAMPLE", expiry=expiry,
                    kind=side, strike=str(strike), lot_size=100, oi=oi)
    rows[-1]["derivatives"] = [option("CE",500,total-300_000), option("PE",460,300_000)]
    return rows


def assessment(rows):
    inventory = {}
    for row in rows[-1]["derivatives"]:
        if row["kind"] in {"CE", "PE"}:
            inventory.setdefault(row["symbol"]+":"+row["expiry"], []).append(row["identity"])
    return dict(version=ASSESSMENT_VERSION, dataset_hash=dataset_hash(rows),
                known_at="2026-12-03T08:00:00+05:30", reference="Synthetic independently declared inventory fixture",
                oi_unit="underlying_units", cash_turnover_unit="INR", expiry_inventory=inventory)


def run(rows, review=None):
    return build_discovery(rows, TARGET, CUTOFF, assessment=review or assessment(rows))


class DiscoveryTests(unittest.TestCase):
    def test_strict_threshold(self):
        for amount, status in [(999_999,"excluded"),(1_000_000,"excluded"),(1_000_001,"eligible")]:
            with self.subTest(amount=amount):
                result=run(fixture(amount))["results"][0]
                self.assertEqual(result["status"],status)
                self.assertEqual(result["threshold_pass"], amount > 1_000_000)

    def test_expiry_and_futures_are_not_combined(self):
        rows=fixture(700_000)
        later=copy.deepcopy(rows[-1]["derivatives"][0]);later.update(expiry="2027-01-25",oi=2_000_000)
        later["identity"]=later["identity"].replace("2026-12-29","2027-01-25")
        future=copy.deepcopy(later);future.update(kind="FUT",oi=9_000_000,identity="NFO:EXAMPLE:2026-12-29:FUT:0")
        rows[-1]["derivatives"] += [later,future]
        result=run(rows)["results"][0]
        self.assertEqual(result["expiry"],"2026-12-29")
        self.assertEqual(result["total_expiry_oi_units"],700_000)
        self.assertEqual(result["status"],"excluded")

    def test_no_momentum_or_relative_volume_filter_and_distant_level_retained(self):
        result=run(fixture())["results"][0]
        self.assertEqual(result["status"],"eligible")
        call=next(r for r in result["levels"] if r["side"]=="CE")
        self.assertEqual(call["strike"],"500")
        self.assertEqual(call["distance_pct"],-4)
        self.assertIn("global_top_oi",call["reference_reasons"])

    def test_nearby_concentration_can_differ_from_global_leader(self):
        rows=fixture(10_000_000)
        call=rows[-1]["derivatives"][0]
        for strike,oi in [(600,4_000_000),(550,3_000_000),(490,2_000_000),(470,1_500_000)]:
            rows[-1]["derivatives"].append(dict(call,strike=str(strike),oi=oi,
                 identity=f"NFO:EXAMPLE:2026-12-29:CE:{strike}"))
        levels=run(rows)["results"][0]["levels"]
        near=next(r for r in levels if r["side"]=="CE" and r["strike"]=="490")
        self.assertNotIn("global_top_oi",near["reference_reasons"])
        self.assertIn("nearby_above",near["reference_reasons"])
        below=next(r for r in levels if r["side"]=="CE" and r["strike"]=="470")
        self.assertIn("nearby_below",below["reference_reasons"])

    def test_late_build_cannot_look_like_premarket_preparation(self):
        result=build_discovery(fixture(),TARGET,"2026-12-03T10:00:00+05:30")
        self.assertEqual(result["preparation_timing"],"cutoff_at_or_after_open")
        self.assertFalse(result["automatic_monitoring"])

    def test_unreviewed_does_not_claim_normalized_total_or_eligibility(self):
        result=build_discovery(fixture(),TARGET,CUTOFF)["results"][0]
        self.assertEqual(result["status"],"provisional")
        self.assertIsNone(result["total_expiry_oi_units"])
        self.assertIsNone(result["threshold_pass"])
        self.assertIsNone(result["levels"][0]["oi_lots"])

    def test_missing_contract_is_unknown_not_zero(self):
        rows=fixture();review=assessment(rows)
        review["expiry_inventory"]["EXAMPLE:2026-12-29"].append("NFO:EXAMPLE:2026-12-29:CE:520")
        result=run(rows,review)["results"][0]
        self.assertEqual(result["status"],"provisional")
        self.assertEqual(len(result["missing_contracts"]),1)
        self.assertIsNone(result["total_expiry_oi_units"])

    def test_zero_and_missing_oi(self):
        rows=fixture(1_500_000);rows[-1]["derivatives"][1]["oi"]=0
        self.assertEqual(run(rows)["results"][0]["status"],"eligible")
        rows[-1]["derivatives"][1]["oi"]=None
        result=run(rows)["results"][0]
        self.assertEqual(result["status"],"provisional")
        self.assertIsNone(result["total_expiry_oi_units"])

    def test_explicit_contract_conversion_and_no_double_multiplication(self):
        rows=fixture(1_200_000)
        self.assertEqual(run(rows)["results"][0]["total_expiry_oi_units"],1_200_000)
        for row in rows[-1]["derivatives"]:row["oi"]/=100
        review=assessment(rows);review["oi_unit"]="contracts"
        self.assertEqual(run(rows,review)["results"][0]["total_expiry_oi_units"],1_200_000)

    def test_conflicting_lots_fail_closed(self):
        rows=fixture();rows[-1]["derivatives"][1]["lot_size"]=50
        self.assertEqual(run(rows)["results"][0]["status"],"provisional")

    def test_turnover_and_missing_history(self):
        rows=fixture()
        for row in rows:row["cash"][0]["turnover"]=90_000_000
        self.assertEqual(run(rows)["results"][0]["status"],"excluded")
        rows=fixture();rows[0]["cash"]=[]
        result=run(rows)["results"][0]
        self.assertEqual(result["status"],"provisional")
        self.assertEqual(result["history_count"],19)

    def test_duplicate_identity_rejected(self):
        rows=fixture();rows[-1]["derivatives"].append(copy.deepcopy(rows[-1]["derivatives"][0]))
        with self.assertRaises(ValueError):build_discovery(rows,TARGET,CUTOFF)

    def test_future_receipt_and_future_assessment_rejected(self):
        rows=fixture();rows[-1]["imported_at"]="2026-12-03T09:00:00+05:30"
        with self.assertRaises(ValueError):build_discovery(rows,TARGET,CUTOFF)
        rows=fixture();review=assessment(rows);review["known_at"]="2026-12-03T10:00:00+05:30"
        with self.assertRaises(ValueError):run(rows,review)

    def test_assessment_cannot_be_reused_for_revised_import(self):
        rows=fixture();review=assessment(rows);rows[-1]["content_hash"]="revised"
        with self.assertRaises(ValueError):run(rows,review)

    def test_determinism_and_immutable_save(self):
        result=run(fixture())
        self.assertEqual(result,run(fixture()))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"research.sqlite3"
            save_run(path,result);save_run(path,result)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("select count(*) from oi_discovery_runs").fetchone()[0],1)
                self.assertEqual(json.loads(db.execute("select payload from oi_discovery_runs").fetchone()[0]),result)
            result["counts"]["eligible"]=999
            with self.assertRaises(ValueError):save_run(path,result)

    def test_read_snapshot_selects_only_known_revision_without_writes(self):
        rows=fixture()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"research.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("create table eod_imports (id integer,session text, imported_at text,payload text,cash_json text,fo_json text)")
                for row in rows:
                    summary={k:v for k,v in row.items() if k not in {"cash","derivatives","import_id","imported_at"}}
                    db.execute("insert into eod_imports values(?,?,?,?,?,?)",(row['import_id'],row['session'],row['imported_at'],json.dumps(summary),json.dumps(row['cash']),json.dumps(row['derivatives'])))
                db.execute("insert into eod_imports select 99,session,?,payload,cash_json,fo_json from eod_imports where id=20",("2026-12-03T10:00:00+05:30",))
            before=path.read_bytes()
            loaded=load_inputs(path,TARGET,CUTOFF)
            self.assertEqual(loaded[-1]["import_id"],20)
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(dataset_hash(loaded),dataset_hash(rows))
            result=run(loaded)
            save_run(path,result)
            self.assertEqual(replay_run(path,result["id"]),result)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("delete from eod_imports where id=20")
            with self.assertRaisesRegex(ValueError,"missing"):
                replay_run(path,result["id"])


    def test_declared_missing_nearest_expiry_cannot_roll_to_observed_later_expiry(self):
        rows = fixture(1_500_000)
        review = assessment(rows)
        missing = ["NFO:EXAMPLE:2026-12-10:CE:500", "NFO:EXAMPLE:2026-12-10:PE:460"]
        review["expiry_inventory"]["EXAMPLE:2026-12-10"] = missing
        result = run(rows, review)["results"][0]
        self.assertEqual(result["expiry"], "2026-12-10")
        self.assertEqual(result["status"], "provisional")
        self.assertEqual(result["observed_contracts"], 0)
        self.assertEqual(result["expected_contracts"], 2)
        self.assertEqual(result["missing_contracts"], missing)
        for field in ("observed_call_oi_raw", "observed_put_oi_raw", "observed_combined_oi_units",
                      "total_expiry_oi_units", "threshold_pass"):
            self.assertIsNone(result[field])
        self.assertEqual(result["levels"], [])

    def test_declared_symbol_without_observed_options_remains_in_denominator(self):
        rows = fixture()
        for day in rows:
            day["cash"].append(dict(day["cash"][0], symbol="ABSENT"))
        review = assessment(rows)
        missing = ["NFO:ABSENT:2026-12-10:CE:500", "NFO:ABSENT:2026-12-10:PE:460"]
        review["expiry_inventory"]["ABSENT:2026-12-10"] = missing
        report = run(rows, review)
        absent = next(row for row in report["results"] if row["symbol"] == "ABSENT")
        self.assertEqual(absent["status"], "provisional")
        self.assertEqual(absent["expiry"], "2026-12-10")
        self.assertEqual(absent["missing_contracts"], missing)
        self.assertEqual(absent["history_count"], 20)
        self.assertEqual(report["counts"], {"eligible": 1, "provisional": 1, "excluded": 0})

    def test_expired_assessment_inventory_is_not_a_target_expiry_or_member(self):
        rows = fixture()
        review = assessment(rows)
        review["expiry_inventory"]["EXAMPLE:2026-12-01"] = ["NFO:EXAMPLE:2026-12-01:CE:500"]
        review["expiry_inventory"]["EXPIRED:2026-12-01"] = ["NFO:EXPIRED:2026-12-01:CE:500"]
        report = run(rows, review)
        self.assertEqual([row["symbol"] for row in report["results"]], ["EXAMPLE"])
        self.assertEqual(report["results"][0]["expiry"], "2026-12-29")

    def test_assessment_inventory_keys_and_contract_identities_must_agree(self):
        cases = [
            ("EXAMPLE:not-a-date", "NFO:EXAMPLE:not-a-date:CE:500"),
            ("EXAMPLE:2026-02-30", "NFO:EXAMPLE:2026-02-30:CE:500"),
            ("EXAMPLE:2026-12-29", "NFO:OTHER:2026-12-29:CE:500"),
            ("EXAMPLE:2026-12-29", "NFO:EXAMPLE:2027-01-25:CE:500"),
            ("EXAMPLE:2026-12-29", "NFO:EXAMPLE:2026-12-29:FUT:500"),
            ("EXAMPLE:2026-12-29", "NSE:EXAMPLE:2026-12-29:CE:500"),
            ("EXAMPLE:2026-12-29", "NFO:EXAMPLE:2026-12-29:CE:500.0"),
            ("EXAMPLE:2026-12-29", "NFO:EXAMPLE:2026-12-29:CE:NaN"),
            ("EXAMPLE:2026-12-29", "NFO:EXAMPLE:2026-12-29:CE:-1"),
        ]
        for key, identity in cases:
            with self.subTest(key=key, identity=identity):
                rows = fixture()
                review = assessment(rows)
                review["expiry_inventory"] = {key: [identity]}
                with self.assertRaises(ValueError):
                    run(rows, review)

    def test_local_share_qualification_requires_complete_inventory_and_known_oi(self):
        for missing_oi in (False, True):
            with self.subTest(missing_oi=missing_oi):
                rows = fixture(1_500_000)
                review = assessment(rows)
                if missing_oi:
                    rows[-1]["derivatives"][1]["oi"] = None
                else:
                    review["expiry_inventory"]["EXAMPLE:2026-12-29"].append("NFO:EXAMPLE:2026-12-29:CE:520")
                result = run(rows, review)["results"][0]
                self.assertEqual(result["status"], "provisional")
                self.assertTrue(result["levels"])
                for level in result["levels"]:
                    self.assertIn("global_top_oi", level["reference_reasons"])
                    self.assertFalse(any(reason.startswith("nearby_") for reason in level["reference_reasons"]))
                    self.assertEqual(level["share_qualification_status"], "unavailable_incomplete_inventory_or_oi")
                    self.assertEqual(level["share_scope"], "observed_expiry_rows")

    def test_v2_cutoff_label_does_not_claim_report_existed_before_open(self):
        report = run(fixture())
        self.assertEqual(report["version"], VERSION)
        self.assertEqual(report["preparation_timing"], "cutoff_before_regular_open")
        self.assertIn("does not prove this report existed then", report["notice"])

    def _write_fixture_database(self, root, rows):
        path = root / "data" / "research.sqlite3"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("create table eod_imports (id integer,session text, imported_at text,payload text,cash_json text,fo_json text)")
            for row in rows:
                summary = {k: v for k, v in row.items() if k not in {"cash", "derivatives", "import_id", "imported_at"}}
                db.execute("insert into eod_imports values(?,?,?,?,?,?)", (row["import_id"], row["session"],
                           row["imported_at"], json.dumps(summary), json.dumps(row["cash"]), json.dumps(row["derivatives"])))
        return path

    def test_frozen_v1_identity_and_replay_are_preserved(self):
        rows = fixture()
        legacy = _build_v1(rows, TARGET, CUTOFF, assessment=assessment(rows))
        self.assertEqual(legacy["version"], LEGACY_VERSION)
        self.assertEqual(legacy["id"], "f85201cb858604222274e80248e51977fde237a5dbeed16a3533f2e37cc2c3db")
        with tempfile.TemporaryDirectory() as folder:
            path = self._write_fixture_database(Path(folder), rows)
            save_run(path, legacy)
            self.assertEqual(replay_run(path, legacy["id"]), legacy)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("select version from oi_discovery_runs").fetchone()[0], LEGACY_VERSION)

    def test_v2_missing_inventory_result_replays_without_changing_v1_behavior(self):
        rows = fixture(1_500_000)
        review = assessment(rows)
        review["expiry_inventory"]["EXAMPLE:2026-12-10"] = ["NFO:EXAMPLE:2026-12-10:CE:500"]
        review["expiry_inventory"]["ABSENT:2026-12-10"] = ["NFO:ABSENT:2026-12-10:CE:500"]
        legacy = _build_v1(rows, TARGET, CUTOFF, assessment=review)
        current = run(rows, review)
        self.assertEqual(legacy["results"][0]["expiry"], "2026-12-29")
        self.assertEqual(legacy["counts"]["eligible"], 1)
        self.assertEqual(current["counts"]["provisional"], 2)
        with tempfile.TemporaryDirectory() as folder:
            path = self._write_fixture_database(Path(folder), rows)
            for report in (legacy, current):
                save_run(path, report)
                self.assertEqual(replay_run(path, report["id"]), report)

    def test_cli_preview_is_read_only_and_explains_historical_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = self._write_fixture_database(root, fixture())
            before = path.read_bytes()
            before_paths = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
            args = SimpleNamespace(replay=None, as_of=CUTOFF, assessment=None, save=False, output=None, target=TARGET)
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(args, root), 0)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob("*")), before_paths)
            self.assertIn("Information cutoff:", output.getvalue())
            self.assertIn("does not prove the report existed then", output.getvalue())

    def test_failed_export_does_not_save_or_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = self._write_fixture_database(root, fixture())
            report_file = root / "existing.json"
            report_file.write_text("original report", encoding="utf-8")
            before = path.read_bytes()
            args = SimpleNamespace(replay=None, as_of=CUTOFF, assessment=None, save=True, output=report_file, target=TARGET)
            with self.assertRaises(FileExistsError):
                main(args, root)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(report_file.read_text(encoding="utf-8"), "original report")
            with closing(sqlite3.connect(path)) as db:
                self.assertIsNone(db.execute("select name from sqlite_master where name='oi_discovery_runs'").fetchone())

    def test_successful_export_and_save_match_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = self._write_fixture_database(root, fixture())
            report_file = root / "new.json"
            args = SimpleNamespace(replay=None, as_of=CUTOFF, assessment=None, save=True, output=report_file, target=TARGET)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args, root), 0)
            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["version"], VERSION)
            self.assertEqual(replay_run(path, report["id"]), report)


if __name__ == "__main__":unittest.main()

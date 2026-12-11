import copy
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import fo_intelligence.discovery_service as service_module
from fo_intelligence.bhavcopy import HOST, archive_name
from fo_intelligence.discovery_service import DiscoveryService
from fo_intelligence.oi_discovery import replay_run
from fo_intelligence.sessions import previous_sessions


TARGET = "2026-12-04"


def at(clock="08:30:00", day=TARGET):
    return datetime.fromisoformat(day + "T" + clock + "+05:30")


def inputs():
    rows = []
    for identity, day in enumerate(previous_sessions(TARGET, 20), 1):
        rows.append(dict(import_id=identity, session=day, imported_at=day + "T18:00:00+05:30",
                         content_hash="synthetic-" + day, cash_sha256="synthetic-cash-" + day,
                         fo_sha256="synthetic-fo-" + day, cash_count=1, derivative_count=2,
                         cash=[dict(symbol="EXAMPLE", close=480, turnover=120_000_000)],
                         derivatives=[dict(identity="NFO:EXAMPLE:2026-12-29:CE:500", symbol="EXAMPLE",
                                           expiry="2026-12-29", kind="CE", strike="500", lot_size=100, oi=800_000),
                                      dict(identity="NFO:EXAMPLE:2026-12-29:PE:460", symbol="EXAMPLE",
                                           expiry="2026-12-29", kind="PE", strike="460", lot_size=100, oi=400_000)]))
    return rows


class DiscoveryServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "data").mkdir()
        self.path = self.root / "data" / "research.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE eod_imports (id INTEGER PRIMARY KEY,session TEXT,imported_at TEXT,"
                       "payload TEXT,cash_json TEXT,fo_json TEXT)")
        self.service = DiscoveryService(self.root)

    def insert(self, rows):
        with closing(sqlite3.connect(self.path)) as db, db:
            for row in rows:
                summary = {k: v for k, v in row.items() if k not in {"cash", "derivatives"}}
                db.execute("INSERT INTO eod_imports VALUES(?,?,?,?,?,?)",
                           (row["import_id"], row["session"], row["imported_at"], json.dumps(summary),
                            json.dumps(row["cash"]), json.dumps(row["derivatives"])))

    def status(self, session=None, now=None, service=None):
        with patch("fo_intelligence.discovery_service._now", return_value=now or at()):
            return (service or self.service).status(session)

    def counts(self):
        with closing(sqlite3.connect(self.path)) as db:
            return tuple(db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                         for table in ("oi_discovery_runs", "oi_discovery_preparations", "oi_discovery_bindings"))

    def official_cache(self, rows, *, local=False):
        # Synthetic cache fixture, not real exchange or assessment evidence.
        for row in rows:
            pair = {}
            folder = self.root / "data" / "bhavcopy" / row["session"]
            for segment, key in (("CM", "cash_sha256"), ("FO", "fo_sha256")):
                name = archive_name(segment, row["session"])
                csv = "synthetic " + segment + " " + row["session"]
                row[key] = hashlib.sha256(csv.encode()).hexdigest()
                buffer = io.BytesIO()
                with ZipFile(buffer, "w") as archive:
                    archive.writestr(name[:-4], csv)
                raw = buffer.getvalue()
                digest = hashlib.sha256(raw).hexdigest()
                (folder / segment).mkdir(parents=True)
                (folder / segment / (digest + ".zip")).write_bytes(raw)
                pair[segment] = dict(sha256=digest, filename=name, size=len(raw),
                                     source="local ZIP" if local else f"{HOST}/{segment.lower()}/{name}")
            (folder / "latest.json").write_text(json.dumps(pair), encoding="utf-8")

    def test_status_and_missing_import_refresh_do_not_create_reports(self):
        before = self.path.read_bytes()
        self.assertEqual(self.status()["status"], "missing_imports")
        self.assertEqual(self.service.refresh(at())["status"], "missing_imports")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.status("2026-12-03")["status"], "missing_report")

    def test_provisional_report_has_real_receipt_and_replays_without_upgrade(self):
        self.insert(inputs())
        result = self.service.refresh(at())
        self.assertEqual(result["status"], "provisional")
        self.assertTrue(result["active"])
        self.assertEqual(result["prepared_at"], at().isoformat())
        self.assertEqual(result["preparation_timing"], "before_regular_open")
        self.assertEqual(result["report"], replay_run(self.path, result["report"]["id"]))
        stock = result["report"]["results"][0]
        self.assertIsNone(stock["total_expiry_oi_units"])
        self.assertIsNone(stock["threshold_pass"])
        self.assertEqual(len(stock["levels"]), 2)
        self.assertEqual(result["report"]["counts"]["eligible"], 0)
        for clock in ("08:45:00", "10:00:00"):
            self.service.refresh(at(clock), force=True)
        self.assertEqual(self.counts(), (1, 1, 1))
        self.assertEqual(self.status()["prepared_at"], at().isoformat())

    def test_missing_history_is_explicit_and_backfill_can_refresh_before_open(self):
        rows = inputs()
        self.insert(rows[-1:])
        first = self.service.refresh(at())
        self.assertEqual(first["status"], "missing_history")
        self.assertEqual(len(first["missing_sessions"]), 19)
        self.insert(rows[:-1])
        second = self.service.refresh(at("08:45:00"))
        self.assertEqual(second["status"], "provisional")
        self.assertNotEqual(first["report"]["id"], second["report"]["id"])
        self.assertEqual(self.counts(), (2, 2, 1))

    def test_intraday_first_report_keeps_missing_history_after_late_backfill(self):
        rows = inputs()
        self.insert(rows[-1:])
        first = self.service.refresh(at("10:00:00"))
        self.insert(rows[:-1])
        result = self.service.refresh(at("10:05:00"), force=True)
        self.assertEqual(result["report"], first["report"])
        self.assertEqual(result["status"], "missing_history")
        self.assertTrue(result["frozen_for_session"])
        self.assertIn("later imports do not replace it", result["message"])
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_unchanged_checks_skip_large_inputs_and_archive_bytes(self):
        rows = inputs()
        self.official_cache(rows)
        self.insert(rows)
        with patch.object(service_module, "load_inputs", wraps=service_module.load_inputs) as loader, \
             patch.object(service_module, "_cached_zip", wraps=service_module._cached_zip) as verifier, \
             patch.object(service_module, "build_discovery", wraps=service_module.build_discovery) as builder:
            first = self.service.refresh(at())
            for clock in ("08:31:00", "08:32:00", "08:33:00"):
                self.assertEqual(self.service.refresh(at(clock))["report"], first["report"])
            self.assertEqual(loader.call_count, 1)
            self.assertEqual(verifier.call_count, 40)
            self.service.refresh(at("08:34:00"), force=True)
            self.assertEqual(loader.call_count, 2)
            self.assertEqual(verifier.call_count, 80)
            restarted = DiscoveryService(self.root)
            restarted.refresh(at("08:35:00"))
            self.assertEqual(loader.call_count, 3)
            self.assertEqual(verifier.call_count, 120)
            self.assertEqual(builder.call_count, 1)
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_cache_repair_reassesses_evidence_before_open(self):
        rows = inputs()
        self.official_cache(rows)
        self.insert(rows)
        pointer = self.root / "data" / "bhavcopy" / rows[0]["session"] / "latest.json"
        manifest = pointer.read_bytes()
        pointer.unlink()
        first = self.service.refresh(at())
        self.assertIsNone(first["report"]["source_assessment"])
        pointer.write_bytes(manifest)
        second = self.service.refresh(at("08:35:00"))
        self.assertEqual(second["report"]["source_assessment"]["cash_turnover_unit"], "INR")
        self.assertEqual(second["status"], "provisional")
        self.assertNotEqual(first["report"]["id"], second["report"]["id"])
        self.assertEqual(self.counts(), (2, 2, 1))

    def test_before_open_revision_invalidates_cached_inputs(self):
        rows = inputs()
        self.insert(rows)
        first = self.service.refresh(at())
        revised = copy.deepcopy(rows[-1])
        revised.update(import_id=21, imported_at=at("08:35:00").isoformat(), content_hash="revised-close")
        revised["derivatives"][0]["oi"] = 1
        self.insert([revised])
        second = self.service.refresh(at("08:40:00"))
        self.assertNotEqual(first["report"]["id"], second["report"]["id"])
        self.assertEqual(second["report"]["input_refs"][-1]["import_id"], 21)
        self.assertEqual(self.counts(), (2, 2, 1))

    def test_future_receipt_and_uncompleted_same_day_are_not_selected(self):
        rows = inputs()
        future = copy.deepcopy(rows[-1])
        future.update(import_id=21, imported_at=at("10:00:00").isoformat(), content_hash="future-receipt")
        same_day = copy.deepcopy(rows[-1])
        same_day.update(import_id=22, session=TARGET, imported_at=at("08:00:00").isoformat(), content_hash="premature")
        self.insert(rows + [future, same_day])
        result = self.service.refresh(at())
        self.assertEqual(result["source_session"], "2026-12-03")
        self.assertEqual(result["report"]["input_refs"][-1]["import_id"], 20)

    def test_intraday_revision_and_restart_keep_frozen_report(self):
        rows = inputs()
        self.insert(rows)
        first = self.service.refresh(at())
        revision = copy.deepcopy(rows[-1])
        revision.update(import_id=21, imported_at=at("10:00:00").isoformat(), content_hash="intraday-revision")
        revision["derivatives"][0]["oi"] = 1
        self.insert([revision])
        restarted = DiscoveryService(self.root)
        second = restarted.refresh(at("10:30:00"), force=True)
        self.assertEqual(first["report"], second["report"])
        self.assertEqual(first["prepared_at"], second["prepared_at"])
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_late_first_preparation_is_not_backdated(self):
        self.insert(inputs())
        result = self.service.refresh(at("10:30:00"))
        self.assertEqual(result["prepared_at"], at("10:30:00").isoformat())
        self.assertEqual(result["preparation_timing"], "late_or_retrospective")

    def test_actual_preparation_receipt_is_after_computation_cutoff(self):
        self.insert(inputs())
        with patch("fo_intelligence.discovery_service._now", side_effect=[at("09:14:59"), at("09:15:01")]):
            result = self.service.refresh()
        self.assertEqual(result["report"]["as_of"], at("09:14:59").isoformat())
        self.assertEqual(result["prepared_at"], at("09:15:01").isoformat())
        self.assertEqual(result["preparation_timing"], "late_or_retrospective")

    def test_preparation_crossing_open_keeps_existing_binding(self):
        rows = inputs()
        self.insert(rows[-1:])
        first = self.service.refresh(at())
        self.insert(rows[:-1])
        with patch.object(service_module, "_now", side_effect=[at("09:14:59"), at("09:15:01")]):
            result = self.service.refresh()
        self.assertEqual(result["report"], first["report"])
        self.assertTrue(result["frozen_for_session"])
        self.assertEqual(self.counts(), (2, 2, 1))

    def test_receipt_day_and_cash_close_control_activation(self):
        self.insert(inputs())
        with patch.object(service_module, "_now", side_effect=[at("23:59:59"), at("00:00:01", "2026-12-05")]):
            result = self.service.refresh()
        self.assertEqual(result["status"], "stale")
        self.assertFalse(result["active"])
        self.assertEqual(result["prepared_at"], at("00:00:01", "2026-12-05").isoformat())
        # A preparation receipt in the future cannot be activated by a clock rollback.
        self.assertIsNone(self.status(now=at("23:59:59"))["report"])

    def test_report_is_inactive_after_effective_cash_continuous_close(self):
        self.insert(inputs())
        self.service.refresh(at())
        self.assertTrue(self.status(now=at("15:14:59"))["active"])
        self.assertFalse(self.status(now=at("15:15:00"))["active"])

    def test_next_session_preparation_does_not_replace_current_target(self):
        rows = inputs()
        self.insert(rows)
        first = self.service.refresh(at())
        following = copy.deepcopy(rows[-1])
        following.update(import_id=21, session=TARGET, imported_at=at("18:00:00").isoformat(), content_hash="next-close")
        self.insert([following])
        self.service.refresh(at("18:30:00"))
        current = self.status(now=at("18:30:00"))
        self.assertEqual(current["report"], first["report"])
        self.assertEqual(current["pending_target_session"], "2026-12-07")
        pending = self.status("2026-12-07", now=at("18:30:00"))
        self.assertEqual(pending["status"], "pending")
        self.assertFalse(pending["active"])
        self.assertEqual(pending["source_session"], TARGET)
        self.assertEqual(self.counts(), (2, 2, 2))
        weekend = self.status(now=at(day="2026-12-05"))
        self.assertEqual(weekend["status"], "pending")
        self.assertFalse(weekend["active"])

    def test_stale_import_is_never_activated_or_fabricated_as_history(self):
        self.insert(inputs())
        result = self.service.refresh(at(day="2026-12-07"))
        self.assertEqual(result["status"], "stale")
        self.assertFalse(result["active"])
        self.assertIsNone(result["report"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='oi_discovery_runs'").fetchone())

    def test_historical_lookup_is_read_only_and_cannot_activate_old_report(self):
        self.insert(inputs())
        first = self.service.refresh(at())
        before = self.path.read_bytes()
        result = self.status(TARGET, now=at(day="2026-12-07"))
        self.assertFalse(result["active"])
        self.assertTrue(result["stale"])
        self.assertEqual(result["report"], first["report"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.status(now=at(day="2026-12-07"))["status"], "stale")

    def test_demo_never_reads_live_imports_or_reports(self):
        self.insert(inputs())
        self.service.refresh(at())
        before = self.path.read_bytes()
        demo = DiscoveryService(self.root, mode="demo")
        with patch.object(demo, "_read", side_effect=AssertionError("no live read in demo")):
            self.assertEqual(demo.refresh(at())["status"], "demo")
            self.assertIsNone(self.status(service=demo)["report"])
        self.assertEqual(self.path.read_bytes(), before)

    def test_verified_cached_bytes_can_assess_only_cash_inr(self):
        rows = inputs()
        self.official_cache(rows)
        self.insert(rows)
        result = self.service.refresh(at())
        assessment = result["report"]["source_assessment"]
        self.assertEqual(assessment["cash_turnover_unit"], "INR")
        self.assertEqual(assessment["oi_unit"], "unknown")
        self.assertEqual(assessment["expiry_inventory"], {})
        self.assertEqual(result["status"], "provisional")
        self.assertEqual(result["report"]["results"][0]["mean_cash_turnover_inr"], 120_000_000)
        self.assertIsNone(result["report"]["results"][0]["total_expiry_oi_units"])

    def test_cash_unit_assessment_requires_all_twenty_distinct_sessions(self):
        rows = inputs()
        self.official_cache(rows)
        for incomplete in ([], rows[-1:], rows[1:], rows[1:] + rows[-1:]):
            with self.subTest(count=len(incomplete)):
                self.assertIsNone(self.service._cash_assessment(incomplete, at()))

    def test_local_zip_or_hash_mismatch_cannot_assess_units(self):
        for local in (True, False):
            with self.subTest(local=local):
                rows = inputs()
                if local:
                    self.official_cache(rows, local=True)
                else:
                    for row in rows:
                        row["cash_sha256"] = "mismatched"
                self.assertIsNone(self.service._cash_assessment(rows, at()))

    def test_failure_message_does_not_expose_raw_errors(self):
        self.insert(inputs())
        with patch("fo_intelligence.discovery_service.build_discovery", side_effect=RuntimeError("SECRET /private/path")):
            result = self.service.refresh(at())
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertNotIn("/private/path", json.dumps(result))

    def test_sqlite_failure_preserves_saved_report_and_recovers(self):
        self.insert(inputs())
        first = self.service.refresh(at())
        before = self.path.read_bytes()
        with patch.object(self.service, "_read", side_effect=sqlite3.OperationalError("SECRET locked database")):
            result = self.service.refresh(at("08:35:00"))
            self.assertEqual(result["status"], "unavailable")
            self.assertFalse(result["active"])
            self.assertNotIn("SECRET", json.dumps(result))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.service.refresh(at("08:40:00"))["report"], first["report"])
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_unknown_calendar_cannot_activate_or_prepare(self):
        self.insert(inputs())
        self.service.refresh(at())
        before = self.path.read_bytes()
        result = self.service.refresh(at(day="2027-01-04"))
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["active"])
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()

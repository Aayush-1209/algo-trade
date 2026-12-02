"""Offline final-archive ingestion and revision-integrity checks."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from fo_intelligence import bhavcopy, cli
from fo_intelligence.research_store import ResearchStore
from test_eod import SESSION, fixture_files


def zip_csv(name, content):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as zipped:
        zipped.writestr(name[:-4], content)
    return buffer.getvalue()


class BhavcopyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "data" / "bhavcopy"
        self.store = ResearchStore(self.root / "data" / "research.sqlite3")
        self.folder = self.root / "incoming"
        self.folder.mkdir()
        self.pointer = self.cache / SESSION / "latest.json"
        self.files = {seg: bhavcopy.archive_name(seg, SESSION) for seg in ("CM", "FO")}
        self.write_pair(*fixture_files(SESSION))

    def write_pair(self, cash, fo):
        for segment, csv in (("CM", cash), ("FO", fo)):
            name = self.files[segment]
            (self.folder / name).write_bytes(zip_csv(name, csv))

    def load_local(self):
        return bhavcopy.import_session(self.store, self.cache, SESSION, self.folder)

    def load_cached(self):
        return bhavcopy.import_session(self.store, self.cache, SESSION)

    def test_failed_second_segment_and_schema_validation_preserve_accepted_pair(self):
        original = self.load_local()
        manifest = self.pointer.read_bytes()
        revised_cash, revised_fo = fixture_files(SESSION, final_close=105, call_oi=7000)
        self.write_pair(revised_cash, revised_fo)
        (self.folder / self.files["FO"]).unlink()
        with self.assertRaisesRegex(ValueError, "Missing archive"):
            self.load_local()
        self.assertEqual(self.pointer.read_bytes(), manifest)
        self.write_pair(revised_cash, "invalid,header\n1,2")
        with self.assertRaises(ValueError):
            self.load_local()
        self.assertEqual(self.pointer.read_bytes(), manifest)
        self.assertEqual(self.load_cached()["import_id"], original["import_id"])
        self.write_pair(revised_cash, revised_fo)
        revision = self.load_local()
        self.assertNotEqual(revision["import_id"], original["import_id"])
        self.assertEqual(self.load_cached()["import_id"], revision["import_id"])
        for seg, entry in original["archives"].items():
            self.assertTrue((self.cache / SESSION / seg / (entry["sha256"] + ".zip")).exists())

    def test_cli_detects_corrupted_blob_and_refresh_repairs_same_digest(self):
        original = self.load_local()
        cm = self.cache / SESSION / "CM" / (original["archives"]["CM"]["sha256"] + ".zip")
        valid = cm.read_bytes()
        cm.write_bytes(bytes([valid[0] ^ 1]) + valid[1:])
        error = io.StringIO()
        with patch.object(Path, "cwd", return_value=self.root), contextlib.redirect_stderr(error):
            self.assertEqual(cli.main(["bhavcopy", "--from", SESSION, "--to", SESSION]), 1)
        self.assertIn("checksum", error.getvalue())
        responses = [(self.folder / self.files[seg]).read_bytes() for seg in ("CM", "FO")]
        with patch.object(bhavcopy, "_download", side_effect=responses) as fetch:
            repaired = bhavcopy.import_session(self.store, self.cache, SESSION, refresh=True)
        self.assertEqual(repaired["import_id"], original["import_id"])
        self.assertEqual(cm.read_bytes(), valid)
        self.assertEqual(self.load_cached()["import_id"], original["import_id"])
        self.assertEqual(fetch.call_args_list[0].args[0], f"{bhavcopy.HOST}/cm/{self.files['CM']}")

    def test_legacy_migration_requires_a_previously_validated_csv_pair(self):
        original = self.load_local()
        self.write_pair(*fixture_files(SESSION, final_close=105, call_oi=7000))
        revision = self.load_local()
        self.pointer.unlink()
        for seg, source in (("CM", original), ("FO", revision)):
            (self.cache / SESSION / seg / "latest.json").write_text(json.dumps(source["archives"][seg]))
        with self.assertRaisesRegex(ValueError, "previously imported pair"):
            self.load_cached()
        self.assertFalse(self.pointer.exists())
        (self.cache / SESSION / "CM" / "latest.json").write_text(json.dumps(revision["archives"]["CM"]))
        self.assertEqual(self.load_cached()["import_id"], revision["import_id"])
        self.assertEqual(json.loads(self.pointer.read_text()), revision["archives"])

    def test_cache_manifest_schema_and_member_name_checked_without_download(self):
        original = self.load_local()
        name = self.files["CM"]
        with self.assertRaisesRegex(ValueError, "requested session"):
            bhavcopy.csv_from_zip(zip_csv(name.replace("CM", "FO"), "content"), name)
        malformed = original["archives"]
        malformed["CM"]["sha256"] = 123
        self.pointer.write_text(json.dumps(malformed))
        with patch.object(bhavcopy, "_download", side_effect=AssertionError("unexpected network")):
            with self.assertRaisesRegex(ValueError, "Invalid archive cache"):
                self.load_cached()
        self.pointer.write_text("not JSON")
        self.assertEqual(self.load_local()["import_id"], original["import_id"])

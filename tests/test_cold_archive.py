"""Retention must never erase the only recoverable copy of a sampled quote."""
import gzip
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.cold_archive import ArchiveError, ColdArchive
from fo_intelligence.observation_store import ObservationStore
from test_observations import record, START, IDENTITY


class ColdArchiveTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.store = ObservationStore(self.root / 'observations.sqlite3')
        self.archive = self.store.cold_archive

    def rows(self, mode='live'):
        with self.store.connection() as db:
            return db.execute('SELECT * FROM observations WHERE mode=? ORDER BY source_epoch', (mode,)).fetchall()

    def test_roundtrip_partitions_and_restart_preserve_exact_evidence(self):
        self.store.record([record(0, oi=0), record(1, oi=None, scope_id='basket-v1')])
        demo = ObservationStore(self.store.path, mode='demo')
        demo.record([record(0, oi=999)])
        original = self.rows() + self.rows('demo')
        manifests = self.archive.preserve(original)
        self.assertEqual(len(manifests), 2)
        reopened = ColdArchive(self.archive.directory)
        self.assertTrue(reopened.verify()['valid'])
        self.assertEqual(reopened.verify()['rows'], 3)
        target = self.root / 'recovered.sqlite3'
        self.assertEqual(reopened.restore(target, mode='live')['rows'], 2)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT * FROM observations ORDER BY source_epoch').fetchall(), original[:2])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observation_eod').fetchone()[0], 0)
        with self.assertRaises(ArchiveError):
            reopened.restore(target)

    def test_repeated_write_is_idempotent_and_corrupt_existing_file_is_not_replaced(self):
        self.store.record([record()])
        first = self.archive.preserve(self.rows())
        self.assertEqual(first, self.archive.preserve(self.rows()))
        path = self.archive.directory / first[0]['path']
        path.write_bytes(b'broken')
        with self.assertRaises(ArchiveError):
            self.archive.preserve(self.rows())
        self.assertEqual(path.read_bytes(), b'broken')
        self.assertFalse(self.archive.catalog()['valid'])
        with self.assertRaises(ArchiveError):
            self.archive.restore(self.root / 'failed.sqlite3')
        self.assertFalse((self.root / 'failed.sqlite3').exists())

    def test_truncated_gzip_and_valid_gzip_changed_content_are_detected(self):
        self.store.record([record()])
        manifest = self.archive.preserve(self.rows())[0]
        path = self.archive.directory / manifest['path']
        good = path.read_bytes()
        path.write_bytes(good[:-5])
        with self.assertRaises(ArchiveError):
            list(self.archive.iter_rows(path))
        path.write_bytes(gzip.compress(gzip.decompress(good).replace(b'1000', b'2000')))
        with self.assertRaises(ArchiveError):
            self.archive.verify_file(path)

    def test_failed_publication_cleans_temp_and_retains_source(self):
        self.store.record([record()])
        with patch('fo_intelligence.cold_archive._publish_new', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.archive.preserve(self.rows())
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(list(self.archive.directory.rglob('*.tmp')), [])
        self.assertEqual(list(self.archive.directory.rglob('*.jsonl.gz')), [])

    def test_paths_cannot_escape_archive(self):
        for value in ('../outside.jsonl.gz', 'live/not-a-date/' + 'a'*64 + '.jsonl.gz', 'unknown/2026-11-06/'+'a'*64+'.jsonl.gz'):
            with self.assertRaises(ArchiveError):
                self.archive.verify_file(value)

    def test_overlapping_snapshots_restore_newest_same_minute(self):
        self.store.record([record()])
        old = self.rows()[0]
        self.archive.preserve([old])
        stamp = START + timedelta(seconds=30)
        self.store.record([record(price=110, exchange_time=stamp.isoformat(), received_at=stamp.isoformat())])
        newer = self.rows()[0]
        self.archive.preserve([newer])
        target = self.root / 'newest.sqlite3'
        self.assertEqual(self.archive.restore(target)['rows'], 1)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT * FROM observations').fetchone(), newer)

    def test_conflicting_older_version_is_rejected_even_after_newer_sample(self):
        self.store.record([record()])
        old = self.rows()[0]
        body = json.loads(old[6]); body['price'] = 999
        conflict = (*old[:6], json.dumps(body))
        stamp = START + timedelta(seconds=30)
        self.store.record([record(exchange_time=stamp.isoformat(), received_at=stamp.isoformat())])
        newer = self.rows()[0]
        manifests = [self.archive.preserve([row])[0] for row in (old, newer, conflict)]
        target = self.root / 'conflict.sqlite3'
        with patch.object(self.archive, 'catalog', return_value={'files':manifests,'valid':True}):
            with self.assertRaises(ArchiveError):
                self.archive.restore(target)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.root.glob('.restore-*')), [])

    def test_missing_manifested_chunk_fails_inventory_verify_and_restore(self):
        self.store.record([record()])
        chunk = self.archive.preserve(self.rows())[0]
        self.assertEqual(self.archive.inventory('live')['completeness'], 'expected_files_present')
        (self.archive.directory / chunk['path']).unlink()
        inventory = self.archive.inventory('live')
        self.assertFalse(inventory['valid'])
        self.assertEqual(inventory['completeness'], 'incomplete')
        self.assertEqual(inventory['files'][0]['rows'], 1)
        self.assertFalse(inventory['files'][0]['exists'])
        self.assertEqual(inventory['errors'][0]['error'], 'missing_chunk')
        self.assertFalse(self.archive.verify('live')['valid'])
        with self.assertRaises(ArchiveError):
            self.archive.restore(self.root / 'missing.sqlite3', 'live')

    def test_manifest_publication_is_deterministic_and_never_replaces_corruption(self):
        self.store.record([record()])
        chunks = self.archive.preserve(self.rows())
        before = self.archive.inventory('live')['manifests']
        self.assertEqual(len(before), 1)
        self.assertEqual(chunks, self.archive.preserve(self.rows()))
        self.assertEqual(before, self.archive.inventory('live')['manifests'])
        manifest = self.archive.directory / before[0]['path']
        manifest.write_bytes(b'corrupt manifest')
        with self.assertRaises(ArchiveError):
            self.archive.preserve(self.rows())
        self.assertEqual(manifest.read_bytes(), b'corrupt manifest')
        self.assertFalse(self.archive.inventory('live')['valid'])
        self.assertTrue(self.archive.inventory('demo')['valid'])
        self.assertEqual(self.archive.inventory('live')['errors'][0]['session'], None)

    def test_legacy_files_remain_explicitly_inventory_only_without_gzip_read(self):
        self.store.record([record()])
        self.archive._preserve_group('live', START.date().isoformat(), self.rows())
        with patch.object(self.archive, '_read', side_effect=AssertionError('inventory must be cheap')):
            inventory = self.archive.inventory('live')
        self.assertTrue(inventory['valid'])
        self.assertEqual(inventory['completeness'], 'inventory_only')
        self.assertIsNone(inventory['files'][0]['rows'])
        self.assertFalse(inventory['files'][0]['manifested'])
        self.assertEqual(self.archive.restore(self.root / 'legacy.sqlite3', 'live')['rows'], 1)

    def test_selected_session_filters_unrelated_missing_chunk(self):
        self.store.record([record()])
        first = self.rows()[0]
        later = START + timedelta(days=1)
        self.store.record([record(exchange_time=later.isoformat(), received_at=later.isoformat())])
        chunks = self.archive.preserve(self.rows())
        for chunk in chunks:
            if chunk['session'] == first[2]:
                (self.archive.directory / chunk['path']).unlink()
        self.assertFalse(self.archive.inventory('live')['valid'])
        selected = self.archive.inventory('live', later.date().isoformat())
        self.assertTrue(selected['valid'])
        self.assertEqual(len(selected['files']), 1)
        self.assertEqual(selected['files'][0]['session'], later.date().isoformat())

    def test_self_hashed_malformed_manifest_does_not_escape_or_change_count(self):
        self.store.record([record()])
        self.archive.preserve(self.rows())
        saved = self.archive.inventory('live')['manifests'][0]
        original = json.loads((self.archive.directory / saved['path']).read_text())
        for field, value in [('path', '../outside.jsonl.gz'), ('rows', 2), ('mode', 'demo')]:
            body = json.loads(json.dumps(original))
            body['files'][0][field] = value
            data = (json.dumps(body, allow_nan=False, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
            path = self.archive.directory / 'manifests/live' / (hashlib.sha256(data).hexdigest() + '.json')
            path.write_bytes(data)
            try:
                self.assertFalse(self.archive.inventory('live')['valid'])
                with self.assertRaises(ArchiveError):
                    self.archive.restore(self.root / 'invalid.sqlite3', 'live')
            finally:
                path.unlink()


class RetentionProtectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = ObservationStore(self.root / 'observations.sqlite3', max_rows=2, retention_days=1)

    def count(self, mode='live'):
        with self.store.connection() as db:
            return db.execute('SELECT COUNT(*) FROM observations WHERE mode=?', (mode,)).fetchone()[0]

    def test_row_limit_archives_before_delete_and_records_receipt(self):
        self.store.record([record(i) for i in range(4)])
        self.assertEqual(self.count(), 2)
        archive = self.store.cold_archive.catalog('live')
        self.assertEqual(archive['rows'], 2)
        self.assertEqual(json.loads(next(self.store.cold_archive.iter_rows(archive['files'][0]['path']))[6])['price'],100)
        self.assertFalse(self.store.cold_status['retention_blocked'])
        restored = ObservationStore(self.store.path, max_rows=2)
        self.assertEqual(restored.cold_status['last_rows'],2)
        self.assertIsNotNone(restored.cold_status['last_verified_at'])

    def test_failure_commits_new_samples_without_deletion_then_recovers(self):
        with patch.object(self.store.cold_archive, 'preserve', side_effect=OSError('disk full')):
            self.assertEqual(self.store.record([record(i) for i in range(4)]),4)
        self.assertEqual(self.count(),4)
        self.assertTrue(self.store.cold_status['retention_blocked'])
        self.assertEqual(self.store.history(IDENTITY)[-1]['price'],103)
        self.store.record([record(4)])
        self.assertEqual(self.count(),2)
        self.assertEqual(self.store.cold_archive.catalog()['rows'],3)
        self.assertFalse(self.store.cold_status['retention_blocked'])

    def test_age_retention_is_mode_isolated(self):
        demo = ObservationStore(self.store.path, mode='demo')
        demo.record([record()])
        self.store.record([record()])
        later = START + timedelta(days=2)
        self.store.record([record(exchange_time=later.isoformat(),received_at=later.isoformat())])
        self.assertEqual(self.count(),1)
        self.assertEqual(self.count('demo'),1)
        catalog = self.store.cold_archive.catalog()
        self.assertEqual(catalog['rows'],1)
        self.assertEqual(catalog['files'][0]['mode'],'live')

    def test_rollback_leaves_verified_file_and_retry_does_not_duplicate(self):
        self.store.record([record(i) for i in range(2)])
        with self.store.connection() as db:
            db.execute("""CREATE TRIGGER refuse_delete BEFORE DELETE ON observations
                BEGIN SELECT RAISE(ABORT,'injected rollback'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record([record(2)])
        self.assertEqual(self.count(),2)
        self.assertEqual(self.store.cold_archive.catalog()['rows'],1)
        with self.store.connection() as db:
            db.execute('DROP TRIGGER refuse_delete')
        self.store.record([record(2)])
        self.assertEqual(self.count(),2)
        self.assertEqual(self.store.cold_archive.catalog()['rows'],1)

    def test_manifest_failure_keeps_rows_even_after_chunk_was_saved(self):
        with patch.object(self.store.cold_archive, 'write_manifest', side_effect=OSError('manifest disk failure')):
            self.store.record([record(i) for i in range(4)])
        self.assertEqual(self.count(), 4)
        self.assertTrue(self.store.cold_status['retention_blocked'])
        self.assertEqual(self.store.cold_archive.inventory()['completeness'], 'inventory_only')
        self.store.record([record(4)])
        self.assertEqual(self.count(), 2)
        self.assertFalse(self.store.cold_status['retention_blocked'])
        # The failed attempt's smaller valid chunk remains a legacy orphan;
        # overlapping recovery still contains the complete three removed rows.
        self.assertEqual(self.store.cold_archive.restore(self.root / 'retry.sqlite3')['rows'], 3)


if __name__ == '__main__':
    unittest.main()

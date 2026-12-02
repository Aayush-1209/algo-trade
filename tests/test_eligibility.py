import csv
import io
import tempfile
import unittest
from pathlib import Path

from fo_intelligence.eod import COVERAGE_VERSION, VERSION, scan_imports
from fo_intelligence.eligibility import contract_exit
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import previous_sessions
from test_eod import csv_text, fixture_files


class EligibilityTests(unittest.TestCase):
    def populate(self, *, extra=False, contradictory=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = ResearchStore(Path(temp.name)/'research.sqlite3')
        for day in previous_sessions('2026-11-23', 20)+['2026-11-23']:
            cm, fo = fixture_files(day, expiry='2026-12-28')
            cash = list(csv.DictReader(io.StringIO(cm)))
            # This fixture's original signal date falls inside our prior history.
            # Keep a consistent cash reference throughout this distinct window.
            for row in cash:
                row.update(ClsPric=100, PrvsClsgPric=100, HghPric=101)
            derivatives = list(csv.DictReader(io.StringIO(fo)))
            names = ['IEX','IREDA'] + (['UNKNOWN'] if extra else [])
            all_cash = cash + [dict(row,TckrSymb=name) for name in names for row in cash]
            all_fo = derivatives + [dict(row,TckrSymb=name,XpryDt='2026-12-28' if contradictory and name=='IEX' else '2026-11-23')
                                    for name in names for row in derivatives]
            store.import_eod(csv_text(all_cash),csv_text(all_fo),day)
        return store

    def test_notice_is_point_in_time_and_bounded(self):
        self.assertIsNone(contract_exit('IEX','2026-11-20','2026-11-23'))
        self.assertIsNone(contract_exit('IEX','2026-09-22','2026-11-25'))
        self.assertIsNone(contract_exit('UNKNOWN','2026-11-23','2026-11-25'))
        self.assertIsNone(contract_exit('IEX','2027-01-04','2027-01-05'))
        self.assertEqual(contract_exit('IEX','2026-11-23','2026-11-25')['circular'],'NSE/FAOP/76497')

    def test_verified_exits_no_longer_block_but_old_replay_is_unchanged(self):
        store = self.populate()
        old = store._save(scan_imports(store._inputs('2026-11-23'),'2026-11-23',strategy_version=COVERAGE_VERSION),'eod_runs')
        self.assertEqual(old['missing_symbols'],['IEX','IREDA'])
        self.assertFalse(old['publication_eligible'])
        current = store.scan_eod('2026-11-23')
        self.assertEqual(current['strategy_version'],VERSION)
        self.assertTrue(current['publication_eligible'])
        self.assertEqual(current['missing_symbols'],[])
        self.assertEqual([r['symbol'] for r in current['input_dataset']['coverage']['known_contract_exits']],['IEX','IREDA'])
        self.assertEqual(store.replay_eod(old['id']),{k:v for k,v in old.items() if k not in {'id','created_at'}})
        self.assertEqual(store.replay_eod(current['id'])['input_hash'],current['input_hash'])

    def test_unknown_missing_future_still_blocks_publication(self):
        result = self.populate(extra=True).scan_eod('2026-11-23')
        self.assertFalse(result['publication_eligible'])
        self.assertEqual(result['missing_symbols'],['UNKNOWN'])

    def test_conflicting_reported_future_is_not_silently_discarded(self):
        result = self.populate(contradictory=True).scan_eod('2026-11-23')
        self.assertFalse(result['publication_eligible'])
        self.assertEqual(result['missing_symbols'],['IEX'])

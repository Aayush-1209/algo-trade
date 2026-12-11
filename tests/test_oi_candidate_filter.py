import copy
import unittest
from datetime import datetime, date, timedelta
from types import SimpleNamespace as NS

from fo_intelligence.feed import IST
from fo_intelligence.oi_candidate_filter import screen_candidates


class CandidateFilterTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,11,10,0,tzinfo=IST)
        self.row = dict(symbol='TEST',expiry='2026-12-29',status='provisional',
                        cash_turnover_unit='INR',mean_cash_turnover_inr=100_000_000,history_count=20)
        self.report = dict(target_session='2026-12-11',results=[self.row])
        self.universe = NS(contracts=[NS(token=i, underlying='TEST', kind=k, expiry=date(2026,12,29))
                                     for i,k in ((1,'CE'),(2,'PE'),(3,'CE'),(4,'FUT'))])
        self.quotes = {i:dict(quality='fresh', oi=oi, exchange_time=self.now.isoformat())
                       for i,oi in ((1,600000),(2,400001),(4,99_000_000))}

    def screen(self):
        return screen_candidates(self.report,self.universe,self.quotes,self.now)['TEST']

    def test_partial_lower_bound_passes_without_claiming_full_expiry(self):
        r=self.screen()
        self.assertEqual(r['status'],'passed')
        self.assertEqual(r['observed_combined_oi'],1000001)
        self.assertIsNone(r['total_expiry_oi'])
        self.assertEqual(r['expected_contracts'],3)
        self.assertEqual(self.row['status'],'provisional')

    def test_exact_million_and_missing_rows_do_not_pass(self):
        self.quotes[2]['oi']=400000
        self.assertEqual(self.screen()['status'],'not_passed')
        self.quotes.pop(2)
        self.assertEqual(self.screen()['status'],'not_passed')

    def test_other_expiry_futures_stale_or_bad_values_cannot_fill_threshold(self):
        for bad in (True,float('nan'),-1,None):
            self.quotes[2]['oi']=bad
            self.assertEqual(self.screen()['status'],'not_passed')
        self.quotes[2]['oi']=400001
        self.quotes[2]['exchange_time']=(self.now-timedelta(seconds=61)).isoformat()
        self.assertEqual(self.screen()['status'],'not_passed')
        self.quotes[2]['exchange_time']=self.now.isoformat()
        self.universe.contracts[1].expiry=date(2027,1,25)
        self.assertEqual(self.screen()['status'],'not_passed')

    def test_cash_liquidity_history_and_units_are_required(self):
        original=copy.deepcopy(self.row)
        for field,value in [('history_count',19),('cash_turnover_unit','unknown'),('mean_cash_turnover_inr',99_999_999)]:
            self.row.update(original)
            self.row[field]=value
            self.assertEqual(self.screen()['status'],'not_passed')

    def test_wrong_session_and_future_quotes_do_not_qualify(self):
        self.quotes[2]['exchange_time']=(self.now+timedelta(seconds=1)).isoformat()
        self.assertEqual(self.screen()['status'],'not_passed')
        self.report['target_session']='2026-12-10'
        self.assertEqual(screen_candidates(self.report,self.universe,self.quotes,self.now),{})

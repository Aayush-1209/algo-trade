import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from fo_intelligence.feed import IST
from fo_intelligence.forward_paths import ForwardPaths
from fo_intelligence.level_research import LevelResearch, CONFIG, _quote
from fo_intelligence.observation_store import ObservationStore
from fo_intelligence.runtime import Runtime
from fo_intelligence.server import ORIGIN, create_app


class LevelSequenceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=ObservationStore(self.root/'observations.sqlite3')
        self.cash_paths=ForwardPaths(self.root)
        self.path=self.root/'level_research.sqlite3'
        self.tracker=LevelResearch(self.store,self.path)
        self.start=datetime(2026,12,2,10,0,45,tzinfo=IST)
        self.contracts=[SimpleNamespace(strike=k,kind=side,identity=f'NFO:TESTCO:2026-12-29:{side}:{k:g}')
                        for k in (99,100,100.5) for side in ('CE','PE')]

    def now(self, minute):
        return (self.start+timedelta(minutes=minute+1)).replace(second=5)

    def record(self,minute,price,*,oi=2000,continuity='one',lot=1,missing=None,later=False):
        stamp=self.start+timedelta(minutes=minute)
        shared=dict(symbol='TESTCO',mode='live',quality='fresh',received_at=stamp+timedelta(seconds=1),
                    exchange_time=stamp,continuity_id=continuity,lot_size=lot)
        rows=[dict(shared,identity='NSE:TESTCO:EQ',kind='EQ',price=price,strike=0,lot_size=1)]
        for c in self.contracts:
            value=oi if c.strike==100 else 500
            if later and c.strike==100.5:value=9000
            rows.append(dict(shared,identity=c.identity,kind=c.kind,strike=c.strike,expiry='2026-12-29',price=2,oi=value))
        self.store.record([r for r in rows if r['identity']!=missing])
        self.cash_paths.capture([r for r in rows if r['identity']!=missing])
        return rows

    def step(self,minute,price,**kwargs):
        self.record(minute,price,**kwargs)
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':kwargs.get('continuity','one')},self.now(minute))

    def rows(self,minute,tracker=None,**kwargs):
        return (tracker or self.tracker).report('2026-12-02',now=self.now(minute),connected=True,**kwargs)['rows']

    def ce(self,minute):
        return next(r for r in self.rows(minute) if r['side']=='CE' and r['family']=='oi_concentration')

    def test_frozen_level_survives_new_oi_leader_and_reaction_is_sequential(self):
        for m,p in enumerate((99.5,99.7,99.9,99.8,99.6)):
            self.step(m,p,oi=2000+m,later=m>0)
            self.assertEqual(self.ce(m)['level'],100)
        item=self.ce(4)
        self.assertEqual(item['latest']['stage'],'reaction')
        self.assertFalse(item['live'])
        detail=self.tracker.report('2026-12-02',now=self.now(4),episode_id=item['id'])['rows'][0]
        self.assertEqual([s['stage'] for s in detail['history']],['watching','approaching','in_zone','in_zone','reaction'])
        self.assertEqual(detail['definition']['baseline_option']['oi'],2000)

    def test_bullish_put_bounce_is_symmetric(self):
        for m,p in enumerate((100.5,100.3,100.1,100.2,100.4)):self.step(m,p)
        row=next(r for r in self.rows(4) if r['side']=='PE' and r['level']==100)
        self.assertEqual(row['latest']['stage'],'reaction')
        self.assertEqual(row['direction'],'bullish')

    def test_decline_without_observed_approach_is_not_a_rejection(self):
        for m,p in enumerate((99.9,99.7,99.6)):self.step(m,p)
        self.assertEqual(self.ce(2)['latest']['stage'],'watching')
        self.assertFalse(self.ce(2)['latest']['zone_seen'])

    def test_cross_through_zone_is_not_a_short_reaction(self):
        for m,p in enumerate((99.5,100.2,100.3)):self.step(m,p)
        self.assertEqual(self.ce(2)['latest']['stage'],'crossed')

    def test_one_move_away_requires_second_confirmation(self):
        for m,p in enumerate((99.5,99.9,99.7,99.85)):self.step(m,p)
        self.assertEqual(self.ce(3)['latest']['stage'],'in_zone')
        self.assertEqual(self.ce(3)['latest']['away_count'],0)

    def test_gap_reconnect_lot_and_basket_interrupt_instead_of_fill(self):
        cases=('gap','continuity','lot','basket','missing')
        for case in cases:
            with self.subTest(case=case):
                self.setUp()
                self.step(0,99.5)
                minute=2 if case=='gap' else 1
                kwargs={'continuity':'two'} if case=='continuity' else {'lot':2} if case=='lot' else {}
                if case=='missing':kwargs['missing']='NFO:TESTCO:2026-12-29:CE:100'
                self.record(minute,99.9,**kwargs)
                basket=self.contracts[:-1] if case=='basket' else self.contracts
                self.tracker.evaluate({'TESTCO':basket},{'TESTCO':kwargs.get('continuity','one')},self.now(minute))
                row=self.ce(minute)
                self.assertEqual(row['latest']['stage'],'interrupted')
                self.assertIsNone(row['latest']['cash'])
                self.assertFalse(row['latest']['oi_windows']['5']['available'])

    def test_cumulative_windows_allow_small_steps_and_zero_delta(self):
        for m in range(16):self.record(m,99.5,oi=2000+10*m)
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(15))
        windows=self.ce(15)['latest']['oi_windows']
        for n in (5,10,15):
            self.assertTrue(windows[str(n)]['available'])
            self.assertEqual(windows[str(n)]['change'],10*n)
            self.assertEqual(windows[str(n)]['elapsed_seconds'],60*n)
        self.setUp()
        for m in range(6):self.record(m,99.5)
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(5))
        self.assertEqual(self.ce(5)['latest']['oi_windows']['5']['change_pct'],0)
        self.assertFalse(self.ce(5)['latest']['oi_windows']['10']['available'])

    def test_window_cannot_bridge_an_unobserved_minute(self):
        for m in (0,1,3,4,5):self.record(m,99.5)
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(5))
        self.assertFalse(self.ce(5)['latest']['oi_windows']['5']['available'])

    def test_future_receipt_unfinished_wrong_mode_and_invalid_timestamp_are_rejected(self):
        raw=self.record(0,99.5)[0]
        raw={**raw,'exchange_time':raw['exchange_time'].isoformat(),'received_at':raw['received_at'].isoformat()}
        self.assertIsNotNone(_quote(raw,'live',self.now(0)))
        for changes in ({'received_at':self.now(1).isoformat()},{'mode':'demo'}, {'quality':'stale'},
                        {'price':float('nan')},{'exchange_time':'bad'},{'continuity_id':None}):
            self.assertIsNone(_quote({**raw,**changes},'live',self.now(0)))
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.start)
        self.assertEqual(self.rows(0),[])

    def test_cash_range_control_does_not_require_options_or_oi(self):
        for m in range(11):self.record(m,100 if m==0 else 99.5)
        self.tracker.evaluate({}, {'TESTCO':'one'},self.now(10))
        rows=self.rows(10)
        self.assertTrue(rows)
        self.assertEqual({r['family'] for r in rows},{'price_only'})
        self.assertEqual(next(r for r in rows if r['side']=='CE')['level'],100)
        self.assertTrue(all(r['latest']['oi_windows']=={} for r in rows))

    def test_zero_oi_is_preserved_but_does_not_select_an_empty_concentration(self):
        self.step(0,99.5,oi=0)
        self.assertFalse(any(r['side']=='CE' and r['level']==100 for r in self.rows(0)))
        self.setUp();self.step(0,99.5);self.step(1,99.7,oi=0)
        self.assertEqual(self.ce(1)['latest']['option']['oi'],0)

    def test_storage_is_idempotent_and_restart_does_not_resume_old_sequence(self):
        self.step(0,99.5)
        original=self.ce(0)
        self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(0))
        self.assertEqual(self.ce(0)['samples'],1)
        restarted=LevelResearch(self.store,self.path)
        old=next(r for r in self.rows(0,tracker=restarted) if r['id']==original['id'])
        self.assertTrue(old['previous_capture']);self.assertFalse(old['live'])
        self.record(1,99.9)
        restarted.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(1))
        new=next(r for r in self.rows(1,tracker=restarted) if r['side']=='CE' and not r['previous_capture'])
        self.assertEqual(new['latest']['stage'],'watching')
        self.assertEqual(next(r for r in self.rows(1,tracker=restarted) if r['id']==original['id'])['samples'],1)

    def test_modes_asof_and_disconnect_never_show_old_observations_as_live(self):
        self.step(0,99.5)
        self.assertTrue(self.ce(0)['live'])
        self.assertFalse(self.tracker.report('2026-12-02',now=self.now(0))['rows'][0]['live'])
        self.assertEqual(self.tracker.report('2026-12-02',now=self.start)['rows'],[])
        demo=LevelResearch(self.store,self.path,mode='demo')
        self.assertEqual(demo.report('2026-12-02',now=self.now(1))['rows'],[])

    def test_expiry_and_cooldown_keep_non_reactions_and_do_not_refreeze_immediately(self):
        for m in range(31):self.step(m,99.5)
        original=self.ce(30)
        self.assertEqual(original['latest']['stage'],'expired')
        self.step(31,99.5)
        self.assertEqual(self.ce(31)['id'],original['id'])

    def test_storage_failure_does_not_advance_memory(self):
        self.record(0,99.5)
        with patch.object(self.tracker,'_save',side_effect=sqlite3.OperationalError('locked')):
            self.tracker.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(0))
        self.assertEqual(self.tracker.active,{})
        self.assertIsNone(self.tracker.last_minute)
        self.assertIn('unavailable',self.tracker.status)

    def test_forward_cash_starts_after_reaction_and_gaps_remain_partial(self):
        for m,p in enumerate((99.5,99.7,99.9,99.8,99.6)):self.step(m,p)
        identity=self.ce(4)['id']
        for m in range(5,37):self.record(m,99.6-.01*m)
        row=next(r for r in self.rows(36) if r['id']==identity)
        outcome=row['forward']
        self.assertEqual(outcome['path']['baseline_price'],99.55)
        self.assertEqual(outcome['horizons']['5']['status'],'observed')
        self.assertAlmostEqual(outcome['horizons']['5']['directional_pct'],100*(1-99.5/99.55))
        with closing(sqlite3.connect(self.cash_paths.path)) as db, db:
            db.execute('DELETE FROM cash_minutes WHERE minute=?',(int((self.start+timedelta(minutes=8)).timestamp()//60),))
        row=next(r for r in self.rows(36) if r['id']==identity)
        self.assertEqual(row['forward']['horizons']['5']['status'],'partial')
        self.assertEqual(row['latest']['stage'],'reaction')

    def test_last_regular_minute_is_saved_without_starting_post_close_sequences(self):
        self.start=self.start.replace(hour=15,minute=28)
        self.step(0,99.5)
        self.step(1,99.5)
        row=self.ce(1)
        self.assertEqual(row['samples'],2)
        self.assertEqual(row['latest']['stage'],'expired')
        self.assertIn('session ended',row['latest']['reason'])
        self.assertEqual(self.tracker.active,{})
        fresh=LevelResearch(self.store,self.root/'another.sqlite3')
        fresh.evaluate({'TESTCO':self.contracts},{'TESTCO':'one'},self.now(1))
        self.assertEqual(fresh.report('2026-12-02',now=self.now(1))['rows'],[])


class LevelApiTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.runtime=Runtime(self.root)
        self.client=TestClient(create_app(self.root,runtime=self.runtime),base_url=ORIGIN)
        self.addCleanup(self.client.close)

    def test_feature_readonly_empty_history_validation_and_assets(self):
        self.assertTrue(self.client.get('/api/bootstrap').json()['features']['level_research'])
        self.assertEqual(self.client.get('/api/level-research?session=2026-12-02').json()['rows'],[])
        for query in ('session=invalid','symbol=%3Cscript%3E','episode=bad','family=bad'):
            self.assertEqual(self.client.get('/api/level-research?'+query).status_code,400)
        self.assertEqual(self.client.get('/assets/level-research.js').status_code,200)
        self.assertFalse(self.runtime.level_research.path.exists())

    def test_optional_tracker_failure_cannot_stop_original_recorder(self):
        with patch.object(self.runtime.level_research,'evaluate',side_effect=RuntimeError('test')):
            self.runtime.capture_observations()
        self.assertEqual(self.runtime.level_research.status,'Research tracker unavailable')
        self.assertIn('last_capture',self.runtime.archive_status)

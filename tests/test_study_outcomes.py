import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from sentiscope.analysis.outcomes import track_outcomes, write_ledger, main


DECISION = '2026-12-18T15:01:00+08:00'  # Friday, after the close
OBSERVED = '2027-02-01T18:00:00+08:00'


def _open_days(start=date(2026, 12, 21), count=24):
    result=[]
    current=start
    while len(result)<count:
        if current.weekday()<5:
            result.append(current.isoformat())
        current+=timedelta(days=1)
    return result


def _market(*, omit_target=(), suspended=(), adj=None, omit_benchmark=(),
            market_type='个股', is_proxy=False):
    days=_open_days()
    calendar=[]
    current=date(2026,12,19)
    final=date.fromisoformat(days[-1])
    while current<=final:
        calendar.append(dict(exchange='SSE',cal_date=current.strftime('%Y%m%d'),
            is_open=int(current.isoformat() in days),fetched_at='2026-12-17T10:00:00+08:00',
            version='cal-v1'))
        current+=timedelta(days=1)
    bars=[]
    benchmark=[]
    factors=[]
    adj=adj or {}
    for index,day in enumerate(days):
        if day not in omit_target and day not in suspended:
            bars.append(dict(target='SH600001',ts_code='600001.SH',api='daily',date=day,
                open=10.0,close=10.0+index,high=20.0,low=5.0,
                fetched_at=f'{day}T16:00:00+08:00',version='daily-v1',
                tradable=True))
        if day not in omit_benchmark:
            benchmark.append(dict(target='000300.SH',ts_code='000300.SH',api='index_daily',
                date=day,open=100.0,close=100.0+index,
                fetched_at=f'{day}T16:00:00+08:00',version='index-v2'))
        factors.append(dict(target='SH600001',ts_code='600001.SH',api='adj_factor',
            date=day,adj_factor=adj.get(day,1.0),fetched_at=f'{day}T16:00:00+08:00',
            version='adj-v3'))
    return dict(symbol='SH600001',ts_code='600001.SH',market=market_type,
        is_proxy=is_proxy,status='ok',calendar=calendar,bars=bars,
        suspensions=list(suspended),
        benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',kind='指数',
                                  bars=benchmark)},
        optional={'adj_factor':factors},sources={'target':'cache','benchmark':'cache'})


def _events(decision=DECISION):
    return [dict(event_id='evt-a',symbol='SH600001',trade_date='2026-12-18',mode='asof',
                 decision_at=decision,eligibility='reviewable',selection='selected')]


def _manifest(mode='asof', decision=DECISION, snapshot='snap-a'):
    return dict(mode=mode,decision_at=decision,snapshot_id=snapshot,
                symbol='SH600001',is_proxy=False,
                latest_complete_trade_date='2026-12-18')


class StudyOutcomesTests(unittest.TestCase):
    def _track(self, market=None, *, observed=OBSERVED, existing=(), revision=False,
               events=None, manifest=None):
        return track_outcomes(events or _events(),market or _market(),
            manifest=manifest or _manifest(),observed_at=observed,existing=existing,
            revision=revision)

    def test_entry_is_first_open_strictly_after_decision_and_horizons_are_trading_sessions(self):
        rows=self._track()
        self.assertEqual([row['horizon'] for row in rows],[1,5,10,20])
        self.assertEqual(rows[0]['entry_at'],'2026-12-21T09:30:00+08:00')
        self.assertEqual(rows[0]['end_at'],'2026-12-21T15:00:00+08:00')
        self.assertEqual(rows[1]['end_at'],'2026-12-25T15:00:00+08:00')
        self.assertEqual(rows[2]['end_at'],'2027-01-01T15:00:00+08:00')

    def test_decision_before_open_can_enter_same_day_but_exact_open_is_strict(self):
        before=self._track(events=_events('2026-12-21T09:29:00+08:00'),
                           manifest=_manifest(decision='2026-12-21T09:29:00+08:00'))
        exact=self._track(events=_events('2026-12-21T09:30:00+08:00'),
                          manifest=_manifest(decision='2026-12-21T09:30:00+08:00'))
        self.assertEqual(before[0]['entry_at'],'2026-12-21T09:30:00+08:00')
        self.assertEqual(exact[0]['entry_at'],'2026-12-22T09:30:00+08:00')

    def test_adjusted_asset_return_benchmark_return_and_difference(self):
        days=_open_days()
        market=_market(adj={days[0]:2.0,days[4]:4.0})
        rows=self._track(market)
        first=rows[0]
        # Adjusted close is close * factor; entry open is open * entry factor.
        self.assertAlmostEqual(first['asset_return'],(10.0*2.0)/(10.0*2.0)-1)
        fifth=rows[1]
        self.assertAlmostEqual(fifth['asset_return'],((14.0*4.0)/(10.0*2.0))-1)
        self.assertAlmostEqual(fifth['market_return'],(104.0/100.0)-1)
        self.assertAlmostEqual(fifth['excess_return'],fifth['asset_return']-fifth['market_return'])
        self.assertEqual(fifth['price_version'],'entry=daily-v1;exit=daily-v1')
        self.assertEqual(fifth['market_version'],'entry=index-v2;exit=index-v2')

    def test_missing_benchmark_keeps_asset_observation_without_excess(self):
        rows=self._track(_market(omit_benchmark=_open_days()))
        self.assertEqual(rows[0]['status'],'observed')
        self.assertIsNotNone(rows[0]['asset_return'])
        self.assertIsNone(rows[0]['market_return'])
        self.assertIsNone(rows[0]['excess_return'])
        self.assertIn('benchmark_missing',rows[0]['reason_codes'])

    def test_horizons_use_calendar_sessions_and_do_not_skip_missing_exit_day(self):
        days=_open_days()
        market=_market(omit_target=(days[4],))
        rows=self._track(market)
        # H=5 points to the fifth open session even when the next day has a bar.
        self.assertEqual(rows[1]['end_at'],f'{days[4]}T15:00:00+08:00')
        self.assertEqual(rows[1]['status'],'unavailable')
        self.assertIn('end_bar_missing',rows[1]['reason_codes'])

    def test_suspension_is_unavailable_and_never_rolls_to_a_later_favorable_date(self):
        days=_open_days()
        market=_market(suspended=(days[0],))
        rows=self._track(market)
        self.assertEqual(rows[0]['status'],'unavailable')
        self.assertIn('entry_suspended',rows[0]['reason_codes'])
        self.assertEqual(rows[0]['entry_at'],f'{days[0]}T09:30:00+08:00')

    def test_future_horizon_suspension_stays_pending_until_that_horizon_matures(self):
        days=_open_days()
        market=_market(suspended=(days[4],))
        early=self._track(market,observed='2026-12-22T16:00:00+08:00')
        self.assertEqual(early[1]['status'],'pending')
        later=self._track(market,observed='2026-12-25T16:00:00+08:00')
        self.assertEqual(later[1]['status'],'unavailable')
        self.assertIn('horizon_suspended',later[1]['reason_codes'])

    def test_missing_entry_or_exit_adjustment_factor_is_unavailable(self):
        days=_open_days()
        market=_market()
        market['optional']['adj_factor']=[row for row in market['optional']['adj_factor']
                                          if row['date']!=days[0]]
        rows=self._track(market)
        self.assertEqual(rows[0]['status'],'unavailable')
        self.assertIn('adj_factor_missing',rows[0]['reason_codes'])

    def test_unmatured_horizons_are_pending_and_later_runs_only_fill_mature_horizons(self):
        market=_market()
        first=self._track(market,observed='2026-12-21T16:30:00+08:00')
        self.assertEqual(first[0]['status'],'observed')
        self.assertTrue(all(row['status']=='pending' for row in first[1:]))
        later=self._track(market,existing=first,observed='2026-12-25T16:30:00+08:00')
        self.assertEqual(later[0],first[0])
        self.assertEqual(later[1]['status'],'observed')
        self.assertEqual([row['status'] for row in later[2:]],['pending','pending'])

    def test_market_rows_fetched_after_observed_at_are_not_used(self):
        rows=self._track(observed='2026-12-21T14:59:00+08:00')
        self.assertEqual(rows[0]['status'],'pending')
        self.assertIsNone(rows[0]['asset_return'])

    def test_nonfinite_return_is_unavailable_instead_of_poisoning_jsonl(self):
        market=_market()
        market['bars'][0]['open']=1e-320
        market['bars'][0]['close']=1e308
        rows=self._track(market)
        self.assertEqual(rows[0]['status'],'unavailable')
        self.assertIn('return_calculation_invalid',rows[0]['reason_codes'])
        self.assertIsNone(rows[0]['asset_return'])

    def test_missing_calendar_day_is_not_skipped_to_a_later_open(self):
        market=_market()
        market['calendar']=[row for row in market['calendar']
                            if row['cal_date']!='20261221']
        rows=self._track(market)
        self.assertTrue(all(row['status']=='pending' for row in rows))
        self.assertTrue(all('entry_calendar_gap' in row['reason_codes'] for row in rows))

    def test_fixture_review_missing_decision_and_index_targets_are_rejected(self):
        for manifest in (_manifest(mode='fixture'),_manifest(mode='review'),
                         _manifest(decision=None)):
            with self.subTest(manifest=manifest),self.assertRaises(ValueError):
                self._track(manifest=manifest)
        with self.assertRaises(ValueError):
            self._track(_market(market_type='指数'))
        with self.assertRaises(ValueError):
            self._track(_market(is_proxy=True))
        fixture_market=_market()
        fixture_market['sources']['target']='fixture_bars'
        with self.assertRaises(ValueError):
            self._track(fixture_market)
        for event in (_events()[0] | {'mode':'review'},
                      _events()[0] | {'decision_at':None},
                      _events()[0] | {'decision_at':'2026-12-19T15:01:00+08:00'}):
            with self.subTest(event=event),self.assertRaises(ValueError):
                self._track(events=[event])

    def test_only_latest_complete_reviewable_selected_asof_event_is_registered(self):
        valid=_events()[0]
        blocked=dict(valid,event_id='evt-blocked',eligibility='blocked',
                     selection='not_selected')
        stale=dict(valid,event_id='evt-stale',trade_date='2026-12-17')
        rows=self._track(events=[valid,blocked,stale])
        self.assertEqual({row['event_id'] for row in rows},{'evt-a'})

    def test_same_snapshot_and_horizon_is_idempotent_and_revision_is_appended(self):
        original=self._track()
        repeated=self._track(existing=original)
        self.assertEqual(repeated,original)
        changed_market=_market()
        changed_market['bars'][0]['open']=11.0
        revised=self._track(changed_market,existing=original,revision=True)
        self.assertEqual(len(revised),8)
        first_versions=[row for row in revised if row['horizon']==1]
        self.assertEqual([row['revision'] for row in first_versions],[1,2])
        self.assertEqual([row['snapshot_id'] for row in first_versions],['snap-a','snap-a'])

    def test_records_include_audit_fields_and_ledger_is_atomic_separate_artifact(self):
        records=self._track()
        required={'event_id','snapshot_id','decision_at','entry_at','horizon','end_at',
            'observed_at','entry_open','exit_close','asset_return','market_return',
            'excess_return','price_version','market_version','status','reason_codes',
            'revision','source_fields'}
        self.assertTrue(required<=set(records[0]))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'outcomes.jsonl'
            write_ledger(path,records)
            original=path.read_text('utf8')
            self.assertEqual(len(original.splitlines()),4)
            write_ledger(path,records)
            self.assertEqual(path.read_text('utf8'),original)
            changed=_market()
            changed['bars'][0]['open']=11.0
            revised=self._track(changed,existing=records,revision=True)
            write_ledger(path,revised)
            self.assertEqual(len(path.read_text('utf8').splitlines()),8)

    def test_cli_writes_outcome_ledger_without_mutating_frozen_study_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            study=root/'study'
            study.mkdir()
            (study/'manifest.json').write_text(json.dumps(_manifest()),'utf8')
            (study/'events.jsonl').write_text(json.dumps(_events()[0])+'\n','utf8')
            market_path=root/'market.json'
            market_path.write_text(json.dumps(_market()),'utf8')
            manifest_before=(study/'manifest.json').read_bytes()
            events_before=(study/'events.jsonl').read_bytes()
            ledger=root/'outcomes.jsonl'
            result=main(['--study',str(study),'--market',str(market_path),
                         '--ledger',str(ledger),'--observed-at',OBSERVED])
            self.assertEqual(result,0)
            self.assertTrue(ledger.is_file())
            self.assertEqual((study/'manifest.json').read_bytes(),manifest_before)
            self.assertEqual((study/'events.jsonl').read_bytes(),events_before)


if __name__=='__main__':
    unittest.main()

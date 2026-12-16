"""Deterministic joins and seven first-version market event rules."""
import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

from sentiscope.analysis.events import detect_events, join_market
from sentiscope.analysis.study import StudyConfig, build_study
from sentiscope.analysis.sentiment import label_hash, payload
from sentiscope.messages import digest


def cycle(day, *, S=0, scored=10, pct=0, total=10, E_n=0, E=None, B_n=0, B=None,
          mode='review'):
    current=date.fromisoformat(day)
    previous=current-timedelta(days=1)
    return dict(symbol='SH601318',mode=mode,kind='cycle',trade_date=day,
                window_id=f'cycle:{day}',start=f'{previous.isoformat()}T15:00:00+08:00',
                end=f'{day}T15:00:00+08:00',is_complete=True,coverage_status='complete',
                quality_flags=[],total=total,positive=round((S+1)*scored/2),
                negative=scored-round((S+1)*scored/2),neutral=0,scored=scored,
                S=S,E_n=E_n,E=E,B_n=B_n,B=B,pct_chg=pct,gap_pct=None,
                intraday_pct=None,authors=0,keyed=0,key_coverage=0,profile_scored=0,
                S_combined=None)


class StudyEvents(unittest.TestCase):
    def test_market_join_is_scoped_to_symbol_role_and_cycle(self):
        window=cycle('2026-12-11',S=.2,pct=1.2)
        child=dict(window,kind='hour',window_id='hour:1',start='2026-12-11T09:30:00+08:00',
                   end='2026-12-11T10:30:00+08:00')
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',status='ok',
            calendar=[{'cal_date':'20261211','pretrade_date':'20261210','is_open':1}],
            bars=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                       open=99,high=102,low=98,close=101,pre_close=100,pct_chg=1,
                       vol=120,amount=1000,fetched_at='2026-12-11T18:00:00+08:00')],
            history=[dict(date='2026-12-10',pct_chg=-1,vol=100)],
            benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',bars=[
                dict(target='000300.SH',ts_code='000300.SH',date='2026-12-11',pct_chg=.5)])})
        joined=join_market([window,child],market)
        self.assertAlmostEqual(joined[0]['gap_pct'],-1.0)
        self.assertAlmostEqual(joined[0]['intraday_pct'],100*(101/99-1))
        self.assertEqual(joined[0]['market_pct'],.5)
        self.assertEqual(joined[0]['excess_market_pp'],.5)
        self.assertIsNone(joined[1]['pct_chg'])
        self.assertIsNone(joined[1]['open'])

    def test_calendar_previous_trade_gap_is_not_filled_from_an_older_price_bar(self):
        current=cycle('2026-12-11',S=0,pct=1)
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',status='missing_target',
            calendar=[dict(cal_date='20261209',is_open=1),
                      dict(cal_date='20261210',is_open=1),
                      dict(cal_date='20261211',is_open=1,pretrade_date='20261210')],
            bars=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-09',
                       open=98,high=99,low=97,close=98,pre_close=100,pct_chg=-2),
                  dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                       open=99,high=102,low=98,close=101,pre_close=99,pct_chg=1)],
            benchmarks={})
        joined=join_market([current],market)[0]
        self.assertIsNone(joined['previous_pct_chg'])
        self.assertEqual(joined['previous_pct_status'],'missing_calendar_pretrade_bar')
        prior=cycle('2026-12-09',S=0,pct=-2)
        pre=dict(current,kind='pre',window_id='pre:2026-12-11',trade_date='2026-12-11',
                 E=.5,E_n=6,total=5)
        joined.update(gap_pct=-.5,intraday_pct=1.2)
        self.assertFalse(any('pre_recovery' in event['rules']
                             for event in detect_events([prior,pre,joined])))

    def test_partial_global_market_coverage_does_not_block_complete_event_day(self):
        current=cycle('2026-12-11',S=.5,pct=1,total=10)
        current.update(authors=6,keyed=6,key_coverage=1,profile_scored=10)
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',
            status='missing_target',source_status='cache_only',
            coverage={'target':{'expected':2,'observed':1,'ratio':.5,'complete':False}},
            calendar=[dict(cal_date='20261210',is_open=1),
                      dict(cal_date='20261211',is_open=1,pretrade_date='20261210')],
            bars=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                       open=99,high=102,low=98,close=101,pre_close=100,pct_chg=1,
                       fetched_at='2026-12-11T18:00:00+08:00')],history=[],
            benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',bars=[
                dict(target='000300.SH',ts_code='000300.SH',date='2026-12-11',pct_chg=.5)])})
        joined=join_market([current],market)[0]
        event=detect_events([joined],config=StudyConfig(s_min=10,authors_min=5,
            author_coverage_min=.8))[0]
        self.assertEqual(joined['market_event_status'],'complete')
        self.assertEqual(joined['market_source_status'],'cache_only')
        self.assertEqual(event['eligibility'],'reviewable')

    def test_missing_event_day_market_data_is_blocked_individually(self):
        current=cycle('2026-12-11',S=.5,pct=1,total=10)
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',
            status='missing_target',calendar=[],bars=[],history=[],benchmarks={})
        joined=join_market([current],market)[0]
        self.assertEqual(joined['market_event_status'],'missing_calendar_date')
        self.assertIsNone(joined['pct_chg'])

    def test_missing_calendar_block_is_not_downgraded_when_sentiment_is_absent(self):
        current=cycle('2026-12-11',S=0,pct=1,E_n=5,E=.5,B_n=5,B=-.5)
        current.update(S=None,scored=0)
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',
            status='missing_calendar',calendar=[],history=[],
            bars=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                open=99,high=102,low=98,close=101,pre_close=100,pct_chg=1)],
            benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',bars=[
                dict(target='000300.SH',ts_code='000300.SH',date='2026-12-11',pct_chg=.5)])})
        joined=join_market([current],market)[0]
        event=detect_events([joined],config=StudyConfig(s_min=10,e_min=5,b_min=5))[0]
        self.assertEqual(event['eligibility'],'blocked')
        self.assertIn('missing_calendar',event['reason_codes'])

    def test_all_seven_rules_trigger_on_inclusive_thresholds(self):
        config=StudyConfig(s_min=10,e_min=5,b_min=5)
        rows=[
            cycle('2026-12-01',S=.30,pct=1,total=10),
            cycle('2026-12-02',S=-.30,pct=-1,total=10),
            cycle('2026-12-03',S=.5,pct=-1,total=10),
            cycle('2026-12-04',S=-.5,pct=1,total=10),
            cycle('2026-12-05',S=0,pct=0,total=10,E_n=5,E=.3,B_n=5,B=-.3),
        ]
        for i in range(10):
            rows.append(cycle((date(2026,12,6)+timedelta(days=i)).isoformat(),
                              S=0,pct=0,total=5))
        rows.append(cycle('2026-12-16',S=0,pct=0,total=20))
        recovery=cycle('2026-12-17',S=0,pct=1,total=10)
        recovery.update(gap_pct=-.2,intraday_pct=1)
        rows.append(recovery)
        previous=cycle('2026-12-16',S=0,pct=-1,total=10)
        previous['trade_date']='2026-12-16'
        rows.append(previous)
        pre=dict(previous,kind='pre',window_id='pre:2026-12-17',trade_date='2026-12-17',
                 E_n=5,E=.4,total=5)
        rows.append(pre)
        events=detect_events(rows,config=config)
        rules={rule for event in events for rule in event['rules']}
        self.assertEqual(rules,{'optimism_up','pessimism_down','optimism_down','pessimism_up',
                               'expectation_action_gap','attention_jump','pre_recovery'})
        self.assertTrue(all(event['eligibility']=='describe' for event in events))

    def test_low_sample_is_blocked_and_no_price_creates_no_sentiment_event(self):
        low=cycle('2026-12-01',S=.5,scored=9,pct=1)
        no_price=cycle('2026-12-02',S=.5,pct=None)
        events=detect_events([low,no_price],config=StudyConfig())
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['eligibility'],'blocked')
        self.assertIn('insufficient_s',events[0]['reason_codes'])

    def test_fixture_never_becomes_reviewable_and_future_rows_do_not_change_identity(self):
        row=cycle('2026-12-01',S=.4,pct=1,mode='fixture')
        first=detect_events([row],config=StudyConfig())
        future=cycle('2026-12-02',S=-.4,pct=-1,mode='fixture')
        second=detect_events([row,future],config=StudyConfig())
        matching=next(event for event in second if event['window_id']==row['window_id'])
        self.assertEqual(first[0]['event_id'],matching['event_id'])
        self.assertEqual(first[0]['eligibility'],'describe')

    def test_asof_event_carries_its_actual_decision_timestamp(self):
        row=cycle('2026-12-01',S=.4,pct=1,mode='asof')
        row['decision_at']='2026-11-30T15:00:00+08:00'
        event=detect_events([row],config=StudyConfig())[0]
        self.assertEqual(event['mode'],'asof')
        self.assertEqual(event['decision_at'],row['decision_at'])

    def test_build_study_validates_labels_and_keeps_only_redacted_local_evidence(self):
        symbol='SH601318'
        messages=[]
        for index in range(11):
            unknown=index==10
            text=('匿名正文 example@example.com https://private.test/path 13800138000'
                  if unknown else '明确看好后市')
            messages.append(dict(source='xueqiu',symbol=symbol,symbol_name='中国平安',
                message_id=str(index),root_id=str(index),parent_id=None,message_type='post',
                depth=0,published_at='2026-12-13T12:00:00+08:00',
                observed_at='2026-12-13T12:01:00+08:00',author_key=f'author-{index%5}',
                text=text,url=f'https://xueqiu.com/post/{index}'))
        lookup={f'{symbol}:/post/{row["message_id"]}':row for row in messages}
        rows=[]
        for index,message in enumerate(messages):
            unknown=index==10
            label=dict(symbol=symbol,namespace='post',message_id=str(index),model='test-model',
                rules='rules-v1',sentiment='无法判断' if unknown else '积极',
                evidence='' if unknown else '明确看好后市',action='无',action_time='无',
                action_quote='',price='无',price_quote='')
            label['input_hash']=digest('rules-v1'+json.dumps(payload(message,lookup),ensure_ascii=False))
            label['label_hash']=label_hash(label)
            label['labeled_at']='2026-12-13T12:02:00+08:00'
            rows.append({**message,**label})
        bars=[dict(target=symbol,ts_code='601318.SH',api='daily',date='2026-12-11',
                   fetched_at='2026-12-11T18:00:00+08:00',open=100,high=101,low=99,
                   close=100,pre_close=100,pct_chg=-1,vol=10),
               dict(target=symbol,ts_code='601318.SH',api='daily',date='2026-12-14',
                   fetched_at='2026-12-14T18:00:00+08:00',open=100,high=102,low=99,
                   close=102,pre_close=100,pct_chg=2,vol=20)]
        market=dict(symbol=symbol,ts_code='601318.SH',market='个股',status='ok',issues=[],
            sources={'target':'fixture','benchmark':'fixture'},
            calendar=[dict(cal_date='20261211',is_open=1,pretrade_date='20261210',
                           fetched_at='2026-12-11T18:00:00+08:00'),
                      dict(cal_date='20261214',is_open=1,pretrade_date='20261211',
                           fetched_at='2026-12-14T18:00:00+08:00')],
            bars=[bars[-1]],history=[bars[0]],
            benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',bars=[
                dict(target='000300.SH',ts_code='000300.SH',date='2026-12-14',
                     fetched_at='2026-12-14T18:00:00+08:00',pct_chg=.5)],history=[])})
        with tempfile.TemporaryDirectory() as temp:
            result=build_study(rows,market,out=Path(temp),mode='review',
                coverage={'start':'2026-12-11T15:00:00+08:00',
                          'end':'2026-12-14T15:00:00+08:00'})
            asof_result=build_study(rows,market,out=Path(temp)/'asof',mode='asof',
                cutoff='2026-12-14T19:00:00+08:00',
                coverage={'start':'2026-12-11T15:00:00+08:00',
                          'end':'2026-12-14T15:00:00+08:00'})
            self.assertEqual(asof_result['manifest']['latest_complete_trade_date'],
                             '2026-12-14')
            self.assertTrue(all(event['decision_at']=='2026-12-14T19:00:00+08:00'
                                for event in asof_result['events']))
            self.assertEqual(result['events'][0]['rules'],['optimism_up'])
            self.assertEqual(result['events'][0]['eligibility'],'reviewable')
            content=(result['path']/'local-evidence.jsonl').read_text('utf8')
            for identity in ('example@example.com','private.test','13800138000'):
                self.assertNotIn(identity,content)
            self.assertIn('[隐去]',content)
            self.assertIn('message_id',content)
            with self.assertRaises(FileExistsError):
                build_study(rows,market,out=Path(temp),mode='review')

            changed=deepcopy(market)
            changed['benchmarks']['market']['bars'][0]['pct_chg']=1.5
            changed['benchmarks']['industry']=dict(code='000905.SH',ts_code='000905.SH',
                kind='指数',bars=[dict(target='000905.SH',ts_code='000905.SH',
                    date='2026-12-14',pct_chg=.8,fetched_at='2026-12-14T18:00:00+08:00',
                    version='index-v2')],history=[])
            changed['optional']={'adj_factor':[dict(target=symbol,ts_code='601318.SH',
                api='adj_factor',date='2026-12-14',adj_factor=1.25,
                fetched_at='2026-12-14T18:00:00+08:00',version='adj-v1')]}
            changed_result=build_study(rows,changed,out=Path(temp)/'changed',mode='review',
                coverage={'start':'2026-12-11T15:00:00+08:00',
                          'end':'2026-12-14T15:00:00+08:00'})
            self.assertNotEqual(result['manifest']['snapshot_id'],
                                changed_result['manifest']['snapshot_id'])


if __name__ == '__main__':
    unittest.main()

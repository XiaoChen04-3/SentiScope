"""Safe projection of study facts, model text, and Q-to-message links."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentiscope.analysis.sentiment import uid
from sentiscope.reporting.report import render


def post(message_id='7'):
    return dict(symbol='SH601318',symbol_name='中国平安',message_id=message_id,
        root_id=message_id,parent_id=None,message_type='post',depth=0,source='xueqiu',
        published_at='2026-12-11T12:00:00+08:00',observed_at='2026-12-11T12:01:00+08:00',
        text='匿名发言看好后市',url='https://xueqiu.com/123/456',author_key='private-author',
        sentiment='积极',evidence='看好后市',action='无',action_time='无',action_quote='',
        price='涨',price_quote='看好后市',reason='',model='模型'*40,is_truncated=False)


def study_fixture(row):
    identifier='evt_safe'
    metric_facts={
        'M001':dict(value=.5,numerator=5,denominator=10,unit='score',source='labels',
                    quality_status='ok'),
        'M004':dict(value=1.2,numerator=None,denominator=None,unit='percent',
                    source='target_daily',quality_status='ok'),
        'M007':dict(value=None,numerator=None,denominator=None,unit='percent',
                    source='market_index',quality_status='missing')}
    event=dict(event_id=identifier,symbol=row['symbol'],window_id='cycle:2026-12-11',
        trade_date='2026-12-11',kind='cycle',rules=['optimism_up'],metric_ids=list(metric_facts),
        eligibility='describe',reason_codes=['benchmark_missing','small_author_count'],
        quality_flags=['small_sample'],review_required=True,selection='selected',
        evidence_ids=['Q001'],metric_facts=metric_facts,
        research_question='乐观与上涨的先后关系是否能由其他信息解释？')
    window=dict(symbol=row['symbol'],window_id='cycle:2026-12-11',kind='cycle',
        trade_date='2026-12-11',start='2026-12-10T15:00:00+08:00',
        end='2026-12-11T15:00:00+08:00',total=10,scored=10,S=.5,E=.4,E_n=6,B=None,
        B_n=0,pct_chg=1.2,market_pct=None,industry_pct=None,excess_market_pp=None,
        is_complete=True,quality_flags=['small_sample'],market_status='missing_benchmark')
    a=dict(event_id=identifier,hypothesis='情绪变化与同期上涨共同出现，先后关系仍需核查',
        metric_ids=['M001','M004'],evidence_ids=['Q001'],alternative='其他同期信息也可能解释该现象',
        missing=['industry'],control='比较行业表现相近的历史周期',
        falsifier='补入行业基准后该关联消失')
    b=dict(event_id=identifier,concern='benchmark_missing',
        counter='缺少市场和行业基准，无法辨别共同变化',metric_ids=['M004'],
        evidence_ids=[],check='补齐同一交易日的基准后复算')
    return dict(status='ready',agent_status='complete',
        manifest=dict(symbol=row['symbol'],market_type='个股',ts_code='601318.SH',
            is_proxy=False,mode='review',decision_at=None,coverage=['2026-12-10','2026-12-11'],
            calendar_source='service',market_status='missing_benchmark',
            market_issues=['missing_benchmark'],
            granularity=dict(kind='multi',span=3,short_sample=False,reason='sample'),window_count=1,
            event_count=1,selected_events=1,http_calls=2,snapshot_id='snapshot-hash'),
        windows=[window,dict(window,window_id='half:am',kind='half',S=.2,E=.1,B=None,
                    trade_date='2026-12-11',start='2026-12-11T09:30:00+08:00',
                    end='2026-12-11T11:30:00+08:00'),
                 dict(window,window_id='hour:am',kind='hour',S=.3,E=None,B=None,
                    trade_date='2026-12-11',start='2026-12-11T09:30:00+08:00',
                    end='2026-12-11T10:30:00+08:00'),
                 dict(window,window_id='multi:3',kind='multi',span=3,S=.4,E=.2,B=None,
                    trade_date='2026-12-11',start='2026-12-08T15:00:00+08:00',
                    end='2026-12-11T15:00:00+08:00')],
        events=[event],evidence=[dict(evidence_id='Q001',event_id=identifier,
            window_id=event['window_id'],symbol=row['symbol'],text='看好后市',sentiment='积极',
            price='涨',action='无',action_time='无',category='post_excerpt')],
        local=[dict(evidence_id='Q001',event_id=identifier,uid=uid(row),
            message_id=row['message_id'],url=row['url'],namespace='post')],
        agents={identifier:{'researcher':dict(status='complete',finding=a,tokens=80,
            model='模型'*40,input_chars=1200,cache_key='must-not-export'),
            'reviewer':dict(status='complete',finding=b,tokens=90,model='审查模型')}})


class StudyReport(unittest.TestCase):
    def test_report_exports_only_page_fields_and_links_q_by_uid(self):
        row=post()
        sample=study_fixture(row)
        sample['agents']['evt_safe']['researcher']['finding']['alternative'] += ' <script>alert</script>'
        sample['outcomes']=[dict(event_id='evt_safe',snapshot_id='snapshot-hash',
            decision_at='2026-12-10T15:00:00+08:00',revision=2,horizon=1,status='observed',
            entry_at='2026-12-11T09:30:00+08:00',end_at='2026-12-11T15:00:00+08:00',
            observed_at='2026-12-12T18:00:00+08:00',entry_open=100,exit_close=103,
            entry_adj_factor=2,exit_adj_factor=2,market_entry_open=1000,
            market_exit_close=1010,asset_return=.03,market_return=.01,
            excess_return=.02,price_version='entry=daily-v1;exit=daily-v1',
            market_version='entry=index-v2;exit=index-v2',adj_factor_version='adj-v3',
            source_fields={'target':'daily.open -> daily.close'},
            return_basis='observed_price_return_no_cost_slippage_or_execution',
            secret_url='https://private.example')]
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            page=render([row],root,root,study=sample)
            page_text=page.read_text('utf8')
            encoded=page_text.split('id="data">',1)[1].split('</script>',1)[0]
            payload=json.loads(encoded)
        study=payload['study']
        self.assertEqual(study['events'][0]['evidence'][0]['uid'],uid(row))
        self.assertEqual(study['events'][0]['agents']['researcher']['finding']['hypothesis'],
                         '情绪变化与同期上涨共同出现，先后关系仍需核查')
        self.assertIn(r'\u003cscript',page_text)
        self.assertNotIn('<script>alert',page_text)
        self.assertNotRegex(page_text,r'<script[^>]+src=')
        self.assertNotIn('innerHTML',Path(__file__).parents[1].joinpath(
            'sentiscope/reporting/report.js').read_text('utf8'))
        self.assertNotIn('local',study)
        self.assertNotIn('url',json.dumps(study,ensure_ascii=False))
        self.assertNotIn('message_id',json.dumps(study,ensure_ascii=False))
        self.assertNotIn('cache_key',json.dumps(study,ensure_ascii=False))
        self.assertIn('研究假设',page_text)
        self.assertIn('界面折叠',page_text)
        outcome=study['outcomes'][0]
        self.assertEqual(outcome['decision_at'],'2026-12-10T15:00:00+08:00')
        self.assertEqual(outcome['revision'],2)
        self.assertEqual(outcome['entry_open'],100)
        self.assertNotIn('secret_url',outcome)
        self.assertIn('观察收益',page_text)
        self.assertEqual(study['manifest']['granularity']['kind'],'multi')
        self.assertEqual({row['kind'] for row in study['time_series']},
                         {'cycle','half','hour','multi'})
        self.assertIn('id="studyGrain"',page_text)
        self.assertNotIn('[object Object]',page_text)

    def test_empty_fixture_report_has_zero_stats_and_historical_marker(self):
        study=dict(status='ready',manifest=dict(symbol='BK0088',market_type='板块',
            ts_code='399997.SZ',is_proxy=True,mode='fixture',decision_at=None,
            coverage=['2026-12-11','2026-12-14'],calendar_source='fixture_dates',
            market_status='ok',market_issues=[],granularity='hour',window_count=8,
            event_count=1,selected_events=1,http_calls=0,snapshot_id='fixture'),
            windows=[],events=[dict(event_id='evt_fixture',window_id='cycle:2026-12-14',
                trade_date='2026-12-14',kind='cycle',rules=['pre_recovery'],
                research_question='相似前期跌幅下，盘前预期是否提供额外解释？',
                eligibility='describe',reason_codes=['fixture_only'],quality_flags=[],
                metric_ids=[],metric_facts={},evidence_ids=[],selection='selected')],
            evidence=[],local=[],agents={})
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            page=render([],root,root,study=study)
            page_text=page.read_text('utf8')
            payload=json.loads(page_text.split('id="data">',1)[1].split('</script>',1)[0])
        self.assertEqual(payload['overall']['total'],0)
        self.assertEqual(payload['messages'],[])
        self.assertEqual(payload['study']['manifest']['mode'],'fixture')
        self.assertIn('历史样例',page_text)
        self.assertIn('前期跌幅',page_text)

    def test_missing_study_is_backward_compatible_and_render_failure_keeps_old_page(self):
        row=post()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            page=render([row],root,root)
            self.assertIsNone(json.loads(page.read_text('utf8').split('id="data">',1)[1]
                .split('</script>',1)[0])['study'])
            page.write_text('old report remains reachable','utf8')
            with patch('sentiscope.reporting.report.atomic_path',side_effect=OSError('replace failed')):
                with self.assertRaises(OSError):
                    render([row],root,root,study=study_fixture(row))
            self.assertEqual(page.read_text('utf8'),'old report remains reachable')


if __name__=='__main__':
    unittest.main()

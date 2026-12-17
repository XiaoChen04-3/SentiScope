"""Point-in-time boundaries, independent evidence and conservative missing-data behavior."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch

from sentiscope.analysis.daily_agents import run_daily_judgments
from sentiscope.analysis.pricing import price_comparison, publish
from sentiscope.providers.news import NewsSearch, select_articles
from sentiscope.providers.settings import GO, Provider


START = '2026-12-11T15:00:00+08:00'
END = '2026-12-14T15:00:00+08:00'
DAY = '2026-12-14'


class PricingFlow(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cycle = dict(window_id='w', kind='cycle', start=START, end=END, trade_date=DAY,
                          total=20, scored=20, S=0, pct_chg=0.1, market_pct=-0.3)
        self.study = dict(manifest=dict(symbol='SH600887', snapshot_id='snapshot', mode='review'),
                          windows=[self.cycle], path=root)
        self.search = Mock(return_value=dict(items=[], status='no_matches', start=START, end=END))
        self.options = dict(provider=Provider(GO, 'model'), key='test', cache=root / 'cache',
                            news_search=self.search)
        self.summary = dict(trade_date=DAY, regime='新形态', summary='分歧',
                            needs_research=True, reason='检查非典型分歧', metric_ids=['M001'])

    def run_mock(self, **options):
        def respond(key, prompt, payload, **kw):
            kw['before_request']()
            if '只用本地' in prompt:
                return json.dumps(dict(trade_date=DAY, judgment='possible_underpricing',
                                       explanation='估值偏差假设', counterargument='缺少证据',
                                       metric_ids=['M001'], evidence_ids=[])), {}
            return json.dumps(self.summary), {}
        with patch('sentiscope.providers.opencode.complete', side_effect=respond):
            return run_daily_judgments(self.study, [], **self.options, **options)

    def test_news_boundaries_and_deduplication(self):
        rows = [dict(datetime=t, title='伊利' + t) for t in (
            '2026-12-11 14:59', '2026-12-11 15:00', '2026-12-12 13:42',
            '2026-12-14 14:59', '2026-12-14 15:00', '2026-12-14', 'bad')]
        rows += [dict(datetime=START, title='无关新闻'), rows[1]]
        items = select_articles(rows, START, END, ['伊利'])
        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1]['published_at'], START)
        self.assertEqual(price_comparison(self.cycle)['excess_market_pp'], 0.4)

    def test_missing_news_never_becomes_mispricing(self):
        result = self.run_mock()
        day = result['days'][0]
        self.assertEqual(day['status'], 'incomplete')
        self.assertNotIn('pricing', day)
        self.assertEqual(day['research'], dict(direction='possible_underpricing',
                                               strength='weak', source='local_only'))
        self.assertEqual(result['http_calls'], 2)
        self.search.assert_called_once_with('SH600887', 'SH600887', START, END)
        events = publish(self.study, result)
        self.assertEqual(events[0]['selection'], 'unselected')
        self.assertTrue((self.study['path'] / 'daily-judgments.jsonl').is_file())

    def test_empty_tool_result_fetches_actual_evidence_before_judgment(self):
        rows = [dict(symbol='SH600887', message_id='42', message_type='post', text='失望透了',
                     published_at='2026-12-14T10:00:00+08:00', sentiment='消极')]
        self.search.return_value = dict(status='matched', items=[
            dict(news_id='N001', published_at='2026-12-14T11:00:00+08:00',
                 title='新闻标题', excerpt='', source='测试')])

        def respond(key, prompt, payload, **kw):
            kw['before_request']()
            data = json.loads(payload)
            if 'articles' in data:
                result = dict(judgment='insufficient', explanation='标题无关', news_ids=['N001'])
            elif 'local' in data:
                result = dict(judgment='possible_underpricing', strength='strong', explanation='情绪与价格分歧',
                              falsifier='存在基本面变化', follow_up='核对公告')
            elif 'evidence' in data:
                self.assertEqual(data['evidence']['items'][0]['text'], '失望透了')
                result = dict(judgment='possible_underpricing', explanation='悲观', counterargument='小样本',
                              metric_ids=['M001'], evidence_ids=['Q001'])
            elif '只用本地' in prompt:
                return json.dumps(dict(action='query', tool='search_day_messages',
                                       args=dict(keyword='未出现的词'), why='核对原文')), {}
            else:
                return json.dumps(self.summary), {}
            return json.dumps(dict(result, trade_date=DAY)), {}

        with patch('sentiscope.providers.opencode.complete', side_effect=respond):
            result = run_daily_judgments(self.study, rows, **self.options)
        day = result['days'][0]
        self.assertEqual(day['research'], dict(direction='possible_underpricing',
                                              strength='weak', source='synthesis'))
        self.assertEqual([q['returned_evidence_ids'] for q in day['tool_trace']], [[], ['Q001']])
        self.assertEqual(day['local'][0]['message_id'], '42')
        replay = run_daily_judgments(self.study, rows, offline=True, **self.options)['days'][0]
        self.assertEqual(replay['research'], day['research'])
        self.assertEqual(replay['tool_trace'], day['tool_trace'])

    def test_no_retroactive_news_for_asof(self):
        self.study['manifest'].update(mode='asof', decision_at=END)
        result = self.run_mock()
        self.search.assert_not_called()
        self.assertEqual(result['days'][0]['stages']['news']['status'], 'no_point_in_time_archive')

    def test_no_rule_based_gate_and_no_news_when_false(self):
        self.cycle.update(S=1, pct_chg=-8)
        self.summary['needs_research'] = False
        result = self.run_mock()
        self.assertEqual(result['http_calls'], 1)
        self.assertEqual(result['days'][0]['status'], 'summary_only')
        self.search.assert_not_called()

    def test_offline_budget_and_missing_prices(self):
        self.assertEqual(self.run_mock(offline=True)['http_calls'], 0)
        self.assertEqual(self.run_mock(budget=0)['days'][0]['status'], 'request_budget_exhausted')
        self.cycle['pct_chg'] = None
        self.assertEqual(self.run_mock()['days'][0]['status'], 'missing_price')
        self.search.assert_not_called()

    def test_provider_isolation(self):
        with patch('sentiscope.providers.news._sina', return_value=[]) as sina, \
                patch('sentiscope.providers.news._eastmoney', return_value=[]) as em, \
                patch('sentiscope.providers.news.request_table', return_value=[
                    dict(datetime=START, title='伊利公告', content='测试')]) as wire:
            result = NewsSearch('token')('SH600887', 'XD伊利', START, END)
        sina.assert_called_once_with('SH600887')
        em.assert_called_once_with('伊利')
        self.assertEqual(wire.call_args.kwargs['token'], 'token')
        self.assertEqual(result['status'], 'matched')
        self.assertNotIn('token', json.dumps(result))

"""Point-in-time boundaries, independent evidence and conservative missing-data behavior."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock, patch

from sentiscope.analysis.daily_agents import _parse_response, run_daily_judgments
from sentiscope.analysis.pricing import combine, daily_brief, price_comparison, publish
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
                            needs_research=True, needs_news=True, reason='检查非典型分歧', metric_ids=['M001'])

        self.rows = [dict(symbol='SH600887', message_id='42', message_type='post', text='失望透了',
                          published_at='2026-12-14T10:00:00+08:00', sentiment='消极')]

    def run_mock(self, **options):
        def respond(key, prompt, payload, **kw):
            kw['before_request']()
            if '只用本地' in prompt:
                if 'evidence' not in json.loads(payload):
                    return json.dumps(dict(action='query', tool='sample_day', args={}, why='抽查')), {}
                return json.dumps(dict(trade_date=DAY, judgment='possible_underpricing', at='close', needs_news=False,
                                       explanation='估值偏差假设', counterargument='缺少证据',
                                       strength='moderate', falsifier='新信息', follow_up='观察量价',
                                       metric_ids=['M001'], evidence_ids=['Q001'])), {}
            return json.dumps(self.summary), {}
        with patch('sentiscope.providers.opencode.complete', side_effect=respond):
            return run_daily_judgments(self.study, self.rows, **self.options, **options)

    def test_brief_keeps_denominators_and_missing_data_separate(self):
        cycle = dict(self.cycle, E_n=6, price_up=1, price_down=4, B_n=12, buy=8, add=2)
        brief = daily_brief(cycle, dict(status='summary_only'))
        self.assertIn('正面和负面评价一样多', brief['headline'])
        self.assertIn('1 条看平', brief['detail'])
        self.assertIn('12 条中，10 条说买了', brief['detail'])
        missing = daily_brief({}, dict(status='no_discussion'))
        self.assertIn('当天缺行情', missing['headline'])
        self.assertNotIn('条说买了', missing['detail'])

    def test_model_routing_tags_do_not_bypass_contract(self):
        from sentiscope.analysis.pricing import schema
        contract = schema('summary', DAY, metrics=['M001'])
        query = dict(type='query', tool='sample_day', args={}, why='核查')
        self.assertEqual(_parse_response(query, contract, 'either')['action'], 'query')
        self.assertEqual(_parse_response(dict(self.summary, type='final'), contract, 'final'), self.summary)
        for invalid in (query, dict(self.summary, type='unknown'), dict(self.summary, action='query'),
                        dict(self.summary, type='final', metric_ids=['M999'])):
            with self.assertRaises(ValueError):
                _parse_response(invalid, contract, 'final')

    def test_news_boundaries_and_deduplication(self):
        rows = [dict(datetime=t, title='伊利' + t) for t in (
            '2026-12-11 14:59', '2026-12-11 15:00', '2026-12-12 13:42',
            '2026-12-14 14:59', '2026-12-14 15:00', '2026-12-14', 'bad')]
        rows += [dict(datetime=START, title='无关新闻'), rows[1]]
        items = select_articles(rows, START, END, ['伊利'])
        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1]['published_at'], START)
        self.assertEqual(price_comparison(self.cycle)['excess_market_pp'], 0.4)

    def test_missing_news_preserves_local_finding(self):
        result = self.run_mock()
        day = result['days'][0]
        self.assertEqual(day['status'], 'researched')
        self.assertEqual(day['pricing']['strength'], 'moderate')
        self.assertEqual(day['research'], dict(direction='possible_underpricing',
                                               strength='moderate', source='local_only'))
        self.assertEqual(result['http_calls'], 3)
        self.search.assert_called_once_with('SH600887', 'SH600887', START, END)
        events = publish(self.study, result)
        self.assertEqual(events[0]['selection'], 'selected')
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
            elif 'evidence' in data:
                self.assertEqual(data['evidence']['items'][0]['text'], '失望透了')
                result = dict(judgment='possible_underpricing', at='close', needs_news=False, explanation='悲观', counterargument='小样本',
                              strength='weak', falsifier='基本面变化', follow_up='核对公告',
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
                                              strength='weak', source='local_only'))
        self.assertEqual([q['returned_evidence_ids'] for q in day['tool_trace']], [[], ['Q001']])
        self.assertEqual(day['local'][0]['message_id'], '42')
        replay = run_daily_judgments(self.study, rows, offline=True, **self.options)['days'][0]
        self.assertEqual(replay['research'], day['research'])
        self.assertEqual(replay['tool_trace'], day['tool_trace'])

    def test_no_retroactive_news_for_asof(self):
        self.rows[0]['first_observed_at'] = self.rows[0]['published_at']
        self.study['manifest'].update(mode='asof', decision_at=END)
        result = self.run_mock()
        self.search.assert_not_called()
        self.assertEqual(result['days'][0]['stages']['news']['status'], 'no_point_in_time_archive')

    def test_no_rule_based_gate_and_no_news_when_false(self):
        self.cycle.update(S=1, pct_chg=-8)
        self.summary.update(needs_research=False, needs_news=False)
        result = self.run_mock()
        self.assertEqual(result['http_calls'], 1)
        self.assertEqual(result['days'][0]['status'], 'summary_only')
        self.search.assert_not_called()

    def test_offline_budget_and_missing_prices(self):
        self.assertEqual(self.run_mock(offline=True)['http_calls'], 0)
        self.assertEqual(self.run_mock(budget=0)['days'][0]['status'], 'request_budget_exhausted')
        self.summary['needs_news'] = False
        self.cycle['pct_chg'] = None
        self.assertEqual(self.run_mock()['days'][0]['status'], 'missing_price')
        self.search.assert_not_called()

    def test_news_is_optional_and_failures_preserve_direction(self):
        disabled = self.run_mock(enable_news=False)['days'][0]
        self.search.assert_not_called()
        self.assertEqual(disabled['stages']['news']['status'], 'disabled')
        self.search.side_effect = TimeoutError
        failed = self.run_mock()['days'][0]
        self.assertEqual(failed['stages']['news']['status'], 'unavailable')
        self.assertEqual(failed['pricing'], disabled['pricing'])
        self.assertEqual(failed['status'], 'researched')

    def test_missing_local_never_uses_news_as_replacement(self):
        self.rows.clear()
        day = self.run_mock()['days'][0]
        self.assertEqual(day['status'], 'incomplete')
        self.assertNotIn('pricing', day)
        self.search.assert_called_once()

    def test_only_cited_text_supports_a_bonus(self):
        local = self.run_mock(enable_news=False)['days'][0]['local_analysis']
        news = dict(judgment='supports', news_ids=['N001'])
        article = dict(news_id='N001', title='标题', excerpt='公司公告的正文')
        self.assertEqual(combine(local, news, [article])['strength'], 'strong')
        for excerpt in ('', '标题'):
            self.assertEqual(combine(local, news, [dict(article, excerpt=excerpt)])['strength'], 'moderate')
        for result in ('explains', 'conflicts', 'insufficient'):
            decision = combine(local, dict(news, judgment=result), [article])
            self.assertEqual(decision['strength'], 'moderate')
            self.assertEqual(decision['judgment'], local['judgment'])

    def test_multiple_queries_use_real_returned_ids_only(self):
        self.summary['needs_news'] = False
        self.rows.append(dict(self.rows[0], message_id='43', text='也有好消息'))
        self.rows.append(dict(self.rows[0], message_id='44', text='不确定'))
        self.rows.append(dict(self.rows[0], message_id='45', text='其他发言'))
        queries = iter(('失望', '好消息', '不确定'))

        def respond(key, prompt, payload, **kwargs):
            kwargs['before_request']()
            data = json.loads(payload)
            if 'screening' not in data:
                return json.dumps(self.summary), {}
            if len(data.get('queries', [])) < 3:
                return json.dumps(dict(action='query', tool='search_day_messages',
                                       args=dict(keyword=next(queries)), why='核查反例')), {}
            self.assertEqual(len(data['evidence']['items']), 3)
            return json.dumps(dict(trade_date=DAY, judgment='explained', at='none', needs_news=False, explanation='有合理解释',
                                   strength='moderate', counterargument='存在分歧', falsifier='后续公告',
                                   follow_up='查成交', metric_ids=['M001'], evidence_ids=['Q001', 'Q003'])), {}

        with patch('sentiscope.providers.opencode.complete', side_effect=respond):
            result = run_daily_judgments(self.study, self.rows, **self.options)
        day = result['days'][0]
        self.assertEqual(result['http_calls'], 5)
        self.assertEqual(day['research']['direction'], 'explained')
        self.assertEqual(len(day['tool_trace']), 3)
        self.search.assert_not_called()
        replay = self.run_mock(offline=True)['days'][0]
        self.assertEqual(replay['tool_trace'], day['tool_trace'])
        self.assertEqual(replay['pricing'], day['pricing'])

    def test_summary_can_request_news_without_local_research(self):
        self.summary.update(needs_research=False, needs_news=True)
        day = self.run_mock()['days'][0]
        self.search.assert_called_once()
        self.assertNotIn('local', day['stages'])
        self.assertNotIn('pricing', day)

    def test_direction_does_not_require_news_and_open_is_not_a_close_signal(self):
        self.summary['needs_news'] = False
        result = self.run_mock()
        self.search.assert_not_called()
        day = result['days'][0]
        local = dict(day['local_analysis'], at='open')
        news = dict(judgment='supports', news_ids=['N001'])
        article = dict(news_id='N001', title='公告', excerpt='公司公告的正文',
                       published_at=DAY + 'T10:30:00+08:00')
        day['pricing'] = combine(local, news, [article])
        self.assertEqual(day['pricing']['strength'], 'moderate')
        self.assertEqual(publish(self.study, result)[0]['selection'], 'unselected')

    def test_headline_only_cannot_support_or_explain(self):
        from sentiscope.analysis.pricing import schema
        contract = schema('news', DAY, news=['N001'], directional=True, headlines_only=True)
        for judgment in ('supports', 'explains', 'conflicts'):
            response = dict(trade_date=DAY, judgment=judgment, explanation='待核实', news_ids=['N001'])
            with self.assertRaises(ValueError):
                _parse_response(response, contract, 'final')

    def test_local_can_initiate_news_with_no_pricing_direction(self):
        self.summary['needs_news'] = False

        def respond(key, prompt, payload, **kwargs):
            kwargs['before_request']()
            data = json.loads(payload)
            if 'articles' in data:
                self.assertIsNone(data['hypothesis'])
                self.assertEqual(data['before_open_ids'], ['N001'])
                self.assertEqual(data['after_open_ids'], ['N002'])
                return json.dumps(dict(trade_date=DAY, judgment='insufficient',
                                       news_ids=['N001'], explanation='标题待查')), {}
            if 'screening' not in data:
                return json.dumps(self.summary), {}
            if 'evidence' not in data:
                return json.dumps(dict(action='query', tool='sample_day', args={}, why='查证')), {}
            return json.dumps(dict(trade_date=DAY, judgment='insufficient', at='none', needs_news=True,
                                   strength='weak', explanation='提及年报', counterargument='样本有限',
                                   falsifier='公告内容不同', follow_up='核对年报', metric_ids=['M001'],
                                   evidence_ids=['Q001'])), {}

        self.search.return_value = dict(status='matched', items=[
            dict(news_id=key, published_at=DAY + 'T' + hour + ':00+08:00',
                 source='测试', title='公告', excerpt='')
            for key, hour in [('N001', '09:29'), ('N002', '09:30')]])
        with patch('sentiscope.providers.opencode.complete', side_effect=respond):
            day = run_daily_judgments(self.study, self.rows, **self.options)['days'][0]
        self.assertEqual(day['news_analysis']['judgment'], 'insufficient')
        self.assertEqual(day['research']['direction'], 'insufficient')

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

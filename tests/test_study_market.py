"""Strict simulated Tushare responses and cache selection for joint studies."""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from sentiscope.messages import write
from sentiscope.providers import market


def response(api, fields, rows, code=0, msg=''):
    class Reply:
        status_code = 200
        def json(self):
            return {'code': code, 'msg': msg,
                    'data': {'fields': fields, 'items': rows}}
    return Reply()


class StudyMarket(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'market_daily'
        self.cache.mkdir()

    def test_request_table_validates_shape_and_keeps_https_defaults(self):
        fields = ['ts_code', 'trade_date', 'open', 'high', 'low', 'close',
                  'pre_close', 'pct_chg']
        good = response('daily', fields, [['601318.SH', '20261211', 10, 11, 9, 10.5, 10, 5]])
        with patch.object(market.requests, 'post', return_value=good) as post, \
                patch.object(market.time, 'sleep'):
            rows = market.request_table('daily', {'ts_code': '601318.SH'}, fields,
                                        token='secret')
        self.assertEqual(rows[0]['close'], 10.5)
        self.assertTrue(post.call_args.args[0].startswith('https://'))
        self.assertEqual(post.call_args.kwargs['timeout'], (10, 35))
        self.assertNotIn('verify', post.call_args.kwargs)
        malformed = [
            response('daily', fields[:-1], []),
            response('daily', fields, [[], ['short']]),
            response('daily', fields, [], code=400, msg='private token'),
        ]
        for obj in malformed:
            with patch.object(market.requests, 'post', return_value=obj), \
                    patch.object(market.time, 'sleep'):
                with self.assertRaises(ValueError):
                    market.request_table('daily', {}, fields, token='secret')

    def test_fetch_compatibility_accepts_optional_volume_columns_absent(self):
        fields = ['ts_code', 'trade_date', 'open', 'high', 'low', 'close',
                  'pre_close', 'pct_chg']
        obj = response('daily', fields, [['601318.SH', '20261211', 10, 11, 9, 10.5, 10, 5]])
        target = self.cache / 'one.jsonl'
        with patch.object(market.requests, 'post', return_value=obj), \
                patch.object(market.time, 'sleep'):
            rows = market.fetch('SH601318', date(2026, 12, 11), date(2026, 12, 11),
                                target, 'secret')
        self.assertEqual(rows[0]['target'], 'SH601318')
        self.assertIsNone(rows[0].get('vol'))
        self.assertEqual(len(list(market.read(target))), 1)

    def test_load_market_offline_reads_by_content_and_never_networks(self):
        file = self.cache / 'legacy-wrong-name.jsonl'
        write(file, [dict(target='SH601318', ts_code='601318.SH', api='daily',
                          date='2026-12-11', fetched_at='2026-12-11T18:00:00+08:00',
                          open=10, high=11, low=9, close=10.5, pre_close=10,
                          pct_chg=5)])
        with patch.object(market.requests, 'post', side_effect=AssertionError('network')):
            loaded = market.load_market('SH601318', date(2026, 12, 11), date(2026, 12, 11),
                                        cache=self.cache, token=None, offline=True)
        self.assertEqual(loaded['bars'][0]['date'], '2026-12-11')
        self.assertEqual(loaded['status'], 'missing_calendar')
        self.assertEqual(loaded['sources']['target'], 'legacy_cache')

    def test_market_status_separates_source_health_and_partial_coverage(self):
        calendar=[dict(cal_date='20261210',is_open=1,pretrade_date='20261209'),
                  dict(cal_date='20261211',is_open=1,pretrade_date='20261210')]
        target=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                     open=10,high=11,low=9,close=10.5,pre_close=10,pct_chg=5)]
        benchmark=[dict(target='000300.SH',ts_code='000300.SH',date=day,
                        open=10,high=11,low=9,close=10.5,pre_close=10,pct_chg=1)
                   for day in ('2026-12-10','2026-12-11')]
        def read_market(cache,code,ts_code,api,start,end,cutoff=None):
            return (target if code=='SH601318' else benchmark),['legacy_cache'],[]
        with patch.object(market,'_read_calendar_cache',return_value=(calendar,[])), \
                patch.object(market,'_read_market_cache',side_effect=read_market), \
                patch.object(market,'_read_optional_cache',return_value=([],[])):
            loaded=market.load_market('SH601318',date(2026,12,10),date(2026,12,11),
                cache=self.cache,token=None,offline=True,
                config={'include_optional':False})
        self.assertEqual(loaded['status'],'missing_target')
        self.assertEqual(loaded['source_status'],'cache_only')
        self.assertEqual(loaded['coverage']['target'],
                         {'expected':2,'observed':1,'ratio':.5,'complete':False})
        self.assertEqual(loaded['coverage']['benchmark'],
                         {'expected':2,'observed':2,'ratio':1.0,'complete':True})

    def test_request_assembly_sorts_calendar_and_target_and_benchmark(self):
        trade_fields = ['exchange', 'cal_date', 'is_open', 'pretrade_date']
        bar_fields = ['ts_code', 'trade_date', 'open', 'high', 'low', 'close',
                      'pre_close', 'pct_chg']
        calls = []
        def post(url, *, json, **kwargs):
            api = json['api_name']
            calls.append((api, json['params'].get('ts_code')))
            if api == 'trade_cal':
                return response(api, trade_fields, [
                    ['SSE', '20261211', 1, '20261210'],
                    ['SSE', '20261210', 1, '20261209']])
            ts = json['params']['ts_code']
            return response(api, bar_fields, [
                [ts, '20261211', 10, 11, 9, 10.5, 10, 5],
                [ts, '20261210', 10, 11, 9, 10, 10, 0]])
        with patch.object(market.requests, 'post', side_effect=post), \
                patch.object(market.time, 'sleep') as sleep:
            loaded = market.load_market('SH601318', date(2026, 12, 10), date(2026, 12, 11),
                                        cache=self.cache, token='secret', offline=False,
                                        config={'include_optional': False})
        self.assertEqual([row['date'] for row in loaded['bars']], ['2026-12-10', '2026-12-11'])
        self.assertEqual([row['cal_date'] for row in loaded['calendar']],
                         ['20261210', '20261211'])
        self.assertIn(('daily', '601318.SH'), calls)
        self.assertIn(('index_daily', '000300.SH'), calls)
        self.assertEqual(loaded['status'], 'ok')
        self.assertGreaterEqual(sleep.call_count, 1)

    def test_duplicate_or_nonfinite_rows_and_permission_errors_are_not_retried(self):
        fields = ['ts_code', 'trade_date', 'open', 'high', 'low', 'close',
                  'pre_close', 'pct_chg']
        duplicates = response('daily', fields, [
            ['601318.SH', '20261211', 10, 11, 9, 10, 10, 0],
            ['601318.SH', '20261211', 10, 11, 9, 10, 10, 0]])
        with patch.object(market.requests, 'post', return_value=duplicates), \
                patch.object(market.time, 'sleep'):
            with self.assertRaises(ValueError):
                market.fetch('SH601318', date(2026, 12, 11), date(2026, 12, 11),
                             self.cache / 'dup.jsonl', 'secret')
        denied = response('daily', fields, [], code=401, msg='token secret denied')
        with patch.object(market.requests, 'post', return_value=denied) as post:
            with patch.object(market.time, 'sleep'):
                result = market.load_market('SH601318', date(2026, 12, 11),
                                            date(2026, 12, 11), cache=self.cache,
                                            token='secret', offline=False)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result['status'], 'permission_denied')
        self.assertNotIn('secret', json.dumps(result))

    def test_asof_cache_filters_later_versions_and_never_fetches(self):
        write(self.cache / 'target.jsonl', [dict(
            target='SH601318', ts_code='601318.SH', api='daily',
            date='2026-12-11', fetched_at='2026-12-11T18:00:00+08:00',
            open=10, high=11, low=9, close=10.5, pre_close=10, pct_chg=5)])
        with patch.object(market.requests, 'post', side_effect=AssertionError('network')):
            loaded = market.load_market('SH601318', date(2026, 12, 11), date(2026, 12, 11),
                                        cache=self.cache, token='secret', offline=False,
                                        cutoff='2026-12-11T15:00:00+08:00')
        self.assertEqual(loaded['bars'], [])
        self.assertIn('missing_target', loaded['issues'])

    def test_cache_revisions_choose_latest_fetch_time(self):
        common = dict(target='SH601318', ts_code='601318.SH', api='daily',
                      date='2026-12-11', open=10, high=11, low=9,
                      pre_close=10, pct_chg=0)
        write(self.cache / 'revision-one.jsonl', [dict(common, version='v1', close=10,
                                                      fetched_at='2026-12-11T18:00:00+08:00')])
        write(self.cache / 'revision-two.jsonl', [dict(common, version='v2', close=10.5,
                                                      fetched_at='2026-12-12T18:00:00+08:00')])
        loaded = market.load_market('SH601318', date(2026, 12, 11), date(2026, 12, 11),
                                    cache=self.cache, token=None, offline=True)
        self.assertEqual(loaded['bars'][0]['close'], 10.5)

    def test_long_ranges_are_split_at_supported_boundary(self):
        chunks = list(market._date_chunks(date(2010, 1, 1), date(2026, 12, 31)))
        self.assertEqual(chunks[0][0], date(2010, 1, 1))
        self.assertEqual(chunks[-1][1], date(2026, 12, 31))
        self.assertTrue(all((end - start).days <= 3650 for start, end in chunks))

    def test_optional_adjustment_factor_uses_strict_numeric_schema(self):
        fields = ['ts_code', 'trade_date', 'adj_factor']
        obj = response('adj_factor', fields, [['601318.SH', '20261211', 1.25]])
        with patch.object(market.requests, 'post', return_value=obj), \
                patch.object(market.time, 'sleep'):
            rows = market._optional_rows('adj_factor', 'SH601318', '601318.SH',
                                         date(2026, 12, 11), date(2026, 12, 11), 'secret')
        self.assertEqual(rows[0]['adj_factor'], 1.25)
        bad = response('adj_factor', fields, [['601318.SH', '20261211', 'nan']])
        with patch.object(market.requests, 'post', return_value=bad), \
                patch.object(market.time, 'sleep'):
            with self.assertRaisesRegex(ValueError, '数值'):
                market._optional_rows('adj_factor', 'SH601318', '601318.SH',
                                      date(2026, 12, 11), date(2026, 12, 11), 'secret')


if __name__ == '__main__':
    unittest.main()

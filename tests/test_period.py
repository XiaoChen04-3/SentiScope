"""All eligible days, bounded historical lookup and one stable period finding."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from sentiscope.analysis.daily_agents import run_daily_judgments
from sentiscope.analysis.period import period_packet, summarize_period
from sentiscope.providers.news import NewsSearch


class PeriodTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.options = dict(cache=Path(temp.name), key='test')
        self.days = [f'2026-12-{n:02}' for n in (1, 2, 3, 4, 7, 8, 9, 10)]
        windows = [dict(kind='cycle', window_id=d, trade_date=d, total=i, scored=i,
                        start=d+'T09:30:00+08:00', end=d+'T15:00:00+08:00',
                        pct_chg=1, is_complete=i != 7) for i, d in enumerate(self.days)]
        self.study = dict(manifest=dict(symbol='SH600887', snapshot_id='test', mode='review'),
                          windows=windows)
        self.finding = dict(headline='阶段分歧', plain='发言太少，还看不清。', assessment='持续性待核查', pricing='证据不足',
                            limitation='样本不足', dates=self.days[1:3])

    def test_all_days_cache_and_date_validation(self):
        def respond(key, prompt, payload, **kwargs):
            kwargs['before_request']()
            data = json.loads(payload)
            if 'days' in data:
                self.assertEqual([d['date'] for d in data['days']], self.days[:-1])
                self.assertNotIn('private-text', payload)
                return json.dumps(self.finding), {}
            return json.dumps(dict(trade_date=data['trade_date'], regime='分歧', summary='样本有限',
                                   reason='暂无异常', needs_research=False, needs_news=False, metric_ids=['M008'])), {}

        with patch('sentiscope.providers.opencode.complete', side_effect=respond) as model:
            rows = run_daily_judgments(self.study, [], **self.options)['days']
            self.assertEqual([r['trade_date'] for r in rows], self.days[-2::-1])
            self.assertEqual(rows[-1]['status'], 'no_discussion')
            rows[0]['evidence'] = ['private-text']
            result = summarize_period(self.study, rows, **self.options)
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual(model.call_count, 8)
            replay = summarize_period(self.study, rows[::-1], offline=True, **self.options)
            self.assertEqual(replay['status'], 'cached')
            rows[-1]['final']['summary'] = '更改了最早一天'
            miss = summarize_period(self.study, rows, offline=True, **self.options)
            self.assertEqual(miss['status'], 'offline_cache_miss')
            self.finding['dates'] = [self.days[-1]]
            invalid = summarize_period(self.study, rows, **self.options)
            self.assertEqual(invalid['status'], 'validation_failed')

    def test_aligned_curves_and_only_compact_sections(self):
        windows = self.study['windows'][:2]
        windows[0].update(close=10, S=0, E=-1, E_n=1)
        windows[1].update(close=11, S=1, B=0.5, B_n=4)
        records = [dict(trade_date=w['trade_date'], status='summary_only',
                        final=dict(summary='当日小结', reason='private', needs_research=False),
                        local_analysis='private', news_analysis=dict(explanation='private'), evidence='private')
                   for w in reversed(windows)]
        packet = period_packet(self.study['manifest'], windows, records)
        self.assertNotIn('private', json.dumps(packet))
        curves = packet['curves']
        self.assertEqual(curves['dates'], self.days[:2])
        self.assertEqual(curves['close'], [10, 11])
        self.assertEqual(curves['S'], [0, 1])
        self.assertEqual(curves['E'], [-1, None])
        self.assertEqual(curves['B'], [None, 0.5])
        self.assertEqual(packet['days'][0]['summary'], '当日小结')

    def test_historical_index(self):
        def fetch(symbol, page=1):
            day = 12 - page
            return [dict(datetime=f'2026-12-{day:02} 10:00', title=f'伊利公告{day}')]

        search = NewsSearch()
        with patch('sentiscope.providers.news._eastmoney', return_value=[]), patch(
                'sentiscope.providers.news._sina', side_effect=fetch) as mock:
            args = ('SH600887', '伊利', '2026-12-04T15:00:00+08:00', '2026-12-06T15:00:00+08:00')
            result = search(*args)
            self.assertEqual([x['title'] for x in result['items']], ['伊利公告6', '伊利公告5'])
            count = mock.call_count
            search(*args)
            self.assertEqual(mock.call_count, count)

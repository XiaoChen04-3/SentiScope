"""Trading-window boundaries, aggregation conservation, and display density."""
import unittest
import tempfile
from datetime import date
from pathlib import Path

from sentiscope.analysis.windows import aggregate, choose_granularity, make_windows
from sentiscope.analysis.study import build_study


def post(message_id, published_at, *, sentiment='积极', price='涨', action='无',
         action_time='无', symbol='SH601318', author_key=None):
    return dict(uid=f'{symbol}:/post/{message_id}', symbol=symbol, source='xueqiu',
                message_type='post', published_at=published_at, sentiment=sentiment,
                price=price, action=action, action_time=action_time, author_key=author_key)


class StudyWindows(unittest.TestCase):
    def test_left_closed_right_open_boundaries_and_utc_cross_day(self):
        dates = [{'trade_date': '2026-12-11'}, {'trade_date': '2026-12-14'}]
        rows = [
            post('start', '2026-12-11T15:00:00+08:00'),
            post('weekend', '2026-12-12T02:00:00Z'),
            post('pre', '2026-12-14T09:29:59+08:00'),
            post('open', '2026-12-14T09:30:00+08:00'),
            post('ten', '2026-12-14T10:30:00+08:00'),
            post('lunch', '2026-12-14T11:30:00+08:00'),
            post('pm', '2026-12-14T13:00:00+08:00'),
            post('two', '2026-12-14T14:00:00+08:00'),
            post('end', '2026-12-14T15:00:00+08:00'),
        ]
        windows = make_windows(rows, dates, mode='fixture', include_segments=True)
        stats = {w['kind'] + ':' + w['start']: aggregate(w, rows) for w in windows}
        cycle = next(w for w in stats.values() if w['kind'] == 'cycle')
        pre = next(w for w in stats.values() if w['kind'] == 'pre')
        session = next(w for w in stats.values() if w['kind'] == 'session')
        self.assertEqual(cycle['total'], 8)
        self.assertEqual(pre['total'], 3)
        self.assertEqual(session['total'], 5)
        self.assertEqual(cycle['total'], pre['total'] + session['total'])
        hours = [w for w in stats.values() if w['kind'] == 'hour']
        lunch = next(w for w in stats.values() if w['kind'] == 'lunch')
        self.assertEqual(session['total'], sum(w['total'] for w in hours) + lunch['total'])
        self.assertEqual([w['total'] for w in hours], [1, 1, 1, 1])
        self.assertEqual(lunch['total'], 1)
        self.assertFalse(any(w['start'].endswith('15:00:00+08:00') for w in hours))

    def test_empty_windows_and_cycle_only_fixture(self):
        calendar = [{'trade_date': '2026-12-11'}, {'trade_date': '2026-12-14'}]
        rows = [post('1', '2026-12-14T15:00:00+08:00')]
        cycles = make_windows(rows, calendar, mode='fixture', include_segments=False)
        self.assertEqual([w['kind'] for w in cycles], ['cycle'])
        row = aggregate(cycles[0], rows)
        self.assertEqual(row['total'], 0)
        self.assertEqual(row['scored'], 0)
        self.assertIsNone(row['S'])
        self.assertIsNone(row['E'])
        self.assertIsNone(row['B'])

    def test_multi_day_author_discount_reuses_author_day_weights_without_reweighting_daily_scores(self):
        rows=[post(f'a{i}',f'2026-12-11T15:0{i}:00+08:00',author_key='A')
              for i in range(4)]
        rows.extend(post(f'{author}',f'2026-12-14T10:0{i}:00+08:00',
                         sentiment='消极',author_key=author)
                    for i,author in enumerate(('B','C','D')))
        window=dict(symbol='SH601318',window_id='cycle:2026-12-11:14',kind='cycle',
            trade_date='2026-12-14',start='2026-12-11T15:00:00+08:00',
            end='2026-12-14T15:00:00+08:00',is_complete=True,coverage_status='complete',
            quality_flags=[])
        result=aggregate(window,rows)
        self.assertEqual(result['S_combined'],-.2)

    def test_calendar_holidays_form_one_cycle_without_synthetic_sessions(self):
        calendar = [{'trade_date': '2026-12-11'}, {'trade_date': '2026-12-16'}]
        rows = [post('1', '2026-12-12T09:00:00+08:00')]
        windows = make_windows(rows, calendar, mode='fixture', include_segments=True)
        cycle = next(w for w in windows if w['kind'] == 'cycle')
        self.assertEqual((cycle['start'], cycle['end']),
                         ('2026-12-11T15:00:00+08:00', '2026-12-16T15:00:00+08:00'))
        self.assertEqual(sum(w['kind'] == 'hour' for w in windows), 4)

    def test_granularity_prefers_hour_when_half_have_enough_and_cycle_for_dense_days(self):
        hourly = []
        for i in range(4):
            hourly.append(dict(kind='hour', trade_date='2026-12-14', scored=10 if i<2 else 0))
        hourly.append(dict(kind='cycle', trade_date='2026-12-14', scored=20))
        self.assertEqual(choose_granularity(hourly)['kind'], 'hour')
        cycles = [dict(kind='cycle', trade_date=f'2026-12-{i:02}', scored=18)
                  for i in range(1, 5)]
        self.assertEqual(choose_granularity(cycles)['kind'], 'cycle')

    def test_half_and_rolling_three_five_session_windows_are_materialized(self):
        calendar=[{'trade_date':f'2026-12-{day:02}'} for day in range(1,8)]
        rows=[post(str(i),f'2026-12-{day:02}T10:00:00+08:00')
              for i,day in enumerate(range(2,8))]
        windows=make_windows(rows,calendar,mode='fixture',include_segments=True)
        halves=[row for row in windows if row['kind']=='half']
        multis=[row for row in windows if row['kind']=='multi']
        self.assertEqual(len(halves),12)
        self.assertEqual(sum(row['span']==3 for row in multis),4)
        self.assertEqual(sum(row['span']==5 for row in multis),2)
        self.assertTrue(all(row['start']<row['end'] for row in (*halves,*multis)))
        first_multi=next(row for row in multis if row['span']==3)
        self.assertEqual(first_multi['cycle_count'],3)

    def test_granularity_uses_materialized_half_and_multi_window_counts(self):
        windows=[dict(kind='cycle',trade_date=f'2026-12-{i:02}',scored=4,
                      is_complete=True) for i in range(1,7)]
        windows.extend(dict(kind='multi',trade_date=f'2026-12-{i+2:02}',span=3,
                           scored=12,is_complete=True) for i in range(1,5))
        self.assertEqual(choose_granularity(windows)['kind'],'multi')
        self.assertEqual(choose_granularity(windows)['span'],3)

    def test_fixture_preserves_reference_segment_switch_and_excludes_new_grains(self):
        rows=[post('one','2026-12-14T10:00:00+08:00')]
        market=dict(symbol='SH601318',ts_code='601318.SH',market='个股',status='ok',
            issues=[],sources={'target':'fixture_bars'},calendar_source='fixture_dates',
            calendar=[dict(trade_date='2026-12-11'),dict(trade_date='2026-12-14')],
            bars=[dict(target='SH601318',ts_code='601318.SH',api='daily',
                date='2026-12-14',fetched_at='2026-12-14T18:00:00+08:00',
                open=100,high=101,low=99,close=100,pre_close=100,pct_chg=0)],
            history=[],benchmarks={},optional={})
        with tempfile.TemporaryDirectory() as temp:
            result=build_study(rows,market,out=Path(temp)/'cycle',mode='fixture')
            segmented=build_study(rows,market,out=Path(temp)/'segments',mode='fixture',
                                   fixture_segments=True)
        kinds=[row['kind'] for row in result['windows']]
        self.assertEqual(kinds,['cycle'])
        segment_kinds=[row['kind'] for row in segmented['windows']]
        self.assertEqual(segment_kinds.count('cycle'),1)
        self.assertEqual(segment_kinds.count('pre'),1)
        self.assertEqual(segment_kinds.count('session'),1)
        self.assertEqual(segment_kinds.count('hour'),4)
        self.assertEqual(segment_kinds.count('lunch'),1)
        self.assertNotIn('half',segment_kinds)
        self.assertNotIn('multi',segment_kinds)


if __name__ == '__main__':
    unittest.main()

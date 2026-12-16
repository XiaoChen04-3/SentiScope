"""Trading-window boundaries, aggregation conservation, and display density."""
import unittest
from datetime import date

from sentiscope.analysis.windows import aggregate, choose_granularity, make_windows


def post(message_id, published_at, *, sentiment='积极', price='涨', action='无',
         action_time='无', symbol='SH601318'):
    return dict(uid=f'{symbol}:/post/{message_id}', symbol=symbol, source='xueqiu',
                message_type='post', published_at=published_at, sentiment=sentiment,
                price=price, action=action, action_time=action_time, author_key=None)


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


if __name__ == '__main__':
    unittest.main()

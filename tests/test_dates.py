import unittest
from datetime import date

from sentiscope.messages import cn_day, cn_datetime, cn_range
from sentiscope.analysis.timeline import joint
from sentiscope.reporting.report import summary


class Dates(unittest.TestCase):
    def test_cross_midnight_and_missing_days(self):
        rows = [dict(published_at=t, sentiment='无法判断', message_type='post',
                     price='无', action='无', action_time='无') for t in (
            '2026-01-01T16:30:00+00:00', '2026-01-04T00:30:00+08:00')]
        self.assertEqual(cn_range(rows), (date(2026,1,2), date(2026,1,4)))
        days = list(summary(rows))[1:3]
        self.assertEqual([d['day'] for d in days], ['2026-01-02','2026-01-04'])
        self.assertTrue(all(d['S'] is None and d['delta'] is None for d in days))
        self.assertEqual({d['day'] for d in joint(rows)}, {'2026-01-02','2026-01-04'})
        self.assertEqual(cn_day(rows[0]['published_at']), date(2026,1,2))
        with self.assertRaises(ValueError):
            cn_datetime('2026-01-01T12:00:00')

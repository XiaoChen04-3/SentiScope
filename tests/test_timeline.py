import unittest

from sentiscope.analysis.timeline import signals, joint
from sentiscope.reporting.report import summary


class Timeline(unittest.TestCase):
    def test_pairs_and_triples(self):
        rows = [dict(sentiment='消极', price='涨', action='加仓', action_time='当前'),
                dict(sentiment='积极', price='涨', action='卖出', action_time='计划'),
                dict(sentiment='中性', price='平', action='减仓', action_time='当前'),
                dict(sentiment='积极', price='涨', action='买入', action_time='当前')]
        s = signals(rows)
        self.assertEqual((s['E_n'],s['E'],s['B_n'],s['B']), (4,.75,3,.333333))
        self.assertEqual((s['sent_price_same'],s['sent_price_diff']), (2,1))
        self.assertEqual((s['price_trade_same'],s['price_trade_diff']), (2,0))
        self.assertEqual((s['sent_trade_same'],s['sent_trade_diff']), (1,1))
        self.assertEqual((s['triple_n'],s['triple_same'],s['triple_diff']), (2,1,1))
        self.assertEqual(sum(r['count'] for r in joint(dict(day='2026-12-01',**r) for r in rows)),4)

    def test_no_cross_message_matches(self):
        rows=[dict(sentiment='积极'),dict(sentiment='混合',price='跌'),
              dict(sentiment='无法判断',action='持有',action_time='当前'),
              dict(sentiment='待处理')]
        s=signals(rows)
        self.assertEqual((s['sent_price_n'],s['triple_n'],s['hold']), (0,0,1))
        self.assertIsNone(s['B'])
        self.assertIsNone(signals(rows[:1])['E'])

    def test_day_and_scope(self):
        rows=[dict(sentiment='消极',price='涨',message_type='post',published_at='2026-12-11T16:01:00Z'),
              dict(sentiment='积极',price='涨',message_type='reply',published_at='2026-12-12T10:00:00+08:00')]
        overall,day,posts,_,replies,_=summary(rows)
        self.assertEqual((day['day'],overall['sent_price_n']),('2026-12-12',2))
        self.assertEqual((posts['sent_price_diff'],replies['sent_price_same']),(1,1))

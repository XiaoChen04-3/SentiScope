import unittest

from sentiscope.analysis.evaluation import align, compare, daily_metrics, index, metrics


class Evaluation(unittest.TestCase):
    def test_compound_keys_and_legacy_migration(self):
        rows = [dict(symbol=s, namespace=n, message_id='1', reference='积极', sentiment='积极')
                for s,n in [('SH600001','post'), ('SH600001','comment'), ('SZ000001','post')]]
        ref = index(rows)
        self.assertEqual(len(ref), 3)
        self.assertEqual(len(compare(ref, index(reversed(rows)))), 3)
        with self.assertRaisesRegex(ValueError, '迁移'):
            align(index([dict(message_id='1', reference='积极')]), ref)
        single = index(rows[:1])
        self.assertEqual(len(compare(index([dict(message_id='1', reference='积极')]), single)), 1)
        with self.assertRaisesRegex(ValueError, '复合'):
            align(single, index(rows[1:2]))
    def test_alignment(self):
        ref = {'1': {'reference': '积极'}, '2': {'reference': '混合'}}
        pred = {'2': {'sentiment': '中性'}, '1': {'sentiment': '积极'}}
        result = metrics(compare(ref, pred))
        self.assertEqual((result['agreement'], result['exact']), (2, 1))
        with self.assertRaises(ValueError):
            compare(ref, {})
        with self.assertRaises(ValueError):
            index([{'message_id': '1'}] * 2)

    def test_pending_is_error(self):
        result = metrics([('消极', '积极'), ('无关', '待处理'), ('中性', '中性')])
        self.assertEqual((result['agreement'], result['reversed'], result['pending']), (1, 1, 1))
        self.assertAlmostEqual(result['macro'], 2 / 9)

    def test_daily_equal_weight(self):
        pairs = [('积极', '消极'), ('中性', '中性'), ('混合', '积极'), ('无关', '无法判断')]
        result = daily_metrics(pairs, [1, 1, 2, 3])
        self.assertEqual(result, dict(days=1, skipped=2, daily_mae=1))
        self.assertIsNone(daily_metrics([('积极', '无法判断')], [1])['daily_mae'])

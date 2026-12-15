import unittest

from sentiscope.analysis.authors import comparisons, long_reach, official
from sentiscope.collection.feed import profile


def row(author, label='积极', **kw):
    return dict(
        dict(
            symbol='BK0001',
            source='xueqiu',
            message_type='post',
            published_at='2026-01-01T15:59:00+00:00',
            sentiment=label,
            author_key=author,
        ),
        **kw,
    )


class AuthorTests(unittest.TestCase):
    def test_day_and_denominator(self):
        posts = [row('a')] * 4 + [
            row('b', '消极'),
            row('b', '混合'),
            row('a', '消极', published_at='2026-01-01T16:00:00+00:00'),
            row('a', message_type='reply'),
        ]
        total, first, second = comparisons(posts)
        self.assertEqual((total['scored'], first['S_sqrt'], second['S']), (6, 0.333333, -1))
        self.assertEqual((total['S_equal_day'], total['S_sqrt']), (-0.333333, 0))

    def test_missing_keys_not_pooled(self):
        result = next(comparisons([row(None), row(None), row('b', '消极')]))
        self.assertEqual(result['S_combined'], result['S'])
        self.assertEqual(result['keyed'], 1)
        self.assertIsNone(next(comparisons([row(None, '待处理')]))['S_combined'])

    def test_official_not_individual(self):
        for name in ['财经官方账号', '媒体官方帐号', '平台官方发布']:
            x = profile(dict(verified=True, verified_description=name, verified_type=1))
            self.assertTrue(official(x))
            self.assertIsNone(next(comparisons([row('u', **x)]))['S_combined'])
        for name in ['投资达人', '财经自媒体', '基金公司研究员', '非官方账号', '并非 公司 官方发布']:
            self.assertFalse(
                official(profile(dict(verified=True, verified_type=1, verified_description=name)))
            )
        self.assertFalse(official(profile(dict(verified=False, verified_description='官方账号'))))

    def test_length_and_followers(self):
        p = row('a', text='文 ' * 1000, followers_count=10000)
        self.assertTrue(long_reach(p))
        self.assertFalse(long_reach(dict(p, followers_count=9999)))
        self.assertFalse(long_reach(dict(p, text='文' * 999 + '//@作者：长文')))
        self.assertEqual(next(comparisons([p, row('b', '消极')]))['S_combined'], -0.111111)

    def test_profile_coverage_uses_only_scored_posts(self):
        rows = [
            row('a', '无法判断', verified=True, followers_count=20000),
            row('b', '消极'),
            row('c', '积极', verified=False),
        ]
        result = next(comparisons(rows))
        self.assertEqual(result['verified_scored'], 1)
        self.assertEqual(result['fans_scored'], 0)
        self.assertEqual(result['profile_scored'], 0)
        self.assertEqual(result['S_combined'], 0)

    def test_mixed_symbols_rejected(self):
        with self.assertRaises(ValueError):
            list(comparisons([row('a'), row('a', symbol='BK0002')]))

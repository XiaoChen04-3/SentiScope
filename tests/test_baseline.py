"""Synthetic, public regression fixture. No collected messages or credentials."""
import json
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import render, summary

MESSAGES = [
    dict(symbol='BK9999', symbol_name='示例板块', message_id='1', root_id='1',
         parent_id=None, message_type='post', depth=0, source='xueqiu',
         published_at='2026-01-01T23:30:00+08:00', text='行业需求增长，我看好后市。'),
    dict(symbol='BK9999', symbol_name='示例板块', message_id='1', root_id='1',
         parent_id='1', message_type='comment', depth=1, source='xueqiu',
         published_at='2026-01-02T00:30:00+08:00', text='行业估值偏高，我预计会跌。'),
    dict(symbol='BK9999', symbol_name='示例板块', message_id='3', root_id='3',
         parent_id=None, message_type='post', depth=0, source='xueqiu',
         published_at='2026-01-02T09:00:00+08:00', text='今天成交量增加。'),
]
LABELS = [
    dict(sentiment='积极', evidence='我看好后市', action='无', action_time='无',
         action_quote='', price='涨', price_quote='我看好后市', model='fixture'),
    dict(sentiment='消极', evidence='行业估值偏高', action='无', action_time='无',
         action_quote='', price='跌', price_quote='我预计会跌', model='fixture'),
    dict(sentiment='无法判断', evidence='', action='无', action_time='无',
         action_quote='', price='无', price_quote='', model='fixture'),
]


class Baseline(unittest.TestCase):
    def test_contract(self):
        rows = [{**r, **label} for r, label in zip(MESSAGES, LABELS, strict=True)]
        total, first, second = list(summary(rows))[:3]
        self.assertEqual((total['total'], total['scored'], total['S']), (3, 2, 0))
        self.assertEqual((first['day'], first['S'], second['day'], second['S']),
                         ('2026-01-01', 1, '2026-01-02', -1))
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            html = render(rows, folder, folder).read_text('utf8')
            payload = json.loads(html.split('id="data">')[1].split('</script>')[0])
            self.assertEqual(len(payload['messages']), 3)
            self.assertEqual({r['text'] for r in payload['messages']}, {r['text'] for r in rows})
            for control in ('id="drawer"', 'id="search"', 'id="more"', 'id="relation"'):
                self.assertIn(control, html)

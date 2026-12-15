import json
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from sentiscope.analysis.workflow import analyze_target
from sentiscope.analysis import sentiment
from sentiscope.discussion import validate
from sentiscope.providers import opencode
from sentiscope.providers.settings import Provider, GO


class Shared(unittest.TestCase):
    def test_research_cache_corruption(self):
        task = dict(target='BK9999', name='示例', text='我看好行业')
        label = dict(relevance='相关', short='未知', long='未知', unspecified='涨',
                     emotion='平静', intent='未知', topic='行业', quote='看好行业')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'broken.jsonl').write_text('{broken', 'utf8')
            (folder/'valid.jsonl').write_text(json.dumps(dict(key=opencode.key(task), label=label,
                model=opencode.MODEL, prompt=opencode.VERSION), ensure_ascii=False), 'utf8')
            with warnings.catch_warnings(record=True) as messages:
                warnings.simplefilter('always')
                cache = opencode.load_cache(folder)
            self.assertEqual(len(messages), 1)
            self.assertEqual(opencode.cached_label(cache, task), label)
            cache[opencode.key(task)] = dict(label, quote='不存在')
            self.assertIsNone(opencode.cached_label(cache, task))
            self.assertTrue((folder/'broken.jsonl').exists())

    def test_equal_core_statistics(self):
        rows = [dict(symbol='BK9999', symbol_name='示例', message_id='1', root_id='1',
                     message_type='post', depth=0, source='xueqiu',
                     published_at='2026-01-01T12:00:00+08:00', text='行业看好后市')]
        label = dict(sentiment='积极', evidence='看好后市', action='无', action_time='无',
                     action_quote='', price='无', price_quote='')
        with tempfile.TemporaryDirectory() as tmp, patch.object(opencode, 'request', return_value=({0:label}, 0)):
            root = Path(tmp)
            stats = []
            for name in ('cli', 'desktop'):
                report = analyze_target('BK9999', rows, root/name, root/(name+'.db'), root/'market',
                    provider=Provider(GO, 'test'), key='dummy', online_name=False)
                html = report.read_text('utf8')
                stats.append(json.loads(html.split('id="data">')[1].split('</script>')[0])['overall'])
            self.assertEqual(stats[0], stats[1])

    def test_protocol_boundaries(self):
        for length in (44, 45, 46):
            body = '甲'*length
            for topic in ('字', '两字', '字'*10, '字'*11):
                row = [0, '相关', '涨', '未知', '未知', '平静', '未知', topic, body]
                got = opencode.parse(json.dumps(dict(rows=[row])), [['A', '名', body]])
                self.assertEqual(bool(got), length <= 45 and 2 <= len(topic) <= 10)
        for n in (60, 61):
            body = '甲'*n
            row = [0, '积极', body, '无', '无', '', '无', '']
            self.assertEqual(bool(sentiment.parse(json.dumps(dict(rows=[row])), [['A','名',[],body]])), n == 60)
        snap = dict(metrics={'M1':{}}, evidence={})
        for n in (200, 201):
            answer = dict(text='字'*n, metric_ids=['M1'], support_ids=[], counter_ids=[])
            if n == 200:
                validate(answer, snap, 'draft')
            else:
                with self.assertRaises(ValueError):
                    validate(answer, snap, 'draft')

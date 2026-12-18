import json
import os
import shutil
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from sentiscope.analysis import sentiment as s
from sentiscope.discussion import publish
from sentiscope.analysis.snapshot import freeze
from sentiscope.analysis.workflow import fork_run
from sentiscope.reporting.report import render
from sentiscope.messages import read, write
from sentiscope.providers.settings import Provider, GO
from sentiscope.providers import opencode
from sentiscope.cli import main


def message(i='1', **kw):
    return dict(symbol='BK9999', symbol_name='示例', message_id=i, root_id=i,
                message_type='post', parent_id=None, depth=0, source='xueqiu',
                published_at='2026-01-01T12:00:00+08:00', text='行业需求增长，我看好后市。', **kw)


def infer(key, items, **kwargs):
    rows = [[i, '积极', '我看好后市', '无', '无', '', '涨', '我看好后市']
            for i in range(len(items))]
    return s.parse(json.dumps(dict(rows=rows)), items), 0


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.provider = Provider(GO, 'test-model')
        self.rows = [message()]
        self.db = s.connect(':memory:')
        self.addCleanup(self.db.close)

    def run_label(self, rows=None, **kw):
        return s.annotate(rows or self.rows, self.db, self.root, provider=self.provider, **kw)

    def test_missing_database_and_partial_hit(self):
        with patch.object(opencode, 'request', side_effect=infer):
            self.run_label(key='dummy')
        self.db.execute('DELETE FROM annotations')
        with patch.object(opencode, 'request', side_effect=infer) as call:
            result = self.run_label(self.rows + [message('2')], key='dummy')
        self.assertEqual([r['sentiment'] for r in result], ['积极', '积极'])
        self.assertEqual(len(call.call_args.args[1]), 1)
        self.db.execute('DELETE FROM annotations')
        with patch.object(opencode, 'request', side_effect=AssertionError):
            self.assertEqual(self.run_label([*self.rows, message('2')], infer=False)[0]['sentiment'], '积极')

    def test_changed_model_parent_and_symbol_preserve_files(self):
        reply = dict(message('2'), message_type='comment', root_id='1', parent_id='1', depth=1)
        with patch.object(opencode, 'request', side_effect=infer):
            self.run_label([*self.rows, reply], key='dummy')
        before = (self.root/'labels.jsonl').read_bytes()
        for rows in ([dict(self.rows[0], text='改写父帖'), reply],
                     [dict(r, symbol='BK9998') for r in [*self.rows, reply]]):
            with self.assertRaisesRegex(ValueError, '保留'):
                self.run_label(rows, infer=False)
            self.assertEqual(before, (self.root/'labels.jsonl').read_bytes())
        with self.assertRaisesRegex(ValueError, '保留'):
            s.annotate([*self.rows, reply], self.db, self.root, infer=False,
                       provider=Provider(GO, 'other-model'))

    def test_interruption_and_corrupt_cache(self):
        with patch.object(opencode, 'request', side_effect=infer):
            self.run_label(key='dummy')
        before = (self.root/'labels.jsonl').read_bytes()
        with patch.object(opencode, 'request', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_label([*self.rows, message('2')], key='dummy')
        self.assertEqual(before, (self.root/'labels.jsonl').read_bytes())
        (self.root/'labels.jsonl').unlink()
        self.db.execute('PRAGMA ignore_check_constraints=ON')
        self.db.execute("UPDATE annotations SET sentiment='broken'")
        self.db.execute('PRAGMA ignore_check_constraints=OFF')
        with patch.object(opencode, 'request', side_effect=AssertionError):
            self.assertEqual(self.run_label(infer=False)[0]['sentiment'], '待处理')

    def test_outbound_redaction_and_local_audit(self):
        identity = 'example@example.com 13800138000 https://example.com/private'
        parent = dict(self.rows[0], text='父帖 '+identity+'，看好行业')
        reply = dict(message('2'), message_type='comment', root_id='1', parent_id='1', depth=1,
                     text='我看好后市//@转述甲：观点甲//@转述乙:观点乙 '+identity)
        write(self.root/'messages.jsonl', [parent, reply])
        item = s.payload(reply, {s.uid(parent):parent, s.uid(reply):reply})
        with patch.object(opencode.requests, 'post') as post:
            post.return_value.status_code=200
            post.return_value.json.return_value={'choices':[{'message':{'content':'{}'}}]}
            opencode.complete('dummy', 'prompt', opencode.serialized([item]), provider=self.provider)
            sent = json.dumps(post.call_args.kwargs['json'], ensure_ascii=False)
        for secret in ('转述甲','转述乙','example@example.com','13800138000','https://example.com/private'):
            self.assertNotIn(secret, sent)
        self.assertIn(identity, list(read(self.root/'messages.jsonl'))[0]['text'])
        self.assertIn('观点甲', sent)
        self.assertIn('观点乙', sent)

    def test_publish_failure_preserves_previous_link(self):
        dest = self.root/'discussion'/('a'*24)/('b'*24)
        dest.mkdir(parents=True)
        report = self.root/'index.html'
        report.write_text('<footer><a href="discussion/old.html">研究讨论 · 旧版</a></footer>', 'utf8')
        original = report.read_bytes()
        snap = dict(snapshot_id='s', cutoff=None)
        result = dict(mode='single', turns={}, claim_id='c', previous=None, status='完成', calls=0)
        with patch('sentiscope.reporting.discussion.render', side_effect=OSError('private path')):
            with self.assertRaises(OSError):
                publish(dest, snap, result)
        self.assertEqual(report.read_bytes(), original)
        self.assertFalse((dest/'runs.jsonl').exists())
        self.assertTrue((dest/'publish-errors.jsonl').exists())
        self.assertFalse(list(dest.glob('.ss-*')))

    def test_deep_path_and_replace_failure(self):
        root = self.root
        first = self.root/('a'*45)
        def cleanup_deep():
            target = first.resolve()
            if target.parent != self.root.resolve():
                raise ValueError('temporary target escaped test directory')
            if target.exists():
                path = Path(chr(92)*2+'?'+chr(92)+str(target)) if os.name == 'nt' else target
                shutil.rmtree(path)
        self.addCleanup(cleanup_deep)
        for part in ('a'*45, 'b'*45, 'c'*45):
            root = root/part
        if os.name == 'nt':
            root = Path(chr(92)*2+'?'+chr(92)+str(root.resolve()))
        dest = root/'discussion'/('d'*24)/('e'*24)
        dest.mkdir(parents=True)
        report = root/'index.html'
        report.write_text('<footer>旧入口</footer>', 'utf8')
        snap = dict(snapshot_id='s', cutoff=None)
        result = dict(mode='single', turns={}, claim_id='c', previous=None, status='完成', calls=0)
        def render_page(path, *_):
            path.write_text('页面', 'utf8')
        replace = Path.replace
        def fail_report(path, target):
            if target == report:
                raise OSError('simulated')
            return replace(path, target)
        with patch('sentiscope.reporting.discussion.render', side_effect=render_page), \
                patch.object(Path, 'replace', fail_report):
            with self.assertRaises(OSError):
                publish(dest, snap, result)
        self.assertEqual(report.read_text('utf8'), '<footer>旧入口</footer>')
        entry = next(read(dest/'runs.jsonl'))
        self.assertEqual((dest/entry['page']).read_text('utf8'), '页面')
        self.assertTrue((dest/'publish-errors.jsonl').exists())

    def test_tampered_label_with_unchanged_input_hash(self):
        with patch.object(opencode, 'request', side_effect=infer):
            data = self.run_label(key='dummy')
        write(self.root/'messages.jsonl', self.rows)
        render(data, self.root, self.root)
        labels = list(read(self.root/'labels.jsonl'))
        for changes in (dict(sentiment='消极'), dict(action='买入', action_time='无'),
                        dict(price_quote='不存在的引文')):
            write(self.root/'labels.jsonl', [dict(labels[0], **changes)])
            with self.assertRaisesRegex(ValueError, '标签'):
                freeze(self.root)

    def test_replay_preserves_source_on_mismatch(self):
        source = self.root/'source'
        source.mkdir()
        with patch.object(opencode, 'request', side_effect=infer):
            s.annotate(self.rows, self.db, source, provider=self.provider, key='dummy')
        write(source/'messages.jsonl', self.rows)
        original = (source/'labels.jsonl').read_bytes()
        out = fork_run(source)
        changed = [dict(self.rows[0], text='父帖已修改')]
        self.db.execute('DELETE FROM annotations')
        data = s.annotate(changed, self.db, out, infer=False, provider=self.provider,
                          label_source=source/'labels.jsonl')
        self.assertEqual(data[0]['sentiment'], '待处理')
        self.assertIn('失效', data[0]['reason'])
        self.assertEqual(original, (source/'labels.jsonl').read_bytes())

    def test_offline_cli_without_database_or_network(self):
        source = self.root/'source'
        source.mkdir()
        write(source/'messages.jsonl', self.rows)
        with patch.object(opencode, 'request', side_effect=infer):
            s.annotate(self.rows, self.db, source, provider=self.provider, key='dummy')
        original = {p.name:p.read_bytes() for p in source.iterdir()}
        with chdir(self.root), patch('sys.argv', ['sentiscope','BK9999','--resume',str(source),
                                                  '--offline']), \
                patch('socket.socket.connect', side_effect=AssertionError('network')), \
                patch('requests.get', side_effect=AssertionError('network')), \
                patch('requests.post', side_effect=AssertionError('network')):
            main()
        replay = next(self.root.glob('replay-*'))
        self.assertEqual(list(read(replay/'labels.jsonl'))[0]['sentiment'], '积极')
        self.assertEqual(original, {p.name:p.read_bytes() for p in source.iterdir()})

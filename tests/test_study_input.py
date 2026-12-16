"""Isolated fixture ingestion and production label integrity checks."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentiscope.analysis.sentiment import (LABEL_FIELDS, annotate, connect, label_hash,
    payload, rules_for, uid)
from sentiscope.analysis.study_replay import load_fixture, replay_fixture
from sentiscope.messages import digest, read, write
import sentiscope.providers.opencode as flash


class StudyFixtureInput(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.symbol = self.root / 'BK0088'
        self.symbol.mkdir()
        self.audit = self.symbol / 'audit.csv'
        self.bars = self.root / 'bars.jsonl'
        self._write()

    def _write(self, rows=None, bar_symbol='BK0088', ts_code='399997.SZ'):
        fields = ['message_id', 'message_type', 'published_at', 'sentiment', 'price',
                  'action', 'action_time', 'text', 'author_key', 'evidence']
        values = rows or [dict(message_id='1', message_type='post',
                               published_at='2026-12-11T15:00:00+08:00', sentiment='积极',
                               price='无', action='无', action_time='无',
                               text='must not enter the normalized fixture',
                               author_key='private-author', evidence='private evidence')]
        with self.audit.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(values)
        self.bars.write_text(json.dumps(dict(target=bar_symbol, ts_code=ts_code,
                                             date='2026-12-11', open=1, high=2,
                                             low=1, close=2, pre_close=1,
                                             pct_chg=100, api='index_daily'),
                                        ensure_ascii=False) + '\n', encoding='utf8')

    def test_only_allowlisted_audit_fields_and_local_bar_calendar(self):
        with patch('requests.get', side_effect=AssertionError('network')), \
                patch('requests.post', side_effect=AssertionError('network')):
            fixture = load_fixture('BK0088', self.audit, self.bars)
        self.assertEqual(len(fixture.rows), 1)
        row = fixture.rows[0]
        self.assertEqual((row['symbol'], row['uid'], row['namespace']),
                         ('BK0088', 'BK0088:/post/1', 'post'))
        self.assertNotIn('author_key', row)
        self.assertEqual(set(row), {'symbol', 'message_id', 'namespace', 'uid',
                                    'message_type', 'published_at', 'sentiment', 'price',
                                    'action', 'action_time', 'source'})
        self.assertEqual(fixture.calendar_source, 'fixture_dates')
        self.assertEqual(fixture.calendar, [{'trade_date': '2026-12-11',
                                             'previous_trade_date': None}])

    def test_rejects_wrong_symbol_directory_and_bar_mapping(self):
        with self.assertRaisesRegex(ValueError, '目录'):
            load_fixture('SH601318', self.audit, self.bars)
        with self.assertRaisesRegex(ValueError, '行情'):
            load_fixture('BK0088', self.audit, self.bars, expected_ts_code='000001.SZ')
        self._write(bar_symbol='SH601318')
        with self.assertRaisesRegex(ValueError, '行情'):
            load_fixture('BK0088', self.audit, self.bars)

    def test_rejects_duplicate_composite_keys_and_invalid_labels(self):
        row = dict(message_id='1', message_type='post',
                   published_at='2026-12-11T15:00:00+08:00', sentiment='积极',
                   price='无', action='无', action_time='无')
        self._write([row, row])
        with self.assertRaisesRegex(ValueError, '重复'):
            load_fixture('BK0088', self.audit, self.bars)
        row['sentiment'] = 'not-a-label'
        self._write([row])
        with self.assertRaisesRegex(ValueError, '枚举'):
            load_fixture('BK0088', self.audit, self.bars)

    def test_rejects_timezone_naive_timestamp(self):
        row = dict(message_id='1', message_type='post', published_at='2026-12-11T15:00:00',
                   sentiment='积极', price='无', action='无', action_time='无')
        self._write([row])
        with self.assertRaisesRegex(ValueError, '时区'):
            load_fixture('BK0088', self.audit, self.bars)

    def test_replay_writes_a_new_minimized_output_and_refuses_overwrite(self):
        result = self.root / 'results'
        first = json.loads(self.bars.read_text('utf8'))
        second = dict(first, date='2026-12-14', close=2.1, pct_chg=5)
        self.bars.write_text('\n'.join(json.dumps(row) for row in (first, second))+'\n', 'utf8')
        before = (self.audit.read_bytes(), self.bars.read_bytes())
        with patch('requests.get', side_effect=AssertionError('network')), \
                patch('requests.post', side_effect=AssertionError('network')):
            windows_path = replay_fixture('BK0088', self.audit, self.bars, result)
        rows = list(read(windows_path))
        report_path=windows_path.parents[1]/'index.html'
        self.assertTrue(report_path.exists())
        report_text=report_path.read_text('utf8')
        report_payload=json.loads(report_text.split('id="data">',1)[1].split('</script>',1)[0])
        self.assertEqual(report_payload['study']['manifest']['mode'],'fixture')
        self.assertIn('历史样例',report_text)
        self.assertEqual(report_payload['messages'],[])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['mode'], 'fixture')
        self.assertNotIn('text', rows[0])
        self.assertEqual(before, (self.audit.read_bytes(), self.bars.read_bytes()))
        with self.assertRaises(FileExistsError):
            replay_fixture('BK0088', self.audit, self.bars, result)


class ProductionLabelPairing(unittest.TestCase):
    def setUp(self):
        self.parent = dict(symbol='SH601318', symbol_name='中国平安', message_id='1',
                           message_type='post', root_id='1', parent_id=None, depth=0,
                           source='xueqiu', published_at='2026-12-10T12:00:00+08:00',
                           text='父帖原文', observed_at='2026-12-10T12:01:00+08:00')
        self.reply = dict(symbol='SH601318', symbol_name='中国平安', message_id='2',
                          message_type='comment', root_id='1', parent_id='1', depth=1,
                          source='xueqiu', published_at='2026-12-10T12:02:00+08:00',
                          text='我看好后市', observed_at='2026-12-10T12:03:00+08:00')
        self.messages = [self.parent, self.reply]
        lookup = {uid(row): row for row in self.messages}
        item = payload(self.reply, lookup)
        self.label = dict(symbol='SH601318', namespace='comment', message_id='2',
                          model='test-model', rules='rules-v1', input_hash=digest(
                              'rules-v1' + json.dumps(item, ensure_ascii=False)),
                          sentiment='积极', evidence='我看好后市', action='无', action_time='无',
                          action_quote='', price='无', price_quote='')
        self.label['label_hash'] = label_hash(self.label)

    def test_valid_pair_and_parent_edit_invalidate_input_digest(self):
        from sentiscope.analysis.sentiment import validate_label_pair
        lookup = {uid(row): row for row in self.messages}
        self.assertTrue(validate_label_pair(self.label, self.reply, lookup))
        self.assertFalse(validate_label_pair(self.label, self.reply, lookup,
                                             require_labeled_at=True))
        timestamped = dict(self.label, labeled_at='2026-12-10T12:04:00+08:00')
        self.assertTrue(validate_label_pair(timestamped, self.reply, lookup,
                                            require_labeled_at=True))
        edited = [dict(self.parent, text='改写后的父帖'), self.reply]
        edited_lookup = {uid(row): row for row in edited}
        self.assertFalse(validate_label_pair(self.label, self.reply, edited_lookup))

    def test_wrong_symbol_and_tampered_label_hash_are_rejected(self):
        from sentiscope.analysis.sentiment import validate_label_pair
        lookup = {uid(row): row for row in self.messages}
        self.assertFalse(validate_label_pair(dict(self.label, symbol='SH600000'),
                                             self.reply, lookup))
        tampered = dict(self.label, evidence='不同的引文')
        self.assertFalse(validate_label_pair(tampered, self.reply, lookup))

    def test_partial_pending_label_survives_consecutive_offline_recovery(self):
        lookup={uid(row):row for row in self.messages}
        item=payload(self.reply,lookup)
        provider=flash.PROVIDER
        pending=dict(symbol='SH601318',namespace='comment',message_id='2',
            model=provider.model,rules=rules_for(provider),input_hash=digest(
                rules_for(provider)+json.dumps(item,ensure_ascii=False)),
            sentiment='待处理',reason='响应中断')
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)
            write(out/'labels.jsonl',[pending])
            db=connect(out/'labels.db')
            try:
                first=annotate(self.messages,db,out,infer=False)
                second=annotate(self.messages,db,out,infer=False)
            finally:
                db.close()
            self.assertEqual(first[1]['sentiment'],'待处理')
            self.assertEqual(second[1]['sentiment'],'待处理')
            restored=next(row for row in read(out/'labels.jsonl')
                          if row.get('message_id')=='2')
            self.assertNotIn('evidence',restored)
            self.assertNotIn('label_hash',restored)
            self.assertEqual(restored['reason'],'响应中断')


if __name__ == '__main__':
    unittest.main()

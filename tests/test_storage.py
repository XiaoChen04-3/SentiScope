"""Tests for the unified SQLite storage layer, migrations, and DB-backed rendering."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sentiscope.analysis.snapshot import freeze
from sentiscope.analysis.study_replay import load_fixture
from sentiscope.messages import build, inputs, write
from sentiscope.reporting.report import render
from sentiscope.research.verify import verify as verify_research
from sentiscope.research.viewer import render as render_research
from sentiscope.storage import (
    BUSINESS_TABLES,
    LegacyDatabaseError,
    SCHEMA_VERSION,
    connect_db,
    db_file,
    export_table_csv,
    load_collection_rows,
    load_report_payload,
    load_report_table,
    load_research_table,
    open_db,
    save_collection_rows,
    save_research_table,
)


class StorageTests(unittest.TestCase):
    def test_fresh_nine_table_schema_and_legacy_database_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fresh.db'
            with connect_db(path) as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
                self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0].lower(), 'wal')
                self.assertEqual(conn.execute('PRAGMA foreign_keys').fetchone()[0], 1)
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, BUSINESS_TABLES)
                self.assertEqual(len(tables), 9)

            legacy_path = Path(tmp) / 'legacy.db'
            legacy = sqlite3.connect(legacy_path)
            legacy.execute('CREATE TABLE labels(uid TEXT PRIMARY KEY)')
            legacy.commit()
            legacy.close()
            with self.assertRaises(LegacyDatabaseError):
                open_db(legacy_path)

    def test_collection_sqlite_inputs_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [
                dict(id='10', symbol='BK0088', time_cn='2026-12-10T10:00:00+08:00',
                     observed_at='2026-12-10T10:05:00+08:00', text='第一条'),
                dict(id='10', symbol='BK0088', time_cn='2026-12-10T10:00:00+08:00',
                     observed_at='2026-12-10T10:05:00+08:00', text='第一条'),
                dict(id='11', symbol='BK0088', time_cn='2026-12-10T11:00:00+08:00',
                     observed_at='2026-12-10T11:05:00+08:00', text='第二条'),
            ]
            save_collection_rows(root, 'BK0088', rows)
            db_path = db_file(root)
            loaded = load_collection_rows(db_path, symbol='BK0088')
            self.assertEqual([r['id'] for r in loaded], ['10', '11'])
            ingested = list(inputs([db_path]))
            self.assertEqual([r['id'] for r in ingested], ['10', '11'])
            tasks = build([db_path], root, '2026-12-11T00:00:00+08:00', 'published', 'BK0088')
            self.assertEqual(len(tasks), 2)

    def test_report_html_reads_from_sqlite_without_csv_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rows = [
                dict(
                    symbol='SH601318', symbol_name='中国平安', message_id='101',
                    root_id='101', message_type='post', depth=0, source='xueqiu',
                    published_at='2026-12-11T10:00:00+08:00',
                    observed_at='2026-12-11T10:01:00+08:00',
                    text='=HYPERLINK("x") 看好中国平安', sentiment='积极',
                    evidence='看好中国平安', action='买入', action_time='当前',
                    action_quote='看好中国平安', price='涨', price_quote='看好中国平安',
                    url='https://xueqiu.com/1/101',
                )
            ]
            html_path = render(rows, out, out)
            self.assertTrue(html_path.exists())
            self.assertEqual(list(out.glob('*.csv')), [])
            db_path = db_file(out)
            self.assertTrue(db_path.exists())
            payload = load_report_payload(db_path)
            embedded = json.loads(html_path.read_text('utf8').split('id="data">', 1)[1].split('</script>', 1)[0])
            self.assertEqual(embedded['overall'], payload['overall'])
            self.assertEqual(embedded['messages'][0]['message_id'], '101')
            self.assertFalse(embedded['has_csv_files'])
            self.assertEqual(len(load_report_table(db_path, 'audit')), 1)

            # On-demand CSV export remains available when explicitly requested.
            exported = export_table_csv(db_path, 'audit', out / 'manual_export.csv')
            self.assertTrue(exported.exists())
            self.assertIn("'=HYPERLINK", exported.read_text('utf-8-sig'))

    def test_snapshot_and_study_replay_support_sqlite_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sym_dir = root / 'BK0088'
            sym_dir.mkdir()
            msg = dict(
                source='xueqiu', symbol='BK0088', symbol_name='白酒板块',
                message_id='1', root_id='1', parent_id=None, message_type='post',
                depth=0, published_at='2026-12-11T10:00:00+08:00',
                observed_at='2026-12-11T10:01:00+08:00',
                text='看好白酒板块', url='https://xueqiu.com/1/1',
            )
            label = dict(
                symbol='BK0088', namespace='post', message_id='1',
                model='test-model', rules='r1', input_hash='',
                sentiment='积极', evidence='看好白酒板块',
                action='无', action_time='无', action_quote='',
                price='无', price_quote='',
            )
            from sentiscope.analysis.sentiment import label_hash, payload as msg_payload, rules_for
            from sentiscope.messages import digest
            from sentiscope.providers.settings import GO, Provider
            rules = rules_for(Provider(GO, 'test-model'))
            label['rules'] = rules
            label['input_hash'] = digest(rules + json.dumps(msg_payload(msg, {'BK0088:/post/1': msg}), ensure_ascii=False))
            label['label_hash'] = label_hash(label)
            write(sym_dir / 'messages.jsonl', [msg])
            write(sym_dir / 'labels.jsonl', [label])
            merged = [{**msg, **label}]
            render(merged, sym_dir, sym_dir)
            snap = freeze(sym_dir)
            self.assertEqual(snap['code'], 'BK0088')

            bars = root / 'bars.jsonl'
            write(bars, [dict(
                target='BK0088', ts_code='399997.SZ', api='index_daily',
                date='2026-12-11', open=10.0, high=11.0, low=9.5, close=10.5,
                pre_close=10.0, pct_chg=5.0,
            )])
            fixture = load_fixture('BK0088', db_file(sym_dir), bars)
            self.assertEqual(len(fixture.rows), 1)
            self.assertEqual(fixture.rows[0]['sentiment'], '积极')

    def test_research_viewer_and_verify_from_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            db_path = db_file(base)
            row = dict(
                target='BK0088', horizon='stance', total=1, n=1, known=1,
                bull=1, bear=0, neutral=0, unknown=0, pending=0, copies=0,
                off_target=0, uncertain=0, empty=0, eligible=1, S=1.0,
                bull_coverage=None, bear_coverage=None,
            )
            save_research_table(db_path, 'overview', [row])
            save_research_table(db_path, 'clusters', [dict(row, cluster='T001')])
            save_research_table(db_path, 'by_day', [dict(row, day='2026-12-11')])
            save_research_table(db_path, 'daily_market', [dict(
                target='BK0088', day='2026-12-11', total=1, n=1, known=1, S=1.0,
                status='有日线', close=105.0, pre_close=100.0, pct_chg=5.0,
            )])
            save_research_table(db_path, 'examples', [dict(target='BK0088', cluster='T001', size=1, topic='估值')])
            save_research_table(db_path, 'timeline', [dict(row, minutes=1440, end='2026-12-11T15:00:00+08:00')])
            save_research_table(db_path, 'topic_timeline', [dict(row, cluster='T001', minutes=1440, end='2026-12-11T15:00:00+08:00')])
            write(base / 'labels.jsonl', [dict(
                mid='1', version='v1', target='BK0088', name='白酒板块',
                at='2026-12-11T10:00:00+08:00', observed='2026-12-11T10:01:00+08:00',
                stance='涨', screened='涨', short='未知', long='未知', unspecified='涨',
                cluster='T001', emotion='平静', intent='未知', topic='估值',
                quote='看好白酒', text='看好白酒', review_flags=[], state='有效',
                model_clipped=False,
            )])
            write(base / 'trace.jsonl', [dict(version='v1', mid='1', url='https://xueqiu.com/1/1')])
            write(base / 'pending.jsonl', [])
            (base / 'manifest.json').write_text(json.dumps(dict(
                clock='published', model='m', cutoff='2026-12-12T00:00:00+08:00',
                focus='BK0088', targets=1, messages=1, states={'有效': 1}, files={},
            )), 'utf8')
            render_research(base)
            self.assertTrue((base / 'index.html').exists())
            self.assertEqual(list(base.glob('*.csv')), [])
            self.assertEqual(len(load_research_table(db_path, 'overview')), 1)
            verify_research(base)


if __name__ == '__main__':
    unittest.main()

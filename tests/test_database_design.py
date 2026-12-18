"""Acceptance tests for the empty-start nine-table database and publication rules."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sentiscope.analysis.sentiment import payload as label_payload, rules_for
from sentiscope.providers.settings import GO, Provider
from sentiscope.storage import (
    BUSINESS_TABLES,
    begin_analysis_run,
    connect_db,
    load_annotation,
    save_annotation,
    save_report_bundle,
    upsert_canonical_messages,
)


class NineTableDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'sentiscope.db'
        self.symbol = 'SH601318'

    def test_schema_has_nine_business_tables_and_enforces_relationships(self):
        with connect_db(self.db) as conn:
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(names, BUSINESS_TABLES)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO stocks(exchange,code,name,asset_type) VALUES('SH','12','bad','stock')")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO trading_calendar VALUES('SH','2026-02-30',1,'test','2026-02-01T00:00:00Z')")

    def test_annotation_reuse_requires_current_body_and_full_input(self):
        row = dict(source='xueqiu', symbol=self.symbol, message_id='p-1', root_id='p-1',
                   message_type='post', published_at='2026-12-14T10:00:00+08:00',
                   observed_at='2026-12-14T10:01:00+08:00', text='看好中国平安',
                   symbol_name='中国平安')
        provider = Provider(GO, 'test-model')
        item = label_payload(row, {self.symbol + ':/post/p-1': row})
        rules = rules_for(provider)
        label = dict(symbol=self.symbol, namespace='post', message_id='p-1',
                     model=provider.model, rules=rules,
                     input_hash=hashlib.sha256((rules + json.dumps(item, ensure_ascii=False)).encode()).hexdigest()[:24],
                     labeled_at='2026-12-14T10:02:00+08:00', sentiment='积极', evidence='看好中国平安',
                     price='无', price_quote='', action='无', action_time='无', action_quote='')
        with connect_db(self.db) as conn:
            upsert_canonical_messages(conn, [row])
            self.assertTrue(save_annotation(conn, row, item, label))
            cached = load_annotation(conn, row, item, model=provider.model, rules=rules)
            self.assertEqual(cached['sentiment'], '积极')
            changed = dict(row, text='已经改成谨慎')
            upsert_canonical_messages(conn, [changed])
            changed_item = label_payload(changed, {self.symbol + ':/post/p-1': changed})
            self.assertIsNone(load_annotation(conn, changed, changed_item,
                                              model=provider.model, rules=rules))

    def _study(self, *, pct_chg=1.0, close=11.0, total=1):
        day = '2026-12-14'
        cycle = dict(window_id='cycle-1', kind='cycle', trade_date=day,
                     start='2026-12-11T15:00:00+08:00', end='2026-12-14T15:00:00+08:00',
                     is_complete=True, coverage_status='complete', total=total,
                     scored=total, positive=total, negative=0, neutral=0, mixed=0,
                     S=1.0 if total else None, E_n=0, E=None, B_n=0, B=None,
                     close=close, pct_chg=pct_chg)
        return dict(
            status='ready',
            manifest=dict(symbol=self.symbol, schema_version='study-1', mode='review',
                          research_path='pricing', snapshot_id='a' * 64, input_hash='b' * 64,
                          config={'rule_version': 'study-1'}),
            windows=[cycle], events=[], evidence=[], local=[],
            daily_judgments=[dict(
                trade_date=day, status='summary_only',
                final=dict(needs_research=False, regime='普通波动', summary='情绪与行情均有观测', reason='无需核查'),
                stages={'summary': {'status': 'complete'}},
            )],
            period=dict(status='complete', start=day, end=day, days=[dict(date=day)],
                        model='test-model', input_hash='c' * 64,
                        finding=dict(headline='区间样本有限', assessment='只总结已发布日研',
                                     pricing='缺少方向线索', limitation='继续观察', dates=[day])),
        )

    def _market(self, *, include_bar=True):
        day = '2026-12-14'
        return dict(
            symbol=self.symbol,
            bars=([dict(target=self.symbol, ts_code='601318.SH', api='daily', date=day,
                        fetched_at='2026-12-14T15:01:00+08:00', close=11.0,
                        pre_close=10.8, pct_chg=1.85, price_basis='unadjusted',
                        source='fixture-market')] if include_bar else []),
            history=[], benchmarks={}, optional={},
            calendar=[dict(exchange='SH', cal_date='20261214', is_open=1,
                           fetched_at='2026-12-14T18:00:00+08:00', source='fixture-calendar')],
        )

    def test_run_generation_cas_and_period_basis(self):
        config = {'rule_version': 'study-1', 'analysis_mode': 'facts'}
        old_run = begin_analysis_run(self.db, self.symbol, config=config,
                                     start_date='2026-12-14', end_date='2026-12-14')
        new_run = begin_analysis_run(self.db, self.symbol, config=config,
                                     start_date='2026-12-14', end_date='2026-12-14')
        for run_id, study, market in (
            (new_run, self._study(), self._market()),
            (old_run, self._study(pct_chg=-1.0, close=10.0), self._market()),
        ):
            save_report_bundle(
                self.db, run_id=str(run_id), analysis_run_id=run_id,
                payload={'code': self.symbol, 'name': '中国平安'},
                summary_rows=[dict(scope='全部', day='2026-12-14', total=1)],
                study=study, market_data=market, report_dir=self.root / str(run_id),
            )
        with connect_db(self.db) as conn:
            daily = conn.execute('SELECT * FROM daily_reviews WHERE stock_id=1').fetchone()
            self.assertEqual(daily['run_id'], new_run)
            self.assertEqual(daily['market_state'], 'available')
            period = conn.execute('SELECT * FROM period_reviews WHERE stock_id=1').fetchone()
            self.assertEqual(period['run_id'], new_run)
            self.assertEqual(json.loads(period['basis_json'])[0]['run_id'], new_run)
            states = {row['status'] for row in conn.execute('SELECT status FROM analysis_runs')}
            self.assertEqual(states, {'published', 'superseded'})
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_missing_market_does_not_replace_published_market_row(self):
        config = {'rule_version': 'study-1'}
        first = begin_analysis_run(self.db, self.symbol, config=config,
                                   start_date='2026-12-14', end_date='2026-12-14')
        later = begin_analysis_run(self.db, self.symbol, config=config,
                                   start_date='2026-12-14', end_date='2026-12-14')
        for run_id, study, market in (
            (first, self._study(), self._market()),
            (later, self._study(pct_chg=None, close=None), self._market(include_bar=False)),
        ):
            save_report_bundle(
                self.db, run_id=str(run_id), analysis_run_id=run_id,
                payload={'code': self.symbol},
                summary_rows=[dict(scope='全部', day='2026-12-14', total=1)],
                study=study, market_data=market, report_dir=self.root / str(run_id),
            )
        with connect_db(self.db) as conn:
            daily = conn.execute('SELECT * FROM daily_reviews WHERE stock_id=1').fetchone()
            self.assertEqual(daily['run_id'], first)
            self.assertEqual(daily['market_state'], 'available')
            self.assertEqual(conn.execute(
                'SELECT status FROM analysis_runs WHERE run_id=?', (later,)).fetchone()[0], 'superseded')


if __name__ == '__main__':
    unittest.main()

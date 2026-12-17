"""Unit tests for F1 report payload contract and HTML rendering split."""
import json
import tempfile
import unittest
from pathlib import Path

from sentiscope.analysis.authors import LONG_CHARS, LONG_WEIGHT, MIN_FANS
from sentiscope.reporting.report import (
    REPORT_SCHEMA,
    TEMPLATE_VERSION,
    build_report_payload,
    render,
    render_html,
)


def _msg(message_id, message_type='post', published_at='2026-12-11T10:00:00+08:00',
         sentiment='积极', price='涨', action='无', action_time='无', symbol='SH601318'):
    return dict(
        symbol=symbol,
        symbol_name='中国平安' if symbol == 'SH601318' else None,
        message_id=str(message_id),
        root_id='1',
        parent_id='1' if message_type == 'reply' else None,
        message_type=message_type,
        depth=1 if message_type == 'reply' else 0,
        source='xueqiu',
        published_at=published_at,
        observed_at=published_at,
        text='测试发言 ' + str(message_id),
        url=f'https://xueqiu.com/1/{message_id}',
        sentiment=sentiment,
        evidence='测试发言',
        action=action,
        action_time=action_time,
        action_quote='测试' if action != '无' else '',
        price=price,
        price_quote='测试' if price != '无' else '',
        reason='',
        model='test-model',
        is_truncated=False,
    )


class ReportPayloadTests(unittest.TestCase):
    def test_post_summary_and_post_days_exclude_replies(self):
        rows = [
            _msg('1', 'post', '2026-12-11T10:00:00+08:00', sentiment='积极', price='涨', action='买入', action_time='当前'),
            _msg('2', 'reply', '2026-12-11T10:05:00+08:00', sentiment='消极', price='跌', action='卖出', action_time='当前'),
            _msg('3', 'reply', '2026-12-12T10:00:00+08:00', sentiment='消极', price='跌'),
        ]
        market_data = dict(
            ts_code='601318.SH',
            bars=[dict(target='SH601318', ts_code='601318.SH', date='2026-12-11',
                       close=55.0, pct_chg=1.2, fetched_at='2026-12-11T16:00:00+08:00')],
        )
        payload = build_report_payload(rows, market_data=market_data)
        self.assertEqual(payload['report_schema'], REPORT_SCHEMA)
        self.assertEqual(payload['template_version'], TEMPLATE_VERSION)
        self.assertEqual(payload['overall']['total'], 3)
        self.assertEqual(payload['post_summary']['total'], 1)
        self.assertEqual(payload['post_summary']['S'], 1.0)
        self.assertEqual(payload['post_summary']['E'], 1.0)
        self.assertEqual(payload['post_summary']['B'], 1.0)
        self.assertEqual(len(payload['days']), 2)
        self.assertEqual(len(payload['post_days']), 1)
        self.assertEqual(payload['post_days'][0]['day'], '2026-12-11')
        self.assertEqual(payload['post_days'][0]['close'], 55.0)
        self.assertEqual(payload['coverage']['posts_range'], ['2026-12-11T10:00:00+08:00', '2026-12-11T10:00:00+08:00'])

    def test_replies_only_keeps_post_summary_empty_with_reason(self):
        rows = [_msg('10', 'reply', '2026-12-11T10:05:00+08:00', sentiment='积极')]
        payload = build_report_payload(rows)
        self.assertEqual(payload['overall']['total'], 1)
        self.assertEqual(payload['post_summary']['total'], 0)
        self.assertIsNone(payload['post_summary']['S'])
        self.assertEqual(payload['post_days'], [])
        self.assertFalse(payload['coverage']['has_posts'])
        self.assertTrue(payload['coverage']['has_replies'])
        self.assertIn('回复', payload['limits']['empty_post_reason'])

    def test_study_time_series_filters_prewarm_and_keeps_prices_only_for_cycles(self):
        rows = [
            _msg('1', 'post', '2026-12-11T10:00:00+08:00', sentiment='积极', price='涨', action='买入', action_time='当前'),
            _msg('2', 'post', '2026-12-12T10:00:00+08:00', sentiment='消极', price='跌', action='卖出', action_time='当前'),
        ]
        study = dict(
            status='ready',
            agent_status='complete',
            manifest=dict(
                schema_version='study-1',
                symbol='SH601318',
                market_type='个股',
                ts_code='601318.SH',
                is_proxy=False,
                mode='review',
                decision_at=None,
                latest_complete_trade_date='2026-12-11',
                coverage=['2026-12-11T10:00:00+08:00', '2026-12-12T10:00:00+08:00'],
                config=dict(s_min=10, e_min=5, b_min=5),
                granularity=dict(kind='cycle', span=1, short_sample=False),
                window_count=5,
                event_count=1,
                selected_events=1,
                http_calls=0,
                snapshot_id='snap-1',
            ),
            windows=[
                dict(
                    window_id='prewarm-cycle', kind='cycle', trade_date='2026-08-01',
                    start='2026-07-31T15:00:00+08:00', end='2026-08-01T15:00:00+08:00',
                    total=0, scored=0, S=None, E=None, E_n=0, B=None, B_n=0,
                    close=50.0, pct_chg=0.5, is_complete=False, coverage_status='partial',
                ),
                dict(
                    window_id='cycle-12-11', kind='cycle', trade_date='2026-12-11',
                    start='2026-12-10T15:00:00+08:00', end='2026-12-11T15:00:00+08:00',
                    total=1, scored=1, positive=1, negative=0, neutral=0,
                    price_up=1, price_down=0, price_flat=0,
                    buy=1, add=0, sell=0, reduce=0, hold=0, wait=0,
                    S=1.0, E=1.0, E_n=1, B=1.0, B_n=1,
                    price_trade_n=1, price_trade_same=1, price_trade_diff=0,
                    authors=1, key_coverage=1.0,
                    open=54.5, high=55.5, low=54.0, close=55.0, pre_close=54.0, pct_chg=1.85,
                    is_complete=True, coverage_status='complete', market_event_status='complete',
                ),
                dict(
                    window_id='hour-12-11', kind='hour', trade_date='2026-12-11',
                    start='2026-12-11T09:30:00+08:00', end='2026-12-11T10:30:00+08:00',
                    total=1, scored=1, positive=1, negative=0, neutral=0,
                    S=1.0, E=1.0, E_n=1, B=1.0, B_n=1,
                    close=55.0, pct_chg=1.85,  # must be nulled on non-cycle
                    is_complete=True, coverage_status='complete',
                ),
                dict(
                    window_id='cycle-12-12-gap', kind='cycle', trade_date='2026-12-12',
                    start='2026-12-11T15:00:00+08:00', end='2026-12-12T15:00:00+08:00',
                    total=1, scored=1, positive=0, negative=1, neutral=0,
                    S=-1.0, E=-1.0, E_n=1, B=-1.0, B_n=1,
                    close=None, pct_chg=None,
                    is_complete=False, coverage_status='partial', market_event_status='missing_target_bar',
                ),
            ],
            events=[],
            evidence=[],
            local=[],
            agents={},
        )
        payload = build_report_payload(rows, study=study)
        ts_rows = payload['study']['time_series']
        ids = [w['window_id'] for w in ts_rows]
        self.assertNotIn('prewarm-cycle', ids)
        self.assertEqual(ids, ['cycle-12-11', 'hour-12-11', 'cycle-12-12-gap'])
        cycle_row = ts_rows[0]
        self.assertEqual(cycle_row['close'], 55.0)
        self.assertEqual(cycle_row['pct_chg'], 1.85)
        self.assertEqual(cycle_row['positive'], 1)
        self.assertEqual(cycle_row['buy'], 1)
        self.assertEqual(cycle_row['price_trade_n'], 1)
        self.assertEqual(cycle_row['authors'], 1)
        hour_row = ts_rows[1]
        self.assertIsNone(hour_row.get('close'))
        self.assertIsNone(hour_row.get('pct_chg'))
        self.assertEqual(payload['study']['manifest']['config'], dict(s_min=10, e_min=5, b_min=5))
        self.assertEqual(payload['coverage']['complete_cycle_count'], 1)
        self.assertEqual(payload['limits']['author_rules']['long_chars'], LONG_CHARS)
        self.assertEqual(payload['limits']['author_rules']['min_fans'], MIN_FANS)
        self.assertEqual(payload['limits']['author_rules']['long_weight'], LONG_WEIGHT)

    def test_render_html_includes_template_version_and_missing_name_uses_code(self):
        rows = [_msg('1', 'post', symbol='SZ000001')]
        payload = build_report_payload(rows)
        self.assertEqual(payload['name'], 'SZ000001')
        html = render_html(payload)
        self.assertIn(f'name="sentiscope-template-version" content="{TEMPLATE_VERSION}"', html)

    def test_render_writes_sqlite_without_csv_and_matches_split_payload(self):
        from sentiscope.storage import db_file, load_report_payload, load_report_table
        rows = [_msg('1', 'post', sentiment='积极')]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = render(rows, out, out)
            self.assertTrue(path.exists())
            self.assertEqual(list(out.glob('*.csv')), [])
            db_path = db_file(out)
            self.assertTrue(db_path.exists())
            for table_name in ('summary', 'daily_signals', 'actions', 'audit', 'joint'):
                self.assertTrue(load_report_table(db_path, table_name), table_name)
            db_payload = load_report_payload(db_path)
            data = json.loads(path.read_text('utf8').split('id="data">', 1)[1].split('</script>', 1)[0])
            self.assertEqual(data['report_schema'], REPORT_SCHEMA)
            self.assertEqual(data['post_summary']['total'], 1)
            self.assertFalse(data['has_csv_files'])
            self.assertEqual(data['overall'], db_payload['overall'])


if __name__ == '__main__':
    unittest.main()

"""Tests for F3 SVG chart rendering, single-cycle mode, boundaries, and card linkage."""
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import build_report_payload, render_html


def _post(mid, day):
    return dict(
        symbol='SH601318', symbol_name='中国平安', message_id=str(mid),
        root_id=str(mid), message_type='post', depth=0, source='xueqiu',
        published_at=f'{day}T10:00:00+08:00', observed_at=f'{day}T10:05:00+08:00',
        text='测试 ' + str(mid), url=f'https://xueqiu.com/1/{mid}',
        sentiment='积极', evidence='测试', action='无', action_time='无', price='涨',
    )


def _multi_cycle_study():
    w1 = dict(
        window_id='w1', kind='cycle', trade_date='2026-12-11',
        start='2026-12-10T15:00:00+08:00', end='2026-12-11T15:00:00+08:00',
        total=20, scored=12, S=0.5, E=0.4, E_n=6, B=None, B_n=0,
        close=54.98, pct_chg=-0.04, is_complete=True, coverage_status='complete',
    )
    w2 = dict(
        window_id='w2', kind='cycle', trade_date='2026-12-14',
        start='2026-12-11T15:00:00+08:00', end='2026-12-14T15:00:00+08:00',
        total=25, scored=14, S=-0.2, E=0.2, E_n=5, B=-0.6, B_n=5,
        close=54.80, pct_chg=-0.33, is_complete=True, coverage_status='complete',
    )
    w3 = dict(
        window_id='w3', kind='cycle', trade_date='2026-12-15',
        start='2026-12-14T15:00:00+08:00', end='2026-12-15T15:00:00+08:00',
        total=40, scored=20, S=0.6, E=0.8, E_n=8, B=-0.5, B_n=6,
        price_trade_n=0, price_trade_diff=0,
        close=53.40, pct_chg=-2.55, is_complete=True, coverage_status='complete',
    )
    e_old = dict(
        event_id='evt_11', symbol='SH601318', window_id='w1', trade_date='2026-12-11',
        kind='cycle', rules=['optimism_up'], eligibility='reviewable',
        reason_codes=[], metric_ids=['M001'], metric_facts={}, evidence_ids=[],
        research_question='旧事件问题',
    )
    e_new = dict(
        event_id='evt_15a', symbol='SH601318', window_id='w3', trade_date='2026-12-15',
        kind='cycle', rules=['optimism_down'], eligibility='reviewable',
        reason_codes=[], metric_ids=['M001', 'M004'], metric_facts={}, evidence_ids=[],
        research_question='乐观是在下跌前还是下跌后？',
    )
    e_blk = dict(
        event_id='evt_15b', symbol='SH601318', window_id='w3', trade_date='2026-12-15',
        kind='cycle', rules=['expectation_action_gap'], eligibility='blocked',
        reason_codes=['insufficient_e'], metric_ids=['M002', 'M003'], metric_facts={}, evidence_ids=[],
        research_question='背离问题',
    )
    return dict(
        status='ready', agent_status='complete',
        manifest=dict(
            symbol='SH601318', ts_code='601318.SH', market_type='个股', is_proxy=False,
            mode='review', latest_complete_trade_date='2026-12-15',
            coverage=['2026-12-11T10:00:00+08:00', '2026-12-15T10:00:00+08:00'],
            config=dict(s_min=10, e_min=5, b_min=5),
            granularity=dict(kind='cycle', span=1, short_sample=False),
        ),
        windows=[w1, w2, w3],
        events=[e_old, e_new, e_blk],
        evidence=[], local=[], agents={},
    )


def _single_cycle_study():
    segs = [
        dict(window_id='c0', kind='cycle', trade_date='2026-12-14',
             start='2026-12-11T15:00:00+08:00', end='2026-12-14T15:00:00+08:00',
             total=50, scored=20, S=0.14, E=0.3, E_n=10, B=0.2, B_n=5,
             close=7405.38, pct_chg=0.79, is_complete=False, coverage_status='partial'),
        dict(window_id='pre0', kind='pre', trade_date='2026-12-14',
             start='2026-12-11T15:00:00+08:00', end='2026-12-14T09:30:00+08:00',
             total=30, scored=12, S=0.12, E=0.2, E_n=6, B=0.0, B_n=2, is_complete=False, coverage_status='partial'),
        dict(window_id='half0_am', kind='half', trade_date='2026-12-14',
             start='2026-12-14T09:30:00+08:00', end='2026-12-14T11:30:00+08:00',
             total=10, scored=4, S=0.25, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='l0', kind='lunch', trade_date='2026-12-14',
             start='2026-12-14T11:30:00+08:00', end='2026-12-14T13:00:00+08:00',
             total=5, scored=2, S=0.5, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='half0_pm', kind='half', trade_date='2026-12-14',
             start='2026-12-14T13:00:00+08:00', end='2026-12-14T15:00:00+08:00',
             total=5, scored=2, S=0.0, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='c1', kind='cycle', trade_date='2026-12-15',
             start='2026-12-14T15:00:00+08:00', end='2026-12-15T15:00:00+08:00',
             total=100, scored=40, S=-0.01, E=0.36, E_n=22, B=-0.33, B_n=6,
             close=7289.23, pct_chg=-1.57, is_complete=True, coverage_status='complete'),
        dict(window_id='pre1', kind='pre', trade_date='2026-12-15',
             start='2026-12-14T15:00:00+08:00', end='2026-12-15T09:30:00+08:00',
             total=40, scored=15, S=0.2, E=0.5, E_n=8, B=0.0, B_n=2, is_complete=True),
        dict(window_id='half1_am', kind='half', trade_date='2026-12-15',
             start='2026-12-15T09:30:00+08:00', end='2026-12-15T11:30:00+08:00',
             total=27, scored=10, S=-0.5, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='l1', kind='lunch', trade_date='2026-12-15',
             start='2026-12-15T11:30:00+08:00', end='2026-12-15T13:00:00+08:00',
             total=10, scored=5, S=0.4, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='half1_pm', kind='half', trade_date='2026-12-15',
             start='2026-12-15T13:00:00+08:00', end='2026-12-15T15:00:00+08:00',
             total=23, scored=10, S=0.3, E=None, E_n=0, B=None, B_n=0, is_complete=True),
        dict(window_id='ses1', kind='session', trade_date='2026-12-15',
             start='2026-12-15T09:30:00+08:00', end='2026-12-15T15:00:00+08:00',
             total=60, scored=25, S=-0.1, E=0.2, E_n=14, B=-0.5, B_n=4, is_complete=True),
    ]
    return dict(
        status='ready', agent_status='complete',
        manifest=dict(
            symbol='BK0088', ts_code='399997.SZ', market_type='中证白酒指数（板块代理）',
            is_proxy=True, mode='review', latest_complete_trade_date='2026-12-15',
            coverage=['2026-12-14T10:00:00+08:00', '2026-12-15T15:00:00+08:00'],
            config=dict(s_min=10, e_min=5, b_min=5),
            granularity=dict(kind='half', span=1, short_sample=True),
        ),
        windows=segs,
        events=[],
        evidence=[], local=[], agents={},
    )


class ReportChartTests(unittest.TestCase):
    def test_chart_js_embedded_and_safe(self):
        root = Path(__file__).parents[1]
        chart_file = root / 'sentiscope' / 'reporting' / 'chart.js'
        self.assertTrue(chart_file.exists())
        self.assertNotIn('innerHTML', chart_file.read_text('utf8'))
        self.assertIn('chart.js', (root / 'sentiscope' / 'package_windows.py').read_text('utf8'))
        html = render_html(build_report_payload([_post(1, '2026-12-15')], study=_multi_cycle_study()))
        self.assertIn('SentiChartRender', html)

    @unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
    def test_browser_chart_interactions_and_boundaries(self):
        from playwright.sync_api import sync_playwright
        rows = [_post(1, '2026-12-11'), _post(2, '2026-12-14'), _post(3, '2026-12-15')]
        html_multi = render_html(build_report_payload(rows, study=_multi_cycle_study()))
        html_single = render_html(build_report_payload([_post(1, '2026-12-15')], study=_single_cycle_study()))

        # 1-point boundary & empty study boundary
        one_pt_study = _multi_cycle_study()
        one_pt_study['windows'] = [one_pt_study['windows'][2]]
        one_pt_study['events'] = []
        html_one = render_html(build_report_payload([_post(1, '2026-12-15')], study=one_pt_study))

        empty_study = _multi_cycle_study()
        empty_study['windows'] = []
        empty_study['events'] = []
        empty_study['manifest']['mode'] = 'fixture'
        html_empty = render_html(build_report_payload([], study=empty_study))
        html_fallback_days = render_html(build_report_payload([_post(1, '2026-12-15')], study=empty_study))

        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = Path(tmp)
            (root / 'multi.html').write_text(html_multi, 'utf8')
            (root / 'single.html').write_text(html_single, 'utf8')
            (root / 'one.html').write_text(html_one, 'utf8')
            (root / 'empty.html').write_text(html_empty, 'utf8')
            (root / 'days.html').write_text(html_fallback_days, 'utf8')
            browser = pw.chromium.launch(channel='msedge', headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))

                # Multi-cycle SVG line + bars + S/E/B toggle + date click + stepper
                page.goto((root / 'multi.html').as_uri(), wait_until='load')
                self.assertEqual(page.locator('#chart svg polyline').count(), 1)
                self.assertNotIn('NaN', page.locator('#chart').inner_html())
                # Multi-event marker count badge '2' on 12-15
                self.assertIn('2', page.locator('#chart svg').text_content())

                # Switch S -> E preserves selected 12/15 and updates legend
                page.locator('#seg button', has_text='E 预期').click()
                self.assertIn('正向预期', page.locator('#legend').inner_text())
                self.assertIn('12/15', page.locator('#focus').inner_text())

                # Click 12/14 (no event) -> switches focus card to 交易周期快照
                page.locator('#chart [data-window-id="w2"]').click()
                self.assertIn('交易周期快照', page.locator('#focus').inner_text())

                # Click 12/15 again, then click '上一事件' stepper -> moves to evt_11 (12/11)
                page.locator('#chart [data-window-id="w3"]').click()
                page.locator('#focus button[aria-label="上一事件"]').click()
                self.assertIn('乐观伴随上涨', page.locator('#focus').inner_text())

                # Sessions mode: alternating open & break intervals across days with daily close price overlay
                page.goto((root / 'single.html').as_uri(), wait_until='load')
                self.assertEqual(page.locator('#chart svg polyline').count(), 1)
                self.assertIn('整日周期基准', page.locator('#legend').inner_text())
                self.assertIn('开盘与休市时段', page.locator('#studyGrain').inner_text())
                self.assertNotIn('单周期六段', page.locator('#studyGrain').inner_text())
                chart_txt = page.locator('#chart svg').text_content()
                for lbl in ('12/14', '12/15', '休市', '上午', '午休', '下午'):
                    self.assertIn(lbl, chart_txt)
                self.assertIn('7289.23', page.locator('#hint').inner_text())

                # Single closing point: circle exists, NO polyline
                page.goto((root / 'one.html').as_uri(), wait_until='load')
                self.assertEqual(page.locator('#chart svg polyline').count(), 0)
                self.assertGreaterEqual(page.locator('#chart svg circle').count(), 1)
                self.assertNotIn('NaN', page.locator('#chart').inner_html())

                # Empty windows with posts: falls back to natural days
                page.goto((root / 'days.html').as_uri(), wait_until='load')
                self.assertIn('12/15', page.locator('#chart svg').text_content())
                self.assertNotIn('NaN', page.locator('#chart').inner_html())

                # Empty windows and no posts: clean empty state, no NaN
                page.goto((root / 'empty.html').as_uri(), wait_until='load')
                self.assertIn('暂无', page.locator('#chart').inner_text())
                self.assertNotIn('NaN', page.locator('#chart').inner_html())

                self.assertFalse(errors, errors)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

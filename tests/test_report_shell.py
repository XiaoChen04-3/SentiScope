"""Tests for F2 report shell, KPI sparklines, accessible tabs, and 1440x900 layout anchors."""
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import build_report_payload, render_html


def _post(message_id, day, sentiment='积极', price='涨', action='无', action_time='无'):
    return dict(
        symbol='SH601318',
        symbol_name='中国平安',
        message_id=str(message_id),
        root_id=str(message_id),
        parent_id=None,
        message_type='post',
        depth=0,
        source='xueqiu',
        published_at=f'{day}T12:00:00+08:00',
        observed_at=f'{day}T12:05:00+08:00',
        text=f'测试主帖 {message_id}',
        url=f'https://xueqiu.com/1/{message_id}',
        sentiment=sentiment,
        evidence='测试主帖',
        action=action,
        action_time=action_time,
        price=price,
        reason='',
        model='test-model',
        is_truncated=False,
    )


def _sample_study():
    w1 = dict(
        window_id='SH601318:cycle:2026-12-14T15:00:00+08:00:2026-12-15T15:00:00+08:00',
        kind='cycle', trade_date='2026-12-15',
        start='2026-12-14T15:00:00+08:00', end='2026-12-15T15:00:00+08:00',
        total=30, scored=15, positive=10, negative=5, neutral=0,
        S=0.333333, E=-1.0, E_n=3, B=0.6, B_n=10,
        price_up=0, price_down=3, price_flat=0, buy=8, add=0, sell=2, reduce=0,
        close=53.4, pct_chg=-2.55, is_complete=True, coverage_status='complete',
        market_event_status='complete',
    )
    w0 = dict(
        window_id='SH601318:cycle:2026-12-11T15:00:00+08:00:2026-12-14T15:00:00+08:00',
        kind='cycle', trade_date='2026-12-14',
        start='2026-12-11T15:00:00+08:00', end='2026-12-14T15:00:00+08:00',
        total=20, scored=12, positive=6, negative=6, neutral=0,
        S=0.0, E=0.5, E_n=6, B=-0.5, B_n=6,
        price_up=4, price_down=1, price_flat=1, buy=1, add=0, sell=4, reduce=0,
        price_trade_n=0, price_trade_diff=0,
        close=54.8, pct_chg=-0.33, is_complete=True, coverage_status='complete',
        market_event_status='complete',
    )
    blocked_evt = dict(
        event_id='evt_blocked', symbol='SH601318', window_id=w1['window_id'],
        trade_date='2026-12-15', kind='cycle', rules=['expectation_action_gap'],
        research_question='差异来自不同发言人汇总，还是同一帖的表达冲突？',
        eligibility='blocked', reason_codes=['insufficient_e'], quality_flags=[],
        review_required=False, selection='selected', metric_ids=['M002', 'M003'],
        metric_facts={
            'M002': dict(value=-1.0, numerator=-3, denominator=3, unit='expectation', quality_status='ok'),
            'M003': dict(value=0.6, numerator=6, denominator=10, unit='self_reported_action', quality_status='ok'),
        },
        evidence_ids=[],
    )
    reviewable_evt = dict(
        event_id='evt_reviewable', symbol='SH601318', window_id=w1['window_id'],
        trade_date='2026-12-15', kind='cycle', rules=['attention_jump'],
        research_question='讨论热度上升是否能由其他同期信息解释？',
        eligibility='reviewable', reason_codes=[], quality_flags=[],
        review_required=False, selection='selected', metric_ids=['M009'],
        metric_facts={'M009': dict(value=30, numerator=30, denominator=None, unit='posts', quality_status='ok')},
        evidence_ids=[],
    )
    return dict(
        status='ready', agent_status='complete',
        manifest=dict(
            schema_version='study-1', symbol='SH601318', market_type='个股',
            ts_code='601318.SH', is_proxy=False, mode='review', decision_at=None,
            latest_complete_trade_date='2026-12-15',
            coverage=['2026-12-14T12:00:00+08:00', '2026-12-15T12:00:00+08:00'],
            config=dict(s_min=10, e_min=5, b_min=5),
            granularity=dict(kind='cycle', span=1, short_sample=False),
            window_count=2, event_count=2, selected_events=2, http_calls=1, snapshot_id='snap',
        ),
        windows=[w0, w1],
        events=[blocked_evt, reviewable_evt],
        evidence=[],
        local=[],
        agents={
            'evt_reviewable': {
                'researcher': dict(
                    status='complete', model='test-model', tokens=50,
                    finding=dict(
                        event_id='evt_reviewable', hypothesis='讨论量高于前10日基线',
                        metric_ids=['M009'], evidence_ids=[], alternative='同期公司公告引发讨论',
                        missing=['volume'], control='对比同涨幅非事件日', falsifier='剔除公告后热度回落',
                    ),
                ),
            },
        },
    )


class ReportShellTests(unittest.TestCase):
    def test_template_contains_new_shell_and_removes_legacy_stacked_ids(self):
        rows = [_post('1', '2026-12-14'), _post('2', '2026-12-15', sentiment='消极')]
        html = render_html(build_report_payload(rows, study=_sample_study()))
        self.assertIn('role="tablist"', html)
        self.assertIn('id="stats"', html)
        self.assertIn('id="btnMethod"', html)
        self.assertIn('id="btnExport"', html)
        self.assertNotIn('id="relations"', html)

    @unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
    def test_browser_shell_tabs_sparklines_default_event_and_anchors(self):
        from playwright.sync_api import sync_playwright
        rows = [
            _post('1', '2026-12-14', sentiment='积极', price='涨'),
            _post('2', '2026-12-15', sentiment='积极', price='涨'),
        ]
        html = render_html(build_report_payload(rows, study=_sample_study()))
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            page_file = Path(tmp) / 'index.html'
            page_file.write_text(html, 'utf8')
            browser = pw.chromium.launch(channel='msedge', headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.goto(page_file.as_uri(), wait_until='load')

                # 4 accessible tabs
                tabs = page.get_by_role('tab')
                self.assertEqual(tabs.count(), 4)
                self.assertEqual(
                    [tabs.nth(i).inner_text().strip() for i in range(4)],
                    ['研究概览', '窗口明细', '作者对照', '证据核查'],
                )

                # Single-target: no select dropdown switcher; non-fixture: no 历史样例 badge
                self.assertEqual(page.locator('#targetSelect').count(), 0)
                self.assertNotIn('历史样例', page.locator('.intro').inner_text())

                # Sparklines have no NaN even with equal values / null E/B
                spark_html = page.locator('#stats').inner_html()
                self.assertNotIn('NaN', spark_html)

                # Default selection picks reviewable attention_jump, NOT blocked expectation_action_gap
                focus_text = page.locator('#focus').inner_text()
                self.assertIn('讨论热度上升', focus_text)
                self.assertNotIn('低开后日内修复', focus_text)

                # 1440x900 layout anchors within tolerance of Section 2.2
                anchors = page.evaluate("""() => {
                    const box = sel => {
                        const r = document.querySelector(sel).getBoundingClientRect();
                        return {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)};
                    };
                    return {
                        intro: box('.intro'),
                        stats: box('#stats'),
                        nav: box('#nav'),
                        chartPanel: box('.grid > .panel:first-child'),
                        focusPanel: box('#focus'),
                        listPanel: box('#list'),
                    };
                }""")
                self.assertAlmostEqual(anchors['intro']['w'], 1325, delta=12)
                self.assertAlmostEqual(anchors['intro']['y'], 95, delta=16)
                self.assertAlmostEqual(anchors['stats']['y'], 188, delta=16)
                self.assertAlmostEqual(anchors['nav']['y'], 332, delta=16)
                self.assertAlmostEqual(anchors['chartPanel']['y'], 403, delta=16)
                self.assertAlmostEqual(anchors['focusPanel']['y'], 403, delta=16)
                self.assertEqual(anchors['chartPanel']['y'], anchors['focusPanel']['y'])
                self.assertTrue(anchors['chartPanel']['x'] < anchors['focusPanel']['x'])

                # Switch tabs works cleanly with no errors
                for i in range(4):
                    tabs.nth(i).click()
                    self.assertEqual(tabs.nth(i).get_attribute('aria-selected'), 'true')
                self.assertFalse(errors, errors)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

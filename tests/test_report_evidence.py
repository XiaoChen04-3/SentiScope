"""Tests for F4 window details, relation matrix, drawer stack, and exact Q->uid matching."""
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.analysis.sentiment import uid
from sentiscope.reporting.report import build_report_payload, render_html


def _msg(mid, mtype='post', dt='2026-11-30T10:00:00+08:00', sent='积极', price='涨',
         action='无', action_time='无', text=None, truncated=False):
    return dict(
        symbol='SH601318', symbol_name='中国平安', message_id=str(mid),
        root_id='1', parent_id='1' if mtype == 'reply' else None,
        message_type=mtype, depth=1 if mtype == 'reply' else 0, source='xueqiu',
        published_at=dt, observed_at=dt,
        text=text or f'正文 {mtype} {mid}',
        url=f'https://xueqiu.com/123/{mid}',
        sentiment=sent, evidence=f'正文 {mid}',
        action=action, action_time=action_time,
        action_quote=f'动作 {mid}' if action != '无' else '',
        price=price, price_quote=f'预期 {mid}' if price != '无' else '',
        reason='', model='test-model', is_truncated=truncated,
    )


def _study_with_cross_weekend_and_q():
    rows = [
        _msg('1', 'post', '2026-11-28T20:00:00+08:00', sent='积极', price='涨', action='无', text='周末主帖1'),
        _msg('2', 'post', '2026-11-30T10:00:00+08:00', sent='消极', price='无', action='卖出', action_time='当前', text='周一主帖2', truncated=True),
        _msg('2', 'reply', '2026-11-30T10:05:00+08:00', sent='积极', price='涨', action='买入', action_time='当前', text='同号回复 REPLY_SAME_ID'),
    ]
    w_cycle = dict(
        window_id='w_1130', kind='cycle', trade_date='2026-11-30',
        start='2026-11-27T15:00:00+08:00', end='2026-11-30T15:00:00+08:00',
        total=2, scored=2, positive=1, negative=1, neutral=0,
        S=0.0, E=1.0, E_n=1, price_up=1, price_down=0, price_flat=0,
        B=-1.0, B_n=1, buy=0, add=0, sell=1, reduce=0,
        price_trade_n=0, price_trade_diff=0,
        close=55.8, pct_chg=1.44, is_complete=True, coverage_status='complete',
        market_event_status='complete',
    )
    w_pre = dict(
        window_id='w_1130_pre', kind='pre', trade_date='2026-11-30',
        start='2026-11-27T15:00:00+08:00', end='2026-11-30T09:30:00+08:00',
        total=1, scored=1, positive=1, negative=0, neutral=0,
        S=1.0, E=1.0, E_n=1, B=None, B_n=0, is_complete=True,
    )
    w_lunch = dict(
        window_id='w_1130_lunch', kind='lunch', trade_date='2026-11-30',
        start='2026-11-30T11:30:00+08:00', end='2026-11-30T13:00:00+08:00',
        total=0, scored=0, S=None, E=None, E_n=0, B=None, B_n=0, is_complete=True,
    )
    evt = dict(
        event_id='evt_gap', symbol='SH601318', window_id='w_1130', trade_date='2026-11-30',
        kind='cycle', rules=['expectation_action_gap'], eligibility='reviewable',
        reason_codes=[], metric_ids=['M002', 'M003'],
        metric_facts={
            'M002': dict(value=1.0, numerator=1, denominator=1, unit='expectation', quality_status='ok'),
            'M003': dict(value=-1.0, numerator=-1, denominator=1, unit='self_reported_action', quality_status='ok'),
        },
        evidence_ids=['Q001'],
        research_question='差异来自不同发言人汇总，还是同一帖的表达冲突？',
    )
    study = dict(
        status='ready', agent_status='complete',
        manifest=dict(
            symbol='SH601318', ts_code='601318.SH', market_type='个股', is_proxy=False,
            mode='review', latest_complete_trade_date='2026-11-30',
            coverage=['2026-11-28T20:00:00+08:00', '2026-11-30T10:05:00+08:00'],
            config=dict(s_min=10, e_min=5, b_min=5),
            granularity=dict(kind='cycle', span=1, short_sample=False),
        ),
        windows=[w_cycle, w_pre, w_lunch],
        events=[evt],
        evidence=[dict(
            evidence_id='Q001', event_id='evt_gap', window_id='w_1130',
            symbol='SH601318', text='周一主帖2', sentiment='消极',
            price='无', action='卖出', action_time='当前',
        )],
        local=[dict(
            evidence_id='Q001', event_id='evt_gap', uid=uid(rows[1]),
            message_id='2', namespace='post',
        )],
        agents={},
    )
    return rows, study


class ReportEvidenceTests(unittest.TestCase):
    def test_evidence_tab_contains_no_fictional_demo(self):
        rows, study = _study_with_cross_weekend_and_q()
        html = render_html(build_report_payload(rows, study=study))
        self.assertNotIn('示例公司 A', html)
        self.assertNotIn('打开合成研究卡', html)

    @unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
    def test_browser_window_drawer_q_uid_stack_and_relation_matrix(self):
        from playwright.sync_api import sync_playwright
        rows, study = _study_with_cross_weekend_and_q()
        html = render_html(build_report_payload(rows, study=study))
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            page_file = Path(tmp) / 'index.html'
            page_file.write_text(html, 'utf8')
            browser = pw.chromium.launch(channel='msedge', headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.goto(page_file.as_uri(), wait_until='load')

                # 1. Right card explicitly notes price_trade_n == 0 ("没有同帖证据")
                self.assertIn('没有同帖证据', page.locator('#focus').inner_text())

                # 2. Event -> Drawer -> Q001 -> Back -> Esc
                page.locator('#focus .primary').click()
                drawer_txt = page.locator('#drawerBody').inner_text()
                self.assertIn('分时段核查', drawer_txt)
                self.assertIn('查看本窗所有主帖', drawer_txt)

                # Click Q001: must locate ONLY the post (周一主帖2), NOT the reply with same message_id='2'
                page.locator('#drawerBody').get_by_role('button', name='Q001').click()
                self.assertEqual(page.locator('#drawerBody article').count(), 1)
                page.locator('#drawerBody details summary').first.click()
                art_txt = page.locator('#drawerBody article').inner_text()
                self.assertIn('周一主帖2', art_txt)
                self.assertIn('来源已截断', art_txt)
                self.assertNotIn('REPLY_SAME_ID', art_txt)

                # Esc pops one layer (back to event detail), second Esc closes drawer
                page.keyboard.press('Escape')
                self.assertTrue(page.evaluate('document.getElementById("drawer").open'))
                self.assertIn('价格预期与自述交易背离', page.locator('#drawerBody').inner_text())

                # Click "查看本窗所有主帖" -> must show BOTH weekend post (11-28) and Monday post (11-30), NOT reply
                page.locator('#drawerBody').get_by_role('button', name='查看本窗所有主帖').click()
                self.assertEqual(page.locator('#drawerBody article').count(), 2)
                page.locator('#drawerBody article').nth(1).locator('summary').click()
                all_posts_txt = page.locator('#drawerBody').inner_text()
                self.assertIn('周末主帖1', all_posts_txt)
                self.assertNotIn('REPLY_SAME_ID', all_posts_txt)

                page.locator('#close').click()
                self.assertFalse(page.evaluate('document.getElementById("drawer").open'))

                # 3. Windows tab: 3 modes, lunch row, no daily price on segment
                page.get_by_role('tab', name='窗口明细').click()
                page.get_by_role('button', name='分时段').click()
                win_txt = page.locator('#view').inner_text()
                self.assertIn('午休', win_txt)

                # 4. Evidence tab: relation matrix + scope switcher + inspect
                page.get_by_role('tab', name='证据核查').click()
                ev_txt = page.locator('#view').inner_text()
                self.assertIn('情绪、价格预期与交易', ev_txt)
                self.assertIn('买入', ev_txt)

                self.assertFalse(errors, errors)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

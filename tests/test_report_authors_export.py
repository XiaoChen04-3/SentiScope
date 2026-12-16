"""Tests for F5 author comparisons, method drawer, and safe inline CSV exports."""
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import build_report_payload, render_html


def _author_msg(mid, day, author, sentiment, verified=False, fans=100, text=None, official_marker=None):
    return dict(
        symbol='SH601318', symbol_name='中国平安', message_id=str(mid),
        root_id=str(mid), message_type='post', depth=0, source='xueqiu',
        published_at=f'{day}T10:00:00+08:00', observed_at=f'{day}T10:05:00+08:00',
        text=text or f'发言 {mid}', url=f'https://xueqiu.com/1/{mid}',
        author_key=author, verified=verified, followers_count=fans,
        official_marker=official_marker,
        sentiment=sentiment, evidence=f'发言 {mid}', action='无', action_time='无', price='无',
    )


class ReportAuthorsExportTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
    def test_author_dynamic_titles_daily_table_and_safe_csv_export(self):
        from playwright.sync_api import sync_playwright

        # Scenario 1: direction flip (1 official + 3 positive repeats vs 2 negative distinct authors)
        flip_rows = [
            _author_msg(1, '2026-12-11', 'u1', '积极', text='=HYPERLINK("http://evil") 正文'),
            _author_msg(2, '2026-12-11', 'u1', '积极', text='-cmd 负号非数字'),
            _author_msg(3, '2026-12-11', 'u1', '积极', text='正常正文3'),
            _author_msg(4, '2026-12-11', 'u_off', '积极', verified=True, official_marker='官方账号', text='官方发声'),
            _author_msg(5, '2026-12-11', 'u2', '消极', text='负面1'),
            _author_msg(6, '2026-12-11', 'u3', '消极', text='负面2'),
        ]
        # S = (4 - 2)/6 = +0.3333; no official: u1(3 pos -> sqrt weight 1/sqrt(3) each => sqrt(3)=1.732), u2(-1), u3(-1) => (1.732 - 2)/3.732 = -0.0718 (FLIP!)
        study = dict(
            status='ready', agent_status='facts_only',
            manifest=dict(
                symbol='SH601318', ts_code='601318.SH', market_type='个股', is_proxy=False,
                mode='review', coverage=['2026-12-11T10:00:00+08:00', '2026-12-11T10:00:00+08:00'],
                config=dict(s_min=10, e_min=5, b_min=5), snapshot_id='snap-f5',
            ),
            windows=[dict(
                window_id='w1', kind='cycle', trade_date='2026-12-11',
                start='2026-12-10T15:00:00+08:00', end='2026-12-11T15:00:00+08:00',
                total=6, scored=6, S=0.333333, E=None, E_n=0, B=-0.123, B_n=1,
                close=55.0, pct_chg=-0.5, is_complete=True, coverage_status='complete',
            )],
            events=[], evidence=[], local=[], agents={},
        )
        html_flip = render_html(build_report_payload(flip_rows, study=study))

        # Scenario 2: missing author metadata
        no_auth_rows = [dict(_author_msg(1, '2026-12-11', None, '积极'), author_key=None, verified=None, followers_count=None)]
        html_no_auth = render_html(build_report_payload(no_auth_rows))

        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = Path(tmp)
            (root / 'flip.html').write_text(html_flip, 'utf8')
            (root / 'no_auth.html').write_text(html_no_auth, 'utf8')
            browser = pw.chromium.launch(channel='msedge', headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.add_init_script("""
                    window.__exports = [];
                    const origCreate = URL.createObjectURL;
                    URL.createObjectURL = blob => {
                        const reader = new FileReader();
                        reader.onload = () => window.__exports.push(reader.result);
                        reader.readAsText(blob);
                        return 'blob:mock';
                    };
                """)

                page.goto((root / 'flip.html').as_uri(), wait_until='load')
                page.get_by_role('tab', name='作者对照').click()
                auth_txt = page.locator('#view').inner_text()
                self.assertIn('方向翻转', auth_txt)
                self.assertIn('-0.0718', auth_txt)
                self.assertIn('2026-12-11', auth_txt)

                # Click daily author row -> opens messages drawer for 2026-12-11
                page.locator('#view tbody tr').nth(1).click()
                self.assertTrue(page.evaluate('document.getElementById("drawer").open'))
                self.assertIn('匹配 6 条', page.locator('#drawerBody').inner_text())
                page.locator('#close').click()

                # Method drawer shows snapshot_id, thresholds, author rules
                page.locator('#btnMethod').click()
                m_txt = page.locator('#drawerBody').inner_text()
                self.assertIn('snap-f5', m_txt)
                self.assertIn('10000', m_txt)
                page.locator('#close').click()

                # Export drawer: export cycles CSV (contains negative number -0.123 NOT prefixed with ')
                page.locator('#btnExport').click()
                exp_txt = page.locator('#drawerBody').inner_text()
                self.assertIn('交易周期指标', exp_txt)
                self.assertIn('自然日指标', exp_txt)
                self.assertIn('作者敏感性对照', exp_txt)
                page.locator('#drawerBody').get_by_role('button', name='导出 交易周期指标').click()
                page.wait_for_timeout(150)

                # Export summary messages (no full text) vs separate full-text export (contains escaped formula)
                page.locator('#drawerBody').get_by_role('button', name='导出 逐条核查摘要').click()
                page.wait_for_timeout(150)
                page.locator('#drawerBody').get_by_role('button', name='导出全文与原帖').click()
                page.wait_for_timeout(150)

                exports = page.evaluate('window.__exports')
                self.assertEqual(len(exports), 3)
                # Cycles CSV has CRLF and unquoted/unprefixed negative numbers
                self.assertIn('\r\n', exports[0])
                self.assertIn('-0.123', exports[0])
                self.assertNotIn("'-0.123", exports[0])
                # Summary CSV does NOT include raw full text with HYPERLINK
                self.assertNotIn('HYPERLINK', exports[1])
                # Full-text CSV protects =HYPERLINK and -cmd with leading apostrophe
                self.assertIn("'=HYPERLINK", exports[2])
                self.assertIn("'-cmd", exports[2])

                # No-author metadata report shows 无法比较
                page.goto((root / 'no_auth.html').as_uri(), wait_until='load')
                page.get_by_role('tab', name='作者对照').click()
                self.assertIn('无法比较', page.locator('#view').inner_text())

                self.assertFalse(errors, errors)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

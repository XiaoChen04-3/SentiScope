"""Tests for F6 offline report rebuild and F7 explicit multi-target combine."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import TEMPLATE_VERSION, build_report_payload, render, render_html


def _msg(symbol, mid, dt='2026-12-15T10:00:00+08:00', sent='积极', text=None):
    return dict(
        symbol=symbol, symbol_name='中国平安' if symbol == 'SH601318' else '白酒板块',
        message_id=str(mid), root_id=str(mid), message_type='post', depth=0, source='xueqiu',
        published_at=dt, observed_at=dt,
        text=text or f'{symbol} 正文 {mid}', url=f'https://xueqiu.com/1/{mid}',
        sentiment=sent, evidence=f'摘要 {mid}', action='无', action_time='无', price='无',
    )


def _study_for(symbol, snapshot_id='snap-1', mode='review'):
    w = dict(
        window_id=f'{symbol}:cycle:2026-12-15',
        symbol=symbol, kind='cycle', trade_date='2026-12-15',
        start='2026-12-14T15:00:00+08:00', end='2026-12-15T15:00:00+08:00',
        total=1, scored=1, positive=1, negative=0, neutral=0,
        S=1.0, E=None, E_n=0, B=None, B_n=0,
        close=53.4 if symbol == 'SH601318' else 7289.23,
        pct_chg=-2.55 if symbol == 'SH601318' else -1.57,
        is_complete=True, coverage_status='complete',
    )
    return dict(
        status='ready', agent_status='facts_only',
        manifest=dict(
            symbol=symbol, market_type='个股' if symbol == 'SH601318' else '中证白酒指数（板块代理）',
            ts_code='601318.SH' if symbol == 'SH601318' else '399997.SZ',
            is_proxy=(symbol == 'BK0088'), mode=mode,
            latest_complete_trade_date='2026-12-15',
            coverage=['2026-12-15T10:00:00+08:00', '2026-12-15T10:00:00+08:00'],
            config=dict(s_min=10, e_min=5, b_min=5),
            snapshot_id=snapshot_id,
        ),
        windows=[w], events=[], evidence=[], local=[], agents={},
    )


def _write_source_run(folder: Path, symbol: str, *, snapshot_id='snap-1', mode='review', with_study_files=True):
    folder.mkdir(parents=True, exist_ok=True)
    rows = [_msg(symbol, 1)]
    study = _study_for(symbol, snapshot_id=snapshot_id, mode=mode)
    render(rows, folder, folder, study=study)
    # Create sensitive files that rebuild must NEVER read or copy
    (folder / 'labels.db').write_text('secret-db', 'utf8')
    (folder / 'messages.jsonl').write_text(
        json.dumps(_msg(symbol, 999, dt='2026-12-20T10:00:00+08:00', text='FUTURE_SECRET'), ensure_ascii=False) + '\n',
        'utf8',
    )
    if with_study_files:
        sdir = folder / 'study'
        sdir.mkdir()
        (sdir / 'manifest.json').write_text(json.dumps(study['manifest'], ensure_ascii=False), 'utf8')
        (sdir / 'windows.jsonl').write_text(json.dumps(study['windows'][0], ensure_ascii=False) + '\n', 'utf8')


class ReportRebuildTests(unittest.TestCase):
    def test_rebuild_single_and_combine_preserves_sources_and_blocks_secrets(self):
        from sentiscope.reporting.rebuild import rebuild_reports

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s_bk = root / 'src' / 'BK0088'
            s_pa = root / 'src' / 'SH601318'
            _write_source_run(s_bk, 'BK0088')
            _write_source_run(s_pa, 'SH601318', mode='asof')
            bk_hash = hashlib.sha256((s_bk / 'index.html').read_bytes()).hexdigest()
            pa_hash = hashlib.sha256((s_pa / 'index.html').read_bytes()).hexdigest()

            out = root / 'rebuilt'
            result = rebuild_reports([s_bk, s_pa], out, combine=True)

            self.assertEqual(hashlib.sha256((s_bk / 'index.html').read_bytes()).hexdigest(), bk_hash)
            self.assertEqual(hashlib.sha256((s_pa / 'index.html').read_bytes()).hexdigest(), pa_hash)

            self.assertTrue((out / 'BK0088' / 'index.html').exists())
            self.assertTrue((out / 'SH601318' / 'index.html').exists())
            self.assertTrue((out / 'index.html').exists())

            # Sensitive files must not be copied; future messages.jsonl must not leak into asof
            self.assertFalse((out / 'SH601318' / 'labels.db').exists())
            self.assertFalse((out / 'SH601318' / 'messages.jsonl').exists())
            pa_html = (out / 'SH601318' / 'index.html').read_text('utf8')
            self.assertNotIn('FUTURE_SECRET', pa_html)
            self.assertIn(f'content="{TEMPLATE_VERSION}"', pa_html)

            # Combined payload has both targets
            comb = json.loads((out / 'index.html').read_text('utf8').split('id="data">', 1)[1].split('</script>', 1)[0])
            self.assertEqual([t['code'] for t in comb['targets']], ['BK0088', 'SH601318'])

            # Refuses overwrite if destination exists
            with self.assertRaises(FileExistsError):
                rebuild_reports([s_bk], out, combine=False)

    def test_rebuild_rejects_snapshot_conflict_and_duplicate_combine_symbols(self):
        from sentiscope.reporting.rebuild import rebuild_reports

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = root / 'src1' / 'BK0088'
            _write_source_run(s1, 'BK0088', snapshot_id='snap-A')
            # Tamper manifest snapshot_id on disk to simulate mismatch
            (s1 / 'study' / 'manifest.json').write_text(
                json.dumps(dict(_study_for('BK0088')['manifest'], snapshot_id='snap-B')), 'utf8',
            )
            with self.assertRaises(ValueError):
                rebuild_reports([s1], root / 'out_conflict')

            # Legacy run without study folder degrades cleanly
            s_legacy = root / 'src_legacy' / 'BK0088'
            _write_source_run(s_legacy, 'BK0088', with_study_files=False)
            res = rebuild_reports([s_legacy], root / 'out_legacy')
            self.assertTrue((root / 'out_legacy' / 'BK0088' / 'index.html').exists())

            # Duplicate symbol with --combine rejected
            s_dup = root / 'src_dup' / 'BK0088'
            _write_source_run(s_dup, 'BK0088')
            with self.assertRaises(ValueError):
                rebuild_reports([s_legacy, s_dup], root / 'out_dup', combine=True)

    @unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
    def test_combined_report_switches_targets_without_residual_and_works_offline(self):
        from playwright.sync_api import sync_playwright
        from sentiscope.reporting.rebuild import rebuild_reports

        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = Path(tmp)
            s_bk = root / 'src' / 'BK0088'
            s_pa = root / 'src' / 'SH601318'
            _write_source_run(s_bk, 'BK0088')
            _write_source_run(s_pa, 'SH601318')
            out = root / 'rebuilt'
            rebuild_reports([s_bk, s_pa], out, combine=True)

            browser = pw.chromium.launch(channel='msedge', headless=True, timeout=15000)
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900}, device_scale_factor=1)
                errors = []
                blocked_http = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.route('http://**/*', lambda route: (blocked_http.append(route.request.url), route.abort()))
                page.route('https://**/*', lambda route: (blocked_http.append(route.request.url), route.abort()))

                page.goto((out / 'index.html').as_uri(), wait_until='load')
                self.assertIn('白酒板块', page.locator('.intro').inner_text())

                # Open drawer on BK0088, then switch to SH601318 -> drawer/filters must reset cleanly
                page.locator('#targetSelect').select_option('SH601318')
                self.assertIn('中国平安', page.locator('.intro').inner_text())
                self.assertNotIn('白酒板块', page.locator('#view').inner_text())
                self.assertEqual(blocked_http, [])
                self.assertFalse(errors, errors)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()

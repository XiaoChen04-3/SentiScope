"""Opt-in Edge checks for portable reports. Uses synthetic data only."""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

from sentiscope.reporting.report import render
from sentiscope.reporting.discussion import render as discussion
from sentiscope.research.viewer import render as research
from sentiscope.messages import write


@unittest.skipUnless(os.getenv('SENTISCOPE_BROWSER_TEST') == '1', 'requires local Edge')
class Browser(unittest.TestCase):
    def test_portable_long_text(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = Path(tmp)
            long = ('长中文内容' * 100) + ('X' * 400) + '\n第二行'
            rows = [dict(symbol='BK9999', symbol_name='示例', message_id=str(i),
                         root_id=str(i), message_type='post', published_at='2026-01-01T12:00:00+08:00',
                         text=long+str(i), sentiment='积极', evidence='长中文内容', action='无',
                         model='模型' * 80, url='https://example.com/'+'x'*300, is_truncated=(i==1))
                    for i in range(2)]
            report = render(rows, root, root)
            ref = root/'research'
            ref.mkdir()
            def table(name, records):
                with (ref/(name+'.csv')).open('w', encoding='utf-8-sig', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=records[0].keys())
                    writer.writeheader()
                    writer.writerows(records)
            base = dict(target='BK9999', horizon='stance', total=1, n=1, known=1, S=1,
                        unknown=0, pending=0, copies=0, off_target=0, uncertain=0)
            table('overview', [base])
            table('by_day', [dict(base, day='2026-01-01', bull=1, bear=0, neutral=0)])
            table('examples', [dict(target='BK9999', cluster=1, topic=long, size=1)])
            write(ref/'labels.jsonl', [dict(mid='1', target='BK9999', name='示例', at='2026-01-01T12:00:00+08:00',
                stance='涨', screened='涨', short='未知', long='未知', unspecified='涨', cluster=1,
                emotion='平静', intent='未知', topic=long, quote=long, text=long, review_flags=[],
                state='有效', truncated=True)])
            write(ref/'trace.jsonl', [dict(mid='1', url='https://xueqiu.com/1/2')])
            (ref/'manifest.json').write_text(json.dumps(dict(clock='published', model=long,
                cutoff='2026-01-02T00:00:00+08:00', files={})), 'utf8')
            research(ref)
            snap = dict(name=long, code='BK9999', mode='回顾', window=['开始','结束'], cutoff=None, snapshot_id='demo',
                        metrics={'M1':dict(numerator=1,denominator=1,value=1,day='全期',kind='净情绪',
                                           missing='')}, evidence={'E1':dict(label='积极',text=long)},
                        local={'E1':dict(uid=long,url=None,published='今天',observed=None)},
                        threshold=.5, authors=0, excluded={}, review=[], layers=[])
            discussion(root/'discussion.html', snap, dict(turns={}, status='完成', question=long, trigger=[]))
            browser = pw.chromium.launch(channel='msedge', headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.add_init_script("""Object.defineProperty(navigator,'clipboard',{value:{
                    writeText: async value => {window.copied=value}
                }});""")
                for file in (report, ref/'index.html', root/'discussion.html'):
                    for width in (320, 768, 1280):
                        page.set_viewport_size(dict(width=width, height=900))
                        page.goto(file.as_uri())
                        for zoom in (1, 2):
                            page.evaluate('(z)=>document.documentElement.style.zoom=z', zoom)
                            self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'),
                                            (file.name, width, zoom))
                page.goto(report.as_uri())
                page.locator('#browse').click()
                page.locator('#search').fill('1')
                page.locator('#results details').first.locator('summary').press('Enter')
                self.assertIn('来源已截断', page.locator('#results details').first.inner_text())
                page.locator('#results details').first.get_by_role('button', name='复制全文').first.click()
                self.assertEqual(page.evaluate('window.copied'), long+'1')
                page.goto((ref/'index.html').as_uri())
                page.locator('#find').fill('长中文内容')
                page.locator('#evidence summary').press('Enter')
                page.locator('#evidence details').get_by_role('button', name='复制全文').click()
                self.assertEqual(page.evaluate('window.copied'), long)
                page.goto((root/'discussion.html').as_uri())
                toggle = page.get_by_role('button', name='展开').first
                toggle.press('Enter')
                self.assertEqual(page.locator('button[aria-expanded="true"]').count(), 1)
                self.assertFalse(errors, errors)
            finally:
                browser.close()

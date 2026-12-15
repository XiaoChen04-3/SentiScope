import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from datetime import date,datetime
from pathlib import Path
import sentiscope.providers.opencode as flash
import sentiscope.providers.market as prices
from sentiscope.messages import write,build,CN

class FocusTests(unittest.TestCase):
    def test_focus(self):
        with TemporaryDirectory() as td:
            out=Path(td)
            f=out/'data.jsonl'
            r=dict(id='1',symbol='BK0088',time_cn='2026-12-10T12:00:00+08:00',text='白酒会涨，$兴业银行(SH601166)$会跌')
            write(f,[r,r,dict(r,symbol='SH601166',id='2')])
            tasks=build([f],out,'2026-12-15','published','BK0088')
            self.assertEqual([(t['target'],t['text']) for t in tasks],[('BK0088',r['text'])])

    def test_limits(self):
        small=['A','股','短句"\n']
        large=flash.payload(dict(target='A',name='股',text='前'*2700+'保留结尾'))
        self.assertEqual(large[2],'前'*2700+'保留结尾')
        data=dict(a=small,b=small,c=small,d=large,e=small)
        n=flash.budget([small,small])
        m=flash.budget([large])
        self.assertEqual(list(flash.batches(data,10,n,m)),[['a','b'],['c'],['d'],['e']])
        self.assertEqual(list(flash.batches(data,1,n,m-1)),[['a'],['b'],['c'],['e']])
        self.assertEqual(list(flash.batches(data,10,n-1,m)),[[k] for k in data])

    def test_oversize_offline(self):
        with TemporaryDirectory() as td,patch('sentiscope.providers.opencode.request') as request:
            t=dict(target='BK0088',name='白酒',text='酒'*16001)
            self.assertEqual(flash.annotate([t],Path(td)),[])
            request.assert_not_called()

    def test_market(self):
        self.assertEqual(prices.series('SH601166')[:2],('daily','601166.SH'))
        with TemporaryDirectory() as td,patch('sentiscope.providers.market.requests.post') as post:
            out=Path(td)
            f=out/'BK0088_2026-12-07_2026-12-14.jsonl'
            write(f,[dict(target='BK0088',ts_code='399997.SZ',date='2026-12-11',close=100,pct_chg=-1)])
            self.assertFalse(prices.download(['BK0088'],date(2026,12,10),date(2026,12,11),out))
            post.assert_not_called()
            (out/'by_day.csv').write_text('target,day,total,n,known,S,horizon\n'+''.join(
                f'BK0088,2026-12-{i},1,1,1,0,stance\n' for i in (11,12,14)))
            rows=prices.join_daily(out,out,datetime(2026,12,14,tzinfo=CN))
            self.assertEqual([r['close'] for r in rows],[100,None,None])
            self.assertEqual([r['status'] for r in rows],['有日线','周末','当日未结束'])

    def test_rate_limit(self):
        with TemporaryDirectory() as td,patch('sentiscope.providers.market.getpass.getpass',return_value='dummy'),patch(
            'sentiscope.providers.market.fetch',side_effect=RuntimeError('HTTP 429')) as fetch:
            self.assertTrue(prices.download(['BK0088','SH601166'],date(2026,12,7),date(2026,12,14),Path(td)))
            self.assertEqual(fetch.call_count,1)


import unittest,json,tempfile
from pathlib import Path
from datetime import datetime
import numpy as np
from sentiscope.messages import build,write,timestamp
from sentiscope.research.metrics import metrics,windows,overall
from sentiscope.providers.opencode import parse
from sentiscope.research.workflow import screen
from sentiscope.research.topics import assign

def sample(i,thread,d='涨'):
    return dict(mid=str(i),thread=thread,kind='post',author=str(i),state='有效',target='A',
                stance=d,screened=d,at='2026-12-01T09:56:00+08:00')

class ResearchTests(unittest.TestCase):
    def test_s(self):
        rows=[sample(i,i,d) for i,d in enumerate(['涨']*30+['跌']*18+['观望']*6+['未知']*6)]
        m,_=metrics(rows)
        self.assertAlmostEqual(m['S'],12/54,places=5)
        self.assertEqual(m['unknown_rate'],.1)
        self.assertIsNone(m['bull_coverage'])
        self.assertIsNone(metrics(rows[-6:])[0]['S'])
        self.assertIsNone(metrics(rows[-6:])[0]['bear_hhi'])

    def test_concentration(self):
        a=[sample(i,i//10,'涨' if i<60 else '跌') for i in range(100)]
        b=[sample(i,i//10,'涨' if i%10<6 else '跌') for i in range(100)]
        x,y=metrics(a)[0],metrics(b)[0]
        self.assertEqual(x['S'],y['S'])
        self.assertEqual((x['bull_coverage'],y['bull_coverage']),(.6,1))
        self.assertGreater(x['bull_hhi'],y['bull_hhi'])
        seq=list(windows(a+[dict(r,at='2026-12-01T10:02:00+08:00') for r in b],5,
                         datetime.fromisoformat('2026-12-01T10:05:00+08:00')))
        self.assertEqual(seq[1]['bull_stay'],.4)

    def test_missing_authors(self):
        self.assertIsNone(metrics([dict(sample(i,i//4),author=None) for i in range(20)])[0]['bull_coverage'])

    def test_gap(self):
        rows=[sample(0,1),dict(sample(1,2),at='2026-12-01T10:08:00+08:00')]
        self.assertEqual(len(list(windows(rows,5,datetime.fromisoformat('2026-12-01T10:09:00+08:00')))),1)
        self.assertIsNone(list(windows(rows,5,datetime.fromisoformat('2026-12-01T10:10:00+08:00')))[1]['delta_S'])

    def test_bitemporal(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            item=dict(symbol='BK0088',id='1',text='abc',time_cn='2026-12-01T00:00:00+08:00',
                      observed_at='2026-12-02T00:00:00+08:00')
            path=p/'test.jsonl'
            write(path,[item,item,dict(item,observed_at='2026-12-04T00:00:00+08:00',text='edited')])
            cutoff=timestamp('2026-12-03T00:00:00+08:00')
            rows=build([path],p,cutoff,'observed')
            self.assertEqual([i['text'] for i in rows],['abc'])
            self.assertEqual(rows[0]['at'],timestamp(item['observed_at']))
            self.assertEqual(build([path],p,timestamp(item['observed_at']),'observed'),[])

    def test_evidence(self):
        r=[0,'相关','涨','未知','未知','担忧','买入','预期','明天涨']
        self.assertEqual(parse(json.dumps({'rows':[r]}),[['A','A','昨日上涨']]),{})
        self.assertEqual(parse(json.dumps({'rows':[r]}),[['A','A','预计明天涨']])[0]['short'],'涨')
        self.assertEqual(overall(dict(short='涨',long='跌',unspecified='未知')),'未知')
        self.assertTrue(screen(dict(text='$宁德时代(SZ300750)$ 白酒反弹，你跌',target='BK0088',
                                   name='白酒板块',quote='你跌',stance='跌',model_clipped=False)))

    def test_online(self):
        rows=[dict(sample(i,i),text=str(i)) for i in range(3)]
        v={str(i):np.array(x) for i,x in enumerate([[1.,0],[0.,1],[1.,0]])}
        assign(rows[:2],v,.76)
        old=[x['cluster'] for x in rows[:2]]
        assign(rows,v,.76)
        self.assertEqual([r['cluster'] for r in rows],old+old[:1])

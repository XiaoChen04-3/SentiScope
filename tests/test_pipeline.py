import os
import unittest,tempfile,json
from pathlib import Path
from unittest.mock import Mock,patch
from sentiscope.analysis.sentiment import annotate,batches,connect,parse,payload,post,uid
from sentiscope.collection.crawler import expand
from sentiscope.reporting.report import summary,stats
from sentiscope.providers import opencode as flash

class Workflow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.root=post(dict(id=1,symbol='BK0088',time_cn='2026-12-10T11:00:00+08:00',text='白酒上涨',reply_count=2))
    def test_thread(self):
        c=Mock()
        item=dict(id=2,in_reply_to_comment_id=0,created_at=1797045200000,text='不同意')
        child=dict(item,id=3,in_reply_to_comment_id=2,text='我同意')
        page=dict(comments=[dict(item,child_comments=[child])],next_max_id=23)
        c.get.side_effect=[page,dict(comments=[child],next_max_id=0,has_filtered=True)]
        state={}
        rows=expand(c,[self.root],self.out,state)
        self.assertEqual([r['depth'] for r in rows],[0,1,2])
        self.assertEqual(payload(rows[-1],{uid(x):x for x in rows})[2],['白酒上涨','不同意'])
        self.assertTrue(state['threads']['1']['filtered'])
        self.assertEqual(expand(c,[self.root],self.out,state),rows)
        self.assertEqual(c.get.call_count,2)

    def test_cursor(self):
        c=Mock()
        c.get.return_value=dict(comments=[dict(id=2,created_at=1797045200000,text='同意')],next_max_id=2)
        with self.assertRaises(ValueError):expand(c,[self.root],self.out,{})
    def test_proof(self):
        row=[0,'积极','上涨','无','无','','涨','上涨']
        item=payload(self.root,{})
        self.assertIn(0,parse(json.dumps(dict(rows=[row])),[item]))
        self.assertFalse(parse(json.dumps(dict(rows=[row])),[[1,2,[],'下跌']]))
        with self.assertRaises(ValueError):parse(json.dumps(dict(rows=[row,row])),[item])
    def test_cache(self):
        db=connect(':memory:')
        self.addCleanup(db.close)
        result=dict(sentiment='积极',evidence='上涨',action='无',action_time='无',
                    action_quote='',price='无',price_quote='')
        with patch.dict(os.environ,OPENCODE_API_KEY='dummy'),patch('sentiscope.providers.opencode.request',return_value=({0:result},0)) as req:
            for i,text in enumerate(['白酒上涨','白酒上涨','白酒上涨了']):
                folder=self.out/str(i)
                folder.mkdir()
                annotate([dict(self.root,text=text)],db,folder)
            self.assertEqual(req.call_count,2)
    def test_gap(self):
        data=[dict(self.root,sentiment='混合'),dict(self.root,sentiment='积极'),dict(self.root,sentiment='消极',published_at='2026-12-12T12:00:00+08:00')]
        a,b,c=list(summary(data))[:3]
        self.assertEqual((a['S'],a['identified'],a['scored'],b['S'],c['delta']),(0,3,2,1,None))
        self.assertIsNone(stats(data[:1])['S'])
    def test_action(self):
        text='白酒前景暗淡，如果回调我再添两手'
        row=[0,'消极','前景暗淡','加仓','条件','如果回调我再添两手','无','']
        msg=dict(self.root,text=text)
        result=parse(json.dumps(dict(rows=[row])),[payload(msg,{})])
        db=connect(':memory:')
        self.addCleanup(db.close)
        with patch.dict(os.environ,OPENCODE_API_KEY='dummy'),patch.object(flash,'request',return_value=(result,0)) as req:
            v=annotate([msg],db,self.out)[0]
            req.assert_called_once()
        self.assertEqual((v['sentiment'],v['action'],v['action_time']),('消极','加仓','条件'))
        self.assertFalse(parse(json.dumps(dict(rows=[row])),[payload(dict(msg,text=text.replace('，','//@')),{})]))
    def test_long(self):
        self.assertEqual(list(batches({'a':['长'*17000],'b':['长'*9000],'c':['短']})),[['b'],['c']])

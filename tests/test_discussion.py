import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentiscope.discussion import execute, validate
from sentiscope.analysis.snapshot import fingerprint, freeze
from sentiscope.analysis.sentiment import post, uid, payload, label_hash
from sentiscope.messages import digest, write
from sentiscope.reporting.report import render
from sentiscope.providers.settings import DEFAULT, Provider, select
from sentiscope.providers.instruments import resolve, from_title


class Review(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.provider=Provider('https://example.org/v1',DEFAULT)
        self.rows=[]
        self.calls=[]
        labels=[]
        for i,(d,s) in enumerate([(1,'积极'),(1,'积极'),(2,'消极'),(2,'积极')]):
            ts=f'2026-12-0{d}T12:00:00+08:00'
            r=post(dict(id=i,symbol='SH601318',text='观点'+str(i),time_cn=ts,observed_at=ts))
            r['author_key']='a' if s=='积极' else 'b'
            self.rows.append(r)
            label=dict(symbol=r['symbol'],message_id=str(i),namespace='post', model='test-model',
                sentiment=s, evidence=r['text'],rules='demo',action='无',action_time='无',
                action_quote='',price='无',price_quote='',
                input_hash=digest('demo'+json.dumps(payload(r,{}),ensure_ascii=False)))
            label['label_hash'] = label_hash(label)
            labels.append(label)
        write(self.path/'messages.jsonl',self.rows)
        write(self.path/'labels.jsonl',labels)
        render([{**r,**l} for r,l in zip(self.rows,labels)],self.path,self.path)
        self.snap=freeze(self.path)

    def call(self,key,prompt,text,provider):
        self.calls.append(json.loads(text))
        return json.dumps(dict(text='样本判断',metric_ids=['M1'],support_ids=['E1'],counter_ids=[],
            revision='收窄',decision='需收窄',reason='样本有限',unresolved=[],excluded=[])),{}

    def run_review(self,**kw):
        return execute(self.path,self.snap,self.provider,'secret',**kw)

    @patch('sentiscope.providers.settings.Provider.models',return_value=[DEFAULT])
    def test_debate(self,models):
        with patch('sentiscope.providers.opencode.complete',side_effect=self.call):
            short=self.run_review(mode='debate',budget=2)
            self.assertEqual(short['status'],'复核未完成')
            r=self.run_review(mode='debate')
            self.assertEqual(r['calls'],3)
            self.assertEqual(len(self.calls),5)
            self.assertNotIn('locked',self.calls[1])
            self.assertNotIn('trigger',self.calls[1])
            self.assertNotIn('local',self.calls[1]['snapshot'])
            models.reset_mock()
            self.assertEqual(self.run_review(mode='debate',offline=True)['calls'],0)
            models.assert_not_called()
            self.assertEqual(self.run_review(mode='independent')['calls'],1)
            self.assertEqual(self.run_review()['status'],'单次分析')

    def test_integrity(self):
        self.assertEqual(self.snap['triggers'][0]['reason'],'单日集中')
        self.assertEqual(freeze(self.path,'2026-12-01T23:59:59+08:00')['excluded']['future'],2)
        self.assertEqual(self.run_review(dependency='cause')['status'],'证据不足')
        self.assertEqual(self.run_review(offline=True)['status'],'未运行讨论')
        for text,ref in [('观点','M999'),('上涨30%','M1')]:
            with self.assertRaises(ValueError):
                validate(dict(text=text,metric_ids=[ref],support_ids=[],counter_ids=[]),self.snap,'draft')
        self.rows[0]['text']='被替换'
        write(self.path/'messages.jsonl',self.rows)
        with self.assertRaises(ValueError):
            freeze(self.path)

    @patch('sentiscope.providers.settings.Provider.models',return_value=[DEFAULT])
    def test_model_and_retry(self,models):
        with patch('sentiscope.providers.opencode.complete',side_effect=self.call):
            r=self.run_review(mode='debate',models={'J':'missing'})
            self.assertEqual(r['failed_stage'],'judge')
            self.assertFalse(list(self.path.rglob('verdicts.jsonl')))
        with patch('sentiscope.providers.opencode.complete',return_value=('{}',{})):
            r=self.run_review(question='新问题')
            self.assertEqual(r['calls'],2)
            self.assertFalse(r['turns'])

    def test_providers(self):
        self.assertEqual(select([DEFAULT]),'deepseek-v4.1-flash')
        with self.assertRaises(ValueError):
            select([DEFAULT],'missing')
        with self.assertRaises(ValueError):
            Provider('http://example.org',DEFAULT)
        self.assertEqual(from_title('SH510300','基金(SH510300)价格'),'基金')
        self.assertIsNone(from_title('SH510300','基金(SH510301)'))
        with patch('requests.get',side_effect=AssertionError):
            self.assertEqual(resolve('SH510300',[dict(text='$基金(SH510300)$')]),'基金')
            self.assertEqual(resolve('SH510300',[dict(text='$其它(SH510310)$')]),'SH510300')

    def test_replay_and_cutoff(self):
        self.rows[0]['observed_at']=None
        self.rows[1]['observed_at']='2026-12-10T00:00:00+08:00'
        write(self.path/'messages.jsonl',self.rows)
        replay=freeze(self.path,'2026-12-03T00:00:00+08:00')
        self.assertEqual(replay['excluded'],{'unknown':1,'future':1})
        self.assertEqual(replay['metrics']['M1']['denominator'],2)
        self.assertFalse(replay['triggers'])
        self.assertTrue(all(v['day']=='2026-12-02' for v in replay['evidence'].values()))

    def test_zero_and_wrong_scope(self):
        self.snap['metrics']['M1']['denominator']=0
        self.snap.pop('snapshot_id')
        self.snap['snapshot_id']=fingerprint(self.snap)
        self.assertEqual(self.run_review()['status'],'证据不足')
        self.rows[0]['symbol']='SH600009'
        write(self.path/'messages.jsonl',self.rows)
        with self.assertRaises(ValueError):
            freeze(self.path)

    def test_opposite_author_weights(self):
        self.rows[0]['author_key']='unique'
        self.rows[1]['author_key']='unique'
        self.rows[3]['author_key']='unique'
        write(self.path/'messages.jsonl',self.rows)
        self.assertNotIn('口径翻转',[t['reason'] for t in freeze(self.path)['triggers']])

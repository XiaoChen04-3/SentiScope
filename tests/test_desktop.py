import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from sentiscope import workbench as w
from sentiscope.providers.settings import Provider, DEFAULT, GO


class Desktop(unittest.TestCase):
    def test_symbol(self):
        self.assertEqual(w.symbol_url('https://xueqiu.com/S/SH601318?q=3'),'SH601318')
        self.assertEqual(w.symbol_url('https://www.xueqiu.com/S/BK0088'),'BK0088')
        self.assertIsNone(w.symbol_url('https://xueqiu.com.invalid/S/SH601318'))
        self.assertIsNone(w.symbol_url('https://xueqiu.com/S/BK0088/other'))

    def test_run_and_resume(self):
        with tempfile.TemporaryDirectory() as d, patch.object(w,'HOME',Path(d)):
            row=w.post(dict(id=2,time_cn='2026-12-10T10:00:00+08:00',
                symbol='SH601318',symbol_name='中国平安',text='平安值得长期持有'))
            settings=(Provider(GO,DEFAULT),'test-token','')
            result={0:dict(sentiment='积极',evidence='值得长期持有',price='无',price_quote='',
                           action='无',action_time='无',action_quote='')}
            with patch.object(w,'collect',return_value=[row]) as collect, \
                    patch.object(Provider,'models',return_value=[DEFAULT]), \
                    patch('sentiscope.providers.opencode.request',return_value=(result,0)) as request:
                report=w.analyze('SH601318',settings,'off',False,lambda s:None)
                w.analyze('SH601318',settings,'off',False,lambda s:None,report.parent)
                collect.assert_called_once()
                request.assert_called_once()
                self.assertNotIn('test-token',report.read_text('utf8'))
                self.assertFalse(list(report.parent.glob('*.csv')))
                from sentiscope.storage import load_report_table
                db_path = Path(d) / 'labels.db'
                self.assertTrue(db_path.exists())
                self.assertEqual(len(load_report_table(db_path, 'daily_signals',
                                                       report_dir=report.parent)), 1)

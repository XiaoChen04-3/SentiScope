"""Shared workflow integration, frozen market versions, and safe degradation."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sentiscope.analysis.workflow import analyze_target
from sentiscope.cli import main as cli_main
from sentiscope.providers.settings import Provider, GO


def message():
    return dict(source='xueqiu',symbol='SH601318',symbol_name='中国平安',message_id='1',
        root_id='1',parent_id=None,message_type='post',depth=0,
        published_at='2026-12-11T12:00:00+08:00',observed_at='2026-12-11T12:01:00+08:00',
        author_key='author-1',text='我看好后市')


def market_data():
    return dict(symbol='SH601318',ts_code='601318.SH',market='个股',status='ok',issues=[],
        sources={'target':'simulated','benchmark':'simulated'},
        calendar=[dict(cal_date='20261210',is_open=1,pretrade_date='20261209',
                       fetched_at='2026-12-10T18:00:00+08:00'),
                  dict(cal_date='20261211',is_open=1,pretrade_date='20261210',
                       fetched_at='2026-12-11T18:00:00+08:00')],
        history=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-10',
                      fetched_at='2026-12-10T18:00:00+08:00',open=100,high=101,low=99,
                      close=100,pre_close=100,pct_chg=0,vol=10)],
        bars=[dict(target='SH601318',ts_code='601318.SH',date='2026-12-11',
                   fetched_at='2026-12-11T18:00:00+08:00',open=100,high=102,low=99,
                   close=101,pre_close=100,pct_chg=1,vol=20)],
        benchmarks={'market':dict(code='000300.SH',ts_code='000300.SH',bars=[
            dict(target='000300.SH',ts_code='000300.SH',date='2026-12-11',
                 fetched_at='2026-12-11T18:00:00+08:00',pct_chg=.5)],history=[])})


class StudyWorkflow(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.provider=Provider(GO,'test-study')
        self.rows=[message()]
        self.reply={0:dict(sentiment='积极',evidence='我看好后市',action='无',action_time='无',
                           action_quote='',price='无',price_quote='')}

    def run_target(self, name, **kwargs):
        prices=kwargs.pop('prices',lambda *args:market_data())
        return analyze_target('SH601318',self.rows,self.root/name,self.root/(name+'.db'),
            self.root/'market',provider=self.provider,key='dummy',online_name=False,
            prices=prices,**kwargs)

    def test_callback_market_object_is_shared_by_study_and_report(self):
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)):
            report=self.run_target('one',study_mode='facts')
        run=report.parent
        study=json.loads((run/'study'/'manifest.json').read_text('utf8'))
        self.assertEqual(study['market_status'],'ok')
        self.assertTrue((run/'study'/'windows.jsonl').exists())
        html=report.read_text('utf8')
        self.assertIn('"study"',html)
        self.assertIn('"pct_chg": 1',html)

    def test_two_entry_points_share_identical_windows_events_and_statistics(self):
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)):
            first=self.run_target('cli',study_mode='facts')
            second=self.run_target('desktop',study_mode='facts')
        for name in ('windows.jsonl','events.jsonl'):
            self.assertEqual((first.parent/'study'/name).read_bytes(),
                             (second.parent/'study'/name).read_bytes())
        def payload(path):
            html=path.read_text('utf8')
            encoded=html.split('id="data">',1)[1].split('</script>',1)[0]
            return json.loads(encoded)
        self.assertEqual(payload(first)['overall'],payload(second)['overall'])

    def test_none_callback_falls_back_to_offline_cache_and_report_survives(self):
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)), \
                patch('sentiscope.providers.market.load_market',return_value={
                    **market_data(),'status':'missing_benchmark','benchmarks':{}}) as load:
            report=self.run_target('none',study_mode='facts',prices=lambda *args:None)
        self.assertTrue(report.exists())
        load.assert_called_once()
        self.assertEqual(json.loads((report.parent/'study'/'manifest.json').read_text('utf8'))[
            'market_status'],'missing_benchmark')

    def test_study_never_runs_legacy_review_and_off_mode_keeps_it(self):
        review=Mock()
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)):
            self.run_target('facts',study_mode='facts',review=review)
        review.assert_not_called()
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)):
            self.run_target('legacy',study_mode='off',review=review)
        review.assert_called_once()

    def test_agent_modes_are_only_triggered_from_shared_study_workflow(self):
        agents=dict(status='complete',http_calls=1,agents={'evt':{}})
        daily=dict(status='confirmed_single',http_calls=1,days=[])
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)), \
                patch('sentiscope.analysis.study_agents.run_study',return_value=agents) as run, \
                patch('sentiscope.analysis.daily_agents.run_daily_judgments',return_value=daily) as run_daily:
            facts=self.run_target('facts-only',study_mode='facts')
            run.assert_not_called()
            run_daily.assert_not_called()
            auto=self.run_target('auto',study_mode='auto')
        run.assert_not_called()
        run_daily.assert_called_once()
        self.assertEqual(run_daily.call_args.kwargs['agent_mode'],'auto')
        self.assertTrue(facts.exists())
        self.assertTrue(auto.exists())

    def test_local_first_run_with_news_and_period_in_current_database(self):
        day = '2026-12-11'
        for i, stamp in enumerate(('2026-12-10T14:59:00+08:00', '2026-12-11T15:01:00+08:00'), 2):
            self.rows.append(dict(message(), message_id=str(i), root_id=str(i),
                                  published_at=stamp, observed_at=stamp))
        calls = []

        def respond(key, prompt, payload, **kwargs):
            kwargs['before_request']()
            data = json.loads(payload)
            calls.append(data)
            if 'curves' in data:
                return json.dumps(dict(headline='观察走势', plain='这天涨了。', assessment='样本有限', pricing='存在局部线索',
                                       limitation='需更多交易日', dates=[day])), {}
            if 'articles' in data:
                result = dict(judgment='supports', news_ids=['N001'], explanation='公告内容支持假设')
            elif 'evidence' in data:
                result = dict(judgment='possible_overpricing', at='close', needs_news=False, strength='weak', explanation='乐观',
                              counterargument='样本小', falsifier='后续披露', follow_up='核对公告',
                              metric_ids=['M008'], evidence_ids=['Q001'])
            elif 'screening' in data:
                return json.dumps(dict(action='query', tool='sample_day', args={}, why='核对原文')), {}
            else:
                result = dict(regime='情绪升温', summary='价格上涨', reason='对照原文',
                              needs_research=True, needs_news=True, metric_ids=['M008'])
            return json.dumps(dict(result, trade_date=day)), {}

        article = dict(news_id='N001', source='测试', title='公司披露', excerpt='测试正文',
                       published_at=day + 'T09:30:00+08:00')
        with patch('sentiscope.providers.opencode.request', return_value=(self.reply, 0)), \
                patch('sentiscope.providers.opencode.complete', side_effect=respond), \
                patch('sentiscope.analysis.daily_agents.DEFAULT_CACHE', self.root / 'cache'), \
                patch('sentiscope.providers.news.NewsSearch.__call__',
                      return_value=dict(status='matched', items=[article])):
            report = self.run_target('integrated', study_mode='auto')
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[-1]['curves']['close'], [101])
        self.assertIn('收盘涨了1.00%', calls[-1]['days'][0]['brief']['headline'])
        self.assertIn('这天涨了。', report.read_text('utf8'))
        self.assertEqual(calls[-1]['leads'][0]['strength'], 'moderate')
        self.assertIn('观察走势', report.read_text('utf8'))
        db = sqlite3.connect(self.root / 'integrated.db')
        self.addCleanup(db.close)
        finding, merged = db.execute(
            'SELECT finding, synthesis_json FROM daily_reviews WHERE trade_date=?', (day,)).fetchone()
        self.assertEqual(finding, 'possible_overpricing')
        self.assertEqual(json.loads(merged)['research']['source'], 'corroborated')

    def test_bad_label_study_failure_keeps_base_report_with_reason(self):
        with patch('sentiscope.providers.opencode.request',return_value=(self.reply,0)), \
                patch('sentiscope.analysis.study.build_study',side_effect=ValueError('tampered label')):
            report=analyze_target('SH601318',self.rows,self.root/'bad',self.root/'bad.db',
                self.root/'market',provider=self.provider,key='dummy',online_name=False,
                prices=lambda *args:market_data(),study_mode='facts')
        self.assertTrue(report.exists())
        html=report.read_text('utf8')
        self.assertIn('研究数据校验失败',html)
        self.assertFalse((report.parent/'study'/'events.jsonl').exists())

    def test_asof_report_uses_only_cutoff_messages_and_market_rows(self):
        first=message()
        future=dict(message(),message_id='future',root_id='future',
            published_at='2100-01-02T12:00:00+08:00',
            observed_at='2100-01-02T12:01:00+08:00',text='未来信息')
        replies={0:dict(self.reply[0]),1:dict(self.reply[0])}
        replies[1]['evidence']='未来信息'
        market=market_data()
        market['bars'].append(dict(target='SH601318',ts_code='601318.SH',
            date='2100-01-02',fetched_at='2100-01-02T18:00:00+08:00',
            open=100,high=102,low=99,close=101,pre_close=100,pct_chg=1,vol=10))
        market['calendar'].append(dict(cal_date='21000102',is_open=1,
            pretrade_date='21000101',fetched_at='2100-01-02T18:00:00+08:00'))
        with patch('sentiscope.providers.opencode.request',return_value=(replies,0)):
            report=analyze_target('SH601318',[first,future],self.root/'asof',
                self.root/'asof.db',self.root/'market',provider=self.provider,key='dummy',
                online_name=False,prices=lambda *args:market,study_mode='facts',
                study_cutoff='2099-12-31T23:59:00+08:00')
        page=report.read_text('utf8')
        payload=json.loads(page.split('id="data">',1)[1].split('</script>',1)[0])
        self.assertEqual([row['message_id'] for row in payload['messages']],['1'])
        self.assertNotIn('未来信息',page)
        self.assertNotIn('2100-01-02',json.dumps(payload['days'],ensure_ascii=False))
        study=json.loads((report.parent/'study'/'manifest.json').read_text('utf8'))
        self.assertEqual(study['coverage'],['2026-12-11T12:00:00+08:00',
                                            '2026-12-11T12:00:00+08:00'])

    def test_cli_removes_mode_selection_flags(self):
        for flag in (['--study','facts'],['--discussion','off']):
            with patch('sys.argv',['sentiscope','SH601318',*flag]):
                with self.assertRaises(SystemExit):
                    cli_main()


if __name__ == '__main__':
    unittest.main()

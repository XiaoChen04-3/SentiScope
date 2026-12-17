"""Tests for V2 SQLite deduplication, smart nested replies, multi-source market, propagation metrics, and daily multi-agent."""
import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from sentiscope.analysis.daily_agents import (
    DailyEvidenceRetriever,
    build_daily_packet,
    run_daily_judgments,
    should_review,
    validate_stage_output,
)
from sentiscope.analysis.events import join_market
from sentiscope.analysis.sentiment import annotate, connect, label_hash, payload, post, uid, validated_label_pairs
from sentiscope.analysis.study import build_study
from sentiscope.analysis.windows import aggregate, make_windows
from sentiscope.collection.crawler import expand
from sentiscope.messages import digest
from sentiscope.providers import market
from sentiscope.providers.settings import GO, Provider
from sentiscope.reporting.report import build_report_payload, render_html
from sentiscope.storage import (
    load_canonical_messages,
    load_report_payload,
    save_report_bundle,
    upsert_canonical_messages,
)


def _msg(mid, mtype='post', published_at='2026-12-11T10:00:00+08:00', *,
         root_id=None, parent_id=None, depth=0, sentiment='积极', price='涨',
         action='无', action_time='无', text='看好后市表现', like_count=0,
         observed_at=None, last_observed_at=None):
    return dict(
        source='xueqiu',
        symbol='SH601318',
        symbol_name='中国平安',
        message_id=str(mid),
        root_id=str(root_id or mid),
        parent_id=str(parent_id) if parent_id is not None else None,
        message_type=mtype,
        depth=depth,
        published_at=published_at,
        observed_at=observed_at or published_at,
        first_observed_at=observed_at or published_at,
        last_observed_at=last_observed_at or observed_at or published_at,
        author_key=f'author-{mid}',
        like_count=like_count,
        text=text,
        url=f'https://xueqiu.com/1/{root_id or mid}',
        sentiment=sentiment,
        price=price,
        action=action,
        action_time=action_time,
        uid=f'SH601318:/{"post" if mtype == "post" else "comment"}/{mid}',
    )


class DailyUpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_canonical_dedup_preserves_first_observed_and_smart_threads_reuse(self):
        db = self.root / 'store.db'
        first = _msg('10', 'post', '2026-12-11T10:00:00+08:00', like_count=1,
                     observed_at='2026-12-11T10:05:00+08:00')
        updated = _msg('10', 'post', '2026-12-11T10:00:00+08:00', like_count=25,
                       observed_at='2026-12-12T10:00:00+08:00')
        total1, new1 = upsert_canonical_messages(db, [first])
        total2, new2 = upsert_canonical_messages(db, [updated])
        self.assertEqual((total1, new1), (1, 1))
        self.assertEqual((total2, new2), (1, 0))
        loaded = load_canonical_messages(db, symbol='SH601318')
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]['first_observed_at'], '2026-12-11T10:05:00+08:00')
        self.assertEqual(loaded[0]['last_observed_at'], '2026-12-12T10:00:00+08:00')
        self.assertEqual(loaded[0]['like_count'], 25)

        root_post = post(dict(id=100, symbol='SH601318', time_cn='2026-12-11T10:00:00+08:00',
                              text='主帖内容', reply_count=2))
        client = Mock()
        item = dict(id=201, in_reply_to_comment_id=0, created_at=1797045200000, text='同意看法', like_count=3)
        child = dict(item, id=202, in_reply_to_comment_id=201, text='我反对这个看法', like_count=8)
        client.get.return_value = dict(comments=[dict(item, child_comments=[child])], next_max_id=0)
        out1 = self.root / 'run1'
        out1.mkdir()
        rows1 = expand(client, [root_post], out1, {}, threads_mode='smart', store_db=db)
        self.assertEqual(len(rows1), 3)
        self.assertEqual(client.get.call_count, 1)

        out2 = self.root / 'run2'
        out2.mkdir()
        rows2 = expand(client, [root_post], out2, {}, threads_mode='smart', store_db=db)
        self.assertEqual(len(rows2), 3)
        self.assertEqual(client.get.call_count, 1)

    def test_noise_reply_filtered_without_llm_and_passes_label_validation(self):
        db = connect(':memory:')
        self.addCleanup(db.close)
        p = _msg('1', 'post', text='业绩稳定看好')
        r_noise = _msg('2', 'reply', root_id='1', parent_id='1', depth=1, text='顶')
        r_real = _msg('3', 'reply', root_id='1', parent_id='1', depth=1, text='估值偏高要谨慎')
        msgs = [{k: v for k, v in m.items() if k not in ('sentiment', 'price', 'action', 'action_time')}
                for m in (p, r_noise, r_real)]
        resp = {
            0: dict(sentiment='积极', evidence='业绩稳定看好', action='无', action_time='无',
                    action_quote='', price='无', price_quote=''),
            1: dict(sentiment='消极', evidence='估值偏高要谨慎', action='无', action_time='无',
                    action_quote='', price='无', price_quote=''),
        }
        with patch.dict(os.environ, OPENCODE_API_KEY='dummy'), \
                patch('sentiscope.providers.opencode.request', return_value=(resp, 10)) as req:
            labeled = annotate(msgs, db, self.root, provider=Provider(GO, 'm1'), key='dummy')
        self.assertEqual(req.call_count, 1)
        self.assertEqual(len(req.call_args.args[1]), 2)
        noise_row = next(x for x in labeled if x['message_id'] == '2')
        self.assertEqual(noise_row['sentiment'], '无关')
        self.assertEqual(noise_row['reason'], '短回复过滤')
        labels = [
            {k: x[k] for k in ('symbol', 'namespace', 'message_id', 'model', 'rules',
                               'input_hash', 'label_hash', 'labeled_at', 'sentiment',
                               'evidence', 'action', 'action_time', 'action_quote',
                               'price', 'price_quote') if k in x}
            for x in labeled
        ]
        for lab, x in zip(labels, labeled):
            lab['namespace'] = 'post' if x['message_type'] == 'post' else 'comment'
        self.assertEqual(len(validated_label_pairs(msgs, labels, expected_symbol='SH601318')), 3)

    def test_multi_source_fallback_and_trend_features(self):
        cache = self.root / 'mkt'
        cache.mkdir()
        days = [date(2026, 11, 16) + timedelta(days=i) for i in range(30)]
        open_days = [d for d in days if d.weekday() < 5][:22]
        cal = []
        last_open = None
        for d in days:
            if d > open_days[-1]:
                break
            opened = 1 if d.weekday() < 5 else 0
            cal.append(dict(
                exchange='SSE', cal_date=d.strftime('%Y%m%d'), is_open=opened,
                pretrade_date=last_open,
                fetched_at='2026-12-16T18:00:00+08:00', version='baostock-cal-v1',
            ))
            if opened:
                last_open = d.strftime('%Y%m%d')
        def fake_daily(code, ts_code, start, end):
            out = []
            for i, d in enumerate(open_days):
                pre = 100.0 + i * 0.5
                close = pre * 1.01
                out.append(dict(
                    target=code, market='个股' if code.startswith('SH') else '沪深300指数',
                    api='daily' if code.startswith('SH') else 'index_daily',
                    date=d.isoformat(), fetched_at='2026-12-16T18:00:00+08:00',
                    version='baostock-daily-v1', ts_code=ts_code,
                    trade_date=d.strftime('%Y%m%d'),
                    open=pre, high=close * 1.01, low=pre * 0.99, close=close,
                    pre_close=pre, pct_chg=1.0, vol=1000.0 + i * 10, amount=10000.0,
                ))
            return out
        def fake_intra(code, ts_code, start, end):
            d = open_days[-1].isoformat()
            return [
                dict(target=code, ts_code=ts_code, date=d, session_half='am',
                     open=110.0, close=111.1, pct_chg=1.0, vol=500.0, amount=5000.0,
                     fetched_at='2026-12-16T18:00:00+08:00', version='baostock-60m-v1'),
                dict(target=code, ts_code=ts_code, date=d, session_half='pm',
                     open=111.1, close=110.0, pct_chg=-0.99, vol=500.0, amount=5000.0,
                     fetched_at='2026-12-16T18:00:00+08:00', version='baostock-60m-v1'),
            ]
        with patch.object(market, 'fetch_baostock_calendar', return_value=cal), \
                patch.object(market, 'fetch_baostock_daily', side_effect=fake_daily), \
                patch.object(market, 'fetch_baostock_intraday_60m', side_effect=fake_intra):
            loaded = market.load_market('SH601318', open_days[0], open_days[-1],
                                        cache=cache, token=None, offline=False,
                                        config={'include_optional': False})
        self.assertEqual(loaded['status'], 'ok')
        self.assertEqual(loaded['sources']['target'], 'service:baostock')
        self.assertEqual(loaded['sources']['intraday'], 'service:baostock')
        self.assertEqual(len(loaded['intraday']), 2)

        offline_loaded = market.load_market('SH601318', open_days[0], open_days[-1],
                                            cache=cache, token=None, offline=True,
                                            config={'include_optional': False})
        self.assertEqual(offline_loaded['status'], 'ok')
        self.assertEqual(len(offline_loaded['intraday']), 2)

        last_day = open_days[-1].isoformat()
        prev_day = open_days[-2].isoformat()
        cyc = dict(symbol='SH601318', window_id=f'c:{last_day}', kind='cycle',
                   trade_date=last_day, start=f'{prev_day}T15:00:00+08:00',
                   end=f'{last_day}T15:00:00+08:00', quality_flags=[])
        sub = dict(cyc, window_id=f'h:{last_day}', kind='half')
        joined = join_market([cyc, sub], offline_loaded)
        self.assertIsNotNone(joined[0]['amplitude_pct'])
        self.assertIsNotNone(joined[0]['close_position'])
        self.assertEqual(joined[0]['am_pct_chg'], 1.0)
        self.assertEqual(joined[0]['pm_pct_chg'], -0.99)
        self.assertIsNotNone(joined[0]['ret_5d_pct'])
        self.assertIsNotNone(joined[0]['ret_20d_pct'])
        self.assertEqual(joined[0]['streak_days'], 22)
        self.assertIsNotNone(joined[0]['ma5_dist_pct'])
        self.assertIsNotNone(joined[0]['ma20_dist_pct'])
        self.assertIsNotNone(joined[0]['pos_20d'])
        self.assertIsNone(joined[1]['am_pct_chg'])
        self.assertIsNone(joined[1]['ret_5d_pct'])

    def test_propagation_metrics_trailing_pre_and_asof_like_guard(self):
        cal = [{'trade_date': '2026-12-10'}, {'trade_date': '2026-12-11'}]
        rows = [
            _msg('old', 'post', '2026-12-10T10:00:00+08:00', sentiment='积极', like_count=10),
            _msg('p1', 'post', '2026-12-11T10:00:00+08:00', sentiment='积极', like_count=2),
            _msg('r1', 'reply', '2026-12-11T10:30:00+08:00', root_id='p1', parent_id='p1',
                 depth=1, sentiment='消极', like_count=20),
            _msg('r2', 'reply', '2026-12-11T10:40:00+08:00', root_id='p1', parent_id='r1',
                 depth=2, sentiment='消极', like_count=5),
            _msg('r_old', 'reply', '2026-12-11T14:00:00+08:00', root_id='old', parent_id='old',
                 depth=1, sentiment='消极', like_count=1),
            _msg('evening', 'post', '2026-12-11T20:00:00+08:00', sentiment='积极', like_count=3),
        ]
        windows = make_windows(rows, cal, mode='review', include_segments=True)
        pre_windows = [w for w in windows if w['kind'] == 'pre']
        self.assertEqual(len(pre_windows), 2)
        self.assertFalse(pre_windows[-1]['is_complete'])

        cyc = next(w for w in windows if w['kind'] == 'cycle')
        agg = aggregate(cyc, rows)
        self.assertEqual(agg['total'], 1)
        self.assertEqual(agg['S'], 1.0)
        self.assertEqual(agg['reply_total'], 3)
        self.assertEqual(agg['S_reply'], -1.0)
        self.assertEqual(agg['all_total'], 4)
        self.assertEqual(agg['S_all'], -0.5)
        self.assertEqual(agg['reply_divergence'], -2.0)
        self.assertAlmostEqual(agg['nested_ratio'], 1 / 3, places=5)
        self.assertEqual(agg['reactivated_threads'], 1)
        self.assertIsNotNone(agg['thread_hhi'])
        self.assertIsNotNone(agg['S_like_weighted'])

        # asof mode with post-cutoff last_observed_at must block S_like_weighted and like sorting
        asof_rows = [dict(r, last_observed_at='2026-12-12T10:00:00+08:00') for r in rows]
        cyc_asof = dict(cyc, mode='asof')
        agg_asof = aggregate(cyc_asof, asof_rows, cutoff='2026-12-11T16:00:00+08:00')
        self.assertIsNone(agg_asof['S_like_weighted'])
        ret = DailyEvidenceRetriever('SH601318', cyc_asof, asof_rows, mode='asof',
                                     cutoff='2026-12-11T16:00:00+08:00')
        res = ret.execute('fetch_segment_messages', {'segment': 'half_am', 'sort': 'likes'})
        self.assertTrue(res['like_asof_blocked'])

    def test_daily_three_stage_multi_agent_and_offline_cache_and_report_roundtrip(self):
        rows = [
            _msg('p1', 'post', '2026-12-11T10:00:00+08:00', sentiment='积极', text='早盘看好券商保险'),
            _msg('p2', 'post', '2026-12-11T10:30:00+08:00', sentiment='积极', text='主力资金流入'),
            _msg('p3', 'post', '2026-12-11T14:00:00+08:00', sentiment='积极', text='尾盘稳住了'),
            *[
                _msg(f'r{i}', 'reply', f'2026-12-11T10:{10+i:02d}:00+08:00', root_id='p1',
                     parent_id='p1', depth=1, sentiment='消极', like_count=10 + i,
                     text=f'评论区不同意，基本面承压 {i} 13800138000')
                for i in range(10)
            ],
        ]
        windows = [
            dict(symbol='SH601318', window_id='c:11', kind='cycle', trade_date='2026-12-11',
                 start='2026-12-10T15:00:00+08:00', end='2026-12-11T15:00:00+08:00',
                 is_complete=True, coverage_status='complete', total=3, scored=3,
                 positive=3, negative=0, neutral=0, S=1.0, S_combined=0.9,
                 reply_total=10, reply_scored=10, S_reply=-1.0, all_total=13, all_scored=13,
                 S_all=-0.538462, reply_divergence=-2.0, nested_ratio=0.0, thread_hhi=0.85,
                 reactivated_threads=0, S_like_weighted=-0.6, authors=3, author_max_share=0.33,
                 pct_chg=-1.5, intraday_pct=-1.2, ret_5d_pct=2.0, market_event_status='complete'),
            dict(symbol='SH601318', window_id='pre:11', kind='pre', trade_date='2026-12-11',
                 start='2026-12-10T15:00:00+08:00', end='2026-12-11T09:30:00+08:00',
                 is_complete=True, total=0, scored=0, S=None, all_total=0, all_scored=0, S_all=None),
            dict(symbol='SH601318', window_id='am:11', kind='half', trade_date='2026-12-11',
                 start='2026-12-11T09:30:00+08:00', end='2026-12-11T11:30:00+08:00',
                 is_complete=True, total=2, scored=2, S=1.0, reply_total=10, reply_scored=10,
                 S_reply=-1.0, all_total=12, all_scored=12, S_all=-0.666667),
            dict(symbol='SH601318', window_id='lun:11', kind='lunch', trade_date='2026-12-11',
                 start='2026-12-11T11:30:00+08:00', end='2026-12-11T13:00:00+08:00',
                 is_complete=True, total=0, scored=0, S=None, all_total=0, all_scored=0, S_all=None),
            dict(symbol='SH601318', window_id='pm:11', kind='half', trade_date='2026-12-11',
                 start='2026-12-11T13:00:00+08:00', end='2026-12-11T15:00:00+08:00',
                 is_complete=True, total=1, scored=1, S=1.0, all_total=1, all_scored=1, S_all=1.0),
        ]
        study = dict(
            manifest=dict(symbol='SH601318', mode='review', snapshot_id='snap-daily-1',
                          config=dict(s_min=10, move_pct=1.0, daily_agent_days=5, daily_http_budget=15)),
            windows=windows,
            events=[],
        )

        # Agent 1 (query -> final), Gate Agent (needs_review=True), Agent 2 (query -> final blind review), Agent 3 (final arbiter)
        responses = [
            json.dumps(dict(action='query', tool='fetch_divergent_replies',
                            args=dict(direction='counter_post', limit=3), why='核查评论区反水')),
            json.dumps(dict(action='final', result=dict(
                trade_date='2026-12-11', regime='情绪与走势共振',
                summary='主帖看多但评论区明显反向，日线回落。',
                intraday_rhythm='上午讨论集中，下午转为少量乐观主帖。',
                propagation_insight='主帖与楼内评论分歧巨大，高赞评论偏空。',
                trend_context='5日累计小涨后当日回调，属于震荡整理。',
                confidence='medium', metric_ids=['M001', 'M002', 'M005', 'M008'],
                evidence_ids=['Q001'], caveats='单一热帖集中度较高。'))),
            json.dumps(dict(trade_date='2026-12-11', needs_review=True,
                            reasons=['评论区反水显著且热帖集中度高'],
                            review_focus='核查最热讨论楼评论区是否普遍反驳楼主')),
            json.dumps(dict(action='query', tool='fetch_hot_threads',
                            args=dict(limit=1, replies_per_thread=3), why='独立核实热帖结构')),
            json.dumps(dict(action='final', result=dict(
                trade_date='2026-12-11', concern='reply_reversal',
                blind_regime='价跌情暖背离',
                counter_thesis='主帖全为乐观，但评论区全口径呈负向且集中在单帖，不应判为共振。',
                verification_note='核查最热讨论楼发现评论区高赞一致反驳楼主。',
                metric_ids=['M001', 'M004', 'M005', 'M016'], evidence_ids=['Q001']))),
            json.dumps(dict(
                verdict_action='revise_regime', trade_date='2026-12-11',
                regime='热帖或大号局部驱动',
                summary='主帖乐观但高赞评论集中反驳且集中在单一讨论楼，整体呈价跌分歧状态。',
                intraday_rhythm='上午盘讨论密集且评论反转，下午主帖寥寥。',
                propagation_insight='评论区反水显著且热帖集中度高，局部博弈主导全天读数。',
                trend_context='在5日偏强背景下当日回落，市场对后市存在分歧。',
                reconciliation_note='采纳独立审查员对单帖集中与评论反水的反证，将初稿共振修正为局部驱动。',
                confidence='medium', metric_ids=['M001', 'M002', 'M005', 'M008', 'M016'],
                evidence_ids=['Q001'], caveats='样本集中在单一主帖楼内，需防局部代表性偏差。')),
        ]
        captured_messages = []
        def fake_post(url, *, json, **kwargs):
            captured_messages.append(json['messages'])
            resp = Mock(status_code=200)
            resp.json.return_value = {
                'choices': [{'message': {'content': responses.pop(0)}}],
                'usage': {'total_tokens': 50},
            }
            return resp

        cache_dir = self.root / 'daily_cache'
        db_path = self.root / 'study.db'
        with patch('sentiscope.providers.opencode.requests.post', side_effect=fake_post):
            res = run_daily_judgments(study, rows, provider=Provider(GO, 'm1'), key='secret-key',
                                      offline=False, agent_mode='auto', db_path=db_path, cache=cache_dir)
        self.assertEqual(res['status'], 'complete')
        self.assertEqual(res['http_calls'], 6)
        day0 = res['days'][0]
        self.assertEqual(day0['status'], 'arbitrated')
        self.assertTrue(day0['gate']['needs_review'])
        self.assertEqual(day0['final']['regime'], '热帖或大号局部驱动')
        self.assertEqual(day0['final']['verdict_action'], 'revise_regime')
        self.assertEqual(len(day0['tool_trace']), 2)
        # Verify PII in replies was redacted and Agent 2 never saw Agent 1 draft!
        joined_prompts = json.dumps(captured_messages, ensure_ascii=False)
        self.assertNotIn('13800138000', joined_prompts)
        self.assertNotIn('secret-key', joined_prompts)
        self.assertNotIn('主帖看多但评论区明显反向', json.dumps(captured_messages[3], ensure_ascii=False))

        # Offline replay must hit SQLite / file cache with 0 HTTP calls
        with patch('sentiscope.providers.opencode.requests.post', side_effect=AssertionError('no network')):
            res_off = run_daily_judgments(study, rows, provider=Provider(GO, 'm1'), key=None,
                                          offline=True, agent_mode='auto', db_path=db_path, cache=cache_dir)
        self.assertEqual(res_off['http_calls'], 0)
        self.assertEqual(res_off['days'][0]['status'], 'arbitrated')
        self.assertEqual(res_off['days'][0]['final']['regime'], '热帖或大号局部驱动')

        # Report payload & SQLite round-trip
        study_for_report = dict(study, status='ready', agent_status='facts_only',
                                daily_agent_status=res['status'], daily_judgments=res['days'],
                                evidence=[], local=[])
        payload_obj = build_report_payload(rows, study=study_for_report)
        self.assertEqual(len(payload_obj['study']['daily_judgments']), 1)
        html = render_html(payload_obj)
        self.assertIn('逐日多 Agent 情绪与走势研判', html)
        self.assertIn("filters: { scope: 'all'", html)
        self.assertNotIn('含评论 S_all', html)
        self.assertNotIn("['S_all', '含评论']", html)
        save_report_bundle(db_path, payload=payload_obj, study=payload_obj['study'])
        loaded_payload = load_report_payload(db_path)
        self.assertEqual(loaded_payload['study']['daily_judgments'][0]['final']['regime'], '热帖或大号局部驱动')

    def test_advisory_filter_allows_factual_action_metrics_and_blocks_advice(self):
        packet = dict(
            trade_date='2026-12-16',
            metrics=[dict(metric_id='M001', value=0.4, quality_status='ok')],
        )
        base_draft = dict(
            trade_date='2026-12-16',
            regime='价跌情暖背离',
            summary='发帖情绪偏暖，自述加仓B=1.0，但价格小幅回落。',
            intraday_rhythm='早盘温和，下午转弱。',
            propagation_insight='无回复样本，仅主帖统计。',
            trend_context='短期两连阴，处于区间下沿。',
            confidence='medium',
            metric_ids=['M001'],
            evidence_ids=['Q001'],
            caveats='样本偏少。',
        )
        self.assertEqual(validate_stage_output(base_draft, packet, ['Q001'], stage='draft')['regime'], '价跌情暖背离')
        for bad_text in ('建议买入该标的', '目标价50元', '可以抄底进场', 'https://evil.test'):
            bad = dict(base_draft, summary=bad_text)
            with self.assertRaises(ValueError):
                validate_stage_output(bad, packet, ['Q001'], stage='draft')

    def test_workbench_and_cli_skip_crawler_when_sqlite_has_data(self):
        from sentiscope import cli, workbench as w
        row = _msg('88', 'post', '2026-12-11T10:00:00+08:00', text='平安分红稳定')
        settings = (Provider(GO, 'm1'), 'dummy', '')
        reply = {0: dict(sentiment='积极', evidence='平安分红稳定', price='无', price_quote='',
                         action='无', action_time='无', action_quote='')}
        home = self.root / 'home'
        home.mkdir()
        upsert_canonical_messages(home / 'labels.db', [row])
        with patch.object(w, 'HOME', home), \
                patch.object(w, 'collect', return_value=[row]) as mock_collect, \
                patch.object(Provider, 'models', return_value=['m1']), \
                patch('sentiscope.providers.opencode.request', return_value=(reply, 0)):
            report = w.analyze('SH601318', settings, 'off', 'full', lambda s: None)
            self.assertTrue(report.exists())
            mock_collect.assert_not_called()
            w.analyze('SH601318', settings, 'off', 'full', lambda s: None, refresh=True)
            mock_collect.assert_called_once()

        work_dir = self.root / 'cli_work'
        work_dir.mkdir()
        (work_dir / '.work').mkdir()
        reply_row = _msg('89', 'reply', '2026-12-11T10:05:00+08:00', root_id='88', parent_id='88',
                         depth=1, text='楼内回复不参与默认分析')
        upsert_canonical_messages(work_dir / '.work' / 'sentiment.db', [row, reply_row])
        prev_cwd = Path.cwd()
        os.chdir(work_dir)
        try:
            with patch('sys.argv', ['sentiscope', 'SH601318']), \
                    patch('sentiscope.providers.settings.load', return_value=Provider(GO, 'm1')), \
                    patch.object(Provider, 'secret', return_value='dummy'), \
                    patch('sentiscope.providers.settings.discover', return_value=Provider(GO, 'm1')), \
                    patch('sentiscope.cli.crawl', return_value=[row]) as mock_crawl, \
                    patch('sentiscope.cli.analyze_target', return_value=work_dir / 'out.html') as mock_analyze:
                cli.main()
                mock_crawl.assert_not_called()
                mock_analyze.assert_called_once()
                analyzed_rows = mock_analyze.call_args.args[1]
                self.assertEqual([r['message_type'] for r in analyzed_rows], ['post'])
            with patch('sys.argv', ['sentiscope', 'SH601318', '--refresh']), \
                    patch('sentiscope.providers.settings.load', return_value=Provider(GO, 'm1')), \
                    patch.object(Provider, 'secret', return_value='dummy'), \
                    patch('sentiscope.providers.settings.discover', return_value=Provider(GO, 'm1')), \
                    patch('sentiscope.cli.crawl', return_value=[row]) as mock_crawl, \
                    patch('sentiscope.cli.analyze_target', return_value=work_dir / 'out.html'):
                cli.main()
                mock_crawl.assert_called_once()
                self.assertEqual(mock_crawl.call_args.kwargs['threads'], 'off')
                self.assertIsNone(mock_crawl.call_args.kwargs['limit'])
            with patch('sys.argv', ['sentiscope', 'SH601318', '--refresh', '--threads']), \
                    patch('sentiscope.providers.settings.load', return_value=Provider(GO, 'm1')), \
                    patch.object(Provider, 'secret', return_value='dummy'), \
                    patch('sentiscope.providers.settings.discover', return_value=Provider(GO, 'm1')), \
                    patch('sentiscope.cli.crawl', return_value=[row]) as mock_crawl, \
                    patch('sentiscope.cli.analyze_target', return_value=work_dir / 'out.html'):
                cli.main()
                mock_crawl.assert_called_once()
                self.assertEqual(mock_crawl.call_args.kwargs['threads'], 'full')
        finally:
            os.chdir(prev_cwd)

    def test_gate_agent_can_skip_review_and_kline_crawls_daily_volume(self):
        from sentiscope.collection.feed import collect_xueqiu_kline, parse_xueqiu_kline
        from sentiscope.storage import load_market_bars_cache

        kline_payload = {
            'data': {
                'symbol': 'SH601318',
                'column': ['timestamp', 'volume', 'open', 'high', 'low', 'close', 'chg', 'percent', 'turnoverrate', 'amount'],
                'item': [
                    [1796918400000, 52000000, 54.5, 55.2, 54.1, 55.0, 0.5, 0.92, 0.48, 2850000000.0],
                ],
            }
        }
        parsed = parse_xueqiu_kline('SH601318', kline_payload)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]['date'], '2026-12-11')
        self.assertEqual(parsed[0]['vol'], 52000000.0)
        self.assertEqual(parsed[0]['amount'], 2850000000.0)
        self.assertEqual(parsed[0]['turnover_rate'], 0.48)

        tab = Mock()
        tab.context.request.get.return_value = Mock(status=200, json=lambda: kline_payload)
        store_db = self.root / 'kline.db'
        mkt_dir = self.root / 'market_daily'
        saved = collect_xueqiu_kline(tab, 'SH601318', store_db=store_db, market_cache_dir=mkt_dir)
        self.assertEqual(len(saved), 1)
        cached_bars = load_market_bars_cache(mkt_dir / 'market_cache.db', 'SH601318', '601318.SH')
        self.assertEqual(len(cached_bars), 1)
        self.assertEqual(cached_bars[0]['vol'], 52000000.0)

        rows = [_msg('p1', 'post', '2026-12-11T10:00:00+08:00', sentiment='积极', text='走势平稳')]
        windows = [
            dict(symbol='SH601318', window_id='c:11', kind='cycle', trade_date='2026-12-11',
                 start='2026-12-10T15:00:00+08:00', end='2026-12-11T15:00:00+08:00',
                 is_complete=True, coverage_status='complete', total=1, scored=1,
                 positive=1, negative=0, neutral=0, S=1.0, vol=52000000.0, pct_chg=0.92),
        ]
        study = dict(manifest=dict(symbol='SH601318', mode='review', snapshot_id='snap-gate',
                                   config=dict(daily_agent_days=2, daily_http_budget=10)),
                     windows=windows, events=[])
        gate_no_review = [
            json.dumps(dict(action='final', result=dict(
                trade_date='2026-12-11', regime='情绪与走势共振',
                summary='量价温和共振。', intraday_rhythm='平稳。',
                propagation_insight='无回复样本。', trend_context='小幅走强。',
                confidence='medium', metric_ids=['M001', 'M008', 'M018'],
                evidence_ids=['Q001'], caveats='样本较少。'))),
            json.dumps(dict(trade_date='2026-12-11', needs_review=False,
                            reasons=[], review_focus='')),
        ]
        def fake_post(url, *, json, **kwargs):
            resp = Mock(status_code=200)
            resp.json.return_value = {'choices': [{'message': {'content': gate_no_review.pop(0)}}], 'usage': {'total_tokens': 20}}
            return resp
        with patch('sentiscope.providers.opencode.requests.post', side_effect=fake_post):
            res = run_daily_judgments(study, rows, provider=Provider(GO, 'm1'), key='secret',
                                      offline=False, agent_mode='auto', cache=self.root / 'gc')
        self.assertEqual(res['http_calls'], 2)
        self.assertEqual(res['days'][0]['status'], 'confirmed_single')
        self.assertFalse(res['days'][0]['gate']['needs_review'])

        payload_obj = build_report_payload(rows, market_data=dict(
            ts_code='601318.SH', bars=cached_bars, history=[],
        ))
        self.assertEqual(payload_obj['days'][0]['vol'], 52000000.0)


if __name__ == '__main__':
    unittest.main()

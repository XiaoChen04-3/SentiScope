"""Report only observed dates. Never infer a trade from attitude."""
import json
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from sentiscope.messages import atomic_path, cn_datetime, cn_day, read, safe_error
from sentiscope.providers.market import series
from sentiscope.analysis.timeline import signals, directions, joint
from sentiscope.analysis.authors import LONG_CHARS, LONG_WEIGHT, MIN_FANS, comparisons
from sentiscope.analysis.sentiment import uid
from sentiscope.storage import db_file, load_report_payload, save_report_bundle


REPORT_SCHEMA = 'report-2'
TEMPLATE_VERSION = '2026-12-17.3'
_NON_CYCLE_PRICE_FIELDS = (
    'open', 'high', 'low', 'close', 'pre_close', 'pct_chg', 'gap_pct',
    'intraday_pct', 'market_pct', 'industry_pct', 'excess_market_pp',
    'excess_industry_pp', 'previous_pct_chg', 'vol', 'amount', 'volume_ratio',
    'amplitude_pct', 'close_position', 'am_pct_chg', 'pm_pct_chg',
    'ret_5d_pct', 'ret_20d_pct', 'streak_days', 'ma5_dist_pct', 'ma20_dist_pct', 'pos_20d',
)


def _filter_study_window(row, mode, referenced_ids, cov_start, cov_end):
    if mode == 'fixture' or row.get('window_id') in referenced_ids:
        return True
    if row.get('is_complete', True) is True or (row.get('total') or 0) > 0:
        return True
    if cov_start is not None and cov_end is not None and row.get('start') and row.get('end'):
        try:
            return cn_datetime(row['end']) > cov_start and cn_datetime(row['start']) <= cov_end
        except (TypeError, ValueError):
            return False
    return False


def _project_window(row, fields):
    projected = {key: row.get(key) for key in fields if key in row}
    if row.get('kind') != 'cycle':
        for field in _NON_CYCLE_PRICE_FIELDS:
            if field in projected:
                projected[field] = None
    return projected


def _study_page(study, rows):
    if study is None:
        return None
    manifest = study.get('manifest') or {}
    manifest_fields = (
        'schema_version', 'research_path', 'symbol', 'market_type', 'ts_code', 'is_proxy', 'mode',
        'decision_at', 'latest_complete_trade_date', 'coverage', 'calendar_source',
        'market_status', 'market_issues', 'market_source_status', 'market_coverage',
        'sources', 'granularity', 'window_count', 'event_count', 'selected_events',
        'http_calls', 'agent_status', 'snapshot_id', 'config',
    )
    page_manifest = {key: manifest.get(key) for key in manifest_fields if key in manifest}
    if isinstance(page_manifest.get('config'), dict):
        cfg_keys = (
            's_min', 'e_min', 'b_min', 'authors_min', 'author_coverage_min',
            'sentiment_cut', 'move_pct', 'lookback_sessions', 'market_code', 'rule_version',
        )
        page_manifest['config'] = {k: page_manifest['config'][k] for k in cfg_keys if k in page_manifest['config']}
    page_manifest.update(symbol=page_manifest.get('symbol') or
                         (rows[0].get('symbol') if rows else None))
    windows = {row.get('window_id'): row for row in study.get('windows', [])}
    local = {(row.get('event_id'), row.get('evidence_id')): row.get('uid')
             for row in study.get('local', []) if row.get('uid')}
    evidence_by_event = {}
    for row in study.get('evidence', []):
        evidence_by_event.setdefault(row.get('event_id'), {})[row.get('evidence_id')] = row
    agents = study.get('agents') or {}
    window_fields = (
        'window_id', 'kind', 'trade_date', 'start', 'end', 'total', 'scored',
        'positive', 'negative', 'neutral', 'mixed', 'S', 'E', 'E_n',
        'price_up', 'price_down', 'price_flat', 'B', 'B_n',
        'buy', 'add', 'sell', 'reduce', 'hold', 'wait',
        'authors', 'key_coverage', 'S_combined', 'author_comparison_status', 'author_max_share',
        'reply_total', 'reply_scored', 'S_reply', 'all_total', 'all_scored', 'S_all',
        'reply_divergence', 'reply_ratio', 'nested_count', 'nested_ratio', 'disagreement',
        'pair_parent_n', 'echo_rate', 'flip_rate', 'active_threads', 'thread_hhi',
        'reactivated_threads', 'S_like_weighted',
        'price_trade_n', 'price_trade_same', 'price_trade_diff',
        'sent_price_n', 'sent_price_diff', 'sent_trade_n', 'sent_trade_diff', 'triple_n', 'triple_diff',
        'open', 'high', 'low', 'close', 'pre_close', 'pct_chg', 'gap_pct', 'intraday_pct',
        'market_pct', 'industry_pct', 'excess_market_pp', 'excess_industry_pp', 'previous_pct_chg',
        'vol', 'amount', 'volume_ratio', 'amplitude_pct', 'close_position',
        'am_pct_chg', 'pm_pct_chg', 'ret_5d_pct', 'ret_20d_pct', 'streak_days',
        'ma5_dist_pct', 'ma20_dist_pct', 'pos_20d', 'is_complete', 'coverage_status',
        'quality_flags', 'market_status', 'market_source_status',
        'market_event_status', 'market_event_coverage',
    )
    time_fields = (
        'window_id', 'kind', 'trade_date', 'start', 'end', 'span', 'cycle_count',
        'start_trade_date', 'end_trade_date', 'total', 'scored',
        'positive', 'negative', 'neutral', 'mixed', 'S', 'E', 'E_n',
        'price_up', 'price_down', 'price_flat', 'B', 'B_n',
        'buy', 'add', 'sell', 'reduce', 'hold', 'wait',
        'authors', 'key_coverage', 'S_combined', 'author_comparison_status', 'author_max_share',
        'reply_total', 'reply_scored', 'S_reply', 'all_total', 'all_scored', 'S_all',
        'reply_divergence', 'reply_ratio', 'nested_count', 'nested_ratio', 'disagreement',
        'pair_parent_n', 'echo_rate', 'flip_rate', 'active_threads', 'thread_hhi',
        'reactivated_threads', 'S_like_weighted',
        'price_trade_n', 'price_trade_same', 'price_trade_diff',
        'sent_price_n', 'sent_price_diff', 'sent_trade_n', 'sent_trade_diff', 'triple_n', 'triple_diff',
        'open', 'high', 'low', 'close', 'pre_close', 'pct_chg', 'gap_pct', 'intraday_pct',
        'market_pct', 'industry_pct', 'excess_market_pp', 'excess_industry_pp', 'previous_pct_chg',
        'vol', 'amount', 'volume_ratio', 'amplitude_pct', 'close_position',
        'am_pct_chg', 'pm_pct_chg', 'ret_5d_pct', 'ret_20d_pct', 'streak_days',
        'ma5_dist_pct', 'ma20_dist_pct', 'pos_20d', 'is_complete', 'coverage_status',
        'quality_flags', 'market_status', 'market_source_status',
        'market_event_status', 'market_event_coverage',
    )
    cov = page_manifest.get('coverage') or []
    cov_start = cov_end = None
    if len(cov) == 2:
        try:
            cov_start, cov_end = cn_datetime(cov[0]), cn_datetime(cov[1])
        except (TypeError, ValueError):
            cov_start = cov_end = None
    referenced_ids = {
        wid for event in study.get('events', [])
        for wid in (event.get('window_id'), event.get('pre_window_id')) if wid
    }
    mode = page_manifest.get('mode')
    time_series = [
        _project_window(row, time_fields)
        for row in study.get('windows', [])
        if _filter_study_window(row, mode, referenced_ids, cov_start, cov_end)
    ]
    metric_fields = ('value', 'numerator', 'denominator', 'unit', 'source', 'quality_status', 'start', 'end')
    extra_event_fields = (
        'rule_values', 'trigger_conditions', 'pre_window_id', 'previous_pct_chg',
        'pre_E', 'pre_E_n', 'prior_10_hourly_median', 'current_hourly_rate', 'overreaction',
    )
    out_events = []
    for event in study.get('events', []):
        event_id = event.get('event_id')
        current = windows.get(event.get('window_id'), {})
        metric_facts = {
            metric_id: {
                key: value for key, value in
                (event.get('metric_facts', {}).get(metric_id) or {}).items()
                if key in metric_fields
            }
            for metric_id in event.get('metric_ids', [])
        }
        evidence = []
        source_rows = evidence_by_event.get(event_id, {})
        for evidence_id in event.get('evidence_ids', []):
            row = source_rows.get(evidence_id)
            if not row:
                continue
            evidence.append(dict(
                evidence_id=evidence_id,
                text=str(row.get('text') or ''), sentiment=row.get('sentiment'),
                price=row.get('price'), action=row.get('action'),
                action_time=row.get('action_time'), category=row.get('category'),
                uid=local.get((event_id, evidence_id)),
            ))
        role_rows = {}
        for role, record in agents.get(event_id, {}).items():
            safe_record = {
                key: record.get(key) for key in
                ('status', 'tokens', 'model', 'input_chars', 'tools', 'error', 'reason') if key in record
            }
            finding = record.get('finding')
            if isinstance(finding, dict):
                allowed = (('event_id', 'hypothesis', 'metric_ids', 'evidence_ids', 'alternative',
                            'missing', 'control', 'falsifier') if role == 'researcher' else
                           ('event_id', 'concern', 'counter', 'metric_ids', 'evidence_ids', 'check'))
                safe_record['finding'] = {key: finding[key] for key in allowed if key in finding}
            role_rows[role] = safe_record
        projected_event = dict(
            event_id=event_id, symbol=event.get('symbol'),
            window_id=event.get('window_id'), trade_date=event.get('trade_date'),
            kind=event.get('kind'), rules=event.get('rules', []),
            question=event.get('research_question') or event.get('question'),
            eligibility=event.get('eligibility'), reason_codes=event.get('reason_codes', []),
            quality_flags=event.get('quality_flags', []), review_required=event.get('review_required', False),
            selection=event.get('selection'), metric_ids=event.get('metric_ids', []),
            metric_facts=metric_facts, window=_project_window(current, window_fields),
            evidence=evidence, agents=role_rows,
        )
        for field in extra_event_fields:
            if field in event:
                projected_event[field] = event.get(field)
        out_events.append(projected_event)
    outcomes = []
    outcome_fields = (
        'event_id', 'snapshot_id', 'decision_at', 'revision', 'horizon', 'status',
        'reason_codes', 'entry_at', 'end_at', 'observed_at', 'entry_open', 'exit_close',
        'entry_adj_factor', 'exit_adj_factor', 'market_entry_open', 'market_exit_close',
        'asset_return', 'market_return', 'excess_return', 'price_version', 'market_version',
        'adj_factor_version', 'source_fields', 'return_basis',
    )
    for row in study.get('outcomes', []):
        outcomes.append({key: row.get(key) for key in outcome_fields if key in row})
    daily_judgments = []
    for day_rec in study.get('daily_judgments') or []:
        if not isinstance(day_rec, dict) or not day_rec.get('trade_date'):
            continue
        local_uids = {
            item.get('evidence_id'): item.get('uid')
            for item in day_rec.get('local', [])
            if isinstance(item, dict) and item.get('evidence_id') and item.get('uid')
        }
        safe_ev = []
        for ev in day_rec.get('evidence', []):
            if not isinstance(ev, dict) or not ev.get('evidence_id'):
                continue
            safe_ev.append(dict(
                evidence_id=ev['evidence_id'],
                message_type=ev.get('message_type'),
                segment=ev.get('segment'),
                depth=ev.get('depth'),
                thread_tag=ev.get('thread_tag'),
                sentiment=ev.get('sentiment'),
                price=ev.get('price'),
                action=ev.get('action'),
                action_time=ev.get('action_time'),
                text=str(ev.get('text') or ''),
                uid=ev.get('uid') or local_uids.get(ev['evidence_id']),
            ))
        daily_judgments.append(dict(
            trade_date=day_rec.get('trade_date'),
            status=day_rec.get('status'),
            brief=day_rec.get('brief'), stages=day_rec.get('stages', {}),
            prices=day_rec.get('prices'), pricing=day_rec.get('pricing'), research=day_rec.get('research'),
            local_analysis=day_rec.get('local_analysis'), news_analysis=day_rec.get('news_analysis'),
            news_sources=day_rec.get('news_sources'),
            trigger_reasons=list(day_rec.get('trigger_reasons') or []),
            gate=day_rec.get('gate'),
            draft=day_rec.get('draft'),
            review=day_rec.get('review'),
            final=day_rec.get('final'),
            tool_trace=list(day_rec.get('tool_trace') or []),
            evidence=safe_ev,
            tokens=int(day_rec.get('tokens') or 0),
            http_calls=int(day_rec.get('http_calls') or 0),
        ))
    output = dict(
        status=study.get('status', 'ready'),
        agent_status=study.get('agent_status'),
        agent_error=safe_error(study['agent_error']) if study.get('agent_error') else None,
        manifest=page_manifest, events=out_events,
        time_series=time_series, outcomes=outcomes,
        period=study.get('period'), daily_judgments=daily_judgments,
        daily_agent_status=study.get('daily_agent_status'),
        pricing_note=study.get('pricing_note'), error_title=study.get('error_title'),
        error=safe_error(study['error']) if study.get('error') else None,
        market_warning=safe_error(study['market_warning']) if study.get('market_warning') else None,
    )
    if not out_events and output['status'] == 'ready':
        output['empty_reason'] = ('该窗口没有可展示的日度研判' if manifest.get('research_path') == 'pricing'
                                  else '该窗口未发现满足条件的事件')
    return output


def stats(data):
    c = Counter(r['sentiment'] for r in data)
    p, n, z, m = [c[k] for k in ('积极', '消极', '中性', '混合')]
    k = p+n+z
    s = (p-n)/k if k else None
    return dict(**signals(data), total=len(data), positive=p, negative=n, neutral=z, mixed=m, unknown=c['无法判断'],
                unrelated=c['无关'], pending=c['待处理'], identified=k+m, scored=k,
                coverage=round((k+m)/len(data), 5) if data else 0,
                score_coverage=round(k/len(data), 5) if data else 0,
                S=round(s, 6) if k else None, variance=round((p+n)/k-s*s, 6) if k else None,
                expressed=sum((r.get('action') or '无') != '无' for r in data))


def summary(rows):
    for scope in ('全部', '列表', '楼内'):
        group = [r for r in rows if scope == '全部' or (
            r['message_type'] == 'post') == (scope == '列表')]
        if not group:
            continue
        yield dict(scope=scope, day='全期', delta=None, **stats(group))
        days = defaultdict(list)
        for r in group:
            days[cn_day(r['published_at'])].append(r)
        prev = None
        for d in sorted(days):
            x = stats(days[d])
            diff = None
            if prev and d-prev[0] == timedelta(days=1) and None not in (x['S'], prev[1]):
                diff = round(x['S']-prev[1], 6)
            yield dict(scope=scope, day=d.isoformat(), delta=diff, **x)
            prev = d, x['S']


_AUDIT_FIELDS = (
    'message_id root_id parent_id message_type published_at sentiment evidence '
    'action action_time action_flag action_candidate candidate_quote action_quote '
    'price price_quote reason text url is_truncated'
).split()


def _sanitize_rows(rows):
    return [dict(r, **{k: safe_error(r[k]) for k in ('reason', 'action_flag') if r.get(k)}) for r in rows]


def _load_markets(code, *, folder=None, market_data=None):
    markets = {}
    try:
        _, ts, market_name = series(code)
    except ValueError:
        ts, market_name = '', '未配置行情'
    if market_data is None:
        if folder is not None:
            for f in Path(folder).glob(code + '_*.jsonl'):
                for x in read(f):
                    day = x['date']
                    if x['target'] == code and x['ts_code'] == ts and (
                            day not in markets or markets[day]['fetched_at'] < x['fetched_at']):
                        markets[day] = x
    else:
        frozen_ts = market_data.get('ts_code') or ts
        for x in (*market_data.get('history', []), *market_data.get('bars', [])):
            day = x.get('date')
            if (day and x.get('target') == code and x.get('ts_code') == frozen_ts
                    and (day not in markets or markets[day].get('fetched_at', '') < x.get('fetched_at', ''))):
                markets[day] = x
        ts = frozen_ts
    return markets, ts, market_name


def _summarize_with_markets(rows, markets, ts):
    data = list(summary(rows))
    for x in data:
        m = markets.get(x['day'], {})
        x.update(ts_code=ts, close=m.get('close'), pct_chg=m.get('pct_chg'),
                 vol=m.get('vol'), amount=m.get('amount'), turnover_rate=m.get('turnover_rate'))
    return data


def _build_messages(rows):
    def stamp(r):
        return cn_datetime(r['published_at']).isoformat(timespec='seconds')
    messages = [
        {**{k: r.get(k) for k in _AUDIT_FIELDS}, 'uid': uid(r), 'published_at': stamp(r)}
        for r in rows
    ]
    for r in messages:
        r['signs'] = directions(r)
    messages.sort(key=lambda r: r['published_at'], reverse=True)
    return messages


def build_report_payload(rows, *, market_data=None, study=None, markets=None, ts=None,
                         market_name=None, threads=None, data=None, authors=None,
                         folder=None, out=None, name=None, flags=None, logged=None,
                         has_csv_files=False):
    from sentiscope.providers.instruments import resolve

    rows = _sanitize_rows(rows)
    code = rows[0]['symbol'] if rows else (study or {}).get('manifest', {}).get('symbol')
    if not code:
        raise ValueError('报告缺少标的')
    if markets is None or ts is None or market_name is None:
        loaded_markets, loaded_ts, loaded_name = _load_markets(
            code, folder=folder, market_data=market_data,
        )
        if markets is None:
            markets = loaded_markets
        if ts is None:
            ts = loaded_ts
        if market_name is None:
            market_name = loaded_name
    if data is None:
        data = _summarize_with_markets(rows, markets, ts)
    if authors is None:
        authors = list(comparisons(rows))
    if threads is None and flags is None and logged is None:
        logs = (Path(out) / 'report.json') if out is not None else None
        threads = json.loads(logs.read_text('utf8')).get('threads', {}) if logs and logs.exists() else {}
    if threads is not None and (study or {}).get('manifest', {}).get('mode') == 'asof':
        visible_roots = {str(row.get('root_id')) for row in rows if row.get('root_id') is not None}
        threads = {key: value for key, value in threads.items() if str(key) in visible_roots}
    if flags is None:
        flags = sum(bool(t.get('filtered') or t.get('mismatch') or not t.get('done')) for t in (threads or {}).values())
    if logged is None:
        logged = bool(threads)
    posts = sum(r['message_type'] == 'post' for r in rows)
    messages = _build_messages(rows)
    overall = data[0] if data else dict(scope='全部', day='全期', delta=None, **stats(rows))
    post_rows = [r for r in data if r['scope'] == '列表']
    post_summary = next((r for r in post_rows if r['day'] == '全期'), None)
    if post_summary is None:
        post_summary = dict(scope='列表', day='全期', delta=None, **stats([]), ts_code=ts, close=None, pct_chg=None)
    post_days = [r for r in post_rows if r['day'] != '全期']
    study_page = _study_page(study, rows)
    manifest = (study_page or {}).get('manifest') or {}
    post_times = sorted(
        cn_datetime(r['published_at']).isoformat(timespec='seconds')
        for r in rows if r.get('message_type') == 'post' and r.get('published_at')
    )
    all_times = sorted(
        cn_datetime(r['published_at']).isoformat(timespec='seconds')
        for r in rows if r.get('published_at')
    )
    complete_cycles = [
        w for w in ((study_page or {}).get('time_series') or [])
        if w.get('kind') == 'cycle' and w.get('is_complete') is not False
        and w.get('coverage_status') not in ('partial', 'gap')
        and w.get('pct_chg') is not None
    ]
    market_last_date = manifest.get('latest_complete_trade_date') or (max(markets) if markets else None)
    coverage = dict(
        posts_range=[post_times[0], post_times[-1]] if post_times else [],
        messages_range=[all_times[0], all_times[-1]] if all_times else [],
        market_last_date=market_last_date,
        decision_at=manifest.get('decision_at'),
        complete_cycle_count=len(complete_cycles),
        mode=manifest.get('mode') or ('study' if study_page else 'stats_only'),
        is_fixture=manifest.get('mode') == 'fixture',
        has_posts=posts > 0,
        has_replies=(len(rows) - posts) > 0,
    )
    empty_post_reason = None
    if posts == 0:
        if rows:
            empty_post_reason = '当前样本仅包含楼内回复，缺少列表主帖'
        elif manifest.get('mode') == 'fixture':
            empty_post_reason = '历史样例仅含脱敏窗口聚合，不包含原始主帖'
        else:
            empty_post_reason = '暂无列表主帖数据'
    limits = dict(
        author_rules=dict(
            long_chars=LONG_CHARS,
            min_fans=MIN_FANS,
            long_weight=LONG_WEIGHT,
            official_markers=['官方账号', '官方帐号', '官方发布'],
        ),
        empty_post_reason=empty_post_reason,
    )
    resolved_name = name or resolve(code, rows) or code
    return dict(
        report_schema=REPORT_SCHEMA,
        template_version=TEMPLATE_VERSION,
        code=code,
        name=resolved_name,
        market=market_name,
        ts=ts,
        posts=posts,
        replies=len(rows) - posts,
        flags=flags,
        logged=logged,
        has_csv_files=bool(has_csv_files),
        model=sorted({r['model'] for r in rows if r.get('model')}),
        overall=overall,
        days=[r for r in data if r['scope'] == '全部' and r['day'] != '全期'],
        post_summary=post_summary,
        post_days=post_days,
        coverage=coverage,
        limits=limits,
        messages=messages,
        author_comparisons=authors,
        study=study_page,
    )


def render_html(payload):
    base = Path(__file__).parent
    template = (base / 'template.html').read_text('utf8')
    template = template.replace('__TEMPLATE_VERSION__', str(payload.get('template_version') or TEMPLATE_VERSION))
    for marker, filename in [('__STYLE__', 'style.css'), ('__SCRIPT__', 'report.js')]:
        template = template.replace(marker, (base / filename).read_text('utf8'))
    for marker, filename in [('__TEXT_HELPERS__', 'text.js'), ('__TEXT_STYLE__', 'text.css'), ('__CHART__', 'chart.js')]:
        template = template.replace(marker, (base / filename).read_text('utf8'))
    return template.replace('__REPORT__', json.dumps(
        payload, ensure_ascii=False).replace('<', r'\u003c'))


def render(rows, out, folder, *, market_data=None, study=None,
           analysis_run_id=None, config=None, database=None):
    rows = _sanitize_rows(rows)
    code = rows[0]['symbol'] if rows else (study or {}).get('manifest', {}).get('symbol')
    if not code:
        raise ValueError('报告缺少标的')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    markets, ts, market_name = _load_markets(code, folder=folder, market_data=market_data)
    data = _summarize_with_markets(rows, markets, ts)
    authors = list(comparisons(rows))
    daily_signals = [dict(symbol=code, **d) for d in data
                     if d['scope'] == '全部' and d['day'] != '全期']
    acts = Counter((r.get('action', '待处理'), r.get('action_time', '无'))
                   for r in rows)
    actions_rows = [dict(action=a, time=t, count=n) for (a, t), n in acts.most_common()]
    messages = _build_messages(rows)
    joint_rows = list(joint(dict(day=r['published_at'][:10], **r) for r in messages))
    payload = build_report_payload(
        rows,
        market_data=market_data,
        study=study,
        markets=markets,
        ts=ts,
        market_name=market_name,
        data=data,
        authors=authors,
        out=out,
        has_csv_files=False,
    )
    db_path = Path(database) if database is not None else db_file(out)
    save_report_bundle(
        db_path,
        payload=payload,
        summary_rows=data,
        daily_signals=daily_signals,
        actions=actions_rows,
        audit_rows=messages,
        joint_rows=joint_rows,
        author_rows=authors,
        study=study,
        messages=rows,
        market_data=market_data,
        analysis_run_id=analysis_run_id,
        config=config,
        report_dir=out,
    )
    db_payload = load_report_payload(db_path, report_dir=out)
    page = render_html(db_payload)
    path = out / 'index.html'
    with atomic_path(path) as temporary:
        temporary.write_text(page, encoding='utf8')
    return path

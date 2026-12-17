"""One daily screen, optional parallel evidence checks and pricing synthesis."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import threading
import uuid
from pathlib import Path

from sentiscope.analysis import pricing
from sentiscope.analysis.evidence import DailyEvidenceRetriever, REDACT_CREDENTIALS
from sentiscope.messages import atomic_path, cn_datetime
from sentiscope.providers.news import NewsSearch
from sentiscope.providers import contracts, opencode
from sentiscope.providers.settings import DEFAULT
from sentiscope.storage import load_daily_judgment, save_daily_judgment

PROMPT_VERSION = 'pricing-1'
SCHEMA_VERSION = 'pricing-1'
DEFAULT_CACHE = Path('.work/daily_agent_cache')

DENIED_ADVISORY = re.compile(
    r'https?://|www\.|'
    r'(?:建议|推荐|应当|应该|可以|适合|可考虑|准备|立即|尽快)\s*(?:买入|卖出|加仓|减仓|建仓|清仓|进场)|'
    r'做多|做空|抄底|止损|目标价|目标价格|预期收益率|稳赚|建议交易|建议建仓|建议清仓|立即进场|逢低买|逢高卖',
    re.I,
)

DAILY_CYCLE_FIELDS = (
    'window_id', 'trade_date', 'start', 'end', 'is_complete', 'coverage_status',
    'total', 'scored', 'positive', 'negative', 'neutral', 'S', 'S_combined',
    'E_n', 'E', 'B_n', 'B', 'authors', 'author_max_share', 'key_coverage',
    'reply_total', 'reply_scored', 'S_reply', 'all_total', 'all_scored', 'S_all',
    'reply_divergence', 'reply_ratio', 'nested_ratio', 'disagreement',
    'pair_parent_n', 'echo_rate', 'flip_rate', 'active_threads', 'thread_hhi',
    'reactivated_threads', 'S_like_weighted',
    'open', 'high', 'low', 'close', 'pre_close', 'pct_chg', 'gap_pct',
    'intraday_pct', 'amplitude_pct', 'close_position', 'am_pct_chg', 'pm_pct_chg',
    'ret_5d_pct', 'ret_20d_pct', 'streak_days', 'ma5_dist_pct', 'ma20_dist_pct',
    'pos_20d', 'market_pct', 'industry_pct', 'excess_market_pp', 'excess_industry_pp',
    'vol', 'amount', 'turnover_rate', 'volume_ratio', 'previous_pct_chg',
    'quality_flags',
)
SUBWINDOW_FIELDS = (
    'window_id', 'kind', 'segment', 'trade_date', 'start', 'end', 'is_complete',
    'total', 'scored', 'S', 'reply_total', 'reply_scored', 'S_reply',
    'all_total', 'all_scored', 'S_all', 'reply_divergence', 'nested_ratio',
    'thread_hhi', 'reactivated_threads', 'S_like_weighted', 'E_n', 'E', 'B_n', 'B',
)


class DailyBudgetExhausted(RuntimeError):
    pass


class _Budget:
    def __init__(self, limit):
        self.limit = max(0, int(limit))
        self.calls = 0
        self._lock = threading.Lock()

    def before_request(self):
        with self._lock:
            if self.calls >= self.limit:
                raise DailyBudgetExhausted('daily_http_budget_exhausted')
            self.calls += 1


def _subwindow_tag(win):
    kind = win.get('kind')
    if kind == 'half':
        start = str(win.get('start') or '')
        return 'half_am' if start[11:16] < '12:00' else 'half_pm'
    return kind


def _compact(row, fields):
    return {k: row.get(k) for k in fields if k in row}


def _daily_metrics(cycle):
    mapping = [
        ('M001', 'S', 'post_sentiment', cycle.get('positive', 0) - cycle.get('negative', 0), cycle.get('scored')),
        ('M002', 'S_all', 'all_sentiment', None, cycle.get('all_scored')),
        ('M003', 'S_combined', 'author_weighted_sentiment', None, cycle.get('scored')),
        ('M004', 'S_reply', 'reply_sentiment', None, cycle.get('reply_scored')),
        ('M005', 'reply_divergence', 'reply_minus_post', None, cycle.get('reply_scored')),
        ('M006', 'E', 'expectation', None, cycle.get('E_n')),
        ('M007', 'B', 'self_reported_action', None, cycle.get('B_n')),
        ('M008', 'pct_chg', 'target_daily_return_pct', None, None),
        ('M009', 'intraday_pct', 'target_intraday_pct', None, None),
        ('M010', 'am_pct_chg', 'target_am_pct', None, None),
        ('M011', 'pm_pct_chg', 'target_pm_pct', None, None),
        ('M012', 'ret_5d_pct', 'target_5d_return_pct', None, None),
        ('M013', 'ret_20d_pct', 'target_20d_return_pct', None, None),
        ('M014', 'excess_market_pp', 'excess_over_market_pp', None, None),
        ('M015', 'volume_ratio', 'volume_vs_20d_median', None, None),
        ('M016', 'thread_hhi', 'thread_concentration_hhi', None, cycle.get('active_threads')),
        ('M017', 'S_like_weighted', 'like_weighted_sentiment', None, cycle.get('all_scored')),
        ('M018', 'vol', 'daily_volume', None, None),
        ('M019', 'amount', 'daily_amount', None, None),
        ('M020', 'turnover_rate', 'daily_turnover_pct', None, None),
    ]
    out = []
    for mid, name, unit, num, den in mapping:
        val = cycle.get(name)
        out.append(dict(
            metric_id=mid, name=name, value=val, numerator=num, denominator=den,
            unit=unit, quality_status='ok' if val is not None else 'missing',
        ))
    return out


def build_daily_packet(symbol, trade_date, windows, rows, *,
                       mode='review', cutoff=None, snapshot_id=''):
    cycles = sorted((w for w in windows if w.get('kind') == 'cycle'),
                    key=lambda w: w.get('trade_date', ''))
    cycle = next((w for w in cycles if w.get('trade_date') == trade_date), None)
    if cycle is None:
        raise ValueError(f'缺少交易日 {trade_date} 的周期窗口')
    history_fields = ('trade_date', 'S', 'scored', 'E', 'E_n', 'B', 'B_n', 'pct_chg', 'market_pct')
    prior_cycles = [_compact(w, history_fields) for w in cycles
                    if w.get('trade_date', '') < trade_date and w.get('is_complete', True)][-5:]
    day_subs = []
    for w in windows:
        if w.get('trade_date') != trade_date:
            continue
        if w.get('kind') not in ('pre', 'half', 'lunch'):
            continue
        compact = _compact(w, SUBWINDOW_FIELDS)
        compact['segment'] = _subwindow_tag(w)
        day_subs.append(compact)
    day_subs.sort(key=lambda w: (w.get('start', ''), w.get('segment', '')))
    retriever = DailyEvidenceRetriever(symbol, cycle, rows, mode=mode, cutoff=cutoff)
    metrics = _daily_metrics(cycle)
    packet = dict(
        snapshot_id=snapshot_id,
        symbol=symbol,
        trade_date=trade_date,
        mode=mode,
        metrics=metrics,
        cycle=_compact(cycle, DAILY_CYCLE_FIELDS),
        subwindows=day_subs,
        prior_cycles=prior_cycles,
        prices=pricing.price_comparison(cycle),
    )
    return packet, retriever


QUERY_SCHEMA = contracts.record(
    action=contracts.choice(['query']),
    tool=contracts.choice(['sample_day', 'fetch_segment_messages', 'fetch_hot_threads',
                           'fetch_divergent_replies', 'search_day_messages']),
    args=dict(type='object', additionalProperties=False, properties=dict(
        segment=contracts.choice(['pre', 'half_am', 'lunch', 'half_pm']),
        scope=contracts.choice(['post', 'reply', 'all']),
        sentiment=contracts.choice(['积极', '消极', '中性']),
        sort=contracts.choice(['likes', 'time']),
        limit=dict(type='integer', minimum=1, maximum=6),
        replies_per_thread=dict(type='integer', minimum=1, maximum=4),
        direction=contracts.choice(['counter_post', 'high_like_negative', 'high_like_positive']),
        keyword=contracts.text(20))),
    why=contracts.text(100))


def _check_str(val, field, max_len):
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise ValueError(f'invalid {field}')
    if DENIED_ADVISORY.search(val) or REDACT_CREDENTIALS.search(val):
        raise ValueError(f'unsafe claim in {field}')
    return val.strip()


def _available_metrics(packet):
    return {m['metric_id'] for m in packet.get('metrics', [])
            if m.get('value') is not None and m.get('quality_status') != 'missing'}


def _packet_hash(packet):
    return hashlib.sha256(json.dumps(packet, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()[:24]


def _file_cache_path(cache_dir, snapshot_id, symbol, trade_date, stage, model, p_hash):
    key = hashlib.sha256(f'{snapshot_id}|{symbol}|{trade_date}|{stage}|{PROMPT_VERSION}|{model}|{p_hash}'.encode('utf8')).hexdigest()
    return Path(cache_dir) / f'{key}.json'


def _read_stage_cache(db_path, cache_dir, *, snapshot_id, symbol, trade_date, stage, model, p_hash):
    if db_path is not None and str(db_path) != ':memory:':
        hit = load_daily_judgment(
            db_path, snapshot_id=snapshot_id, symbol=symbol, trade_date=trade_date,
            stage=stage, prompt_version=f'{PROMPT_VERSION}:{p_hash}', model=model,
        )
        if hit and hit.get('finding'):
            return hit
    f = _file_cache_path(cache_dir, snapshot_id, symbol, trade_date, stage, model, p_hash)
    if f.exists():
        try:
            obj = json.loads(f.read_text('utf8'))
            if obj.get('schema') == SCHEMA_VERSION and obj.get('finding'):
                return obj
        except (OSError, ValueError, TypeError):
            pass
    return None


def _write_stage_cache(db_path, cache_dir, *, snapshot_id, symbol, trade_date, stage, model,
                       p_hash, status, trigger_reasons, tool_trace, finding, tokens, http_calls):
    if db_path is not None and str(db_path) != ':memory:':
        save_daily_judgment(
            db_path, snapshot_id=snapshot_id, symbol=symbol, trade_date=trade_date,
            stage=stage, prompt_version=f'{PROMPT_VERSION}:{p_hash}', model=model,
            status=status, trigger_reasons=trigger_reasons, tool_trace=tool_trace,
            finding=finding, tokens=tokens, http_calls=http_calls,
        )
    f = _file_cache_path(cache_dir, snapshot_id, symbol, trade_date, stage, model, p_hash)
    f.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(f) as temp:
        temp.write_text(json.dumps(dict(
            schema=SCHEMA_VERSION, status=status, trigger_reasons=trigger_reasons,
            tool_trace=tool_trace, finding=finding, tokens=tokens, http_calls=http_calls,
        ), ensure_ascii=False, separators=(',', ':')), 'utf8')


def _validate(obj, schema):
    result = contracts.validate(obj, schema)
    for field, rule in schema['properties'].items():
        if 'maxLength' in rule:
            _check_str(result[field], field, rule['maxLength'])
    return result


class _Day:
    """A cycle owns its evidence IDs. Neither investigation sees the other's hypothesis."""
    def __init__(self, packet, retriever, provider, key, offline, counter, cache_dir, db_path):
        self.packet = packet
        self.retriever = retriever
        self.provider = provider
        self.key = key
        self.offline = offline
        self.counter = counter
        self.cache_dir = cache_dir
        self.db_path = db_path
        self.day = packet['trade_date']
        self.identity = dict(snapshot_id=packet['snapshot_id'], symbol=packet['symbol'],
                             trade_date=self.day, model=provider.model)
        self.record = dict(trade_date=self.day, prices=packet['prices'], stages={},
                           status='pending', tool_trace=[], final=None)

    def _schema(self, stage, payload):
        return pricing.schema(stage, self.day, metrics=_available_metrics(self.packet),
                              evidence=self.retriever.available_evidence_ids() if stage == 'local' else (),
                              news=[item['news_id'] for item in payload.get('articles', [])])

    def call(self, stage, payload):
        info = dict(status='pending', http_calls=0, tokens=0)
        self.record['stages'][stage] = info

        def count():
            self.counter.before_request()
            info['http_calls'] += 1

        context = dict(provider=self.provider.base, data=payload, prompt=pricing.PROMPTS[stage])
        if stage == 'local':
            context['messages'] = [(r['_uid'], r['_text'], r.get('sentiment'), r.get('like_count'))
                                   for r in self.retriever.items]
        identity = dict(self.identity, stage=stage, p_hash=_packet_hash(context))
        trace = []
        returned = []

        def retrieve(query):
            before = set(self.retriever.available_evidence_ids())
            material = self.retriever.execute(query['tool'], query['args'])
            trace.append(query)
            returned.append(sorted(set(self.retriever.available_evidence_ids()) - before))
            return material

        try:
            cached = _read_stage_cache(self.db_path, self.cache_dir, **identity)
            if cached:
                if stage == 'local':
                    for item in cached.get('tool_trace', []):
                        query = contracts.validate(item, QUERY_SCHEMA)
                        retrieve(query)
                    if self.retriever.items and not self.retriever.available_evidence_ids():
                        raise ValueError('missing cached retrieval')
                result = _validate(cached['finding'], self._schema(stage, payload))
                info['status'] = 'cached'
                return result
            if self.offline or not self.key:
                info['status'] = 'offline_cache_miss' if self.offline else 'credential_unavailable'
                return None

            def ask(data, allow_query):
                schema = self._schema(stage, payload)
                prompt = pricing.PROMPTS[stage] + pricing.COMMON
                if allow_query:
                    prompt += ('本轮必须只提交一次查询。sample_day 可抽取全日不同时段和立场，args 用 {}。'
                               '查时段需 segment，查关键词需 keyword，若没有回复不要查回复。'
                               + contracts.encode(QUERY_SCHEMA))
                else:
                    prompt += contracts.encode(schema)
                    if stage == 'local':
                        prompt += ('检索结束，基于返回材料提交结论。严禁在任何输出字段出现以下字样，'
                                   '即使引文也不允许：抄底、止损、目标价、做多、做空、逢低买、逢高卖。'
                                   '只概括情绪，例如“有乐观发言”，不要逐字引用，证据用编号。')
                raw, usage = opencode.complete(self.key, prompt, contracts.encode(data),
                                              max_tokens=1400, provider=self.provider,
                                              before_request=count, session=uuid.uuid4().hex)
                info['tokens'] += int((usage or {}).get('total_tokens') or 0)
                obj = json.loads(raw)
                if allow_query:
                    return contracts.validate(obj, QUERY_SCHEMA)
                return _validate(obj, schema)

            if stage == 'local' and self.retriever.items:
                query = ask(payload, True)
                evidence = retrieve(query)
                if not returned[-1]:
                    query = dict(action='query', tool='sample_day', args={}, why='初次检索为空，按时段和情绪补查')
                    evidence = retrieve(query)
                result = ask(dict(payload, query=query, evidence=evidence), False)
            else:
                result = ask(payload, False)
            _write_stage_cache(self.db_path, self.cache_dir, **identity, status='complete',
                               trigger_reasons=[], tool_trace=trace, finding=result,
                               tokens=info['tokens'], http_calls=info['http_calls'])
            info['status'] = 'complete'
            return result
        except DailyBudgetExhausted:
            info['status'] = 'request_budget_exhausted'
        except (ValueError, TypeError, KeyError) as exc:
            info.update(status='validation_failed',
                        reason=str(exc)[:100] if type(exc) is ValueError else type(exc).__name__)
        except Exception as exc:
            info.update(status='model_error', reason=type(exc).__name__)
        finally:
            if stage == 'local':
                self.record['tool_trace'] = [dict(stage=stage, **q,
                    returned_evidence_ids=ids) for q, ids in zip(trace, returned)]
        return None

    def screen(self):
        result = self.call('summary', self.packet)
        self.record['final'] = result
        if result is None:
            self.record['status'] = self.record['stages']['summary']['status']
        elif not (self.packet['cycle'].get('all_total') or self.packet['cycle'].get('total')):
            self.record['status'] = 'no_discussion'
        elif not result['needs_research']:
            self.record['status'] = 'summary_only'
        elif self.packet['prices']['pct_chg'] is None:
            self.record['status'] = 'missing_price'
        else:
            self.record['status'] = 'flagged'

    def check_news(self, search):
        cycle = self.packet['cycle']
        start, end = cycle['start'], cycle['end']
        symbol, name = self.packet['symbol'], self.packet['name']
        identity = dict(self.identity, stage='sources', p_hash=_packet_hash([name, start, end]))
        material = dict(status='unavailable', items=[], start=start, end=end, sources={})
        try:
            cached = _read_stage_cache(self.db_path, self.cache_dir, **identity)
            if cached:
                material = cached['finding']
            elif self.offline or not self.key:
                material['status'] = 'offline_cache_miss' if self.offline else 'credential_unavailable'
            elif self.packet['mode'] == 'asof':
                # Today's search index cannot prove what a historical observer knew.
                material['status'] = 'no_point_in_time_archive'
            else:
                material = search(symbol, name, start, end)
            items = material['items']
            if any(not cn_datetime(start) <= cn_datetime(x['published_at']) < cn_datetime(end)
                   for x in items):
                raise ValueError('outside cycle')
            if items and not cached:
                _write_stage_cache(self.db_path, self.cache_dir, **identity, status='complete',
                                   trigger_reasons=[], tool_trace=[], finding=material, tokens=0, http_calls=0)
            self.record['news_sources'] = material
            if not items:
                self.record['stages']['news'] = dict(status=material['status'], http_calls=0)
                return None
            articles = [{k: item[k] for k in ('news_id', 'published_at', 'title', 'excerpt', 'source')}
                        for item in items]
            return self.call('news', dict(symbol=symbol, name=name, start=start, end=end,
                                         trade_date=self.day, prices=self.packet['prices'], articles=articles))
        except Exception as exc:
            self.record['stages']['news'] = dict(status='unavailable', reason=type(exc).__name__,
                                                 http_calls=0)
            return None

    def investigate(self, search, pool):
        local = pool.submit(self.call, 'local', self.packet)
        news = pool.submit(self.check_news, search)
        primary, external = local.result(), news.result()
        self.record.update(local_analysis=primary, news_analysis=external, status='incomplete')
        if primary is None or external is None:
            return
        combined = self.call('synthesis', dict(
            trade_date=self.day, symbol=self.packet['symbol'], prices=self.packet['prices'],
            summary=self.record['final'], local=primary, news=external))
        if combined:
            if ('insufficient' in (combined['judgment'], primary['judgment'], external['judgment'])
                    or not primary['evidence_ids']):
                combined = dict(combined, strength='weak')
            elif combined['strength'] == 'strong' and (
                    not any(a.get('excerpt') for a in self.record['news_sources']['items'])
                    or combined['judgment'] != primary['judgment']):
                combined = dict(combined, strength='moderate')
            self.record.update(pricing=combined, status='researched')

    def finish(self):
        combined = self.record.get('pricing')
        local = self.record.get('local_analysis')
        if combined or local:
            self.record['research'] = dict(
                direction=(combined or local)['judgment'],
                strength=combined['strength'] if combined else 'weak',
                source='synthesis' if combined else 'local_only')
        stages = list(self.record['stages'].values())
        self.record.update(evidence=self.retriever.snapshot_evidence_items(), local=self.retriever.local,
                           tokens=sum(x.get('tokens', 0) for x in stages),
                           http_calls=sum(x['http_calls'] for x in stages))
        return self.record


def run_daily_judgments(study, rows, *, provider=None, key=None, offline=False,
                        agent_mode='auto', budget=None, db_path=None, cache=None,
                        notify=lambda message: None, news_search=None, name=''):
    if agent_mode not in ('off', 'facts', 'single', 'auto', 'independent'):
        raise ValueError('研究 Agent 模式无效')
    if agent_mode in ('off', 'facts'):
        return dict(status='facts_only', days=[], http_calls=0)
    if provider is None:
        from sentiscope.providers.settings import Provider, ROUTES
        provider = Provider(ROUTES['go'], DEFAULT)
    manifest = study['manifest']
    config = manifest.get('config') or {}
    windows = study['windows']
    cutoff = manifest.get('decision_at')
    cycles = sorted((w for w in windows if w['kind'] == 'cycle' and w.get('is_complete', True)
                     and w.get('coverage_status') not in ('partial', 'gap')
                     and (not cutoff or cn_datetime(w['end']) <= cn_datetime(cutoff))),
                    key=lambda w: w['trade_date'], reverse=True)
    limit = config.get('daily_agent_days')
    if limit is not None:
        cycles = cycles[:max(0, int(limit))]
    # Reserve one summary, two local calls, one news check and one synthesis per cycle.
    cap = config.get('daily_http_budget')
    cap = 5 * len(cycles) if cap is None else int(cap)
    counter = _Budget(cap if budget is None else min(cap, budget))
    days = []
    for cycle in cycles:
        packet, retriever = build_daily_packet(
            manifest['symbol'], cycle['trade_date'], windows, rows,
            mode=manifest.get('mode', 'review'), cutoff=cutoff, snapshot_id=manifest['snapshot_id'])
        packet['name'] = name or manifest['symbol']
        if not (cycle.get('all_total') or cycle.get('total')):
            packet['coverage_note'] = '周期内没有发言，仅描述行情，情绪无法判断，needs_research 必须为 false。'
        day = _Day(packet, retriever, provider, key, offline, counter, Path(cache or DEFAULT_CACHE), db_path)
        days.append(day)
    if not days:
        return dict(status='no_complete_days', days=[], http_calls=0)
    search = news_search or NewsSearch()
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Summary coverage takes precedence over optional deep research.
        def screen(day):
            day.screen()
            return day.day

        for date in pool.map(screen, days):
            notify(f'日度总结 {date}')
        for day in days:
            if day.record['status'] == 'flagged' and agent_mode != 'single':
                notify(f'错误定价核查 {day.day} · 本地与新闻并行')
                day.investigate(search, pool)
    records = [day.finish() for day in days]
    done = {'summary_only', 'researched', 'no_discussion'} | ({'flagged'} if agent_mode == 'single' else set())
    status = 'complete' if all(row['status'] in done for row in records) else 'partial'
    return dict(status=status, days=records, http_calls=counter.calls)

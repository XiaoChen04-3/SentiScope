"""One daily screen, bounded local review and optional news corroboration."""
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

PROMPT_VERSION = 'independent-news-1'
SCHEMA_VERSION = 'independent-news-1'
MAX_QUERIES = 3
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
    'price_up', 'price_down', 'buy', 'add',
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
        ('M021', 'gap_pct', 'previous_close_to_open_pct', None, None),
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
    history_fields = ('trade_date', 'open', 'close', 'gap_pct', 'intraday_pct', 'volume_ratio',
                      'S', 'scored', 'E', 'E_n', 'B', 'B_n', 'pct_chg', 'market_pct')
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
    for window in day_subs:
        segment = window['segment']
        mid = {'pre': 'M022', 'half_am': 'M023', 'lunch': 'M024', 'half_pm': 'M025'}[segment]
        if window.get('S') is not None:
            metrics.append(dict(metric_id=mid, name=segment + '_S', unit='post_sentiment',
                                value=window['S'], denominator=window.get('scored'), quality_status='ok'))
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
        timing=('北京时间，区间左闭右开。pre 为上一交易日收盘至当日开盘前，可能跨周末。'
                'gap_pct 是前收盘到开盘，intraday_pct 是开盘到收盘，pct_chg 是前收盘到收盘。'
                '缺少分时价格时不能推断上午、午后具体价格路径。'
                'S 为净情绪、E 为净预期、B 为当期自述买卖净倾向，各有独立分母。'),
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


def _parse_response(obj, schema, mode):
    """Accept only unambiguous routing tags before validating the complete payload."""
    if not isinstance(obj, dict):
        raise ValueError('expected an object')
    obj = obj.copy()
    if mode != 'final' and obj.get('type') == 'query':
        obj.pop('type')
        obj.setdefault('action', 'query')
    if mode == 'query' or (mode == 'either' and obj.get('action') == 'query'):
        return contracts.validate(obj, QUERY_SCHEMA)
    for tag in ('type', 'action'):
        if obj.get(tag) in ('final', 'answer', 'conclusion'):
            obj.pop(tag)
    result = _validate(obj, schema)
    if 'at' in result and (result['judgment'] in pricing.DIRECTIONS) != (result['at'] in pricing.WHEN):
        raise ValueError('inconsistent pricing time')
    return result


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
    """Evidence IDs and retrieval state belong to one cycle."""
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
                              news=[item['news_id'] for item in payload.get('articles', [])],
                              directional=bool(payload.get('hypothesis')),
                              headlines_only=payload.get('headlines_only', False))

    def _review_local(self, payload, ask, retrieve, trace):
        """Require an actual lookup, then offer bounded follow-up searches."""
        result = ask(payload, 'query')
        while result.get('action') == 'query':
            repeated = any((q['tool'], q['args']) == (result['tool'], result['args']) for q in trace)
            if not repeated:
                retrieve(result)
            if not self.retriever.available_evidence_ids():
                retrieve(dict(action='query', tool='sample_day', args={},
                              why='初次检索为空，按时段和情绪补查'))
            evidence = self.retriever.snapshot_evidence_items()
            if not evidence:
                raise ValueError('no local evidence')
            more = not repeated and len(trace) < MAX_QUERIES and len(evidence) < len(self.retriever.items)
            data = dict(payload, queries=trace, evidence=dict(items=evidence))
            result = ask(data, 'either' if more else 'final')
        return result

    def call(self, stage, payload):
        info = dict(status='pending', http_calls=0, tokens=0)
        self.record['stages'][stage] = info

        def count():
            self.counter.before_request()
            info['http_calls'] += 1

        context = dict(provider=self.provider.base, data=payload, prompt=pricing.PROMPTS[stage])
        if stage == 'local':
            fields = ('_uid', '_text', '_seg', 'published_at', 'sentiment', 'price', 'action',
                      'action_time', 'like_count', 'root_id', 'parent_id', 'depth')
            context['messages'] = [[r.get(k) for k in fields] for r in self.retriever.items]
        identity = dict(self.identity, stage=stage, p_hash=_packet_hash(context))
        trace = []
        returned = []

        def retrieve(query):
            if len(trace) >= MAX_QUERIES:
                raise ValueError('too many local queries')
            before = set(self.retriever.available_evidence_ids())
            self.retriever.execute(query['tool'], query['args'])
            trace.append(query)
            returned.append(sorted(set(self.retriever.available_evidence_ids()) - before))

        try:
            if stage == 'local' and not self.retriever.items:
                info['status'] = 'no_evidence'
                return None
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

            def ask(data, mode='final'):
                schema = self._schema(stage, payload)
                prompt = pricing.PROMPTS[stage] + pricing.COMMON
                if mode != 'final':
                    prompt += ('本轮必须只提交一次查询。' if mode == 'query' else
                               '可直接给结论，或仅提交一次不同的补充查询以核对反例。二选一。')
                    prompt += ('查询格式如下。sample_day 可抽取全日不同时段和立场，args 用 {}。'
                               '查时段需 segment，查关键词需 keyword，若没有回复不要查回复。'
                               + contracts.encode(QUERY_SCHEMA))
                if mode != 'query':
                    prompt += '结论格式如下。' + contracts.encode(schema)
                    if stage == 'local':
                        prompt += ('提交结论时只引用已返回的材料。严禁在任何输出字段出现以下字样，'
                                   '即使引文也不允许：抄底、止损、目标价、做多、做空、逢低买、逢高卖。'
                                   '只概括情绪，例如“有乐观发言”，不要逐字引用，证据用编号。')
                if mode != 'query':
                    prompt += '若提交结论，顶层字段必须且只能是' + '、'.join(schema['required']) + '。不加包装。'
                if mode != 'final':
                    prompt += '若查询，只输出 action、tool、args、why 四个字段，action 固定为 query。'
                prompt += '严禁添加 type 字段。'
                raw, usage = opencode.complete(self.key, prompt, contracts.encode(data),
                                              max_tokens=1400, provider=self.provider,
                                              before_request=count, session=uuid.uuid4().hex)
                info['tokens'] += int((usage or {}).get('total_tokens') or 0)
                return _parse_response(json.loads(raw), schema, mode)

            result = self._review_local(payload, ask, retrieve, trace) if stage == 'local' else ask(payload)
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
        if self.packet['mode'] == 'asof':
            # Today's index cannot prove what a historical observer knew.
            self.record['stages']['news'] = dict(status='no_point_in_time_archive', http_calls=0)
            return None
        identity = dict(self.identity, stage='sources', p_hash=_packet_hash([name, start, end]))
        material = dict(status='unavailable', items=[], start=start, end=end, sources={})
        try:
            cached = _read_stage_cache(self.db_path, self.cache_dir, **identity)
            if cached:
                material = cached['finding']
            elif self.offline or not self.key:
                material['status'] = 'offline_cache_miss' if self.offline else 'credential_unavailable'
            else:
                material = search(symbol, name, start, end)
            items = material['items']
            if any(not cn_datetime(start) <= cn_datetime(x['published_at']) < cn_datetime(end)
                   for x in items):
                raise ValueError('outside cycle')
            fields = ('news_id', 'published_at', 'title', 'excerpt', 'source')
            if any(not isinstance(item.get(k), str) for item in items for k in fields):
                raise ValueError('invalid news material')
            if items and not cached:
                _write_stage_cache(self.db_path, self.cache_dir, **identity, status='complete',
                                   trigger_reasons=[], tool_trace=[], finding=material, tokens=0, http_calls=0)
            self.record['news_sources'] = material
            if not items:
                self.record['stages']['news'] = dict(status=material['status'], http_calls=0)
                return None
            articles = [{k: item[k] for k in fields} for item in items]
            for article in articles:
                article['before_open'] = cn_datetime(article['published_at']) < cn_datetime(
                    self.day + 'T09:30:00+08:00')
            primary = self.record.get('local_analysis') or {}
            direction = primary.get('judgment')
            hypothesis = direction if direction in pricing.DIRECTIONS else None
            return self.call('news', dict(
                symbol=symbol, name=name, start=start, end=end, trade_date=self.day,
                prices=self.packet['prices'], articles=articles,
                before_open_ids=[a['news_id'] for a in articles if a['before_open']],
                after_open_ids=[a['news_id'] for a in articles if not a['before_open']],
                headlines_only=not any(pricing.has_excerpt(a) for a in articles),
                question=self.record['final']['reason'], hypothesis=hypothesis,
                at=primary.get('at'), rationale=primary.get('explanation')))
        except Exception as exc:
            self.record['stages']['news'] = dict(status='unavailable', reason=type(exc).__name__,
                                                 http_calls=0)
            return None

    def investigate(self):
        primary = self.call('local', dict(self.packet, screening=self.record['final']))
        self.record.update(local_analysis=primary, status='incomplete' if not primary else 'researched')

    def corroborate(self, search, notify):
        summary = self.record['final']
        if not summary:
            return
        local = self.record.get('local_analysis') or {}
        requested = summary['needs_news'] or local.get('needs_news', False)
        if not requested or search is None:
            status = 'disabled' if search is None else 'not_needed'
            self.record['stages']['news'] = dict(status=status, http_calls=0)
            return
        notify(f'核对同期新闻 {self.day}')
        self.record['news_analysis'] = self.check_news(search)

    def finish(self):
        primary = self.record.get('local_analysis')
        if primary:
            combined = pricing.combine(primary, self.record.get('news_analysis'),
                                       self.record.get('news_sources', {}).get('items', []))
            self.record['pricing'] = combined
            self.record['research'] = dict(direction=combined['judgment'],
                                           strength=combined['strength'], source=combined['source'])
        self.record['brief'] = pricing.daily_brief(self.packet['cycle'], self.record)
        stages = list(self.record['stages'].values())
        self.record.update(evidence=self.retriever.snapshot_evidence_items(), local=self.retriever.local,
                           tokens=sum(x.get('tokens', 0) for x in stages),
                           http_calls=sum(x['http_calls'] for x in stages))
        return self.record


def run_daily_judgments(study, rows, *, provider=None, key=None, offline=False,
                        agent_mode='auto', budget=None, db_path=None, cache=None,
                        notify=lambda message: None, news_search=None, enable_news=True, name=''):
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
    # Reserve the screening, local queries, local finding and optional news call.
    cap = config.get('daily_http_budget')
    cap = (2 + MAX_QUERIES + int(enable_news)) * len(cycles) if cap is None else int(cap)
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
    search = (news_search or NewsSearch()) if enable_news else None
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Summary coverage takes precedence over optional deep research.
        def screen(day):
            day.screen()
            return day.day

        for date in pool.map(screen, days):
            notify(f'日度总结 {date}')
        flagged = [day for day in days if day.record['status'] == 'flagged' and agent_mode != 'single']
        for day in flagged:
            notify(f'本地证据复核 {day.day}')
            day.investigate()
        # Optional work cannot consume budget needed by another day's primary decision.
        if agent_mode != 'single':
            for day in days:
                day.corroborate(search, notify)
    records = [day.finish() for day in days]
    done = {'summary_only', 'researched', 'no_discussion'} | ({'flagged'} if agent_mode == 'single' else set())
    status = 'complete' if all(row['status'] in done for row in records) else 'partial'
    return dict(status=status, days=records, http_calls=counter.calls)

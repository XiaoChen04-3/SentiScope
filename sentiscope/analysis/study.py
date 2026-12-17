"""Versioned configuration and shared deterministic study entry points."""
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import math
import re
import shutil
import tempfile
from pathlib import Path

from sentiscope.analysis.events import detect_events, join_market
from sentiscope.analysis.sentiment import LABEL_FIELDS, validated_label_pairs
from sentiscope.analysis.windows import aggregate, choose_granularity, make_windows
from sentiscope.messages import atomic_path, cn_datetime, redact


@dataclass(frozen=True)
class StudyConfig:
    s_min: int = 10
    e_min: int = 5
    b_min: int = 5
    authors_min: int = 5
    author_coverage_min: float = 0.8
    sentiment_cut: float = 0.30
    move_pct: float = 1.0
    lookback_sessions: int = 120
    market_code: str = '000300.SH'
    max_packets: int = 3
    http_budget: int = 6
    daily_agent_days: int | None = None
    daily_http_budget: int | None = None
    input_chars: int = 12000
    rule_version: str = 'study-1'

    def __post_init__(self):
        if min(self.s_min, self.e_min, self.b_min, self.authors_min,
               self.lookback_sessions) < 1:
            raise ValueError('研究样本和回看参数必须为正数')
        if not 0 < self.author_coverage_min <= 1:
            raise ValueError('作者覆盖率须在 (0,1]')
        if self.sentiment_cut < 0 or self.move_pct < 0:
            raise ValueError('研究阈值不能为负数')
        limits = (self.max_packets, self.http_budget, self.daily_agent_days,
                  self.daily_http_budget, self.input_chars)
        if any(limit is not None and limit < 0 for limit in limits):
            raise ValueError('研究预算不能为负数')

    def as_dict(self):
        return asdict(self)

    def fingerprint(self):
        raw = json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'), allow_nan=False)
        return hashlib.sha256(raw.encode('utf8')).hexdigest()[:24]


DEFAULT_CONFIG = StudyConfig()


def _safe(value):
    if isinstance(value,float):
        return round(value,6) if math.isfinite(value) else None
    if isinstance(value,dict):
        return {key:_safe(item) for key,item in value.items()}
    if isinstance(value,(list,tuple)):
        return [_safe(item) for item in value]
    return value


def _write_jsonl(path,rows):
    with atomic_path(path) as temporary:
        with temporary.open('w',encoding='utf8',newline='') as stream:
            for row in rows:
                stream.write(json.dumps(_safe(row),ensure_ascii=False,allow_nan=False,
                                        separators=(',',':'))+'\n')


def _fixture_source(row):
    """Choose a short, locally auditable excerpt without forwarding attribution."""
    text=row.get('text') or ''
    own=text.partition('//@')[0]
    quote=row.get('evidence') or row.get('candidate_quote') or ''
    excerpt=quote if quote and quote in own else own
    excerpt=redact(re.sub(r'^回复@[^:：\n]{1,60}[:：]', '', excerpt).strip())
    excerpt=excerpt[:120]
    return excerpt


def _evidence(windows,events,rows):
    by_window={row.get('window_id'):row for row in windows}
    output=[]
    local=[]
    from sentiscope.analysis.sentiment import uid as message_uid
    for event in events:
        window=by_window.get(event.get('window_id'))
        if not window or window.get('mode')=='fixture':
            continue
        start,end=cn_datetime(window['start']),cn_datetime(window['end'])
        candidates=[]
        for row in rows:
            if (row.get('symbol')!=event['symbol'] or row.get('message_type')!='post'
                    or row.get('source','xueqiu')!='xueqiu'):
                continue
            when=cn_datetime(row['published_at'])
            excerpt=_fixture_source(row)
            if start<=when<end and excerpt:
                candidates.append((message_uid(row),row,excerpt))
        candidates.sort(key=lambda item:item[0])
        # Ensure the examples represent distinct sentiment/expectation strata first.
        selected=[]
        strata=set()
        excerpts=set()
        for item in candidates:
            row=item[1]
            key=(row.get('sentiment'),row.get('price'),row.get('action'),row.get('action_time'))
            if key not in strata and item[2] not in excerpts:
                selected.append(item)
                strata.add(key)
                excerpts.add(item[2])
            if len(selected)>=6:
                break
        if len(selected)<6:
            used={item[0] for item in selected}
            selected.extend(item for item in candidates if item[0] not in used)
            selected=selected[:6]
        ids=[]
        for _,row,excerpt in selected:
            evidence_id=f'Q{len(output)+1:03d}'
            ids.append(evidence_id)
            output.append(dict(evidence_id=evidence_id,event_id=event['event_id'],
                symbol=event['symbol'],window_id=event['window_id'],text=excerpt,
                sentiment=row.get('sentiment'),price=row.get('price'),
                action=row.get('action'),action_time=row.get('action_time'),
                category='post_excerpt'))
            local.append(dict(evidence_id=evidence_id,event_id=event['event_id'],
                uid=message_uid(row),symbol=row['symbol'],window_id=event['window_id'],
                message_id=str(row['message_id']),namespace='post',url=row.get('url'),
                published_at=row.get('published_at')))
        event['evidence_ids']=ids
    return output,local


def _asof_rows(rows,cutoff):
    cutoff=cn_datetime(cutoff)
    included=[]
    excluded={}
    for row in rows:
        reason=None
        try:
            published=cn_datetime(row['published_at'])
        except (KeyError,TypeError,ValueError):
            reason='published_time_missing'
            published=None
        if reason is None and published>cutoff:
            reason='published_after_cutoff'
        try:
            observed=cn_datetime(row['observed_at']) if row.get('observed_at') else None
        except (TypeError,ValueError):
            observed=None
            reason=reason or 'observed_time_invalid'
        if reason is None and (observed is None or observed>cutoff):
            reason='observed_after_cutoff' if observed else 'observed_time_missing'
        try:
            labeled=cn_datetime(row['labeled_at']) if row.get('labeled_at') else None
        except (TypeError,ValueError):
            labeled=None
            reason=reason or 'label_time_invalid'
        if reason is None and (labeled is None or labeled>cutoff):
            reason='label_time_unproven' if labeled is None else 'label_after_cutoff'
        if reason is None:
            included.append(row)
        else:
            excluded[reason]=excluded.get(reason,0)+1
    return included,excluded


def _available_market(market,cutoff):
    cutoff=cn_datetime(cutoff)
    result=dict(market)
    for key in ('calendar','bars','history','intraday'):
        result[key]=[row for row in market.get(key,[]) if row.get('fetched_at')
                     and cn_datetime(row['fetched_at'])<=cutoff]
    result['benchmarks']={}
    for role,item in market.get('benchmarks',{}).items():
        result['benchmarks'][role]={**item,
            'bars':[row for row in item.get('bars',[]) if row.get('fetched_at')
                    and cn_datetime(row['fetched_at'])<=cutoff],
            'history':[row for row in item.get('history',[]) if row.get('fetched_at')
                       and cn_datetime(row['fetched_at'])<=cutoff]}
    result['optional']={key:[row for row in values if row.get('fetched_at')
                              and cn_datetime(row['fetched_at'])<=cutoff]
                        for key,values in market.get('optional',{}).items()}
    return result


def build_study(rows,market,*,out,config=DEFAULT_CONFIG,mode='review',cutoff=None,
                coverage=None,fixture_segments=False,rule_events=True):
    """Build deterministic windows/events and atomically publish a study subfolder."""
    rows=list(rows)
    config=config or DEFAULT_CONFIG
    if mode not in ('review','asof','fixture'):
        raise ValueError('研究模式无效')
    symbols={row.get('symbol') for row in rows}
    if len(symbols)>1:
        raise ValueError('联合研究仅支持单标的输入')
    symbol=next(iter(symbols),market.get('symbol'))
    if not symbol or (market.get('symbol') and market['symbol']!=symbol):
        raise ValueError('行情标的与消息标的不匹配')
    if mode=='asof':
        if cutoff is None:
            raise ValueError('asof 模式必须提供带时区截止时间')
        cutoff=cn_datetime(cutoff)
        messages=[{k:v for k,v in row.items() if k not in LABEL_FIELDS and k not in
                   ('model','rules','input_hash','label_hash','reason','labeled_at')}
                  for row in rows]
        labels=[]
        metadata=('symbol','namespace','message_id','model','rules','input_hash',
                  'label_hash','labeled_at',*LABEL_FIELDS)
        for row in rows:
            labels.append({key:row[key] for key in metadata if key in row})
        if rows and not all(label.get('model') and label.get('rules') for label in labels):
            raise ValueError('生产标签缺少模型或规则版本')
        if rows:
            validated_label_pairs(messages,labels,expected_symbol=symbol)
        rows,excluded=_asof_rows(rows,cutoff)
        market=_available_market(market,cutoff)
    else:
        excluded={}
        if mode!='fixture' and rows:
            messages=[{k:v for k,v in row.items() if k not in LABEL_FIELDS and k not in
                       ('model','rules','input_hash','label_hash','reason','labeled_at')}
                      for row in rows]
            labels=[]
            metadata=('symbol','namespace','message_id','model','rules','input_hash',
                      'label_hash','labeled_at',*LABEL_FIELDS)
            for row in rows:
                labels.append({key:row[key] for key in metadata if key in row})
            if not all(label.get('model') and label.get('rules') for label in labels):
                raise ValueError('生产标签缺少模型或规则版本')
            validated_label_pairs(messages,labels,expected_symbol=symbol)
    if mode=='fixture' and market.get('calendar_source')!='fixture_dates':
        raise ValueError('fixture 研究必须使用本地样例日期日历')
    calendar=market.get('calendar',[])
    raw_windows=make_windows(rows,calendar,coverage=coverage,config=config,
                             mode=mode,include_segments=True)
    if mode=='asof':
        for window in raw_windows:
            window['decision_at']=cutoff.isoformat(timespec='seconds')
    aggregate_rows=[aggregate(window,rows,config=config,cutoff=cutoff) for window in raw_windows]
    all_windows=join_market(aggregate_rows,market,config=config)
    events=detect_events(all_windows,config=config) if rule_events else []
    evidence,local=_evidence(all_windows,events,rows)
    windows=all_windows
    if mode=='fixture' and not fixture_segments:
        windows=[row for row in all_windows if row.get('kind')=='cycle']
    elif mode=='fixture':
        # Keep the fixture's established segment set stable. Half and rolling
        # multi-day views are exercised by the synthetic windows suite.
        windows=[row for row in all_windows if row.get('kind') not in ('half','multi')]
    # Fixture evidence is never inferred from a reduced audit export.
    if mode=='fixture':
        for event in events:
            if event['eligibility']=='reviewable':
                raise ValueError('fixture 事件不得成为正式研究资格')
    target_rows=[*market.get('history',[]),*market.get('bars',[])]
    benchmark_rows={}
    for role,item in sorted((market.get('benchmarks') or {}).items()):
        values=[*item.get('history',[]),*item.get('bars',[])]
        benchmark_rows[role]=dict(code=item.get('code'),ts_code=item.get('ts_code'),
            kind=item.get('kind'),status=item.get('status'),rows=values)
    optional_rows={key:list(values) for key,values in sorted(
        (market.get('optional') or {}).items())}
    version_rows=[]
    for role,values in [('target',target_rows),
                        *((f'benchmark:{name}',item['rows'])
                          for name,item in benchmark_rows.items()),
                        *((f'optional:{name}',values)
                          for name,values in optional_rows.items())]:
        version_rows.extend((role,row.get('api'),row.get('ts_code'),row.get('date'),
                             row.get('version'),row.get('fetched_at')) for row in values)
    market_versions=sorted(set(version_rows),key=lambda values:tuple(
        '' if value is None else str(value) for value in values))
    market_identity=dict(symbol=market.get('symbol'),ts_code=market.get('ts_code'),
        market=market.get('market'),source_status=market.get('source_status'),
        status=market.get('status'),issues=market.get('issues',[]),
        sources=market.get('sources',{}),coverage=market.get('coverage'),
        calendar=calendar,target_rows=target_rows,benchmarks=benchmark_rows,
        intraday=list(market.get('intraday',[])),optional=optional_rows)
    hash_payload=dict(rows=rows,market=market_identity,config=config.as_dict(),mode=mode,
        cutoff=cutoff.isoformat() if hasattr(cutoff,'isoformat') else cutoff)
    if not rule_events:
        hash_payload['research_path'] = 'pricing'
    input_hash=hashlib.sha256(json.dumps(hash_payload,ensure_ascii=False,
        sort_keys=True,separators=(',',':'),default=str,allow_nan=False).encode('utf8')).hexdigest()
    snapshot_id=hashlib.sha256(json.dumps(dict(input_hash=input_hash,
        config_hash=config.fingerprint(),mode=mode,
        decision_at=cutoff.isoformat() if hasattr(cutoff,'isoformat') else cutoff,
        market_versions=[list(v) for v in market_versions]),ensure_ascii=False,
        sort_keys=True,separators=(',',':'),default=str,allow_nan=False).encode('utf8')).hexdigest()
    coverage=sorted(row['published_at'] for row in rows if row.get('published_at'))
    complete_cycles=[row.get('trade_date') for row in all_windows
        if row.get('kind')=='cycle' and row.get('is_complete',True)
        and row.get('coverage_status') not in ('partial','gap')
        and row.get('pct_chg') is not None]
    latest_complete_trade_date=max(complete_cycles,default=None)
    manifest=dict(schema_version='study-1',research_path='rules' if rule_events else 'pricing',symbol=symbol,market_type=market.get('market'),
        ts_code=market.get('ts_code'),is_proxy=bool(symbol.startswith('BK')),mode=mode,
        decision_at=cutoff.isoformat(timespec='seconds') if isinstance(cutoff,datetime) else None,
        latest_complete_trade_date=latest_complete_trade_date,
        coverage=[coverage[0],coverage[-1]] if coverage else [],
        input_hash=input_hash,snapshot_id=snapshot_id,config=config.as_dict(),config_hash=config.fingerprint(),
        calendar_source=market.get('calendar_source','market_service_or_cache'),
        market_status=market.get('status','not_ready'),market_issues=market.get('issues',[]),
        market_source_status=market.get('source_status','unknown'),
        market_coverage=market.get('coverage',{}),
        sources=market.get('sources',{}),window_count=len(windows),event_count=len(events),
        selected_events=sum(event['selection']=='selected' for event in events),
        evidence_count=len(evidence),excluded=excluded,http_calls=0,
        granularity=choose_granularity(all_windows,config=config),
        market_versions=[list(v) for v in market_versions])
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    destination=out/'study'
    if destination.exists():
        raise FileExistsError(f'研究目录已存在，保留原产物：{destination}')
    staging=None
    try:
        staging=Path(tempfile.mkdtemp(prefix='.study-build-',dir=out))
        _write_jsonl(staging/'windows.jsonl',windows)
        _write_jsonl(staging/'events.jsonl',events)
        _write_jsonl(staging/'local-evidence.jsonl',[*evidence,*local])
        _write_jsonl(staging/'calendar.jsonl',calendar)
        _write_jsonl(staging/'bars.jsonl',target_rows)
        with atomic_path(staging/'manifest.json') as temporary:
            temporary.write_text(json.dumps(_safe(manifest),ensure_ascii=False,sort_keys=True,
                                            indent=2,allow_nan=False),'utf8')
        if destination.exists():
            raise FileExistsError(f'研究目录已存在，保留原产物：{destination}')
        staging.replace(destination)
        staging=None
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
    return dict(manifest=manifest,windows=windows,events=events,evidence=evidence,
                local=local,market=market,rows=rows,path=destination)

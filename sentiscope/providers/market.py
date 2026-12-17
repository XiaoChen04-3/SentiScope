"""Fetch only selected daily series from Tushare via HTTPS, without credentials on disk."""
import argparse
import csv
import getpass
import math
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
import requests
from sentiscope.messages import CN, cn_datetime, cn_day, read, write
from sentiscope.providers.market_sources import (
    MarketSourceUnavailable,
    fetch_akshare_daily,
    fetch_baostock_calendar,
    fetch_baostock_daily,
    fetch_baostock_intraday_60m,
)
from sentiscope.storage import (
    load_market_bars_cache,
    load_market_calendar_cache,
    load_market_intraday_cache,
    save_market_bars_cache,
    save_market_calendar_cache,
    save_market_intraday_cache,
)

FIELDS='ts_code,trade_date,open,high,low,close,pre_close,pct_chg'
URL='https://api.tushare.pro'
OHLC_FIELDS=tuple(FIELDS.split(','))
OPTIONAL_DAILY_FIELDS=('vol','amount')
CALENDAR_FIELDS=('exchange','cal_date','is_open','pretrade_date')
REQUEST_INTERVAL=3.0
_request_lock=threading.Lock()
_last_request=0.0


class MarketRequestError(ValueError):
    """A sanitized market-service error with a stable machine category."""
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind=kind


def _rate_limit():
    global _last_request
    with _request_lock:
        now=time.monotonic()
        delay=max(0,REQUEST_INTERVAL-(now-_last_request)) if _last_request else 0
        if delay:
            time.sleep(delay)
        _last_request=time.monotonic()


def request_table(api, params, fields, *, token, timeout=(10,35), required_fields=None):
    """Make one validated HTTPS Tushare request; never surface raw service text."""
    fields=tuple(fields)
    if not fields or len(set(fields))!=len(fields):
        raise ValueError('行情字段定义无效')
    _rate_limit()
    try:
        response=requests.post(URL,json=dict(api_name=api,token=token,params=params,
                                              fields=','.join(fields)),
                              timeout=timeout,allow_redirects=False)
    except requests.RequestException as exc:
        raise MarketRequestError('network_error','行情网络请求失败') from None
    if response.status_code!=200:
        kind='rate_limited' if response.status_code==429 else (
            'permission_denied' if response.status_code in (401,403) else 'network_error')
        raise MarketRequestError(kind,'行情 HTTP 请求失败')
    try:
        obj=response.json()
    except (ValueError,TypeError):
        raise MarketRequestError('invalid','行情响应不是有效 JSON') from None
    if not isinstance(obj,dict) or obj.get('code')!=0:
        msg=str(obj.get('msg','')).lower() if isinstance(obj,dict) else ''
        if any(w in msg for w in ('权限','积分','token','permission','unauthorized')):
            kind='permission_denied'
        elif any(w in msg for w in ('频率','每分钟','每小时','每天','rate','limit')):
            kind='rate_limited'
        else:
            kind='service_error'
        raise MarketRequestError(kind,'行情服务拒绝请求')
    data=obj.get('data')
    if not isinstance(data,dict):
        raise MarketRequestError('invalid','行情响应缺少数据表')
    columns=data.get('fields')
    items=data.get('items')
    if (not isinstance(columns,list) or not columns or len(columns)!=len(set(columns))
            or not all(isinstance(c,str) for c in columns)
            or not set(required_fields if required_fields is not None else fields)<=set(columns)
            or not isinstance(items,list)):
        raise MarketRequestError('invalid','行情字段或行结构无效')
    rows=[]
    for values in items:
        if not isinstance(values,(list,tuple)) or len(values)!=len(columns):
            raise MarketRequestError('invalid','行情行长度不匹配')
        rows.append(dict(zip(columns,values)))
    return rows

def series(code):
    if code in ('000300.SH','000905.SH','000852.SH','399001.SZ','399006.SZ'):
        return 'index_daily',code,{'000300.SH':'沪深300指数','000905.SH':'中证500指数',
                                  '000852.SH':'中证1000指数','399001.SZ':'深证成指',
                                  '399006.SZ':'创业板指'}[code]
    if code=='BK0088':
        return 'index_daily','399997.SZ','中证白酒指数（板块代理）'
    if re.fullmatch(r'(SH|SZ|BJ)\d{6}',code):
        return 'daily',code[2:]+'.'+code[:2],'个股'
    raise ValueError('无行情映射 '+code)

def _daily_rows(code,start,end,token):
    api,ts,kind=series(code)
    fields=(*OHLC_FIELDS,*OPTIONAL_DAILY_FIELDS)
    params=dict(ts_code=ts,start_date=start.strftime('%Y%m%d'),end_date=end.strftime('%Y%m%d'))
    values=_request_retry(lambda:request_table(api,params,fields,token=token,
                                                required_fields=OHLC_FIELDS))
    rows=[]
    seen=set()
    for item in values:
        try:
            day=datetime.strptime(str(item['trade_date']),'%Y%m%d').date()
        except (KeyError,TypeError,ValueError):
            raise MarketRequestError('invalid','行情日期无效') from None
        if item.get('ts_code')!=ts or not start<=day<=end or day in seen:
            raise ValueError('行情代码、日期或唯一性校验失败')
        seen.add(day)
        normalized=dict(target=code,market=kind,api=api,date=day.isoformat(),
                        fetched_at=datetime.now(CN).isoformat(),version='tushare-daily-v1')
        for field in OHLC_FIELDS:
            raw=item.get(field)
            if field in ('ts_code','trade_date'):
                normalized[field]=raw
            else:
                try:
                    value=float(raw)
                except (TypeError,ValueError):
                    raise ValueError('行情数值无效') from None
                if not math.isfinite(value):
                    raise ValueError('行情数值无效')
                normalized[field]=value
        for field in OPTIONAL_DAILY_FIELDS:
            try:
                value=float(item[field]) if item.get(field) not in (None,'') else None
            except (TypeError,ValueError):
                raise ValueError('可选行情数值无效') from None
            if value is not None and not math.isfinite(value):
                raise ValueError('可选行情数值无效')
            normalized[field]=value
        rows.append(normalized)
    rows.sort(key=lambda r:r['date'])
    return rows


def fetch(code,start,end,cache,token):
    if not isinstance(start,date) or not isinstance(end,date) or end<start:
        raise ValueError('行情日期范围无效')
    rows=_daily_range(code,start,end,token)
    if not rows:raise ValueError('未返回日线')
    write(cache,rows)
    return rows


def _calendar_rows(exchange,start,end,token):
    params=dict(exchange=exchange,start_date=start.strftime('%Y%m%d'),
                end_date=end.strftime('%Y%m%d'))
    values=_request_retry(lambda:request_table('trade_cal',params,CALENDAR_FIELDS,token=token))
    rows=[]
    seen=set()
    for item in values:
        try:
            day=datetime.strptime(str(item['cal_date']),'%Y%m%d').date()
            opened=int(item['is_open'])
        except (KeyError,TypeError,ValueError):
            raise MarketRequestError('invalid','交易日历字段无效') from None
        previous=item.get('pretrade_date') or None
        if (item.get('exchange')!=exchange or not start<=day<=end or opened not in (0,1)
                or (previous and (not isinstance(previous,str) or not re.fullmatch(r'\d{8}',previous)))
                or day in seen):
            raise ValueError('交易日历代码、日期或唯一性校验失败')
        seen.add(day)
        rows.append(dict(exchange=exchange,cal_date=day.strftime('%Y%m%d'),is_open=opened,
                         pretrade_date=previous,fetched_at=datetime.now(CN).isoformat(),
                         version='tushare-trade-cal-v1'))
    rows.sort(key=lambda row:row['cal_date'])
    return rows


def _date_chunks(start,end,max_days=3650):
    cursor=start
    while cursor<=end:
        last=min(end,cursor+timedelta(days=max_days))
        yield cursor,last
        cursor=last+timedelta(days=1)


def _daily_range(code,start,end,token):
    rows=[]
    seen=set()
    for first,last in _date_chunks(start,end):
        for row in _daily_rows(code,first,last,token):
            if row['date'] in seen:
                raise ValueError('分段行情日期重复')
            seen.add(row['date'])
            rows.append(row)
    return sorted(rows,key=lambda row:row['date'])


def _calendar_range(exchange,start,end,token):
    rows=[]
    seen=set()
    for first,last in _date_chunks(start,end):
        for row in _calendar_rows(exchange,first,last,token):
            if row['cal_date'] in seen:
                raise ValueError('分段交易日重复')
            seen.add(row['cal_date'])
            rows.append(row)
    return sorted(rows,key=lambda row:row['cal_date'])


OPTIONAL_FIELDS={
    'daily_basic':('ts_code','trade_date','turnover_rate','pe','pb','total_mv','circ_mv'),
    'adj_factor':('ts_code','trade_date','adj_factor'),
}


def _optional_rows(api,code,ts_code,start,end,token):
    fields=OPTIONAL_FIELDS[api]
    params=dict(ts_code=ts_code,start_date=start.strftime('%Y%m%d'),
                end_date=end.strftime('%Y%m%d'))
    required=fields if api=='adj_factor' else ('ts_code','trade_date')
    values=_request_retry(lambda:request_table(api,params,fields,token=token,
                                                required_fields=required))
    rows=[]
    seen=set()
    for item in values:
        try:
            day=datetime.strptime(str(item['trade_date']),'%Y%m%d').date()
        except (KeyError,TypeError,ValueError):
            raise MarketRequestError('invalid',f'{api} 日期无效') from None
        if item.get('ts_code')!=ts_code or not start<=day<=end or day in seen:
            raise ValueError(f'{api} 代码、日期或唯一性校验失败')
        seen.add(day)
        row=dict(target=code,ts_code=ts_code,api=api,date=day.isoformat(),
                 fetched_at=datetime.now(CN).isoformat(),version=api+'-v1')
        for field in fields[2:]:
            raw=item.get(field)
            try:
                value=float(raw) if raw not in (None,'') else None
            except (TypeError,ValueError):
                raise ValueError(f'{api} 数值无效') from None
            if value is not None and not math.isfinite(value):
                raise ValueError(f'{api} 数值无效')
            row[field]=value
        if api=='adj_factor' and row['adj_factor'] is None:
            raise ValueError('adj_factor 数值缺失')
        rows.append(row)
    return sorted(rows,key=lambda row:row['date'])


def _read_optional_cache(cache,code,ts_code,api,start,end,cutoff=None):
    files=list(cache.glob('*.jsonl'))
    child=cache/'study-cache'
    if child.exists():
        files.extend(child.glob('*.jsonl'))
    versions={}
    conflicts=[]
    for file in files:
        try:
            candidates=list(read(file))
        except (OSError,ValueError,TypeError):
            continue
        for row in candidates:
            if (not isinstance(row,dict) or row.get('api')!=api
                    or row.get('target')!=code or row.get('ts_code')!=ts_code):
                continue
            try:
                day=date.fromisoformat(row['date'])
                if not start<=day<=end:
                    continue
                if cutoff is not None and (not row.get('fetched_at')
                                           or cn_datetime(row['fetched_at'])>cutoff):
                    continue
                normalized=dict(row)
                for field in OPTIONAL_FIELDS[api][2:]:
                    value=row.get(field)
                    if value is not None:
                        value=float(value)
                        if not math.isfinite(value):
                            raise ValueError
                        normalized[field]=value
                if api=='adj_factor' and normalized.get('adj_factor') is None:
                    continue
            except (KeyError,TypeError,ValueError):
                continue
            version=str(row.get('version') or api+'-legacy-v1')
            key=(api,ts_code,day.isoformat(),version)
            prior=versions.get(key)
            stamp=str(row.get('fetched_at') or '')
            if prior and stamp==str(prior.get('fetched_at') or '') and normalized!=prior:
                conflicts.append(day.isoformat())
                continue
            if prior is None or stamp>str(prior.get('fetched_at') or ''):
                versions[key]=normalized
    by_date={}
    for row in versions.values():
        prior=by_date.get(row['date'])
        if prior is None or str(row.get('fetched_at') or '')>str(prior.get('fetched_at') or ''):
            by_date[row['date']]=row
    return sorted(by_date.values(),key=lambda row:row['date']),sorted(set(conflicts))


def _read_market_cache(cache,code,ts_code,api,start,end,cutoff=None):
    """Identify legacy and versioned cache content by fields, not filenames."""
    files=list(cache.glob('*.jsonl'))
    child=cache/'study-cache'
    if child.exists():
        files.extend(child.glob('*.jsonl'))
    versions={}
    sources=set()
    conflicts=[]
    for file in files:
        try:
            candidates=list(read(file))
        except (OSError,ValueError,TypeError):
            continue
        for row in candidates:
            if not isinstance(row,dict) or row.get('target')!=code or row.get('ts_code')!=ts_code:
                continue
            if row.get('api') not in (None,api):
                continue
            try:
                day=date.fromisoformat(row['date'])
                if not start<=day<=end:
                    continue
                if cutoff is not None:
                    if not row.get('fetched_at') or cn_datetime(row['fetched_at'])>cutoff:
                        continue
                normalized=dict(row)
                for field in ('open','high','low','close','pre_close','pct_chg'):
                    value=float(row[field])
                    if not math.isfinite(value):
                        raise ValueError
                    normalized[field]=value
            except (KeyError,TypeError,ValueError):
                continue
            version=str(row.get('version') or 'legacy-v1')
            key=(api,ts_code,day.isoformat(),version)
            prior=versions.get(key)
            stamp=str(row.get('fetched_at') or '')
            if prior and stamp==prior.get('fetched_at') and normalized!=prior:
                conflicts.append(day.isoformat())
                continue
            if prior is None or stamp>str(prior.get('fetched_at') or ''):
                versions[key]=normalized
                sources.add('study_cache' if file.parent==child else 'legacy_cache')
    by_date={}
    for row in versions.values():
        day=row['date']
        prior=by_date.get(day)
        if prior is None or str(row.get('fetched_at') or '')>str(prior.get('fetched_at') or ''):
            by_date[day]=row
    rows=sorted(by_date.values(),key=lambda row:row['date'])
    return rows,sorted(sources),sorted(set(conflicts))


def _read_calendar_cache(cache,exchange,start,end,cutoff=None):
    files=list(cache.glob('*.jsonl'))
    child=cache/'study-cache'
    if child.exists():
        files.extend(child.glob('*.jsonl'))
    rows={}
    conflicts=[]
    for file in files:
        try:
            values=list(read(file))
        except (OSError,ValueError,TypeError):
            continue
        for row in values:
            if not isinstance(row,dict) or row.get('exchange')!=exchange:
                continue
            try:
                day=datetime.strptime(row['cal_date'],'%Y%m%d').date()
                opened=int(row['is_open'])
                if not start<=day<=end or opened not in (0,1):
                    continue
                if cutoff is not None:
                    if not row.get('fetched_at') or cn_datetime(row['fetched_at'])>cutoff:
                        continue
            except (KeyError,TypeError,ValueError):
                continue
            prior=rows.get(row['cal_date'])
            if prior and prior!=row:
                ptime=str(prior.get('fetched_at') or '')
                rtime=str(row.get('fetched_at') or '')
                if ptime==rtime:
                    conflicts.append(row['cal_date'])
                    continue
                if rtime<ptime:
                    continue
            rows[row['cal_date']]=dict(row)
    return sorted(rows.values(),key=lambda row:row['cal_date']),sorted(set(conflicts))


def _cache_write(cache,stem,rows):
    if not rows:
        return None
    folder=cache/'study-cache'
    folder.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f')
    path=folder/f'{stem}_{stamp}.jsonl'
    write(path,rows)
    return path


def _request_retry(call):
    for attempt in range(2):
        try:
            return call()
        except MarketRequestError as exc:
            if exc.kind!='network_error' or attempt:
                raise
        except requests.RequestException:
            if attempt:
                raise MarketRequestError('network_error','行情网络请求失败') from None
    raise MarketRequestError('network_error','行情网络请求失败')


def _calendar_exchange(ts_code):
    exchange=ts_code.rsplit('.',1)[-1]
    return {'SH':'SSE','SZ':'SZSE','BJ':'SSE'}.get(exchange)


def _config_value(config,key,default):
    if config is None:
        return default
    return config.get(key,default) if isinstance(config,dict) else getattr(config,key,default)


def _market_db(cache):
    return Path(cache) / 'market_cache.db'


def _merge_by_date(primary, secondary):
    combined = {r['date']: r for r in primary}
    for r in secondary:
        prior = combined.get(r['date'])
        if prior is None or str(r.get('fetched_at') or '') > str(prior.get('fetched_at') or ''):
            combined[r['date']] = r
    return sorted(combined.values(), key=lambda row: row['date'])


def _fetch_free_calendar(exchange, start, end):
    try:
        rows = fetch_baostock_calendar(exchange, start, end)
        if rows:
            return rows, 'baostock'
    except (MarketSourceUnavailable, OSError, ValueError, RuntimeError):
        pass
    return [], None


def _fetch_free_daily(code, ts_code, start, end):
    for name, fn in (('baostock', fetch_baostock_daily), ('akshare', fetch_akshare_daily)):
        try:
            rows = fn(code, ts_code, start, end)
            if rows:
                return rows, name
        except (MarketSourceUnavailable, OSError, ValueError, RuntimeError):
            continue
    return [], None


def _fetch_free_intraday(code, ts_code, start, end):
    try:
        rows = fetch_baostock_intraday_60m(code, ts_code, start, end)
        if rows:
            return rows, 'baostock'
    except (MarketSourceUnavailable, OSError, ValueError, RuntimeError):
        pass
    return [], None


def load_market(symbol,start,end,*,cache,token,offline,cutoff=None,config=None):
    """Load one target, its calendar, and a synchronized market benchmark.

    Existing flat ``market_daily`` files are read by content. New snapshots are
    isolated in ``study-cache`` and ``market_cache.db`` so the legacy HTML renderer cannot select them.
    """
    symbol=str(symbol).upper()
    cache=Path(cache)
    db_path=_market_db(cache)
    if not isinstance(start,date) or not isinstance(end,date) or end<start:
        raise ValueError('行情日期范围无效')
    end_limit=end
    cutoff_at=None
    if cutoff is not None:
        if isinstance(cutoff,date) and not isinstance(cutoff,datetime):
            cutoff_at=datetime.combine(cutoff,datetime.max.time()).replace(tzinfo=CN)
        else:
            cutoff_at=cn_datetime(cutoff)
        end_limit=min(end_limit,cutoff_at.date())
    end_limit=min(end_limit,datetime.now(CN).date())
    if end_limit<start:
        return dict(symbol=symbol,bars=[],history=[],intraday=[],calendar=[],benchmarks={},sources={},
                    status='not_ready',source_status='not_available',coverage={},
                    issues=['cutoff_before_start'])
    try:
        api,ts_code,kind=series(symbol)
    except ValueError:
        return dict(symbol=symbol,bars=[],history=[],intraday=[],calendar=[],benchmarks={},sources={},
                    status='unsupported',source_status='unsupported',coverage={},
                    issues=['unsupported_target'])
    market_code=str(_config_value(config,'market_code','000300.SH')).upper()
    if market_code==symbol:
        return dict(symbol=symbol,bars=[],history=[],intraday=[],calendar=[],benchmarks={},sources={},
                    status='invalid',source_status='invalid',coverage={},
                    issues=['self_benchmark_not_allowed'])
    try:
        benchmark_api,benchmark_ts,benchmark_kind=series(market_code)
    except ValueError:
        return dict(symbol=symbol,bars=[],history=[],intraday=[],calendar=[],benchmarks={},sources={},
                    status='invalid',source_status='invalid',coverage={},
                    issues=['invalid_market_code'])
    warmup_days=int(_config_value(config,'warmup_calendar_days',240))
    request_start=start-timedelta(days=warmup_days)
    exchange=_calendar_exchange(ts_code)
    issues=[]
    errors=[]
    sources={}
    calendar,calendar_conflicts=_read_calendar_cache(cache,exchange,request_start,end_limit,cutoff_at)
    sqlite_cal=load_market_calendar_cache(db_path,exchange,start=request_start,end=end_limit,cutoff=cutoff_at)
    if sqlite_cal:
        cal_map={r['cal_date']:r for r in calendar}
        for r in sqlite_cal:
            prior=cal_map.get(r['cal_date'])
            if prior is None or str(r.get('fetched_at') or '')>str(prior.get('fetched_at') or ''):
                cal_map[r['cal_date']]=r
        calendar=sorted(cal_map.values(),key=lambda row:row['cal_date'])
    if calendar_conflicts:
        issues.append('calendar_conflict')
    calendar_by_day={r['cal_date']:r for r in calendar}
    covered_requested=all((start+timedelta(days=i)).strftime('%Y%m%d') in calendar_by_day
                          for i in range((end_limit-start).days+1))
    blocked=None
    if not covered_requested and not offline and cutoff_at is None:
        fetched_cal=[]
        cal_provider=None
        if token:
            try:
                fetched_cal=_calendar_range(exchange,request_start,end_limit,token)
                cal_provider='tushare'
                if fetched_cal:
                    _cache_write(cache,f'trade_cal_{exchange}_{request_start}_{end_limit}',fetched_cal)
                sources['calendar']='service' if fetched_cal else 'empty_service'
            except MarketRequestError as exc:
                blocked=exc.kind
                errors.append(exc.kind)
        if not fetched_cal and (not token or blocked in ('network_error','service_error')):
            free_cal,free_name=_fetch_free_calendar(exchange,request_start,end_limit)
            if free_cal:
                fetched_cal=free_cal
                cal_provider=free_name
                blocked=None
                sources['calendar']=f'service:{free_name}'
            elif not token:
                blocked='permission_denied'
                errors.append('missing_token')
        if fetched_cal and cal_provider:
            save_market_calendar_cache(db_path,cal_provider,fetched_cal)
            calendar_by_day.update({r['cal_date']:r for r in fetched_cal})
            calendar=sorted(calendar_by_day.values(),key=lambda row:row['cal_date'])
            covered_requested=all((start+timedelta(days=i)).strftime('%Y%m%d') in calendar_by_day
                                  for i in range((end_limit-start).days+1))
    elif calendar:
        sources['calendar']='cache'
    open_dates={r['cal_date'] for r in calendar if int(r['is_open'])==1}

    target_all,target_sources,target_conflicts=_read_market_cache(
        cache,symbol,ts_code,api,request_start,end_limit,cutoff_at)
    sqlite_target=load_market_bars_cache(db_path,symbol,ts_code,api=api,start=request_start,
                                         end=end_limit,cutoff=cutoff_at)
    if sqlite_target:
        target_all=_merge_by_date(target_all,sqlite_target)
        if 'sqlite_cache' not in target_sources:
            target_sources=[*target_sources,'sqlite_cache']
    if target_conflicts:
        issues.append('target_version_conflict')
    sources['target']=','.join(target_sources) if target_sources else 'missing'
    required_target=sorted(day for day in open_dates if
                           start.strftime('%Y%m%d')<=day<=end_limit.strftime('%Y%m%d'))
    target_days={r['date'].replace('-','') for r in target_all}
    target_complete=bool(required_target) and set(required_target)<=target_days
    if not target_complete and not offline and cutoff_at is None:
        fresh=[]
        used_provider=None
        if token and blocked is None:
            try:
                fresh=_daily_range(symbol,request_start,end_limit,token)
                used_provider='tushare'
                if fresh:
                    _cache_write(cache,f'{api}_{ts_code}_{request_start}_{end_limit}',fresh)
                sources['target']='service' if fresh else 'empty_service'
            except (MarketRequestError,ValueError) as exc:
                kind=getattr(exc,'kind','invalid')
                blocked=kind if kind in ('permission_denied','rate_limited') else blocked
                errors.append(kind)
        if not fresh and (not token or blocked in ('network_error','service_error')):
            free_rows,free_name=_fetch_free_daily(symbol,ts_code,request_start,end_limit)
            if free_rows:
                # Keep a single coherent primary series when replacing missing/failed Tushare data.
                fresh=free_rows
                used_provider=free_name
                blocked=None
                sources['target']=f'service:{free_name}'
        if fresh and used_provider:
            save_market_bars_cache(db_path,used_provider,fresh)
            target_all=(fresh if (used_provider!='tushare' and not target_all)
                        else _merge_by_date(target_all,fresh))
            target_days={r['date'].replace('-','') for r in target_all}
            target_complete=bool(required_target) and set(required_target)<=target_days
    target_bars=[r for r in target_all if start.isoformat()<=r['date']<=end_limit.isoformat()]
    history=[r for r in target_all if request_start.isoformat()<=r['date']<start.isoformat()]

    intraday_rows=[]
    if bool(_config_value(config,'include_intraday',True)):
        intraday_rows=load_market_intraday_cache(db_path,symbol,ts_code,start=start,end=end_limit,cutoff=cutoff_at)
        intraday_days={r['date'].replace('-','') for r in intraday_rows}
        intraday_complete=bool(required_target) and set(required_target)<=intraday_days
        if not intraday_complete and not offline and cutoff_at is None:
            fresh_intra,intra_name=_fetch_free_intraday(symbol,ts_code,start,end_limit)
            if fresh_intra:
                save_market_intraday_cache(db_path,intra_name,fresh_intra)
                intraday_rows=load_market_intraday_cache(db_path,symbol,ts_code,start=start,end=end_limit,cutoff=cutoff_at)
                sources['intraday']=f'service:{intra_name}'
        elif intraday_rows:
            sources['intraday']='sqlite_cache'

    benchmark_all,benchmark_sources,benchmark_conflicts=_read_market_cache(
        cache,market_code,benchmark_ts,benchmark_api,request_start,end_limit,cutoff_at)
    sqlite_bench=load_market_bars_cache(db_path,market_code,benchmark_ts,api=benchmark_api,
                                        start=request_start,end=end_limit,cutoff=cutoff_at)
    if sqlite_bench:
        benchmark_all=_merge_by_date(benchmark_all,sqlite_bench)
        if 'sqlite_cache' not in benchmark_sources:
            benchmark_sources=[*benchmark_sources,'sqlite_cache']
    if benchmark_conflicts:
        issues.append('benchmark_version_conflict')
    benchmark_days={r['date'].replace('-','') for r in benchmark_all}
    benchmark_complete=bool(required_target) and set(required_target)<=benchmark_days
    if not benchmark_complete and not offline and cutoff_at is None:
        fresh=[]
        used_provider=None
        if token and blocked is None:
            try:
                fresh=_daily_range(market_code,request_start,end_limit,token)
                used_provider='tushare'
                if fresh:
                    _cache_write(cache,f'{benchmark_api}_{benchmark_ts}_{request_start}_{end_limit}',fresh)
                benchmark_sources=['service'] if fresh else ['empty_service']
            except (MarketRequestError,ValueError) as exc:
                kind=getattr(exc,'kind','invalid')
                blocked=kind if kind in ('permission_denied','rate_limited') else blocked
                errors.append(kind)
        if not fresh and (not token or blocked in ('network_error','service_error')):
            free_rows,free_name=_fetch_free_daily(market_code,benchmark_ts,request_start,end_limit)
            if free_rows:
                fresh=free_rows
                used_provider=free_name
                blocked=None
                benchmark_sources=[f'service:{free_name}']
        if fresh and used_provider:
            save_market_bars_cache(db_path,used_provider,fresh)
            benchmark_all=(fresh if (used_provider!='tushare' and not benchmark_all)
                           else _merge_by_date(benchmark_all,fresh))
            benchmark_days={r['date'].replace('-','') for r in benchmark_all}
            benchmark_complete=bool(required_target) and set(required_target)<=benchmark_days
    sources['benchmark']=','.join(benchmark_sources) if benchmark_sources else 'missing'
    benchmark_bars=[r for r in benchmark_all if start.isoformat()<=r['date']<=end_limit.isoformat()]

    benchmarks={'market':dict(code=market_code,ts_code=benchmark_ts,kind=benchmark_kind,
                              bars=benchmark_bars,
                              history=[r for r in benchmark_all
                                       if request_start.isoformat()<=r['date']<start.isoformat()])}
    industry_code=_config_value(config,'industry_code',None)
    if industry_code:
        industry_code=str(industry_code).upper()
        if industry_code in (symbol,market_code):
            issues.append('industry_benchmark_invalid')
        else:
            try:
                industry_api,industry_ts,industry_kind=series(industry_code)
            except ValueError:
                issues.append('industry_benchmark_unsupported')
            else:
                industry_all,industry_sources,industry_conflicts=_read_market_cache(
                    cache,industry_code,industry_ts,industry_api,request_start,end_limit,cutoff_at)
                if industry_conflicts:
                    issues.append('industry_version_conflict')
                industry_days={r['date'].replace('-','') for r in industry_all}
                industry_complete=bool(required_target) and set(required_target)<=industry_days
                if not industry_complete and not offline and token and blocked is None and cutoff_at is None:
                    try:
                        fresh=_daily_range(industry_code,request_start,end_limit,token)
                        if fresh:
                            _cache_write(cache,f'{industry_api}_{industry_ts}_{request_start}_{end_limit}',fresh)
                        combined={r['date']:r for r in industry_all}
                        combined.update({r['date']:r for r in fresh})
                        industry_all=sorted(combined.values(),key=lambda row:row['date'])
                        industry_days={r['date'].replace('-','') for r in industry_all}
                        industry_complete=bool(required_target) and set(required_target)<=industry_days
                        industry_sources=['service'] if fresh else ['empty_service']
                    except (MarketRequestError,ValueError) as exc:
                        error=getattr(exc,'kind','invalid')
                        issues.append('industry_'+error)
                        if error=='rate_limited':
                            blocked=error
                if not industry_complete:
                    issues.append('missing_industry')
                benchmarks['industry']=dict(code=industry_code,ts_code=industry_ts,
                    kind=industry_kind,bars=[r for r in industry_all
                        if start.isoformat()<=r['date']<=end_limit.isoformat()],
                    history=[r for r in industry_all
                        if request_start.isoformat()<=r['date']<start.isoformat()],
                    status='ok' if industry_complete else 'missing_industry')
                sources['industry']=','.join(industry_sources) if industry_sources else 'missing'

    optional={}
    if kind=='个股':
        include_optional=bool(_config_value(config,'include_optional',True))
        if include_optional:
            for optional_api in ('daily_basic','adj_factor'):
                values,conflicts=_read_optional_cache(cache,symbol,ts_code,optional_api,
                                                       request_start,end_limit,cutoff_at)
                if conflicts:
                    issues.append(optional_api+'_version_conflict')
                optional_days={row['date'].replace('-','') for row in values}
                complete=bool(required_target) and set(required_target)<=optional_days
                if not complete and not offline and token and blocked is None and cutoff_at is None:
                    try:
                        fresh=[]
                        for first,last in _date_chunks(request_start,end_limit):
                            fresh.extend(_optional_rows(optional_api,symbol,ts_code,first,last,token))
                        if fresh:
                            _cache_write(cache,f'{optional_api}_{ts_code}_{request_start}_{end_limit}',fresh)
                        combined={row['date']:row for row in values}
                        combined.update({row['date']:row for row in fresh})
                        values=sorted(combined.values(),key=lambda row:row['date'])
                        optional_days={row['date'].replace('-','') for row in values}
                        complete=bool(required_target) and set(required_target)<=optional_days
                        sources[optional_api]='service' if fresh else 'empty_service'
                    except (MarketRequestError,ValueError) as exc:
                        error=getattr(exc,'kind','invalid')
                        issues.append(optional_api+'_'+error)
                        if error=='rate_limited':
                            blocked=error
                else:
                    sources[optional_api]='cache' if values else 'missing'
                if not complete:
                    issues.append(optional_api+'_incomplete')
                optional[optional_api]=values

    if not covered_requested:
        issues.append('missing_calendar')
    if not target_bars or not target_complete:
        issues.append('missing_target')
    if not benchmark_bars or not benchmark_complete:
        issues.append('missing_benchmark')
    if blocked:
        issues.extend(errors or [blocked])
        status=blocked
    elif 'missing_calendar' in issues:
        status='missing_calendar'
    elif 'missing_target' in issues:
        status='missing_target'
    elif 'missing_benchmark' in issues:
        status='missing_benchmark'
    else:
        status='ok'
    def coverage(expected,observed):
        expected,observed=int(expected),int(observed)
        return dict(expected=expected,observed=observed,
                    ratio=round(observed/expected,6) if expected else None,
                    complete=bool(expected) and observed>=expected)
    requested_days=(end_limit-start).days+1
    requested_calendar={row['cal_date'] for row in calendar
        if start.strftime('%Y%m%d')<=row['cal_date']<=end_limit.strftime('%Y%m%d')}
    market_coverage=dict(
        calendar=coverage(requested_days,len(requested_calendar)),
        target=coverage(len(required_target),sum(day in target_days for day in required_target)),
        benchmark=coverage(len(required_target),sum(day in benchmark_days
                                                   for day in required_target)))
    if 'industry' in benchmarks:
        industry_days={row['date'].replace('-','') for row in
                       (*benchmarks['industry']['bars'],*benchmarks['industry']['history'])}
        market_coverage['industry']=coverage(len(required_target),sum(
            day in industry_days for day in required_target))
    for api,values in optional.items():
        days={row['date'].replace('-','') for row in values}
        market_coverage[api]=coverage(len(required_target),sum(day in days
                                                               for day in required_target))
    source_tokens={token.strip() for value in sources.values()
                   for token in str(value).split(',')}
    if blocked:
        source_status=blocked
    elif any(token.startswith('service') for token in source_tokens):
        source_status='service_available'
    elif source_tokens & {'cache','legacy_cache','study_cache','sqlite_cache'}:
        source_status='cache_only'
    else:
        source_status='not_available'
    return dict(symbol=symbol,ts_code=ts_code,market=kind,calendar=calendar,
                calendar_exchange=exchange,bars=target_bars,history=history,
                intraday=intraday_rows,
                benchmarks=benchmarks,optional=optional,
                sources=sources,status=status,source_status=source_status,
                coverage=market_coverage,issues=sorted(set(issues)),
                request_start=request_start.isoformat(),request_end=end_limit.isoformat(),
                warmup_sessions=len(history))

def covered(folder,code,start,end):
    for f in folder.glob(code+'_*.jsonl'):
        try:
            _,a,b=f.stem.split('_')
            if date.fromisoformat(a)<=start<=end<=date.fromisoformat(b):
                rows=list(read(f))
                if rows and (end<datetime.now(CN).date() or rows[-1]['date']>=end.isoformat()):
                    return f
        except ValueError:
            continue

def download(codes,start,end,folder,refresh=False):
    if not 0<=(end-start).days<=3650:raise ValueError('日期范围须在十年内')
    folder.mkdir(exist_ok=True,parents=True)
    token=None
    failed=False
    for code in dict.fromkeys(codes):
        api,ts,_=series(code)
        cache=folder/f'{code}_{start}_{end}.jsonl'
        hit=None if refresh else covered(folder,code,start,end)
        if hit:
            print(code,'使用缓存',hit)
            continue
        if token is None:
            token=(os.getenv('TUSHARE_TOKEN') or getpass.getpass('Tushare token (hidden): ')).strip()
            if not token: raise ValueError('缺少 TUSHARE_TOKEN')
        try:
            rows=fetch(code,start,end,cache,token)
            print(ts,api,len(rows),rows[0]['date'],rows[-1]['date'],flush=True)
        except (requests.RequestException,ValueError,RuntimeError) as err:
            failed=True
            reason=(str(err) if isinstance(err,RuntimeError) else
                    getattr(err,'kind',type(err).__name__))
            print(ts,reason,flush=True)
            if (getattr(err,'kind',None) in ('permission_denied','rate_limited')
                    or any(w in reason.lower() for w in ('429','频率','每分钟','每天','每小时','token'))):
                break
    return failed

def join_daily(out,folder,cutoff):
    cutoff=cn_datetime(cutoff)
    from sentiscope.storage import db_file, load_research_table
    db_path = db_file(out)
    if db_path.exists():
        days = [r for r in load_research_table(db_path, 'by_day') if r.get('horizon') == 'stance']
    else:
        with (out/'by_day.csv').open(encoding='utf-8-sig',newline='') as f:
            days=[r for r in csv.DictReader(f) if r['horizon']=='stance']
    index={}
    for code in {r['target'] for r in days}:
        for file in sorted(folder.glob(code+'_*.jsonl')):
            for r in read(file):
                k=(code,r['date'])
                if k not in index or r['fetched_at']>index[k]['fetched_at']:index[k]=r
    rows=[]
    for d in days:
        code,day=d['target'],d['day']
        try:api,ts,kind=series(code)
        except ValueError:api,ts,kind='','','未配置'
        p=index.get((code,day))
        date_cn=cn_day(day)
        status='有日线'
        if date_cn>cutoff.date() or (date_cn==cutoff.date() and cutoff.hour<18):
            p=None
            status='当日未结束'
        elif not p:
            status='周末' if date_cn.weekday()>=5 else '未取得日线'
        if p and (p['ts_code']!=ts or p['target']!=code):raise ValueError('行情代码不匹配')
        row={k:d[k] for k in ['target','day','total','n','known','S']}
        row.update(ts_code=ts,market=kind,api=api,status=status)
        for k in ['open','high','low','close','pre_close','pct_chg','fetched_at']:
            row[k]=p.get(k) if p else None
        rows.append(row)
    return rows

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('codes',nargs='+',type=str.upper)
    p.add_argument('--start',type=date.fromisoformat,required=True)
    p.add_argument('--end',type=date.fromisoformat,required=True)
    p.add_argument('--refresh',action='store_true')
    args=p.parse_args()
    raise SystemExit(int(download(args.codes,args.start,args.end,Path('market_daily'),args.refresh)))

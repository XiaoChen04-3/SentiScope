"""Independent, point-in-time outcome tracking for as-of study events.

Returns are observations from daily prices, before costs, slippage, or execution
checks. This module never edits the frozen study opinion or registers fixtures.
"""
import argparse
from datetime import date, datetime, time, timedelta
import json
import math
from pathlib import Path
import re

from sentiscope.messages import CN, atomic_path, cn_datetime, read


HORIZONS=(1,5,10,20)
ENTRY_TIME=time(9,30)
CLOSE_TIME=time(15,0)


def _date(value):
    if isinstance(value,date) and not isinstance(value,datetime):
        return value
    if isinstance(value,str):
        value=value.replace('-','') if len(value)==8 else value
        if len(value)==8 and value.isdigit():
            return datetime.strptime(value,'%Y%m%d').date()
        return date.fromisoformat(value)
    raise ValueError('行情日期无效')


def _datetime(day, at):
    return datetime.combine(day,at,tzinfo=CN)


def _number(value):
    try:
        result=float(value)
    except (TypeError,ValueError):
        return None
    return result if math.isfinite(result) else None


def _available(row, observed_at):
    if not row.get('fetched_at'):
        return False
    try:
        return cn_datetime(row['fetched_at'])<=observed_at
    except (TypeError,ValueError):
        return False


def _by_date(rows, *, observed_at, target=None, ts_code=None, api=None,
             value_fields=()):
    """Choose latest available row per date and report same-time conflicts."""
    chosen={}
    conflicts=set()
    for row in rows or ():
        if not isinstance(row,dict):
            continue
        if target is not None and row.get('target')!=target:
            continue
        if ts_code is not None and row.get('ts_code')!=ts_code:
            continue
        if api is not None and row.get('api')!=api:
            continue
        if not _available(row,observed_at):
            continue
        try:
            day=_date(row.get('date') or row.get('trade_date'))
            stamp=cn_datetime(row['fetched_at'])
            normalized={**row,'_day':day.isoformat(),'_stamp':stamp}
            for field in value_fields:
                normalized[field]=_number(row.get(field))
        except (TypeError,ValueError):
            continue
        key=day.isoformat()
        prior=chosen.get(key)
        if prior is None:
            chosen[key]=normalized
        elif stamp==prior['_stamp'] and any(normalized.get(field)!=prior.get(field)
                                                for field in value_fields):
            conflicts.add(key)
        elif stamp>prior['_stamp']:
            chosen[key]=normalized
            conflicts.discard(key)
    return chosen,conflicts


def _calendar_state(market, observed_at):
    result={}
    conflicts=set()
    for row in market.get('calendar',[]):
        if not isinstance(row,dict) or not _available(row,observed_at):
            continue
        try:
            opened=int(row.get('is_open',0))
            day=_date(row.get('cal_date') or row.get('trade_date') or row.get('date'))
        except (TypeError,ValueError):
            continue
        key=day.isoformat()
        prior=result.get(key)
        if prior and row.get('fetched_at')==prior.get('fetched_at'):
            if opened!=int(prior.get('is_open',0)):
                conflicts.add(key)
            continue
        if prior is None or cn_datetime(row['fetched_at'])>cn_datetime(prior['fetched_at']):
            result[key]=dict(row)
            conflicts.discard(key)
    opened=sorted(day for day,row in result.items() if int(row.get('is_open',0))==1)
    return result,opened,conflicts


def _calendar_complete(calendar, start, end, conflicts):
    day=start
    while day<=end:
        key=day.isoformat()
        if key not in calendar or key in conflicts:
            return False
        day+=timedelta(days=1)
    return True


def _series(market, observed_at):
    symbol=market.get('symbol')
    ts_code=market.get('ts_code')
    target, target_conflicts=_by_date(market.get('bars',[]),observed_at=observed_at,
        target=symbol,ts_code=ts_code,value_fields=('open','close'))
    optional=market.get('optional',{})
    factors, factor_conflicts=_by_date(optional.get('adj_factor',[]),
        observed_at=observed_at,target=symbol,ts_code=ts_code,api='adj_factor',
        value_fields=('adj_factor',))
    benchmark=market.get('benchmarks',{}).get('market') or {}
    benchmark_rows,benchmark_conflicts=_by_date(benchmark.get('bars',[]),
        observed_at=observed_at,target=benchmark.get('code'),
        ts_code=benchmark.get('ts_code'),value_fields=('open','close'))
    return target,target_conflicts,factors,factor_conflicts,benchmark_rows,benchmark_conflicts


def _validate_scope(events,market,manifest):
    if not isinstance(manifest,dict) or manifest.get('mode')!='asof':
        raise ValueError('正式后续追踪仅接受 asof 研究快照')
    if not manifest.get('snapshot_id'):
        raise ValueError('asof 快照缺少 snapshot_id')
    try:
        decision=cn_datetime(manifest.get('decision_at'))
    except (TypeError,ValueError):
        raise ValueError('asof 快照缺少带时区 decision_at') from None
    try:
        latest_complete=date.fromisoformat(manifest['latest_complete_trade_date']).isoformat()
    except (KeyError,TypeError,ValueError):
        raise ValueError('asof 快照缺少 latest_complete_trade_date') from None
    symbol=market.get('symbol')
    if (not symbol or market.get('market')!='个股' or market.get('is_proxy')
            or not re.fullmatch(r'(SH|SZ|BJ)\d{6}',str(symbol).upper())):
        raise ValueError('正式后续追踪只接受非代理个股')
    sources=market.get('sources') or {}
    if (market.get('calendar_source')=='fixture_dates'
            or any('fixture' in str(value).lower() for value in sources.values())):
        raise ValueError('历史 fixture 不得登记为正式后续观察')
    for event in events:
        if not isinstance(event,dict) or not event.get('event_id'):
            raise ValueError('研究事件缺少 event_id')
        if event.get('symbol')!=symbol:
            raise ValueError('研究事件与行情标的不匹配')
        if event.get('mode')!='asof' or not event.get('decision_at'):
            raise ValueError('正式后续追踪事件必须带 asof decision_at')
        try:
            event_decision=cn_datetime(event['decision_at'])
        except (TypeError,ValueError):
            raise ValueError('事件 decision_at 无效') from None
        if event_decision!=decision:
            raise ValueError('事件与快照 decision_at 不一致')
    return decision,latest_complete


def _pending(event,manifest,decision,observed_at,horizon,reason,entry_at=None,end_at=None):
    return dict(event_id=event['event_id'],snapshot_id=manifest['snapshot_id'],
        decision_at=decision.isoformat(timespec='seconds'),entry_at=entry_at,
        horizon=horizon,end_at=end_at,observed_at=observed_at.isoformat(timespec='seconds'),
        entry_open=None,exit_close=None,entry_adj_factor=None,exit_adj_factor=None,
        market_entry_open=None,market_exit_close=None,asset_return=None,market_return=None,
        excess_return=None,price_version=None,market_version=None,
        source_fields={'target':'bars.open,close','adjustment':'optional.adj_factor',
                       'benchmark':'benchmarks.market.bars.open,close'},
        return_basis='observed_price_return_no_cost_slippage_or_execution',
        status='pending',reason_codes=[reason],revision=1)


def _result(event,manifest,decision,observed_at,horizon,entry_day,end_day,
            target,target_conflicts,factors,factor_conflicts,
            benchmark,benchmark_conflicts,calendar,market):
    entry_at=_datetime(entry_day,ENTRY_TIME)
    end_at=_datetime(end_day,CLOSE_TIME)
    row=_pending(event,manifest,decision,observed_at,horizon,'pending',
                 entry_at.isoformat(timespec='seconds'),end_at.isoformat(timespec='seconds'))
    # The session must mature before a missing daily record can be called unavailable.
    if observed_at<entry_at:
        row['reason_codes']=['entry_not_reached']
        return row
    entry_key=entry_day.isoformat()
    end_key=end_day.isoformat()
    suspended={str(value)[:10] for value in market.get('suspensions',[])}
    entry_target=target.get(entry_key)
    end_target=target.get(end_key)
    if entry_key in suspended or (entry_target and entry_target.get('tradable') is False):
        row.update(status='unavailable',reason_codes=['entry_suspended'])
        return row
    if not entry_target and observed_at>=_datetime(entry_day,CLOSE_TIME):
        row.update(status='unavailable',reason_codes=['entry_bar_missing'])
        return row
    if entry_target is None:
        row['reason_codes']=['entry_bar_pending']
        return row
    entry_open=entry_target.get('open')
    if entry_key in target_conflicts:
        row.update(status='unavailable',reason_codes=['entry_price_conflict'])
        return row
    if entry_open is None or entry_open<=0:
        row.update(status='unavailable',reason_codes=['entry_open_unavailable'])
        return row
    if observed_at<end_at:
        row['reason_codes']=['horizon_not_mature']
        return row
    if end_key in suspended or (end_target and end_target.get('tradable') is False):
        row.update(status='unavailable',reason_codes=['horizon_suspended'])
        return row
    if not end_target:
        row.update(status='unavailable',reason_codes=['end_bar_missing'])
        return row
    if end_key in target_conflicts:
        row.update(status='unavailable',reason_codes=['end_price_conflict'])
        return row
    exit_close=end_target.get('close')
    if exit_close is None or exit_close<=0:
        row.update(status='unavailable',reason_codes=['exit_close_unavailable'])
        return row
    entry_factor=factors.get(entry_key)
    end_factor=factors.get(end_key)
    if entry_key in factor_conflicts or end_key in factor_conflicts:
        row.update(status='unavailable',reason_codes=['adj_factor_conflict'])
        return row
    if (not entry_factor or not end_factor or entry_factor.get('adj_factor') is None
            or end_factor.get('adj_factor') is None or entry_factor['adj_factor']<=0
            or end_factor['adj_factor']<=0):
        row.update(status='unavailable',reason_codes=['adj_factor_missing'])
        return row
    adjusted_entry=_number(entry_open*entry_factor['adj_factor'])
    adjusted_exit=_number(exit_close*end_factor['adj_factor'])
    asset_return=(_number(adjusted_exit/adjusted_entry-1)
                  if adjusted_entry is not None and adjusted_entry>0
                  and adjusted_exit is not None else None)
    if asset_return is None:
        row.update(status='unavailable',reason_codes=['return_calculation_invalid'])
        return row
    market_entry=benchmark.get(entry_key)
    market_exit=benchmark.get(end_key)
    market_open=market_entry.get('open') if market_entry else None
    market_close=market_exit.get('close') if market_exit else None
    reasons=[]
    market_return=None
    if (entry_key not in benchmark_conflicts and end_key not in benchmark_conflicts
            and market_open is not None and market_open>0
            and market_close is not None and market_close>0):
        market_return=_number(market_close/market_open-1)
        if market_return is None:
            reasons.append('benchmark_return_invalid')
    else:
        reasons.append('benchmark_missing')
    row.update(entry_open=entry_open,exit_close=exit_close,
        entry_adj_factor=entry_factor['adj_factor'],exit_adj_factor=end_factor['adj_factor'],
        market_entry_open=market_open,market_exit_close=market_close,
        asset_return=asset_return,market_return=market_return,
        excess_return=(_number(asset_return-market_return)
                       if market_return is not None else None),
        price_version=f"entry={entry_target.get('version') or 'unknown'};exit={end_target.get('version') or 'unknown'}",
        market_version=(f"entry={market_entry.get('version') or 'unknown'};"
                        f"exit={market_exit.get('version') or 'unknown'}"
                        if market_return is not None else None),
        adj_factor_version=(f"entry={entry_factor.get('version') or 'unknown'};"
                            f"exit={end_factor.get('version') or 'unknown'}"),
        source_fields={'target':f"{entry_target.get('api') or 'daily'}.open -> {end_target.get('api') or 'daily'}.close",
            'adjustment':'adj_factor(entry_date), adj_factor(end_date)',
            'benchmark':('market.open -> market.close' if market_return is not None else None)},
        status='observed',reason_codes=reasons)
    return row


def _merge(existing,incoming,*,revision=False):
    output=[]
    latest={}
    positions={}
    for source in existing:
        if not isinstance(source,dict):
            continue
        row=dict(source)
        try:
            key=(row['event_id'],row['snapshot_id'],int(row['horizon']))
            version=int(row.get('revision',1))
        except (KeyError,TypeError,ValueError):
            raise ValueError('已有后续观察账本记录无效') from None
        row['revision']=version
        if (key,version) in positions:
            if output[positions[key,version]]!=row:
                raise ValueError('后续观察账本修订键存在冲突')
            continue
        positions[key,version]=len(output)
        output.append(row)
        prior=latest.get(key)
        if prior is None or int(output[prior].get('revision',1))<version:
            latest[key]=positions[key,version]
    for raw in incoming:
        row=dict(raw)
        key=(row['event_id'],row['snapshot_id'],int(row['horizon']))
        prior_index=latest.get(key)
        if prior_index is None:
            row['revision']=1
            positions[key,1]=len(output)
            output.append(row)
            latest[key]=positions[key,1]
            continue
        prior=output[prior_index]
        next_row={**row,'revision':int(prior.get('revision',1))}
        if prior.get('status')=='pending' and row.get('status')!='pending':
            # Normal maturation fills a pending horizon in place; it is not a correction.
            output[prior_index]=next_row
            positions[key,next_row['revision']]=prior_index
            continue
        comparable=lambda value:{k:v for k,v in value.items() if k!='revision'}
        if revision and comparable(prior)!=comparable(row):
            next_row['revision']=int(prior.get('revision',1))+1
            positions[key,next_row['revision']]=len(output)
            output.append(next_row)
            latest[key]=positions[key,next_row['revision']]
            continue
        # Final outcomes and already pending horizons are stable on ordinary reruns.
    return sorted(output,key=lambda row:(row['snapshot_id'],row['event_id'],
                                         int(row['horizon']),int(row.get('revision',1))))


def track_outcomes(events,market,*,manifest,observed_at,existing=(),revision=False):
    """Calculate T+1/5/10/20 observations without changing the study snapshot.

    ``asset_return`` and ``market_return`` are fractions (0.01 means +1%).
    The market index is a comparison series only; it is never a tradable target.
    """
    events=list(events)
    decision,latest_complete=_validate_scope(events,market,manifest)
    try:
        observed_at=cn_datetime(observed_at)
    except (TypeError,ValueError):
        raise ValueError('observed_at 必须是带时区时间') from None
    if observed_at<decision:
        raise ValueError('观察时间早于研究 decision_at')
    events=[event for event in events if event.get('mode')=='asof'
        and event.get('eligibility')=='reviewable'
        and event.get('selection')=='selected'
        and event.get('trade_date')==latest_complete]
    calendar_map,calendar_days,calendar_conflicts=_calendar_state(market,observed_at)
    target,target_conflicts,factors,factor_conflicts,benchmark,benchmark_conflicts=_series(
        market,observed_at)
    generated=[]
    for event in events:
        # Use the first scheduled session whose actual open is strictly after the decision.
        first=next((index for index,day in enumerate(calendar_days)
                    if _datetime(_date(day),ENTRY_TIME)>decision),None)
        for horizon in HORIZONS:
            if first is None:
                generated.append(_pending(event,manifest,decision,observed_at,horizon,
                                          'entry_calendar_pending'))
                continue
            entry_day=_date(calendar_days[first])
            first_calendar_day=decision.date() if decision.time()<ENTRY_TIME else decision.date()+timedelta(days=1)
            if not _calendar_complete(calendar_map,first_calendar_day,entry_day,calendar_conflicts):
                generated.append(_pending(event,manifest,decision,observed_at,horizon,
                    'entry_calendar_gap'))
                continue
            end_index=first+horizon-1
            if end_index>=len(calendar_days):
                entry_at=_datetime(entry_day,ENTRY_TIME)
                generated.append(_pending(event,manifest,decision,observed_at,horizon,
                    'horizon_calendar_pending',entry_at.isoformat(timespec='seconds')))
                continue
            end_day=_date(calendar_days[end_index])
            if not _calendar_complete(calendar_map,first_calendar_day,end_day,calendar_conflicts):
                generated.append(_pending(event,manifest,decision,observed_at,horizon,
                    'calendar_gap',_datetime(entry_day,ENTRY_TIME).isoformat(timespec='seconds'),
                    _datetime(end_day,CLOSE_TIME).isoformat(timespec='seconds')))
                continue
            generated.append(_result(event,manifest,decision,observed_at,horizon,
                entry_day,end_day,target,target_conflicts,factors,factor_conflicts,
                benchmark,benchmark_conflicts,calendar_map,market))
    return _merge(existing,generated,revision=revision)


def write_ledger(path,records):
    """Atomically replace a separate outcomes ledger after validating its keys."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    # Treat supplied records as ledger history, retaining every explicit revision.
    normalized=_merge(records,())
    with atomic_path(path) as temporary:
        with temporary.open('w',encoding='utf8',newline='') as stream:
            for row in normalized:
                stream.write(json.dumps(row,ensure_ascii=False,sort_keys=True,
                    separators=(',',':'),allow_nan=False)+'\n')
    return path


def _read_json(path):
    with Path(path).open(encoding='utf8') as stream:
        return json.load(stream)


def main(argv=None):
    parser=argparse.ArgumentParser(description='独立计算 asof 研究事件后续观察收益')
    parser.add_argument('--study',required=True,help='冻结的 study 目录')
    parser.add_argument('--market',required=True,help='包含后续日线、日历、基准、adj_factor 的 JSON')
    parser.add_argument('--ledger',required=True,help='独立 outcomes JSONL 账本路径')
    parser.add_argument('--observed-at',required=True,help='带时区的观察时间')
    parser.add_argument('--revision',action='store_true',help='将已完成结果作为新修订版本追加')
    args=parser.parse_args(argv)
    study=Path(args.study)
    manifest=_read_json(study/'manifest.json')
    events=list(read(study/'events.jsonl'))
    market=_read_json(args.market)
    ledger=Path(args.ledger)
    existing=list(read(ledger)) if ledger.exists() else []
    records=track_outcomes(events,market,manifest=manifest,observed_at=args.observed_at,
                           existing=existing,revision=args.revision)
    write_ledger(ledger,records)
    print(f'后续观察账本已更新：{len(records)} 条')
    return 0


if __name__=='__main__':
    raise SystemExit(main())

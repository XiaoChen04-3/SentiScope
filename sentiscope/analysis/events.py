"""Frozen-price joins and first-version deterministic event candidates."""
import hashlib
import math
from datetime import date, datetime
from statistics import median, stdev

from sentiscope.messages import cn_datetime


PRICE_FIELDS=('pct_chg','gap_pct','intraday_pct','open','high','low','close',
              'pre_close','vol','amount','turnover_rate','volume_ratio',
              'market_pct','industry_pct','excess_market_pp','excess_industry_pp',
              'previous_pct_chg','amplitude_pct','close_position','am_pct_chg','pm_pct_chg',
              'ret_5d_pct','ret_20d_pct','streak_days','ma5_dist_pct','ma20_dist_pct','pos_20d')
RULE_ORDER=('optimism_up','pessimism_down','optimism_down','pessimism_up',
            'expectation_action_gap','attention_jump','pre_recovery')
QUESTIONS={
    'optimism_down':'乐观是在下跌之前还是之后形成？',
    'pre_recovery':'相似前期跌幅下，盘前预期是否提供额外解释？',
    'expectation_action_gap':'差异来自不同发言人汇总，还是同一帖的表达冲突？',
    'pessimism_up':'悲观是否早于上涨，还是在上涨后继续存在？',
    'optimism_up':'乐观与上涨的先后关系是否能由其他信息解释？',
    'pessimism_down':'悲观与下跌的先后关系是否能由其他信息解释？',
    'attention_jump':'讨论热度上升是否能由其他同期信息解释？'}


def research_question(rules):
    for rule in RULE_ORDER:
        if rule in rules:
            return QUESTIONS[rule]
    return '当前事实是否存在可检验的替代解释？'


def _finite(value):
    try:
        value=float(value)
    except (TypeError,ValueError):
        return None
    return value if math.isfinite(value) else None


def _latest_by_date(rows, target, ts_code, cutoff=None):
    chosen={}
    conflicts=[]
    for row in rows:
        if row.get('target')!=target or row.get('ts_code')!=ts_code:
            continue
        try:
            day=date.fromisoformat(row['date'])
            available=cn_datetime(row['fetched_at']) if row.get('fetched_at') else None
        except (KeyError,TypeError,ValueError):
            continue
        if cutoff is not None and (available is None or available>cutoff):
            continue
        prior=chosen.get(day.isoformat())
        if prior:
            prior_time=cn_datetime(prior['fetched_at']) if prior.get('fetched_at') else None
            if available==prior_time and row!=prior:
                conflicts.append(day.isoformat())
                continue
            if (available or datetime.min.replace(tzinfo=cn_datetime('2000-01-01T00:00:00+08:00').tzinfo)) <= (prior_time or datetime.min.replace(tzinfo=cn_datetime('2000-01-01T00:00:00+08:00').tzinfo)):
                continue
        chosen[day.isoformat()]=row
    return chosen,sorted(set(conflicts))


def join_market(windows, market, *, config=None):
    """Join matching target and benchmark rows by symbol, role and trade date."""
    windows=list(windows)
    symbol=market.get('symbol')
    ts_code=market.get('ts_code')
    target_rows=market.get('bars',[])+market.get('history',[])
    cutoff_values=[row.get('decision_at') for row in windows if row.get('decision_at')]
    cutoff=cn_datetime(max(cutoff_values)) if cutoff_values else None
    target,conflicts=_latest_by_date(target_rows,symbol,ts_code,cutoff)
    issues=set(market.get('issues',[]))
    if conflicts:
        issues.add('target_version_conflict')
    benchmark_rows={}
    for role,series in market.get('benchmarks',{}).items():
        code,series_ts=series.get('code'),series.get('ts_code')
        values=series.get('bars',[])+series.get('history',[])
        benchmark_rows[role],dups=_latest_by_date(values,code,series_ts,cutoff)
        if dups:
            issues.add(role+'_version_conflict')
    calendar={row.get('cal_date') or str(row.get('trade_date','')).replace('-',''):row
              for row in market.get('calendar',[])
              if row.get('cal_date') or row.get('trade_date')}
    dates=sorted(target)
    intraday_map={}
    for item in market.get('intraday',[]) or ():
        if not isinstance(item,dict):
            continue
        if item.get('target')!=symbol or (ts_code and item.get('ts_code')!=ts_code):
            continue
        if cutoff is not None:
            try:
                avail=cn_datetime(item['fetched_at']) if item.get('fetched_at') else None
            except (TypeError,ValueError):
                avail=None
            if avail is None or avail>cutoff:
                continue
        half=item.get('session_half')
        day_iso=item.get('date')
        if day_iso and half in ('am','pm'):
            intraday_map[day_iso,half]=_finite(item.get('pct_chg'))
    results=[]
    for source in windows:
        row=dict(source)
        row['quality_flags']=sorted(set(row.get('quality_flags',[])))
        for field in PRICE_FIELDS:
            row[field]=None
        row['ts_code']=ts_code
        row['is_proxy']=bool(symbol and symbol.startswith('BK'))
        row['market_status']=market.get('status','not_ready')
        row['market_source_status']=market.get('source_status','unknown')
        row['market_coverage']=market.get('coverage',{})
        row['market_issues']=sorted(issues)
        if source.get('kind')!='cycle':
            results.append(row)
            continue
        day_key=source.get('trade_date','').replace('-','')
        date_row=calendar.get(day_key)
        row['market_event_status']='complete'
        row['market_event_coverage']=dict(calendar=bool(date_row),target_bar=False,
                                          target_return=False)
        if date_row is None:
            row['market_event_status']='missing_calendar_date'
        elif int(date_row.get('is_open',1))!=1:
            row['market_event_status']='not_trading_day'
        current=target.get(source.get('trade_date'))
        if current is None:
            row['market_event_status']=('missing_calendar_date' if date_row is None else
                'not_trading_day' if int(date_row.get('is_open',1))!=1 else 'missing_target_bar')
            row['quality_flags']=sorted(set(row['quality_flags']+['missing_target_bar']))
            results.append(row)
            continue
        row['market_event_coverage']['target_bar']=True
        row['ts_code']=current.get('ts_code')
        for field in ('open','high','low','close','pre_close','vol','amount','turnover_rate'):
            row[field]=_finite(current.get(field))
        row['pct_chg']=_finite(current.get('pct_chg'))
        row['market_event_coverage']['target_return']=row['pct_chg'] is not None
        if row['pct_chg'] is None and row['market_event_status']=='complete':
            row['market_event_status']='missing_target_return'
        opening,previous,close=row['open'],row['pre_close'],row['close']
        if opening is not None and previous is not None and opening>0 and previous>0:
            row['gap_pct']=100*(opening/previous-1)
        if opening is not None and close is not None and opening>0:
            row['intraday_pct']=100*(close/opening-1)
        high,low=row['high'],row['low']
        if high is not None and low is not None and previous is not None and previous>0 and high>=low:
            row['amplitude_pct']=100*(high-low)/previous
        if high is not None and low is not None and close is not None and high>=low:
            row['close_position']=0.5 if high==low else max(0.0,min(1.0,(close-low)/(high-low)))
        row['am_pct_chg']=intraday_map.get((source['trade_date'],'am'))
        row['pm_pct_chg']=intraday_map.get((source['trade_date'],'pm'))
        hist_dates=[d for d in dates if d<=source['trade_date']]
        hist_bars=[target[d] for d in hist_dates]
        if len(hist_bars)>=5:
            closes5=[_finite(b.get('close')) for b in hist_bars[-5:]]
            if all(v is not None for v in closes5):
                ma5=sum(closes5)/5
                if ma5>0 and close is not None:
                    row['ma5_dist_pct']=100*(close/ma5-1)
            base5=_finite(hist_bars[-5].get('pre_close'))
            if base5 is None and len(hist_bars)>=6:
                base5=_finite(hist_bars[-6].get('close'))
            if base5 is not None and base5>0 and close is not None:
                row['ret_5d_pct']=100*(close/base5-1)
        if len(hist_bars)>=20:
            closes20=[_finite(b.get('close')) for b in hist_bars[-20:]]
            highs20=[_finite(b.get('high')) for b in hist_bars[-20:]]
            lows20=[_finite(b.get('low')) for b in hist_bars[-20:]]
            if all(v is not None for v in closes20):
                ma20=sum(closes20)/20
                if ma20>0 and close is not None:
                    row['ma20_dist_pct']=100*(close/ma20-1)
            if all(v is not None for v in highs20) and all(v is not None for v in lows20):
                hi20,lo20=max(highs20),min(lows20)
                if hi20>lo20 and close is not None:
                    row['pos_20d']=max(0.0,min(1.0,(close-lo20)/(hi20-lo20)))
            base20=_finite(hist_bars[-20].get('pre_close'))
            if base20 is None and len(hist_bars)>=21:
                base20=_finite(hist_bars[-21].get('close'))
            if base20 is not None and base20>0 and close is not None:
                row['ret_20d_pct']=100*(close/base20-1)
        streak=0
        sign_dir=None
        for b in reversed(hist_bars):
            p=_finite(b.get('pct_chg'))
            if p is None or p==0:
                break
            d_sign=1 if p>0 else -1
            if sign_dir is None:
                sign_dir=d_sign
            elif d_sign!=sign_dir:
                break
            streak+=d_sign
        row['streak_days']=streak if hist_bars else None
        date_row=date_row or {}
        prior_date=date_row.get('pretrade_date')
        if prior_date:
            prior_iso=datetime.strptime(prior_date,'%Y%m%d').date().isoformat()
            prior=target.get(prior_iso)
            row['previous_pct_chg']=_finite(prior.get('pct_chg')) if prior else None
            row['previous_pct_status']=('available' if row['previous_pct_chg'] is not None
                                        else 'missing_calendar_pretrade_bar')
        else:
            prior_dates=[day for day in dates if day<source['trade_date']]
            if prior_dates:
                row['previous_pct_chg']=_finite(target[prior_dates[-1]].get('pct_chg'))
                row['previous_pct_status']=('available' if row['previous_pct_chg'] is not None
                                            else 'missing_prior_pct_chg')
        market_series=benchmark_rows.get('market',{}).get(source['trade_date'])
        industry_series=benchmark_rows.get('industry',{}).get(source['trade_date'])
        row['market_pct']=_finite(market_series.get('pct_chg')) if market_series else None
        row['industry_pct']=_finite(industry_series.get('pct_chg')) if industry_series else None
        row['market_event_coverage']['market_benchmark']=market_series is not None
        row['market_event_coverage']['industry_benchmark']=industry_series is not None
        if row['pct_chg'] is not None and row['market_pct'] is not None:
            row['excess_market_pp']=row['pct_chg']-row['market_pct']
        if row['pct_chg'] is not None and row['industry_pct'] is not None:
            row['excess_industry_pp']=row['pct_chg']-row['industry_pct']
        open_dates=sorted((row.get('cal_date') or
                           str(row.get('trade_date','')).replace('-',''))
                          for row in market.get('calendar',[])
                          if int(row.get('is_open',1))==1
                          and (row.get('cal_date') or
                               str(row.get('trade_date','')).replace('-',''))
                          and (row.get('cal_date') or
                               str(row.get('trade_date','')).replace('-',''))
                              <source['trade_date'].replace('-',''))[-20:]
        volume_map={day: _finite(item.get('vol')) for day,item in target.items()}
        if len(open_dates)==20 and all(volume_map.get(day) is not None for day in
                                        (datetime.strptime(value,'%Y%m%d').date().isoformat()
                                         for value in open_dates)):
            center=median(volume_map[datetime.strptime(day,'%Y%m%d').date().isoformat()]
                          for day in open_dates)
            if center>0 and row['vol'] is not None:
                row['volume_ratio']=row['vol']/center
        if row['pct_chg'] is None:
            row['quality_flags']=sorted(set(row['quality_flags']+['missing_pct_chg']))
        results.append(row)
    return results


def _cfg(config,key,default):
    if config is None:
        return default
    return config.get(key,default) if isinstance(config,dict) else getattr(config,key,default)


def _event_id(version,symbol,window_id,rule):
    raw='|'.join((version,symbol,window_id,rule))
    return 'evt_'+hashlib.sha256(raw.encode('utf8')).hexdigest()[:24]


def _metric_facts(row):
    return {
        'S':dict(value=row.get('S'),numerator=(row.get('positive',0)-row.get('negative',0)),
                 denominator=row.get('scored',0),unit='score',source='labels'),
        'E':dict(value=row.get('E'),numerator=(row.get('price_up',0)-row.get('price_down',0)),
                 denominator=row.get('E_n',0),unit='expectation',source='labels'),
        'B':dict(value=row.get('B'),numerator=(row.get('buy',0)+row.get('add',0)-row.get('sell',0)-row.get('reduce',0)),
                 denominator=row.get('B_n',0),unit='self_reported_action',source='labels'),
        'pct_chg':dict(value=row.get('pct_chg'),numerator=None,denominator=None,unit='percent',source='target_daily'),
        'gap_pct':dict(value=row.get('gap_pct'),numerator=None,denominator=None,unit='percent',source='target_daily'),
        'intraday_pct':dict(value=row.get('intraday_pct'),numerator=None,denominator=None,unit='percent',source='target_daily'),
        'market_pct':dict(value=row.get('market_pct'),numerator=None,denominator=None,unit='percent',source='market_index'),
        'excess_market_pp':dict(value=row.get('excess_market_pp'),numerator=None,denominator=None,unit='percentage_points',source='target_minus_market'),
        'total':dict(value=row.get('total'),numerator=row.get('total'),denominator=None,unit='posts',source='xueqiu_posts'),
    }


def _candidate(row,rule,config,extra=None):
    reason=[]
    s_min=_cfg(config,'s_min',10)
    if rule in ('optimism_up','pessimism_down','optimism_down','pessimism_up'):
        if row.get('scored',0)<s_min:
            reason.append('insufficient_s')
    if rule=='expectation_action_gap':
        if row.get('E_n',0)<_cfg(config,'e_min',5):
            reason.append('insufficient_e')
        if row.get('B_n',0)<_cfg(config,'b_min',5):
            reason.append('insufficient_b')
    if not row.get('is_complete',True) or row.get('coverage_status') in ('partial','gap'):
        reason.append('incomplete_window')
    if reason:
        eligibility='blocked'
    elif row.get('mode')=='fixture':
        eligibility='describe'
        reason.append('fixture_only')
    else:
        eligibility='reviewable'
        event_market_status=row.get('market_event_status')
        if (row.get('pct_chg') is None or event_market_status in
                ('missing_calendar_date','not_trading_day','missing_target_bar',
                 'missing_target_return')):
            eligibility='blocked'
            reason.append('missing_calendar' if event_market_status in
                          ('missing_calendar_date','not_trading_day') else 'missing_target')
        if row.get('S') is None:
            if eligibility!='blocked':
                eligibility='describe'
            reason.append('missing_sentiment')
        if row.get('market_pct') is None and row.get('industry_pct') is None:
            if eligibility!='blocked':
                eligibility='describe'
            reason.append('benchmark_missing')
        if row.get('authors',0)<_cfg(config,'authors_min',5):
            if eligibility!='blocked':
                eligibility='describe'
            reason.append('small_author_count')
        if row.get('key_coverage') is None or row.get('key_coverage',0)<_cfg(config,'author_coverage_min',.8):
            if eligibility!='blocked':
                eligibility='describe'
            reason.append('author_coverage_low')
        if row.get('decision_at') is None and row.get('mode')=='asof':
            eligibility='blocked'
            reason.append('time_unproven')
    facts=_metric_facts(row)
    metric_map={'S':'M001','E':'M002','B':'M003','pct_chg':'M004','gap_pct':'M005',
                'intraday_pct':'M006','market_pct':'M007','excess_market_pp':'M008','total':'M009'}
    values=list(extra or [])
    if rule in ('optimism_up','pessimism_down','optimism_down','pessimism_up'):
        values.extend(('S','pct_chg'))
    elif rule=='expectation_action_gap':
        values.extend(('E','B'))
    elif rule=='attention_jump':
        values.append('total')
    elif rule=='pre_recovery':
        values.extend(('E','gap_pct','intraday_pct'))
    metric_ids=list(dict.fromkeys(metric_map[key] for key in values if key in facts))
    metrics={metric_map[key]:dict(facts[key],symbol=row['symbol'],start=row.get('start'),
                  end=row.get('end'),quality_status=('ok' if facts[key].get('value') is not None
                                                      else 'missing'))
             for key in values if key in facts}
    event=dict(event_id=_event_id(_cfg(config,'rule_version','study-1'),row['symbol'],
                                  row.get('window_id',''),rule),
               symbol=row['symbol'],window_id=row.get('window_id'),trade_date=row['trade_date'],
               kind=row['kind'],mode=row.get('mode'),decision_at=row.get('decision_at'),
               market_status=row.get('market_status'),
               market_source_status=row.get('market_source_status'),
               market_event_status=row.get('market_event_status'),
               market_event_coverage=row.get('market_event_coverage'),
               rule_version=_cfg(config,'rule_version','study-1'),
               rules=[rule],metric_ids=metric_ids,quality_flags=sorted(set(row.get('quality_flags',[]))),
               eligibility=eligibility,reason_codes=sorted(set(reason)),review_required=False,
               evidence_ids=[],metric_facts=metrics,
               selection='selected',research_question=research_question([rule]))
    return event


def _sign(value):
    value=_finite(value)
    return 1 if value is not None and value>0 else -1 if value is not None and value<0 else 0


def detect_events(windows, *, config=None):
    """Find all rule candidates from complete cycle facts; never uses model output."""
    config=config or {}
    rows=list(windows)
    cycles=sorted((row for row in rows if row.get('kind')=='cycle'),
                  key=lambda row:(row.get('trade_date',''),row.get('window_id','')))
    by_date={row.get('trade_date'):row for row in cycles}
    events=[]
    sentiment_cut=_cfg(config,'sentiment_cut',.30)
    move=_cfg(config,'move_pct',1.0)
    for index,row in enumerate(cycles):
        if (not row.get('is_complete',True) or row.get('coverage_status') in ('partial','gap')
                or row.get('pct_chg') is None):
            continue
        s=_finite(row.get('S'))
        pct=_finite(row.get('pct_chg'))
        candidate=[]
        if s is not None:
            if s>=sentiment_cut and pct>=move:
                candidate.append(('optimism_up',('S','pct_chg')))
            if s<=-sentiment_cut and pct<=-move:
                candidate.append(('pessimism_down',('S','pct_chg')))
            if s>=sentiment_cut and pct<=-move:
                candidate.append(('optimism_down',('S','pct_chg')))
            if s<=-sentiment_cut and pct>=move:
                candidate.append(('pessimism_up',('S','pct_chg')))
        e,b=_finite(row.get('E')),_finite(row.get('B'))
        if (e is not None and b is not None and _sign(e)*_sign(b)<0
                and abs(e)>=sentiment_cut and abs(b)>=sentiment_cut):
            candidate.append(('expectation_action_gap',('E','B')))
        prior=cycles[max(0,index-10):index]
        if len(prior)==10 and _finite(row.get('total')) is not None:
            current_hours=(cn_datetime(row['end'])-cn_datetime(row['start'])).total_seconds()/3600
            rates=[]
            for item in prior:
                duration=(cn_datetime(item['end'])-cn_datetime(item['start'])).total_seconds()/3600
                if item.get('is_complete',True) and duration>0:
                    rates.append(item.get('total',0)/duration)
            if len(rates)==10 and median(rates)>0 and row['total']>=20 and current_hours>0:
                if row['total']/current_hours>=2*median(rates):
                    candidate.append(('attention_jump',('total',)))
        prior_cycles=[item for item in cycles[:index] if item.get('is_complete',True)
                      and item.get('pct_chg') is not None]
        previous_pct=_finite(row.get('previous_pct_chg'))
        if previous_pct is None and prior_cycles and not row.get('previous_pct_status'):
            previous_pct=_finite(prior_cycles[-1].get('pct_chg'))
        pre=next((item for item in rows if item.get('kind')=='pre'
                  and item.get('trade_date')==row.get('trade_date')
                  and item.get('symbol')==row.get('symbol')),None)
        pre_e=_finite(pre.get('E')) if pre else None
        pre_n=(pre.get('E_n',0) if pre else 0)
        if (previous_pct is not None and previous_pct<=-move and pre_e is not None
                and pre_n>=_cfg(config,'e_min',5) and pre_e>=sentiment_cut
                and _finite(row.get('gap_pct')) is not None and row['gap_pct']<0
                and _finite(row.get('intraday_pct')) is not None
                and row['intraday_pct']>=move):
            candidate.append(('pre_recovery',('E','gap_pct','intraday_pct')))
        for rule,fields in candidate:
            event=_candidate(row,rule,config,fields)
            if rule=='pre_recovery':
                event['pre_window_id']=pre.get('window_id') if pre else None
                event['previous_pct_chg']=previous_pct
                event['pre_E']=pre_e
                event['pre_E_n']=pre_n
                event['rule_values']={'E':pre_e,'gap_pct':row.get('gap_pct'),
                                      'intraday_pct':row.get('intraday_pct')}
                if 'M002' in event['metric_facts']:
                    event['metric_facts']['M002'].update(
                        value=pre_e,numerator=((pre or {}).get('price_up',0)
                                                -(pre or {}).get('price_down',0)),
                        denominator=pre_n,start=(pre or {}).get('start'),
                        end=(pre or {}).get('end'),quality_status='ok' if pre_e is not None else 'missing')
            else:
                event['rule_values']={field:row.get(field) for field in fields}
            if rule=='attention_jump':
                event['prior_10_hourly_median']=median(rates)
                event['current_hourly_rate']=row['total']/current_hours
            event['trigger_conditions']=_trigger_conditions(rule,row,event,config)
            if _sign(row.get('S')) and _sign(row.get('S_combined')) not in (0,_sign(row.get('S'))):
                event['reason_codes']=sorted(set(event['reason_codes']+['author_direction_flip']))
                event['review_required']=True
            if row.get('scored',0)>0 and row.get('author_max_share',0)>=.30:
                event['reason_codes']=sorted(set(event['reason_codes']+['single_author_concentration']))
                event['review_required']=True
            if (_sign(row.get('pct_chg')) and _sign(row.get('excess_market_pp'))
                    and _sign(row.get('pct_chg'))!=_sign(row.get('excess_market_pp'))):
                event['reason_codes']=sorted(set(event['reason_codes']+['benchmark_direction_reversal']))
                event['review_required']=True
            if rule in ('optimism_up','pessimism_down') and event['eligibility']=='reviewable':
                excess=row.get('excess_industry_pp')
                if excess is None:
                    excess=row.get('excess_market_pp')
                history=[_finite(item.get('S')) for item in prior_cycles[-20:]]
                if len(history)==20 and all(value is not None for value in history):
                    sigma=stdev(history)
                    mean=sum(history)/20
                    deviation=(s-mean) if s is not None else 0
                    if (sigma>0 and excess is not None and _sign(excess)==_sign(pct)
                            and abs(excess)>=1 and _sign(deviation)==_sign(pct)
                            and abs(deviation)>=1.5*sigma):
                        event['overreaction']='possible_overreaction_to_test'
                        event['review_required']=True
                    else:
                        event['overreaction']='not_triggered'
                else:
                    event['overreaction']='not_estimated'
            events.append(event)
    rank={name:i for i,name in enumerate(RULE_ORDER)}
    events.sort(key=lambda event:(-date.fromisoformat(event['trade_date']).toordinal(),
                                  rank.get(event['rules'][0],99),event['event_id']))
    selected_dates=sorted({event['trade_date'] for event in events
                           if event['eligibility']!='blocked'},reverse=True)[:3]
    for event in events:
        if event['trade_date'] not in selected_dates:
            event['selection']='not_selected'
    return events


def _trigger_conditions(rule,row,event,config):
    """Attach the actual comparisons so a reviewer can audit each trigger."""
    cut=_cfg(config,'sentiment_cut',.30)
    move=_cfg(config,'move_pct',1.0)
    if rule=='optimism_up':
        return [{'metric':'S','operator':'>=','value':row.get('S'),'threshold':cut},
                {'metric':'pct_chg','operator':'>=','value':row.get('pct_chg'),'threshold':move}]
    if rule=='pessimism_down':
        return [{'metric':'S','operator':'<=','value':row.get('S'),'threshold':-cut},
                {'metric':'pct_chg','operator':'<=','value':row.get('pct_chg'),'threshold':-move}]
    if rule=='optimism_down':
        return [{'metric':'S','operator':'>=','value':row.get('S'),'threshold':cut},
                {'metric':'pct_chg','operator':'<=','value':row.get('pct_chg'),'threshold':-move}]
    if rule=='pessimism_up':
        return [{'metric':'S','operator':'<=','value':row.get('S'),'threshold':-cut},
                {'metric':'pct_chg','operator':'>=','value':row.get('pct_chg'),'threshold':move}]
    if rule=='expectation_action_gap':
        return [{'metric':'E','operator':'opposite_abs_gte','value':row.get('E'),
                 'paired_value':row.get('B'),'threshold':cut,
                 'E_n_min':_cfg(config,'e_min',5),'B_n_min':_cfg(config,'b_min',5)}]
    if rule=='attention_jump':
        return [{'metric':'hourly_posts','operator':'>=','value':event.get('current_hourly_rate'),
                 'threshold':2*event.get('prior_10_hourly_median',0),
                 'prior_10_median':event.get('prior_10_hourly_median')}]
    return [{'metric':'previous_pct_chg','operator':'<=','value':event.get('previous_pct_chg'),
             'threshold':-move},
            {'metric':'pre.E','operator':'>=','value':event.get('pre_E'),
             'threshold':cut,'pre_E_n':event.get('pre_E_n'),
             'pre_E_n_min':_cfg(config,'e_min',5)},
            {'metric':'gap_pct','operator':'<','value':row.get('gap_pct'),'threshold':0},
            {'metric':'intraday_pct','operator':'>=','value':row.get('intraday_pct'),
             'threshold':move}]

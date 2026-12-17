"""Beijing-time half-open trade windows and message-level aggregation."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import math
from statistics import median

from sentiscope.analysis.authors import summarize as summarize_authors
from sentiscope.messages import CN, cn_datetime, cn_day
from sentiscope.reporting.report import stats


HOURS = ((time(9, 30), time(10, 30)), (time(10, 30), time(11, 30)),
         (time(13, 0), time(14, 0)), (time(14, 0), time(15, 0)))


def _config(config, key, default):
    if config is None:
        return default
    return config.get(key, default) if isinstance(config, dict) else getattr(config, key, default)


def _day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 8 and value.isdigit():
        return datetime.strptime(value, '%Y%m%d').date()
    return cn_day(value)


def _at(day, clock):
    return datetime.combine(day, clock, tzinfo=CN)


def _stamp(value):
    return value.isoformat(timespec='seconds')


def _window(symbol, kind, trade_date, start, end, *, mode, partial, coverage_gap=False):
    status='partial' if partial else 'gap' if coverage_gap else 'empty'
    return dict(window_id=f'{symbol}:{kind}:{_stamp(start)}:{_stamp(end)}',
                symbol=symbol,mode=mode,kind=kind,trade_date=trade_date.isoformat(),
                start=_stamp(start),end=_stamp(end),is_complete=not partial and not coverage_gap,
                coverage_status=status if (partial or coverage_gap) else 'complete',
                quality_flags=(['partial'] if partial else [])+(['source_gap'] if coverage_gap else []))


def make_windows(posts, calendar, *, coverage=None, config=None, mode='review',
                 include_segments=True):
    """Build adjacent-session windows; a window is always left-closed/right-open."""
    posts=list(posts)
    symbols={row.get('symbol') for row in posts}
    if len(symbols)>1:
        raise ValueError('交易窗口仅支持单标的')
    symbol=next(iter(symbols),_config(config,'symbol',''))
    if not symbol:
        raise ValueError('交易窗口缺少标的')
    days=[]
    for item in calendar:
        if not isinstance(item,dict):
            raise ValueError('交易日历格式无效')
        if item.get('is_open',1) not in (1,'1',True):
            continue
        field=item.get('trade_date') or item.get('cal_date')
        day=_day(field)
        if day in days:
            raise ValueError('交易日重复')
        days.append(day)
    days.sort()
    if len(days)<2:
        return []
    coverage_start=coverage_end=None
    gaps=[]
    if isinstance(coverage,dict):
        coverage_start=cn_datetime(coverage['start']) if coverage.get('start') else None
        coverage_end=cn_datetime(coverage['end']) if coverage.get('end') else None
        gaps=coverage.get('gaps',())
    elif coverage is not None:
        coverage_start,coverage_end=(cn_datetime(v) if v is not None else None for v in coverage)
    elif posts and mode!='fixture':
        dated=[cn_datetime(row['published_at']) for row in posts if row.get('published_at')]
        if dated:
            coverage_start,coverage_end=min(dated),max(dated)
    normalized=[]
    for row in posts:
        if row.get('message_type')!='post' or row.get('source','xueqiu')!='xueqiu':
            continue
        when=cn_datetime(row['published_at'])
        normalized.append((when,row))
    normalized.sort(key=lambda pair:(pair[0],pair[1].get('uid') or
                                     pair[1]['symbol']+':/post/'+str(pair[1]['message_id'])))
    rows=[]
    for prev,current in zip(days,days[1:]):
        cycle_start=_at(prev,time(15,0))
        cycle_end=_at(current,time(15,0))
        definitions=[('cycle',cycle_start,cycle_end)]
        if include_segments:
            definitions.extend([('pre',cycle_start,_at(current,time(9,30))),
                                ('session',_at(current,time(9,30)),cycle_end)])
            definitions.extend(('hour',_at(current,start),_at(current,end))
                               for start,end in HOURS)
            definitions.append(('lunch',_at(current,time(11,30)),_at(current,time(13,0))))
            definitions.extend([('half',_at(current,time(9,30)),_at(current,time(11,30))),
                                ('half',_at(current,time(13,0)),_at(current,time(15,0)))])
        for kind,start,end in definitions:
            partial=bool((coverage_start and start<coverage_start)
                         or (coverage_end and end>coverage_end))
            gap=any(start<cn_datetime(gap_end) and end>cn_datetime(gap_start)
                    for gap_start,gap_end in gaps)
            rows.append(_window(symbol,kind,current,start,end,mode=mode,
                                partial=partial,coverage_gap=gap))
    if include_segments and days and normalized:
        last_day=days[-1]
        tail_start=_at(last_day,time(15,0))
        if any(when>=tail_start for when,_ in normalized):
            next_day=last_day+timedelta(days=1)
            while next_day.weekday()>=5:
                next_day+=timedelta(days=1)
            tail_end=_at(next_day,time(9,30))
            gap=any(tail_start<cn_datetime(gap_end) and tail_end>cn_datetime(gap_start)
                    for gap_start,gap_end in gaps)
            rows.append(_window(symbol,'pre',next_day,tail_start,tail_end,mode=mode,
                                partial=True,coverage_gap=gap))
    if include_segments:
        cycles=sorted((row for row in rows if row['kind']=='cycle'),
                      key=lambda row:row['trade_date'])
        for span in (3,5):
            for offset in range(max(0,len(cycles)-span+1)):
                group=cycles[offset:offset+span]
                start=cn_datetime(group[0]['start'])
                end=cn_datetime(group[-1]['end'])
                partial=any(not row['is_complete'] for row in group)
                gap=any('source_gap' in row['quality_flags'] for row in group)
                window=_window(symbol,'multi',date.fromisoformat(group[-1]['trade_date']),
                    start,end,mode=mode,partial=partial,coverage_gap=gap)
                window.update(window_id=f'{symbol}:multi:{span}:{_stamp(start)}:{_stamp(end)}',
                    span=span,cycle_count=span,start_trade_date=group[0]['trade_date'],
                    end_trade_date=group[-1]['trade_date'])
                rows.append(window)
    return rows


def _msg_id(row):
    return str(row.get('message_id') or row.get('id') or '')


def _parent_lookup_key(row):
    parent = row.get('parent_id')
    if parent not in (None, '', '0', '-1') and str(parent) != str(row.get('root_id') or ''):
        return ('comment', str(parent))
    root = row.get('root_id')
    if root not in (None, ''):
        return ('post', str(root))
    return None


def _like_asof_blocked(rows, mode, cutoff_dt):
    if mode != 'asof':
        return False
    if cutoff_dt is None:
        return True
    for row in rows:
        last_obs = row.get('last_observed_at') or row.get('observed_at')
        if not last_obs:
            return True
        try:
            if cn_datetime(last_obs) > cutoff_dt:
                return True
        except (TypeError, ValueError):
            return True
    return False


def aggregate(window, posts, *, config=None, cutoff=None):
    """Aggregate one window through post counters plus reply propagation structure."""
    start,end=cn_datetime(window['start']),cn_datetime(window['end'])
    cutoff_dt=cn_datetime(cutoff) if cutoff is not None else None
    rows=[]
    replies=[]
    by_ns_id={}
    for row in posts:
        if row.get('symbol')!=window['symbol'] or row.get('source','xueqiu')!='xueqiu':
            continue
        when=cn_datetime(row['published_at'])
        if cutoff_dt is not None and when>cutoff_dt:
            continue
        ns='post' if row.get('message_type')=='post' else 'comment'
        mid=_msg_id(row)
        if mid:
            by_ns_id[(ns,mid)]=row
        if start<=when<end:
            if ns=='post':
                rows.append(row)
            else:
                replies.append(row)
    counted=stats(rows)
    data=dict(window)
    data.update(counted)
    data.update(symbol=window['symbol'],kind=window['kind'],trade_date=window['trade_date'],
                start=window['start'],end=window['end'])
    keyed=[row for row in rows if row.get('author_key')]
    keyed_scored=[row for row in rows if row.get('author_key')
                  and row.get('sentiment') in ('积极','消极','中性')]
    data['keyed']=len(keyed)
    data['authors']=len({row['author_key'] for row in keyed_scored})
    author_counts=defaultdict(int)
    for row in keyed_scored:
        author_counts[row['author_key']]+=1
    data['author_max_share']=(max(author_counts.values(),default=0)/data['scored']
                              if data['scored'] else 0)
    data['profile_scored']=sum(row.get('sentiment') in ('积极','消极','中性')
        and type(row.get('verified')) is bool and row.get('followers_count') is not None
        for row in rows)
    data['key_coverage']=round(len(keyed)/len(rows),6) if rows else None

    author_summary=summarize_authors(window['symbol'],'全期',rows)
    data['S_combined']=author_summary['S_combined']
    data['author_comparison_status']='available' if data['authors'] else 'unavailable'

    # Reply & propagation structure metrics (parallel to pure-post counters).
    reply_stats=stats(replies)
    all_msgs=rows+replies
    all_stats=stats(all_msgs)
    data['reply_total']=reply_stats['total']
    data['reply_positive']=reply_stats['positive']
    data['reply_negative']=reply_stats['negative']
    data['reply_neutral']=reply_stats['neutral']
    data['reply_scored']=reply_stats['scored']
    data['S_reply']=reply_stats['S']
    data['all_total']=all_stats['total']
    data['all_scored']=all_stats['scored']
    data['S_all']=all_stats['S']
    data['reply_divergence']=(round(reply_stats['S']-data['S'],6)
                              if reply_stats['S'] is not None and data['S'] is not None else None)
    data['reply_ratio']=round(len(replies)/len(rows),6) if rows else None
    nested=sum((row.get('depth') or 0)>=2 or (bool(row.get('container_id'))
               and str(row.get('parent_id') or '')!=str(row.get('root_id') or ''))
               for row in replies)
    data['nested_count']=nested
    data['nested_ratio']=round(nested/len(replies),6) if replies else None
    pos_all,neg_all=all_stats['positive'],all_stats['negative']
    data['disagreement']=(round(2*min(pos_all,neg_all)/(pos_all+neg_all),6)
                          if (pos_all+neg_all)>0 else None)

    same_parent=diff_parent=0
    thread_counts=defaultdict(int)
    reactivated=set()
    for row in all_msgs:
        if row.get('sentiment') in ('积极','消极','中性'):
            tid=str(row.get('root_id') or _msg_id(row) or '')
            if tid:
                thread_counts[tid]+=1
    for row in replies:
        root_id=str(row.get('root_id') or '')
        if root_id:
            root_msg=by_ns_id.get(('post',root_id))
            if root_msg and cn_datetime(root_msg['published_at'])<start:
                reactivated.add(root_id)
        rs=row.get('sentiment')
        if rs not in ('积极','消极'):
            continue
        pkey=_parent_lookup_key(row)
        parent_row=by_ns_id.get(pkey) if pkey else None
        if not parent_row and root_id:
            parent_row=by_ns_id.get(('post',root_id))
        ps=parent_row.get('sentiment') if parent_row else None
        if ps in ('积极','消极'):
            if rs==ps:
                same_parent+=1
            else:
                diff_parent+=1
    pair_n=same_parent+diff_parent
    data['pair_parent_n']=pair_n
    data['echo_rate']=round(same_parent/pair_n,6) if pair_n else None
    data['flip_rate']=round(diff_parent/pair_n,6) if pair_n else None
    total_thread_msgs=sum(thread_counts.values())
    data['active_threads']=len(thread_counts)
    data['thread_hhi']=(round(sum((cnt/total_thread_msgs)**2 for cnt in thread_counts.values()),6)
                        if total_thread_msgs else None)
    data['reactivated_threads']=len(reactivated)

    if _like_asof_blocked(all_msgs,window.get('mode'),cutoff_dt):
        data['S_like_weighted']=None
    else:
        w_num=w_den=0.0
        for row in all_msgs:
            s=row.get('sentiment')
            if s not in ('积极','消极','中性'):
                continue
            likes=row.get('like_count')
            weight=1.0+math.log1p(max(0,int(likes) if likes is not None else 0))
            w_den+=weight
            if s=='积极':
                w_num+=weight
            elif s=='消极':
                w_num-=weight
        data['S_like_weighted']=round(w_num/w_den,6) if w_den>0 else None

    data['quality_flags']=sorted(set(window.get('quality_flags',[])
        +(['unknown_authors'] if data['key_coverage'] is None or data['key_coverage']<1 else [])
        +(['small_sample_s'] if data['scored']<_config(config,'s_min',10) else [])))
    return data


def choose_granularity(windows, *, config=None):
    """Choose a display grain from complete windows only; always keep cycle facts."""
    windows=[row for row in windows if row.get('is_complete',True)]
    cycles=sorted((row for row in windows if row.get('kind')=='cycle'),
                  key=lambda row:row.get('trade_date',''))
    if not cycles:
        return dict(kind='none',span=None,short_sample=True,reason='no_complete_cycle')
    minimum=_config(config,'s_min',10)
    short=len(cycles)<3
    hours=defaultdict(list)
    halves=defaultdict(lambda:defaultdict(int))
    for row in windows:
        if row.get('kind')=='hour':
            hours[row.get('trade_date')].append(row)
            if row.get('start'):
                start=cn_datetime(row['start']).time()
                halves[row.get('trade_date')]['am' if start.hour<12 else 'pm']+=row.get('scored',0)
    hour_rows=[row for values in hours.values() for row in values]
    if hour_rows and sum(row.get('scored',0)>=minimum for row in hour_rows)*2>=len(hour_rows):
        return dict(kind='hour',span=1,short_sample=short,reason='half_of_hours_meet_s_min')
    half_rows=[row for row in windows if row.get('kind')=='half']
    half_values=([row.get('scored',0) for row in half_rows] if half_rows else
                 [value for parts in halves.values() for value in parts.values()])
    if half_values and sum(value>=minimum for value in half_values)*2>=len(half_values):
        return dict(kind='half',span=1,short_sample=short,reason='half_of_sessions_meet_s_min')
    if median(row.get('scored',0) for row in cycles)>=minimum:
        return dict(kind='cycle',span=1,short_sample=short,reason='cycle_median_meets_s_min')
    for span in (3,5):
        groups=[row.get('scored',0) for row in windows
                if row.get('kind')=='multi' and row.get('span')==span]
        if not groups:
            for offset in range(0,len(cycles)-span+1,span):
                group=cycles[offset:offset+span]
                if len(group)==span:
                    groups.append(sum(row.get('scored',0) for row in group))
        if groups and median(groups)>=minimum:
            return dict(kind='multi',span=span,short_sample=short,
                        reason=f'{span}_cycle_group_median_meets_s_min')
    return dict(kind='none',span=None,short_sample=short,reason='insufficient_complete_sample')

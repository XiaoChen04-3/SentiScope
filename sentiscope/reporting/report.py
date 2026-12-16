"""Report only observed dates. Never infer a trade from attitude."""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from sentiscope.messages import CN, atomic_path, cn_datetime, cn_day, read, safe_error
from sentiscope.collection.xueqiu import safe_csv
from sentiscope.providers.market import series
from sentiscope.analysis.timeline import signals, directions, joint
from sentiscope.analysis.authors import comparisons
from sentiscope.analysis.sentiment import uid


def table(file, rows):
    with file.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else [])
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_csv(v) for k, v in r.items()})


def _study_page(study, rows):
    if study is None:
        return None
    manifest=study.get('manifest') or {}
    manifest_fields=('schema_version','symbol','market_type','ts_code','is_proxy','mode',
        'decision_at','coverage','calendar_source','market_status','market_issues',
        'sources','granularity','window_count','event_count','selected_events','http_calls',
        'agent_status','snapshot_id')
    page_manifest={key:manifest.get(key) for key in manifest_fields if key in manifest}
    page_manifest.update(symbol=page_manifest.get('symbol') or
                         (rows[0].get('symbol') if rows else None))
    windows={row.get('window_id'):row for row in study.get('windows',[])}
    local={(row.get('event_id'),row.get('evidence_id')):row.get('uid')
           for row in study.get('local',[]) if row.get('uid')}
    evidence_by_event={}
    for row in study.get('evidence',[]):
        evidence_by_event.setdefault(row.get('event_id'),{})[row.get('evidence_id')]=row
    agents=study.get('agents') or {}
    window_fields=('window_id','kind','trade_date','start','end','total','scored','S','E',
        'E_n','B','B_n','pct_chg','gap_pct','intraday_pct','market_pct','industry_pct',
        'excess_market_pp','excess_industry_pp','quality_flags','market_status')
    metric_fields=('value','numerator','denominator','unit','source','quality_status','start','end')
    out_events=[]
    for event in study.get('events',[]):
        event_id=event.get('event_id')
        current=windows.get(event.get('window_id'),{})
        metric_facts={metric_id:{key:value for key,value in
            (event.get('metric_facts',{}).get(metric_id) or {}).items()
            if key in metric_fields}
            for metric_id in event.get('metric_ids',[])}
        evidence=[]
        source_rows=evidence_by_event.get(event_id,{})
        for evidence_id in event.get('evidence_ids',[]):
            row=source_rows.get(evidence_id)
            if not row:
                continue
            evidence.append(dict(evidence_id=evidence_id,
                text=str(row.get('text') or ''),sentiment=row.get('sentiment'),
                price=row.get('price'),action=row.get('action'),
                action_time=row.get('action_time'),category=row.get('category'),
                uid=local.get((event_id,evidence_id))))
        role_rows={}
        for role,record in agents.get(event_id,{}).items():
            safe_record={key:record.get(key) for key in
                ('status','tokens','model','input_chars','error','reason') if key in record}
            finding=record.get('finding')
            if isinstance(finding,dict):
                allowed=(('event_id','hypothesis','metric_ids','evidence_ids','alternative',
                           'missing','control','falsifier') if role=='researcher' else
                         ('event_id','concern','counter','metric_ids','evidence_ids','check'))
                safe_record['finding']={key:finding[key] for key in allowed if key in finding}
            role_rows[role]=safe_record
        out_events.append(dict(event_id=event_id,symbol=event.get('symbol'),
            window_id=event.get('window_id'),trade_date=event.get('trade_date'),
            kind=event.get('kind'),rules=event.get('rules',[]),
            question=event.get('research_question') or event.get('question'),
            eligibility=event.get('eligibility'),reason_codes=event.get('reason_codes',[]),
            quality_flags=event.get('quality_flags',[]),review_required=event.get('review_required',False),
            selection=event.get('selection'),metric_ids=event.get('metric_ids',[]),
            metric_facts=metric_facts,window={key:current.get(key) for key in window_fields
                if key in current},evidence=evidence,agents=role_rows))
    outcomes=[]
    outcome_fields=('event_id','snapshot_id','decision_at','revision','horizon','status',
        'reason_codes','entry_at','end_at','observed_at','entry_open','exit_close',
        'entry_adj_factor','exit_adj_factor','market_entry_open','market_exit_close',
        'asset_return','market_return','excess_return','price_version','market_version',
        'adj_factor_version','source_fields','return_basis')
    for row in study.get('outcomes',[]):
        outcomes.append({key:row.get(key) for key in outcome_fields if key in row})
    output=dict(status=study.get('status','ready'),
        agent_status=study.get('agent_status'),manifest=page_manifest,events=out_events,
        outcomes=outcomes,
        pricing_note=study.get('pricing_note'),error_title=study.get('error_title'),
        error=safe_error(study['error']) if study.get('error') else None,
        market_warning=safe_error(study['market_warning']) if study.get('market_warning') else None)
    if not out_events and output['status']=='ready':
        output['empty_reason']='该窗口未发现满足条件的事件'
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
                expressed=sum(r.get('action', '无') != '无' for r in data))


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


def render(rows, out, folder, *, market_data=None, study=None):
    rows = [dict(r, **{k:safe_error(r[k]) for k in ('reason','action_flag') if r.get(k)}) for r in rows]
    code = rows[0]['symbol'] if rows else (study or {}).get('manifest',{}).get('symbol')
    if not code:
        raise ValueError('报告缺少标的')
    markets = {}
    try:
        _, ts, name = series(code)
    except ValueError:
        ts, name = '', '未配置行情'
    if market_data is None:
        for f in folder.glob(code+'_*.jsonl'):
            for x in read(f):
                day = x['date']
                if x['target'] == code and x['ts_code'] == ts and (day not in markets or markets[day]['fetched_at'] < x['fetched_at']):
                    markets[day] = x
    else:
        frozen_ts=market_data.get('ts_code') or ts
        for x in (*market_data.get('history',[]),*market_data.get('bars',[])):
            day=x.get('date')
            if (day and x.get('target')==code and x.get('ts_code')==frozen_ts
                    and (day not in markets or markets[day].get('fetched_at','')<x.get('fetched_at',''))):
                markets[day]=x
        ts=frozen_ts
    data = list(summary(rows))
    for x in data:
        m = markets.get(x['day'], {})
        x.update(ts_code=ts, close=m.get('close'), pct_chg=m.get('pct_chg'))
    table(out/'summary.csv', data)
    authors = list(comparisons(rows))
    if authors:
        table(out/'author_sensitivity.csv', authors)
    table(out/'daily_signals.csv', [dict(symbol=code, **d) for d in data
                                    if d['scope'] == '全部' and d['day'] != '全期'])
    acts = Counter((r.get('action', '待处理'), r.get('action_time', '无'))
                   for r in rows)
    table(out/'actions.csv', [dict(action=a, time=t, count=n)
          for (a, t), n in acts.most_common()])
    fields = 'message_id root_id parent_id message_type published_at sentiment evidence action action_time action_flag action_candidate candidate_quote action_quote price price_quote reason text url is_truncated'.split()
    table(out/'audit.csv', [{k: r.get(k) for k in fields} for r in rows])
    from sentiscope.providers.instruments import resolve

    logs = out / 'report.json'
    threads = json.loads(logs.read_text('utf8')).get(
        'threads', {}) if logs.exists() else {}
    flags = sum(bool(t.get('filtered') or t.get('mismatch')
                or not t.get('done')) for t in threads.values())
    posts = sum(r['message_type'] == 'post' for r in rows)

    def stamp(r): return cn_datetime(r['published_at']).isoformat(timespec='seconds')
    messages = [{**{k: r.get(k) for k in fields},'uid':uid(r),
                 'published_at': stamp(r)} for r in rows]
    table(out/'joint.csv', joint(dict(day=r['published_at'][:10], **r) for r in messages))
    for r in messages:
        r['signs'] = directions(r)
    messages.sort(key=lambda r: r['published_at'], reverse=True)
    overall=data[0] if data else dict(scope='全部',day='全期',delta=None,**stats(rows))
    study_page=_study_page(study,rows)
    payload = dict(code=code, name=resolve(code, rows), market=name, ts=ts,
                   posts=posts, replies=len(rows)-posts, flags=flags, logged=bool(threads),
                   model=sorted({r['model'] for r in rows if r.get('model')}),
                   overall=overall, days=[
                       r for r in data if r['scope'] == '全部' and r['day'] != '全期'],
                   messages=messages, author_comparisons=authors,study=study_page)
    template = Path(__file__).with_name('template.html').read_text('utf8')
    for marker, filename in [('__STYLE__', 'style.css'), ('__SCRIPT__', 'report.js')]:
        template = template.replace(marker, Path(
            __file__).with_name(filename).read_text('utf8'))
    for marker, filename in [('__TEXT_HELPERS__', 'text.js'), ('__TEXT_STYLE__', 'text.css')]:
        template = template.replace(marker, Path(__file__).with_name(filename).read_text('utf8'))
    page = template.replace('__REPORT__', json.dumps(
        payload, ensure_ascii=False).replace('<', r'\u003c'))
    path = out / 'index.html'
    with atomic_path(path) as temporary:
        temporary.write_text(page, encoding='utf8')
    return path

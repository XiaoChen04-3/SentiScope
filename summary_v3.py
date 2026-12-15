"""Report only observed dates. Never infer a trade from attitude."""
import csv,json,html
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta
from pathlib import Path
from pool import CN,read
from xueqiu import safe_csv
from prices import series

def table(file,rows):
    with file.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:w.writerow({k:safe_csv(v) for k,v in r.items()})

def stats(data):
    c=Counter(r['sentiment'] for r in data)
    p,n,z,m=[c[k] for k in ('积极','消极','中性','混合')]
    k=p+n+z
    s=(p-n)/k if k else None
    return dict(total=len(data),positive=p,negative=n,neutral=z,mixed=m,unknown=c['无法判断'],
        unrelated=c['无关'],pending=c['待处理'],identified=k+m,scored=k,
        coverage=round((k+m)/len(data),5),score_coverage=round(k/len(data),5),
        S=round(s,6) if k else None,variance=round((p+n)/k-s*s,6) if k else None,
        expressed=sum(r.get('action','无')!='无' for r in data))

def summary(rows):
    for scope in ('全部','列表','楼内'):
        group=[r for r in rows if scope=='全部' or (r['message_type']=='post')==(scope=='列表')]
        if not group:continue
        yield dict(scope=scope,day='全期',delta=None,**stats(group))
        days=defaultdict(list)
        for r in group:days[datetime.fromisoformat(r['published_at']).astimezone(CN).date()].append(r)
        prev=None
        for d in sorted(days):
            x=stats(days[d])
            diff=None
            if prev and d-prev[0]==timedelta(days=1) and None not in (x['S'],prev[1]):
                diff=round(x['S']-prev[1],6)
            yield dict(scope=scope,day=d.isoformat(),delta=diff,**x)
            prev=d,x['S']

def render(rows,out,folder):
    code=rows[0]['symbol']
    markets={}
    try:_,ts,name=series(code)
    except ValueError:ts,name='','未配置行情'
    for f in folder.glob(code+'_*.jsonl'):
        for x in read(f):
            day=x['date']
            if x['target']==code and x['ts_code']==ts and (day not in markets or markets[day]['fetched_at']<x['fetched_at']):
                markets[day]=x
    data=list(summary(rows))
    for x in data:
        m=markets.get(x['day'],{})
        x.update(ts_code=ts,close=m.get('close'),pct_chg=m.get('pct_chg'))
    table(out/'summary.csv',data)
    acts=Counter((r.get('action','待处理'),r.get('action_time','无')) for r in rows)
    table(out/'actions.csv',[dict(action=a,time=t,count=n) for (a,t),n in acts.most_common()])
    fields='message_id root_id parent_id message_type published_at sentiment evidence action action_time action_flag action_candidate candidate_quote action_quote price price_quote reason text url'.split()
    table(out/'audit.csv',[{k:r.get(k) for k in fields} for r in rows])
    daily=[r for r in data if r['scope']=='全部' and r['day']!='全期']
    a=data[0]
    def fmt(v):return '—' if v is None else f'{v:+.3f}'
    def line(r):
        bar=''.join('<i style="width:%.4f%%;background:%s"></i>'%(100*v/r['total'],color)
            for v,color in zip([r['positive'],r['negative'],r['neutral'],r['mixed']],['#c85539','#148075','#8294ac','#dcaa48']))
        pct=r['pct_chg']
        return f"""<tr><td>{r['day']}</td><td>{r['total']}</td><td><div class="bar">{bar}</div></td>
        <td>{r['positive']} / {r['negative']} / {r['neutral']} / {r['mixed']}</td><td>{r['scored']}</td>
        <td>{fmt(r['S'])}</td><td>{fmt(r['delta'])}</td><td>{'—' if pct is None else str(pct)+'%'}</td></tr>"""
    root=sum(x['message_type']=='post' for x in rows)
    cards=''.join(f'<div>{title}<b>{value}</b></div>' for title,value in [
        ('本批发言',a['total']),('可识别态度',a['identified']),('参与计分',a['scored']),('净情绪 S',fmt(a['S']))])
    report=out/'report.json'
    log=json.loads(report.read_text('utf8')) if report.exists() else {}
    flags=sum(bool(v.get('filtered') or v.get('mismatch') or not v['done']) for v in log.get('threads',{}).values())
    boundary=f'过滤、计数不符或未结束的线程共 {flags} 个。' if log else '本地样本复算，无法验证完整覆盖。'
    items=json.dumps([{k:r.get(k) for k in fields} for r in rows],ensure_ascii=False).replace('<',r'\u003c')
    page=Path(__file__).with_name('v3.html').read_text('utf8')
    from string import Template
    page=Template(page).substitute(code=html.escape(code),cards=cards,lines=''.join(map(line,daily)),items=items,
        start=html.escape(min(r['published_at'] for r in rows)[:19].replace('T',' ')),
        end=html.escape(max(r['published_at'] for r in rows)[:19].replace('T',' ')),
        root=root,replies=len(rows)-root,boundary=boundary,market=name+' '+ts,**a)
    (out/'index.html').write_text(page,'utf8')
    print(a)

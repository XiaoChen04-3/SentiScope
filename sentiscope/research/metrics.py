"""RQ1/RQ2. All input must already be unique by message and target."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta
from sentiscope.messages import cn_datetime

HORIZONS=('short','long','unspecified')

def overall(r):
    values={r[h] for h in HORIZONS}-{'未知'}
    return next(iter(values)) if len(values)==1 else '未知'

def group(rows,fields):
    groups=defaultdict(list)
    for r in rows:
        groups[tuple(r[f] for f in fields)].append(r)
    return groups

def ratio(a,b):
    return round(a/b,6) if b else None

def metrics(rows,h='stance'):
    used=[r for r in rows if r['state']=='有效']
    c=Counter(r[h] for r in used)
    n=len(used)
    known=n-c['未知']
    counts=Counter(r['state'] for r in rows)
    active=group(used,['thread'])
    votes={}
    for (tid,),members in active.items():
        valid=[r for r in members if r[h]!='未知']
        if len({r['author'] for r in valid if r.get('author')})<3:
            continue
        d=Counter(r[h] for r in valid)
        votes[tid]=next((s for s in ('涨','跌') if d[s]*2>len(valid)),'其他')
    out=dict(total=len(rows),pending=counts['待标注'],copies=counts['传播'],off_target=counts['无关'],
             uncertain=counts['存疑'],empty=counts['空白'],n=n,known=known,
             bull=c['涨'],bear=c['跌'],neutral=c['观望'],unknown=c['未知'],
             S=ratio(c['涨']-c['跌'],known),unknown_rate=ratio(c['未知'],n),
             disagreement=ratio(2*min(c['涨'],c['跌']),c['涨']+c['跌']),
             active_threads=len(active),eligible=len(votes),
             new_posts=sum(r['kind']=='post' for r in used),
             replies=sum(r['kind']=='reply' for r in used))
    for side,name in [('涨','bull'),('跌','bear'),('观望','neutral')]:
        out[name+'_rate']=ratio(c[side],n)
        if side=='观望':continue
        per=Counter(r['thread'] for r in used if r[h]==side)
        out[name+'_hhi']=ratio(sum(x*x for x in per.values()),c[side]**2)
        out[name+'_coverage']=ratio(sum(x==side for x in votes.values()),len(votes)) if len(votes)>=5 else None
    return out,votes

def summary(rows,fields):
    for keys,items in sorted(group(rows,fields).items()):
        for h in ('stance','screened',*HORIZONS):
            yield dict(zip(fields,keys),horizon=h,**metrics(items,h)[0])

def floor(t,m):
    t=t.replace(second=0,microsecond=0)
    return t-timedelta(minutes=(t.hour*60+t.minute)%m)

def windows(rows,minutes,cutoff,by_topic=False,clock='published'):
    width=timedelta(minutes=minutes)
    bins=defaultdict(list)
    for r in rows:
        if by_topic and not r.get('cluster'):continue
        start=floor(cn_datetime(r['at']),minutes)
        if start+width<=cutoff:
            bins[(r['target'],r['cluster'] if by_topic else '',start)].append(r)
    prev={}
    known_roots={}
    for r in rows:
        if r['kind']=='post':
            known_roots[r['thread']]=cn_datetime(r['at'])
    for (target,topic,t),items in sorted(bins.items()):
        out,votes=metrics(items)
        screened,_=metrics(items,'screened')
        out.update(screened_S=screened['S'],screened_known=screened['known'])
        out.update(target=target,cluster=topic,minutes=minutes,clock=clock,start=t.isoformat(),
                   end=(t+width).isoformat(),last_activity=max(r['at'] for r in items))
        threads={r['thread'] for r in items if r['state']=='有效'}
        out['reactivated']=sum(k in known_roots and known_roots[k]<t for k in threads)
        out['missing_root']=len(threads-known_roots.keys())
        old,prior=prev.get((target,topic,t-width),({},{}))
        for col in ('S','bull_coverage','bear_coverage'):
            out['delta_'+col]=round(out[col]-old[col],6) if out.get(col)!=None and old.get(col)!=None else None
        enough=len(votes)>=5 and len(prior)>=5
        for side,name in [('涨','bull'),('跌','bear')]:
            # Exact decomposition of B(t)-B(t-1), including denominator change.
            edges={'enter':votes.keys()-prior.keys(),'stay':votes.keys()&prior.keys(),'exit':prior.keys()-votes.keys()}
            for k,ids in edges.items():
                out[name+'_'+k]=round(sum((votes.get(i)==side)/len(votes)-
                    (prior.get(i)==side)/len(prior) for i in ids),6) if enough else None
        prev[target,topic,t]=out,votes
        yield out

"""Local audit and deterministic sampling for a single discussion window."""
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from statistics import mean

from sentiscope.analysis.sentiment import uid, payload, validate_label
from sentiscope.messages import CN, digest, read
from sentiscope.providers.instruments import resolve
from sentiscope.reporting.report import summary, stats


def stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError('时间必须带时区')
    return dt.astimezone(CN)


def fingerprint(obj):
    return digest(json.dumps(obj, sort_keys=True, ensure_ascii=False))


def freeze(folder, cutoff=None, threshold=.5):
    if not 0 < threshold <= 1:
        raise ValueError('阈值应在 (0,1]')
    messages = list(read(folder/'messages.jsonl'))
    labels = list(read(folder/'labels.jsonl'))
    if not messages:
        raise ValueError('没有消息')
    code = messages[0]['symbol']
    lookup = {uid(r): r for r in messages}
    if len(lookup) != len(messages) or len(messages) != len(labels):
        raise ValueError('消息重复或标签数量不匹配')
    name = resolve(code,messages)
    rows, review, seen = [], [], set()
    for label in labels:
        k = label['symbol']+':/'+label['namespace']+'/'+label['message_id']
        if k in seen or k not in lookup or label['symbol'] != code:
            raise ValueError('标的或消息 ID 不匹配')
        seen.add(k)
        row = lookup[k]
        if row.get('source') != 'xueqiu':
            raise ValueError('来源不匹配')
        item = payload(dict(row,symbol_name=name), lookup)
        if label.get('input_hash') != digest(label['rules']+json.dumps(item,ensure_ascii=False)):
            raise ValueError('原文或规则与标签摘要不符')
        if label.get('sentiment') != '待处理' and not validate_label(label, item):
            raise ValueError('标签枚举、引文、行为时间或标签摘要无效')
        body = item[-1]
        q = label.get('evidence') or ''
        if label['sentiment'] == '待处理' or (label['sentiment'] in ('积极','消极','中性','混合') and not q) or any(
                (label.get(field) or '') not in body for field in ('evidence','price_quote','action_quote')):
            review.append(k)
        rows.append(dict(row, **{key: label.get(key) for key in
                                  ('sentiment','price','action','action_time','evidence','rules')}, body=body))
    with (folder/'summary.csv').open(encoding='utf-8-sig', newline='') as f:
        saved = [d for d in csv.DictReader(f) if d['scope']=='全部']
    end = stamp(cutoff) if cutoff else None
    for row in rows:
        if row['action'] is None:
            row.pop('action')
    dated = [r for r in rows if r.get('published_at')]
    if not end and len(dated)!=len(rows):
        raise ValueError('缺少发布时间')
    # An undated record cannot be assigned to a day during replay.
    saved = saved if len(dated)==len(rows) else saved[:1]
    check = (summary(rows) if len(dated)==len(rows) else [dict(scope='全部',day='全期',delta=None,**stats(rows))])
    for a, b in zip(saved, (d for d in check if d['scope']=='全部'), strict=True):
        for key in b:
            if a[key] != ('' if b[key] is None else str(b[key])):
                raise ValueError('指标无法复算 '+key)
    exclusions = Counter()
    groups, strata = defaultdict(list), defaultdict(list)
    eligible = []
    review_set = set(review)
    for r in rows:
        if not r.get('published_at'):
            exclusions['unknown'] += 1
            continue
        t = stamp(r['published_at'])
        obs = stamp(r['observed_at']) if r.get('observed_at') else None
        if end and (not obs or max(t, obs)>end):
            exclusions['unknown' if not obs else 'future'] += 1
            continue
        if uid(r) in review_set and r['sentiment'] != '待处理':
            exclusions['invalid_quote'] += 1
            continue
        eligible.append(r)
        day = t.date().isoformat()
        groups[day].append(r)
        if r['body'] and uid(r) not in review_set:
            strata[day,r['sentiment'],r['message_type']].append(r)
    if not eligible:
        raise ValueError('截止时刻内没有可核验证据 '+str(dict(exclusions)))
    metrics, triggers = {}, []

    def metric(kind, day, num, den):
        key = 'M'+str(len(metrics)+1)
        metrics[key] = dict(kind=kind, day=day, numerator=num, denominator=den,
                            value=round(num/den,6) if den else None, missing='' if den else '分母为零')
        return key

    def net(items):
        s = stats(items)
        return s['positive']-s['negative'], s['scored']

    diff, n = net(eligible)
    metric('净情绪','全期',diff,n)
    daily = [(d,*net(groups[d])) for d in sorted(groups)]
    enough = sum(k>0 for _,_,k in daily)>=2
    for day, delta, count in daily:
        m = metric('净情绪',day,delta,count)
        drop = metric('删除该日后净情绪',day,diff-delta,n-count)
        if enough and diff*delta>0 and (diff-delta)/diff <= 1-threshold:
            triggers.append(dict(reason='单日集中',day=day,ids=['M1',m,drop]))
    for day, items in [('全期',eligible),*sorted(groups.items())]:
        s = stats(items)
        metric('发言数', day,len(items),1)
        metric('计分量',day,s['scored'],1)
        metric('计分覆盖率',day,s['scored'],len(items))
        metric('净预期',day,s['price_up']-s['price_down'],s['E_n'])
        metric('净交易倾向',day,s['buy']+s['add']-s['sell']-s['reduce'],s['B_n'])
        for k in ('sent_price','sent_trade','price_trade','triple'):
            metric(k+' 同向比例',day,s[k+'_same'],s[k+'_n'])
    authors = defaultdict(list)
    for r in eligible:
        if r.get('author_key') and r['sentiment'] in ('积极','消极','中性'):
            authors[r['author_key']].append({'积极':1,'消极':-1,'中性':0}[r['sentiment']])
    if authors:
        a = metric('有键发言等权','全期',sum(map(sum,authors.values())),sum(map(len,authors.values())))
        b = metric('有键作者等权','全期',sum(map(mean,authors.values())),len(authors))
        if metrics[a]['numerator']*metrics[b]['numerator']<0:
            triggers.append(dict(reason='口径翻转',ids=[a,b]))
    evidence, local, used, layers = {}, {}, set(), []
    # Allocate one example per stratum first. Never infer frequency from excerpts.
    for layer, items in sorted(strata.items(),key=lambda pair:(pair[0][1] not in ('积极','消极'),len(pair[1]),pair[0])):
        selected = 0
        for r in sorted(items,key=uid):
            text = r['body']
            start = max(0,text.find(r['evidence'] or '')-35)
            excerpt = text[start:start+130]
            key = re.sub(r'\s+','',excerpt)
            if key in used or len(evidence)>=64:
                continue
            used.add(key)
            eid = 'E'+str(len(evidence)+1)
            evidence[eid] = dict(day=layer[0],label=layer[1],kind=layer[2],text=excerpt,
                                 price=r['price'],action=r.get('action'),time=r['action_time'])
            local[eid] = dict(uid=uid(r),url=r.get('url'),published=r['published_at'],observed=r.get('observed_at'))
            selected = 1
            break
        layers.append([*layer,len(items),selected])
    times = [stamp(r['published_at']) for r in eligible]
    snapshot = dict(code=code,name=resolve(code,eligible),instrument='板块' if code.startswith('BK') else '证券',source='雪球',window=[min(times).isoformat(),max(times).isoformat()],
                    cutoff=end.isoformat() if end else None, mode='历史回放' if end else '采集后回顾',
                    threshold=threshold,triggers=triggers,metrics=metrics,evidence=evidence,local=local,
                    authors=len(authors),review=review,excluded=dict(exclusions),layers=layers,
                    rules=sorted({r['rules'] for r in eligible}),source_hash=fingerprint([messages,labels]))
    snapshot['snapshot_id'] = fingerprint(snapshot)
    return snapshot

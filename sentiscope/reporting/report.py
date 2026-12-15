"""Report only observed dates. Never infer a trade from attitude."""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from sentiscope.messages import CN, cn_datetime, cn_day, read, safe_error
from sentiscope.collection.xueqiu import safe_csv
from sentiscope.providers.market import series
from sentiscope.analysis.timeline import signals, directions, joint
from sentiscope.analysis.authors import comparisons


def table(file, rows):
    with file.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_csv(v) for k, v in r.items()})


def stats(data):
    c = Counter(r['sentiment'] for r in data)
    p, n, z, m = [c[k] for k in ('积极', '消极', '中性', '混合')]
    k = p+n+z
    s = (p-n)/k if k else None
    return dict(**signals(data), total=len(data), positive=p, negative=n, neutral=z, mixed=m, unknown=c['无法判断'],
                unrelated=c['无关'], pending=c['待处理'], identified=k+m, scored=k,
                coverage=round((k+m)/len(data), 5), score_coverage=round(k/len(data), 5),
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


def render(rows, out, folder):
    rows = [dict(r, **{k:safe_error(r[k]) for k in ('reason','action_flag') if r.get(k)}) for r in rows]
    code = rows[0]['symbol']
    markets = {}
    try:
        _, ts, name = series(code)
    except ValueError:
        ts, name = '', '未配置行情'
    for f in folder.glob(code+'_*.jsonl'):
        for x in read(f):
            day = x['date']
            if x['target'] == code and x['ts_code'] == ts and (day not in markets or markets[day]['fetched_at'] < x['fetched_at']):
                markets[day] = x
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
    messages = [{**{k: r.get(k) for k in fields},
                 'published_at': stamp(r)} for r in rows]
    table(out/'joint.csv', joint(dict(day=r['published_at'][:10], **r) for r in messages))
    for r in messages:
        r['signs'] = directions(r)
    messages.sort(key=lambda r: r['published_at'], reverse=True)
    payload = dict(code=code, name=resolve(code, rows), market=name, ts=ts,
                   posts=posts, replies=len(rows)-posts, flags=flags, logged=bool(threads),
                   model=sorted({r['model'] for r in rows if r.get('model')}),
                   overall=data[0], days=[
                       r for r in data if r['scope'] == '全部' and r['day'] != '全期'],
                   messages=messages, author_comparisons=authors)
    template = Path(__file__).with_name('template.html').read_text('utf8')
    for marker, filename in [('__STYLE__', 'style.css'), ('__SCRIPT__', 'report.js')]:
        template = template.replace(marker, Path(
            __file__).with_name(filename).read_text('utf8'))
    for marker, filename in [('__TEXT_HELPERS__', 'text.js'), ('__TEXT_STYLE__', 'text.css')]:
        template = template.replace(marker, Path(__file__).with_name(filename).read_text('utf8'))
    page = template.replace('__REPORT__', json.dumps(
        payload, ensure_ascii=False).replace('<', r'\u003c'))
    path = out / 'index.html'
    path.write_text(page, encoding='utf8')
    return path

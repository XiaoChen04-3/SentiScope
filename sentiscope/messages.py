"""Canonical, versioned discussion inputs. Only normalized text is sent for inference."""
import csv, json, re, hashlib
import os
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from collections import defaultdict

CN=timezone(timedelta(hours=8))
from sentiscope.providers.instruments import resolve
TAG=re.compile(r'\$([^$\n()]{1,20})\(((?:SH|SZ|BJ)\d{6}|BK\d{4})\)\$',re.I)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()[:24]

@contextmanager
def atomic_path(path):
    """Replace a file only after a complete sibling has been written."""
    fd, name = tempfile.mkstemp(prefix='.ss-', suffix='.tmp', dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        yield temp
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write(path,rows):
    with atomic_path(path) as tmp:
        with tmp.open('w',encoding='utf8') as f:
            for row in rows:
                f.write(json.dumps(row,ensure_ascii=False)+'\n')

def read(path):
    with path.open(encoding='utf-8-sig') as f:
        for line in f:
            if line.strip():
                yield json.loads(line)

def inputs(files):
    for path in sorted(set(map(Path,files))):
        suffix = path.suffix.lower()
        if suffix in ('.db', '.sqlite', '.sqlite3'):
            from sentiscope.storage import load_collection_rows
            for r in load_collection_rows(path):
                yield dict(
                    r,
                    id=r.get('id') or r.get('post_id') or r.get('root_id') or r.get('message_id'),
                    time_cn=r.get('time_cn') or r.get('published_at'),
                )
        elif suffix == '.jsonl':
            yield from read(path)
        else:
            with path.open(encoding='utf-8-sig',newline='') as stream:
                for r in csv.DictReader(stream):
                    pid=r.get('requested_post_id') or r.get('post_id')
                    if not pid or not r.get('reply_id'):
                        raise ValueError(f'缺少帖子或回复 ID {path}')
                    yield dict(source={'xq':'xueqiu','guba':'eastmoney'}[r['site']],
                        symbol=r['requested_stock'],id=pid,reply_id=r['reply_id'],
                        container_id=r.get('container_id') or None,parent=r.get('in_reply_to_comment_id') or None,
                        author_key=r.get('author_key') or None,
                        like_count=int(r['like_count']) if r.get('like_count') else None,
                        time_cn=r['time_cn'],text=r['text'],observed_at=r.get('observed_at'))

def cn_datetime(value):
    t = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(t, datetime) or t.tzinfo is None or t.utcoffset() is None:
        raise ValueError('时间必须带时区')
    return t.astimezone(CN)


def cn_day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 10:
        return date.fromisoformat(value)
    return cn_datetime(value).date()


def cn_range(rows, field='published_at'):
    days = [cn_day(r[field]) for r in rows]
    if not days:
        raise ValueError('没有日期')
    return min(days), max(days)


def timestamp(v):
    return cn_datetime(v).isoformat(timespec='microseconds') if v else None

def build(files,out,cutoff,clock,focus=None):
    versions,links,counts={}, {}, {}
    for r in inputs(files):
        if focus and r['symbol'].upper()!=focus:
            continue
        src=r.get('source','xueqiu')
        pub=timestamp(r['time_cn'])
        obs=timestamp(r.get('observed_at'))
        if not pub or pub>=cutoff or (clock=='observed' and not obs) or (obs and obs>=cutoff):
            continue
        pid=str(r['id'])
        thread=digest(src+'|'+pid)
        def cid(v):
            return digest(thread+'|'+str(v)) if v and str(v) not in ('0','-1') else None
        mid=cid(r.get('reply_id')) or thread
        title,body=(r.get('title') or '').strip(), (r.get('text') or '').strip()
        text=(title+'\n'+body).strip() if title and not body.startswith(title) else body
        vid=digest(mid+'|'+text+'|'+str(r.get('parent'))+'|'+str(r.get('container_id')))
        code=r['symbol'].upper()
        when=obs if clock=='observed' else pub
        rec=dict(mid=mid,version=vid,thread=thread,kind='post' if mid==thread else 'reply',
            parent_candidate=cid(r.get('parent')),container=cid(r.get('container_id')),
            author=r.get('author_key'),published=pub,observed=obs,at=when,title=title,body=body,text=text,
            truncated=r.get('truncated'),text_source=r.get('text_source'),form=r.get('post_form','unknown'),
            linked_post=digest(src+'|'+str(r['linked_post_id'])) if r.get('linked_post_id') else None)
        if vid not in versions or (obs or '~') < (versions[vid]['observed'] or '~'):
            versions[vid]=rec
        links[vid,code]=dict(version=vid,mid=mid,source=src,post_id=pid,reply_id=r.get('reply_id'),
            entry=code,url=r.get('url'),page=r.get('page'))
        if obs:
            counts[mid,obs]=dict(mid=mid,observed=obs,likes=r.get('like_count'),
                replies=r.get('reply_count'),retweets=r.get('retweet_count'),favorites=r.get('fav_count'))
    latest={}
    for rec in sorted(versions.values(),key=lambda x:(x['observed'] or x['published'],x['version'])):
        latest[rec['mid']]=rec
    write(out/'messages.jsonl',versions.values())
    write(out/'trace.jsonl',links.values())
    write(out/'snapshots.jsonl',counts.values())
    targets=defaultdict(dict)
    names={code:resolve(code,versions.values()) for code in {c for _,c in links}}
    for link in links.values():
        vid,code=link['version'],link['entry']
        targets[vid][code]=[names[code],'entry']
    tasks=[]
    for rec in sorted(latest.values(),key=lambda r:(r['at'],r['mid'])):
        vid=rec['version']
        for code,(name,evidence) in sorted(targets[vid].items()):
            tasks.append(dict(**rec,target=code,name=name,target_evidence=evidence))
    write(out/'targets.jsonl',[{k:r[k] for k in ('version','target','name','target_evidence')} for r in tasks])
    return tasks

def redact(text):
    text=re.sub(r'https?://[^\s，。；]+|[\w.+-]+@[\w.-]+\.\w+|@[^ ：:，,\n]{1,32}|(?<!\d)1[3-9]\d{9}(?!\d)','[隐去]',text)
    return re.sub(r'(?:oc_sk_|sk-)[\w-]{12,}','[隐去]',text)


def quote_body(text):
    """Remove only the attribution immediately following a repost separator."""
    return redact(re.sub(r'^[^:：\n/@]{1,60}[:：][ \t]*', '', text.strip()))


def safe_error(value, secrets=()):
    text = str(value)
    for secret in secrets:
        if secret:
            text = text.replace(secret, '[隐去]')
    text = re.sub(r'(?i)(bearer\s+)[^\s,;]+', r'\1[隐去]', text)
    text = re.sub(r'(?i)((?:api[_-]?key|token|password|cookie|authorization)\s*[:=]\s*)[^\s,;]+',
                  r'\1[隐去]', text)
    return redact(text)

"""Read discussion JSON in one browser session, without navigating between posts."""
import argparse
import json
import re
import sys
import hmac
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from sentiscope.collection.xueqiu import clean, symbol, CST
from sentiscope.storage import save_collection_rows

from sentiscope.collection.session import Client, Error, sync_playwright


def posts(client, args):
    if args.post:
        yield from dict.fromkeys(args.post)
        return
    seen = set()
    if args.site=='guba':
        html=client.page.content()
        match=re.search(r'\bvar\s+article_list\s*=\s*',html)
        if not match:
            raise ValueError('missing article_list')
        rows=json.JSONDecoder().raw_decode(html,match.end())[0]['re']
        for row in rows:
            if str(row.get('stockbar_code'))!=args.stock[2:] or not row.get('post_comment_count'):
                continue
            pid=int(row['post_id'])
            if pid not in seen and f'news,{args.stock[2:]},{pid}.html' in html:
                seen.add(pid)
                yield pid
        return
    for n in range(1, args.lists+1):
        d = client.get('/query/v1/symbol/search/status.json', dict(
            symbol=args.stock, page=n, count=20, sort='time', source='all',
            comment=0, hl=0, q='', type=11))
        if d.get('key') != args.stock or not isinstance(d.get('list'), list):
            raise ValueError('invalid list')
        if str(d.get('page',n)) != str(n):
            raise ValueError('list page mismatch')
        before = len(seen)
        print('list', n, len(d['list']))
        for row in d['list']:
            pid = int(row['id'])
            if pid not in seen:
                seen.add(pid)
                if row.get('reply_count') != 0:
                    yield pid
        if not d['list'] or before == len(seen) or n == d.get('maxPage'):
            break


def guba(client,args,pid,n):
    path='reply/api/Reply/WebArticleNewReplyList'
    param=urlencode(dict(postid=pid,sort=1,sorttype=1,p=n,ps=args.size,needHide='true'))
    d=client.get('/api/getData',dict(code=args.stock[2:],path=path),
                 dict(param=param,plat='Web',path=path,env='2',origin='',version='2022',product='Guba'))
    rows=d.get('re')
    if not isinstance(rows,list) or 'reply_total_count' not in d:
        raise ValueError('unexpected Guba response: '+','.join(list(d)[:6]))
    print('reported',d.get('count'),d.get('reply_total_count'))
    return rows,not rows or (isinstance(d.get('count'),int) and n*args.size>=d['count'])


def reply_pages(client, args, pid):
    cursor = -1
    cursors = set()
    for n in range(1, args.pages+1):
        if cursor in cursors:
            raise ValueError('repeated cursor')
        cursors.add(cursor)
        if args.site == 'xq':
            d = client.get('/statuses/v3/comments.json',dict(id=pid,type=4,size=args.size,max_id=cursor))
            rows = d.get('comments')
            cursor = d.get('next_max_id')
            done = cursor in (-1,'-1',0,'0',None)
            print('filtered',d.get('has_filtered'),'next',cursor)
        else:
            rows,done = guba(client,args,pid,n)
            cursor = n+1
        if not isinstance(rows,list):
            raise ValueError('no reply array')
        yield n,rows
        if done:
            print('end of observed stream, completeness unverified')
            return
    print('page cap reached')


def records(items, pid, root=None):
    for item in items:
        ref = item.get('source_post_id') or item.get('statusId')
        if item.get('source_post_id') and str(ref) != str(pid):
            raise ValueError(f'post mismatch: {ref}, root={item.get("root_in_reply_to_status_id")}, status={(item.get("status") or {}).get("id")}, nested={bool(root)}')
        key = item.get('reply_id') or item.get('id')
        if not key:
            raise ValueError('missing reply id')
        stamp = item.get('reply_publish_time') or item.get('created_at') or item.get('reply_time')
        if isinstance(stamp,(float,int)):
            date = datetime.fromtimestamp(stamp/1000 if stamp>10**11 else stamp,CST)
        elif stamp:
            date = datetime.fromisoformat(stamp)
            date = date.astimezone(CST) if date.tzinfo else date.replace(tzinfo=CST)
        else:
            date = None
        yield (str(key),root,date,clean(item.get('reply_text') or item.get('text') or item.get('description')),
               ref,item.get('root_in_reply_to_status_id'),item.get('in_reply_to_comment_id'),
               item.get('user_id') or (item.get('user') or {}).get('id'),
               item.get('reply_like_count',item.get('like_count')))
        children = item.get('child_replys') or item.get('child_comments') or []
        if isinstance(children,list):
            yield from records(children,pid,root or str(key))


def run(page,args):
    host = 'https://xueqiu.com' if args.site=='xq' else 'https://guba.eastmoney.com'
    entry = '/S/'+args.stock if args.site=='xq' else '/list,'+args.stock[2:]+'.html'
    r = page.goto(host+entry,wait_until='domcontentloaded')
    if r.status != 200:
        raise ValueError(f'entry HTTP {r.status}')
    if args.login:
        input('请在临时窗口登录并回到股票页，按回车继续。关闭后会话不保留。')
        r=page.goto(host+entry,wait_until='domcontentloaded')
        if r.status!=200:
            raise ValueError(f'after login HTTP {r.status}')
    page.wait_for_timeout(2500)
    allowed={'xueqiu.com','www.xueqiu.com'} if args.site=='xq' else {'guba.eastmoney.com'}
    print('entry',urlsplit(page.url).hostname)
    if urlsplit(page.url).hostname not in allowed or not page.url.startswith('https://') or any(w in page.title() for w in ('验证','访问提示','核实')):
        raise ValueError('check entry or permissions')
    client = Client(page)
    now = datetime.now(CST)
    dest_dir = Path('reply_data')
    dest = dest_dir / 'replies.db'
    run_id = f'{args.site}_{args.stock}_{now:%Y%m%d_%H%M%S_%f}'
    print('SQLite DB if rows found:', dest, flush=True)
    total = 0
    from itertools import islice
    for pid in islice(posts(client,args),args.limit):
        seen = set()
        for n,rows in reply_pages(client,args,pid):
            fresh = []
            before = len(seen)
            observed=datetime.now(CST).isoformat()
            for key,root,date,body,ref,root_status,parent,uid,likes in records(rows,pid):
                if key in seen:
                    continue
                seen.add(key)
                salt=os.getenv('EFUNDS_AUTHOR_KEY')
                src='xueqiu' if args.site=='xq' else 'eastmoney'
                author=hmac.new(salt.encode(),f'{src}:{uid}'.encode(),'sha256').hexdigest() if uid and salt else None
                fresh.append(dict(
                    source=src,
                    site=args.site,
                    symbol=args.stock,
                    id=str(pid),
                    reply_id=str(key),
                    root_id=str(pid),
                    container_id=root,
                    in_reply_to_comment_id=parent,
                    parent=parent,
                    time_cn=date.isoformat() if date else '',
                    text=body,
                    reported_status_id=ref,
                    root_status_id=root_status,
                    observed_at=observed,
                    author_key=author,
                    like_count=likes,
                ))
            print('post',pid,'page',n,'outer',len(rows),'new incl children',len(seen)-before,'kept',len(fresh),flush=True)
            if fresh:
                dest_dir.mkdir(exist_ok=True)
                save_collection_rows(dest_dir, args.stock, fresh, run_id=run_id, kind='reply',
                                     source='xueqiu' if args.site=='xq' else 'eastmoney',
                                     db_name='replies.db')
                total+=len(fresh)
            if len(seen)==before:
                print('no new ids, stopped',flush=True)
                if rows:
                    raise ValueError('Repeated page; partial data saved')
                break
    print('saved',total,dest if total else '')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('site',choices=['xq','guba'])
    parser.add_argument('stock',type=symbol)
    parser.add_argument('--post',nargs='+',type=int)
    parser.add_argument('--pages',type=int,default=2)
    parser.add_argument('--limit',type=int,default=5,help='maximum posts per run')
    parser.add_argument('--lists',type=int,default=1)
    parser.add_argument('--size',type=int,default=20)
    parser.add_argument('--login',action='store_true')
    a=parser.parse_args()
    if a.site=='guba' and a.lists!=1:
        parser.error('guba supports first list only')
    if not (1<=a.limit<=100 and 1<=a.size<=30 and 1<=a.pages<=20 and 1<=a.lists<=10):
        parser.error('invalid page or size limit')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=False)
        try:
            run(browser.new_page(),a)
        except (ValueError,Error) as exc:
            sys.exit(str(exc) if isinstance(exc,ValueError) else 'Browser request failed; stopped')
        finally:
            browser.close()

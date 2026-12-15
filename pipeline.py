"""One login for list and reply pages. The checkpoint contains no credentials."""
import argparse, json, hmac, os, sys
from datetime import datetime,date
from pathlib import Path
from types import SimpleNamespace
from pool import CN,read,write
from sentiment import post,uid,connect,annotate
from feed_output import save_report
import prices

def expand(client,posts,out,state):
    from reply_api import records
    threads=state.setdefault('threads',{})
    folder=out/'threads'
    folder.mkdir(exist_ok=True)
    for root in posts:
        pid=root['message_id']
        if not pid.isdigit():raise ValueError('invalid root ID')
        info=threads.setdefault(pid,dict(expected=root['reply_count'],pages=0,done=False,filtered=False))
        if info['done']:continue
        if info['expected']==0:
            info.update(done=True,count=0)
            continue
        file=folder/(pid+'.jsonl')
        found={r['message_id']:r for r in read(file)} if file.exists() else {}
        cursor=info.get('next',-1)
        visited=set()
        while True:
            if str(cursor) in visited:raise ValueError('重复游标 '+pid)
            visited.add(str(cursor))
            data=client.get('/statuses/v3/comments.json',dict(id=pid,type=4,size=20,max_id=cursor))
            items=data.get('comments')
            if not isinstance(items,list):raise ValueError('缺少回复列表 '+pid)
            now=datetime.now(CN).isoformat()
            before=len(found)
            parent_refs={str(x.get("id")):x.get("in_reply_to_comment_id") for x in items}
            for key,container,stamp,text,ref,reported,parent,author,likes in records(items,pid):
                if key in found:continue
                if not stamp or stamp.tzinfo is None:raise ValueError('缺少回复时间 '+key)
                salt=os.getenv('EFUNDS_AUTHOR_KEY')
                anon=hmac.new(salt.encode(),f'xueqiu:{author}'.encode(),'sha256').hexdigest() if author and salt else None
                parent=str(parent) if parent and str(parent) not in ('0','-1') else None
                direct=not container and not parent and str(parent_refs.get(key)) in ('0','-1')
                found[key]=dict(source='xueqiu',symbol=root['symbol'],message_id=key,root_id=pid,
                    parent_id=pid if direct else parent,container_id=container,reported_root=reported,
                    message_type='comment' if direct else ('reply' if container or parent else 'unknown'),depth=1 if direct else None,
                    text=text,published_at=stamp.astimezone(CN).isoformat(),observed_at=now,
                    author_key=anon,like_count=likes,reply_count=None,is_truncated=None,is_repost=None,url=root['url'])
            cursor=data.get('next_max_id')
            end=cursor in (None,-1,'-1',0,'0')
            if not end and before==len(found):raise ValueError('回复页无新增 '+pid)
            if end:
                for r in found.values():
                    parent=r['parent_id']
                    path={r['message_id']}
                    while r['depth'] is None and parent in found and parent not in path:
                        path.add(parent)
                        higher=found[parent]
                        if higher['depth'] is not None:
                            r['depth']=len(path)-1+higher['depth']
                            break
                        parent=higher['parent_id']
            write(file,found.values())
            info.update(done=end,pages=info['pages']+1,count=len(found),next=cursor,
                        filtered=info['filtered'] or data.get('has_filtered') in (True,1,'1','true'),
                        mismatch=info['expected'] is not None and info['expected']!=len(found))
            save_report(out,state)
            if end:break
    save_report(out,state)
    rows={uid(r):r for r in posts}
    for pid,info in threads.items():
        if info.get('count'):
            for r in read(folder/(pid+'.jsonl')):
                rows.setdefault(uid(r),r)
    return list(rows.values())

def crawl(code,out):
    import stock_feed as feed
    from feed_session import sync_playwright,Client,wait_for_login,open_stock
    checkpoint=out/'report.json'
    state=json.loads(checkpoint.read_text('utf8')) if checkpoint.exists() else dict(symbol=code,threads={})
    if state['symbol']!=code:raise ValueError('断点标的错误')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=False)
        try:
            context=browser.new_context()
            wait_for_login(context,600)
            tab=context.new_page()
            if 'list_folder' not in state:
                now=datetime.now(CN)
                folder=out/('list_'+now.strftime('%H%M%S%f'))
                args=SimpleNamespace(page=1,pages=sys.maxsize,count=20,login=True)
                feed.collect(tab,code,args,folder,None,now)
                state['list_folder']=folder.name
                save_report(out,state)
            else:open_stock(tab,code)
            posts=[post(x) for x in read(out/state['list_folder']/(code+'.jsonl'))]
            state.update(posts=len(posts),stop='正在读取回复')
            rows=expand(Client(tab),posts,out,state)
            state.update(stop='已遍历可见列表与回复游标',messages=len(rows))
            save_report(out,state)
            return rows
        except Exception as exc:
            state.update(stop='中断 '+type(exc).__name__)
            save_report(out,state)
            raise
        finally:browser.close()

def main():
    from stock_feed import stock
    from summary_v3 import render
    parser=argparse.ArgumentParser()
    parser.add_argument('symbol',nargs='?',type=stock)
    parser.add_argument('--input',type=Path,help='重新分析本地 JSONL')
    parser.add_argument('--resume',type=Path,help='已有采集目录')
    parser.add_argument('--offline',action='store_true',help='仅使用本地消息、标签和行情')
    args=parser.parse_args()
    code=args.symbol or stock(input('股票或板块代码：'))
    if args.input and args.resume:parser.error('输入和恢复不能同时使用')
    if args.offline and not (args.input or args.resume):parser.error('离线模式需要本地数据')
    out=args.resume or Path('runs')/(code+'_'+datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f'))
    if not args.resume:out.mkdir(parents=True)
    print('输出目录',out)
    file=out/'messages.jsonl'
    if args.input or file.exists():
        rows={}
        for r in read(args.input or file):
            if r['symbol']!=code:continue
            x=r if 'message_id' in r else post(r)
            rows[uid(x)]=x
        rows=list(rows.values())
    elif args.offline:parser.error('无可用消息')
    else:rows=crawl(code,out)
    if not rows:raise ValueError('无该标的消息')
    write(file,rows)
    Path('.work').mkdir(exist_ok=True)
    db=connect('.work/sentiment.db')
    try:data=annotate(rows,db,out,infer=not args.offline)
    finally:db.close()
    folder=Path('market_daily')
    if not args.offline:
        days=[date.fromisoformat(r['published_at'][:10]) for r in rows]
        try:prices.download([code],min(days),max(days),folder)
        except (ValueError,EOFError) as e:print('行情缺失',e)
    render(data,out,folder)

if __name__=='__main__':main()

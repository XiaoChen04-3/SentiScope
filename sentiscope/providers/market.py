"""Fetch only selected daily series from Tushare via HTTPS, without credentials on disk."""
import argparse
import csv
import getpass
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
import requests
from sentiscope.messages import CN, cn_datetime, cn_day, read, write

FIELDS='ts_code,trade_date,open,high,low,close,pre_close,pct_chg'
URL='https://api.tushare.pro'

def series(code):
    if code=='BK0088':
        return 'index_daily','399997.SZ','中证白酒指数（板块代理）'
    if re.fullmatch(r'(SH|SZ|BJ)\d{6}',code):
        return 'daily',code[2:]+'.'+code[:2],'个股'
    raise ValueError('无行情映射 '+code)

def fetch(code,start,end,cache,token):
    api,ts,kind=series(code)
    params=dict(ts_code=ts,start_date=start.strftime('%Y%m%d'),end_date=end.strftime('%Y%m%d'))
    res=requests.post(URL,json=dict(api_name=api,token=token,params=params,fields=FIELDS),
                      timeout=(10,35),allow_redirects=False)
    if res.status_code!=200:raise RuntimeError(f'HTTP {res.status_code}')
    obj=res.json()
    if obj.get('code')!=0:
        msg=str(obj.get('msg',''))
        hint=next((w for w in ('权限','积分','频率','每分钟','每小时','每天','token','Token') if w in msg),'请求失败')
        raise RuntimeError(f"{api} code={obj.get('code')} {hint}")
    data=obj['data']
    if not set(FIELDS.split(','))<=set(data['fields']):raise ValueError('缺少日线字段')
    rows=[]
    seen=set()
    for values in data['items']:
        item=dict(zip(data['fields'],values))
        day=datetime.strptime(item['trade_date'],'%Y%m%d').date()
        if item['ts_code']!=ts or not start<=day<=end or day in seen:
            raise ValueError('行情代码、日期或唯一性校验失败')
        seen.add(day)
        rows.append(dict(target=code,market=kind,api=api,date=day.isoformat(),
                         fetched_at=datetime.now(CN).isoformat(),**item))
    if not rows:raise ValueError('未返回日线')
    rows.sort(key=lambda r:r['date'])
    write(cache,rows)
    return rows

def covered(folder,code,start,end):
    for f in folder.glob(code+'_*.jsonl'):
        try:
            _,a,b=f.stem.split('_')
            if date.fromisoformat(a)<=start<=end<=date.fromisoformat(b):
                rows=list(read(f))
                if rows and (end<datetime.now(CN).date() or rows[-1]['date']>=end.isoformat()):
                    return f
        except ValueError:
            continue

def download(codes,start,end,folder,refresh=False):
    if not 0<=(end-start).days<=3650:raise ValueError('日期范围须在十年内')
    folder.mkdir(exist_ok=True,parents=True)
    token=None
    last=0
    failed=False
    for code in dict.fromkeys(codes):
        api,ts,_=series(code)
        cache=folder/f'{code}_{start}_{end}.jsonl'
        hit=None if refresh else covered(folder,code,start,end)
        if hit:
            print(code,'使用缓存',hit)
            continue
        if token is None:
            token=(os.getenv('TUSHARE_TOKEN') or getpass.getpass('Tushare token (hidden): ')).strip()
            if not token: raise ValueError('缺少 TUSHARE_TOKEN')
        time.sleep(max(0,3-(time.monotonic()-last)))
        try:
            rows=fetch(code,start,end,cache,token)
            print(ts,api,len(rows),rows[0]['date'],rows[-1]['date'],flush=True)
        except (requests.RequestException,ValueError,RuntimeError) as err:
            failed=True
            reason=str(err) if isinstance(err,RuntimeError) else type(err).__name__
            print(ts,reason,flush=True)
            if any(w in reason for w in ('429','频率','每分钟','每天','每小时','token','Token')):break
        last=time.monotonic()
    return failed

def join_daily(out,folder,cutoff):
    cutoff=cn_datetime(cutoff)
    with (out/'by_day.csv').open(encoding='utf-8-sig',newline='') as f:
        days=[r for r in csv.DictReader(f) if r['horizon']=='stance']
    index={}
    for code in {r['target'] for r in days}:
        for file in sorted(folder.glob(code+'_*.jsonl')):
            for r in read(file):
                k=(code,r['date'])
                if k not in index or r['fetched_at']>index[k]['fetched_at']:index[k]=r
    rows=[]
    for d in days:
        code,day=d['target'],d['day']
        try:api,ts,kind=series(code)
        except ValueError:api,ts,kind='','','未配置'
        p=index.get((code,day))
        date_cn=cn_day(day)
        status='有日线'
        if date_cn>cutoff.date() or (date_cn==cutoff.date() and cutoff.hour<18):
            p=None
            status='当日未结束'
        elif not p:
            status='周末' if date_cn.weekday()>=5 else '未取得日线'
        if p and (p['ts_code']!=ts or p['target']!=code):raise ValueError('行情代码不匹配')
        row={k:d[k] for k in ['target','day','total','n','known','S']}
        row.update(ts_code=ts,market=kind,api=api,status=status)
        for k in ['open','high','low','close','pre_close','pct_chg','fetched_at']:
            row[k]=p.get(k) if p else None
        rows.append(row)
    return rows

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('codes',nargs='+',type=str.upper)
    p.add_argument('--start',type=date.fromisoformat,required=True)
    p.add_argument('--end',type=date.fromisoformat,required=True)
    p.add_argument('--refresh',action='store_true')
    args=p.parse_args()
    raise SystemExit(int(download(args.codes,args.start,args.end,Path('market_daily'),args.refresh)))

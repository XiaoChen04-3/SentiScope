"""Local desktop workflows. Edge runs in a dedicated user profile."""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from sentiscope.analysis.sentiment import annotate, connect, post
from sentiscope.collection import feed
from sentiscope.collection.session import BASE, wait_for_login, logged_in, sync_playwright
from sentiscope.collection.xueqiu import stock
from sentiscope.messages import CN, read, write
from sentiscope.providers.instruments import resolve
from sentiscope.providers.settings import Provider, select
from sentiscope.reporting.report import render
from sentiscope.discussion import execute, freeze

HOME = Path(os.environ.get('LOCALAPPDATA', Path.home()))/'SentiScope'
BUTTON = """() => {
 if (document.getElementById('sentiscope-panel') || !document.body) return;
 const btn=document.createElement('button');
 btn.id='sentiscope-panel';
 btn.textContent='◈  SentiScope · 分析';
 btn.style.cssText='position:fixed;right:22px;bottom:85px;border-radius:28px;background:#10594d;color:white;font:bold 14px system-ui;z-index:2147483646;cursor:pointer;border:1px solid #91e4c8;padding:13px 18px;box-shadow:0 6px 20px #142a3444';
 btn.onclick=e=>{if(e.isTrusted)btn.dataset.selected=location.pathname};
 document.body.appendChild(btn);
}"""


def symbol_url(url):
    loc = urlsplit(url)
    if loc.scheme == 'https' and loc.hostname in ('xueqiu.com','www.xueqiu.com'):
        match = re.fullmatch(r'/S/((?:SH|SZ|BJ)\d{6}|BK\d{4})/?',loc.path,re.I)
        if match:
            return match[1].upper()


def save_config(provider, secret, market, home=HOME):
    import win32crypt
    value = json.dumps([provider.base,provider.model,secret,market]).encode()
    blob = win32crypt.CryptProtectData(value,'SentiScope',None,None,None,1)
    temp = home/'settings.tmp'
    temp.write_bytes(blob)
    temp.replace(home/'settings.dat')


def config(home=HOME):
    import win32crypt
    file = home/'settings.dat'
    if file.exists():
        base,model,key,market = json.loads(win32crypt.CryptUnprotectData(
            file.read_bytes(),None,None,None,1)[1])
        return Provider(base,model),key,market


def edge(pw):
    return pw.chromium.launch_persistent_context(str(HOME/'Edge'),channel='msedge',
                                                 headless=False,no_viewport=True)


def browse():
    from playwright.sync_api import Error
    with sync_playwright() as pw:
        ctx=edge(pw)
        try:
            page=ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(BASE,wait_until='domcontentloaded')
            while ctx.pages:
                for tab in ctx.pages:
                    try:
                        code=symbol_url(tab.url)
                        if not code:
                            continue
                        tab.evaluate(BUTTON)
                        path=tab.evaluate("document.getElementById('sentiscope-panel')?.dataset.selected")
                        if path and path==urlsplit(tab.url).path and symbol_url(tab.url)==code:
                            return code
                    except Error:
                        continue
                ctx.pages[0].wait_for_timeout(500)
        except Error:
            if ctx.pages:
                raise
        finally:
            ctx.close()


def collect(code,out,threads=False):
    from sentiscope.collection.crawler import expand
    from sentiscope.collection.session import Client
    with sync_playwright() as pw:
        ctx=edge(pw)
        try:
            if not logged_in(ctx):
                wait_for_login(ctx,600)
            tab=ctx.new_page()
            args=SimpleNamespace(page=1,pages=sys.maxsize,count=20,login=True)
            folder=out/'list'
            feed.collect(tab,code,args,folder,None,datetime.now(CN))
            rows=[post(x) for x in read(folder/(code+'.jsonl'))]
            if threads:
                rows=expand(Client(tab),rows,out,dict(symbol=code,threads={},list_folder='list'))
            return rows
        finally:
            ctx.close()


def analyze(code,settings,mode,threads,notify,resume=None):
    from sentiscope.providers.market import fetch
    provider,key,token=settings
    notify('验证模型服务')
    select(provider.models(key),provider.model)
    out=resume or HOME/'runs'/(code+'_'+datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(exist_ok=True,parents=True)
    if resume:
        rows=list(read(out/'messages.jsonl'))
    else:
        notify('正在打开专用 Edge，首次使用请登录雪球')
        rows=collect(code,out,threads)
    if not rows or any(r['symbol']!=code for r in rows):
        raise ValueError('没有匹配的发言')
    name=resolve(code,rows,online=True)
    for r in rows:
        r['symbol_name']=name
    if not resume:
        write(out/'messages.jsonl',rows)
    notify(f'正在标注 {name} · {len(rows)} 条发言')
    db=connect(HOME/'labels.db')
    try:
        data=annotate(rows,db,out,provider=provider,key=key)
    finally:
        db.close()
    market=HOME/'market'
    market.mkdir(exist_ok=True)
    if token:
        dates=[datetime.fromisoformat(x['published_at']).date() for x in rows]
        try:
            notify('同步行情')
            fetch(code,min(dates),max(dates),market/(code+'_'+out.name+'.jsonl'),token)
        except (ValueError,RuntimeError,OSError):
            notify('行情暂不可用，继续生成报告')
    report=render(data,out,market)
    if mode!='off':
        notify('正在复核证据与研究结论')
        execute(out,freeze(out),provider,key,mode=mode)
    return report

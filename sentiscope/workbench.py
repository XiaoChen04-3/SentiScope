"""Local desktop workflows. Edge runs in a dedicated user profile."""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from sentiscope.analysis.sentiment import post
from sentiscope.analysis.workflow import analyze_target, fork_run
from sentiscope.collection import feed
from sentiscope.collection.session import BASE, wait_for_login, logged_in, sync_playwright
from sentiscope.messages import CN, cn_range, read
from sentiscope.providers.settings import Provider, select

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


def save_config(provider, secret, market, home=None):
    home = home or HOME
    import win32crypt
    value = json.dumps([provider.base,provider.model,secret,market]).encode()
    blob = win32crypt.CryptProtectData(value,'SentiScope',None,None,None,1)
    temp = home/'settings.tmp'
    temp.write_bytes(blob)
    temp.replace(home/'settings.dat')


def config(home=None):
    home = home or HOME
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


def collect(code, out, threads='off', store_db=None, limit=None):
    from sentiscope.collection.crawler import _normalize_threads_mode, expand
    from sentiscope.collection.session import Client
    from sentiscope.storage import db_file, load_collection_rows, upsert_canonical_messages
    mode = _normalize_threads_mode(threads)
    store = Path(store_db) if store_db is not None else (HOME / 'labels.db')
    with sync_playwright() as pw:
        ctx=edge(pw)
        try:
            if not logged_in(ctx):
                wait_for_login(ctx,600)
            tab=ctx.new_page()
            args=SimpleNamespace(page=1,pages=sys.maxsize,count=20,limit=limit,login=True)
            folder=out/'list'
            feed.collect(tab,code,args,folder)
            feed.collect_xueqiu_kline(tab, code, store_db=store, market_cache_dir=HOME/'market')
            list_db = db_file(folder)
            raw_posts = (load_collection_rows(list_db, symbol=code, kind='post')
                         if list_db.exists() else list(read(folder/(code+'.jsonl'))))
            rows=[post(x) for x in raw_posts]
            if rows:
                upsert_canonical_messages(store, rows)
            if mode != 'off':
                rows=expand(Client(tab),rows,out,dict(symbol=code,threads={},list_folder='list'),
                            threads_mode=mode,store_db=store)
            return rows
        finally:
            ctx.close()


def analyze(code,settings,mode,threads,notify,resume=None,refresh=False,enable_news=True):
    from sentiscope.providers.market import fetch, load_market
    from sentiscope.storage import load_canonical_messages
    provider,key,token=settings
    notify('验证模型服务')
    select(provider.models(key),provider.model)
    study_mode={'仅统计':'off','仅联合数据':'facts','联合研究（按需审查）':'auto',
                '单次研究':'single','独立复核':'independent','debate':'independent'}.get(mode,mode)
    out=fork_run(resume) if resume else HOME/'runs'/(code+'_'+datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(exist_ok=True,parents=True)
    db_path = HOME / 'labels.db'
    include_replies = (
        str(threads).strip().lower() not in ('off', 'false', 'none', '')
        if isinstance(threads, str) else bool(threads)
    )
    if resume:
        rows=list(read(resume/'messages.jsonl'))
    else:
        cached_rows = [] if refresh else load_canonical_messages(db_path, symbol=code)
        if cached_rows:
            notify(f'本地数据库已存在 {len(cached_rows)} 条数据，跳过爬虫直接分析')
            rows = cached_rows
        else:
            notify('正在打开专用 Edge，首次使用请登录雪球')
            rows=collect(code,out,threads)
    if not include_replies:
        rows = [r for r in rows if r.get('message_type', 'post') == 'post']
    def market_policy(code, rows, out, market):
        if study_mode!='off':
            notify('读取行情与交易日历')
            return load_market(code,*cn_range(rows),cache=market,token=token,
                               offline=False)
        market.mkdir(exist_ok=True, parents=True)
        if not token:
            return
        try:
            notify('同步行情')
            fetch(code,*cn_range(rows),market/(code+'_'+out.name+'.jsonl'),token)
        except (ValueError,RuntimeError,OSError):
            notify('行情暂不可用，继续生成报告')
    return analyze_target(code, rows, out, HOME/'labels.db', HOME/'market',
        provider=provider, key=key, label_source=(resume/'labels.jsonl') if resume else None, prices=market_policy,
        review=None,study_mode=study_mode,notify=notify,enable_news=enable_news,news_token=token)

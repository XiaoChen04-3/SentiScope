"""雪球个股页讨论流。只读取 status.json，不调用文章评论接口。"""
import argparse
import hmac
import math
import os
import re
import secrets
import sys
import time
from datetime import datetime
from pathlib import Path
from sentiscope.collection.xueqiu import CST, normalize, stock
from sentiscope.collection.session import Client, Error, sync_playwright, open_stock, wait_for_login, logged_in
from sentiscope.collection.output import append_rows, save_report

ENDPOINT = "/query/v1/symbol/search/status.json"
KLINE_ENDPOINT = "https://stock.xueqiu.com/v5/stock/chart/kline.json"


def _kline_mapping(code):
    code = str(code).upper()
    if code == 'BK0088':
        return 'SZ399997', '399997.SZ', 'index_daily', '中证白酒指数（板块代理）'
    if re.fullmatch(r'(SH|SZ|BJ)\d{6}', code):
        return code, code[2:] + '.' + code[:2], 'daily', '个股'
    return None, None, None, None


def _finite_num(value):
    if value in (None, ''):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def parse_xueqiu_kline(code, payload):
    """Parse Xueqiu daily kline JSON into normalized SentiScope market bar rows."""
    xq_sym, ts_code, api, kind = _kline_mapping(code)
    if not xq_sym:
        return []
    data = payload.get('data') if isinstance(payload, dict) else None
    cols = data.get('column') if isinstance(data, dict) else None
    items = data.get('item') if isinstance(data, dict) else None
    if not isinstance(cols, list) or not isinstance(items, list):
        return []
    now = datetime.now(CST).isoformat()
    rows = []
    prev_close = None
    for values in items:
        if not isinstance(values, list) or len(values) != len(cols):
            continue
        rec = dict(zip(cols, values))
        ts_ms = rec.get('timestamp')
        o = _finite_num(rec.get('open'))
        h = _finite_num(rec.get('high'))
        l = _finite_num(rec.get('low'))
        c = _finite_num(rec.get('close'))
        pct = _finite_num(rec.get('percent'))
        chg = _finite_num(rec.get('chg'))
        if ts_ms is None or None in (o, h, l, c):
            continue
        day_iso = datetime.fromtimestamp(float(ts_ms) / 1000.0, CST).date().isoformat()
        pre = (c - chg) if chg is not None else prev_close
        if pre is None and pct is not None and (1.0 + pct / 100.0) > 0:
            pre = c / (1.0 + pct / 100.0)
        if pre is None:
            pre = o
        if pct is None and pre and pre > 0:
            pct = round(100.0 * (c / pre - 1.0), 6)
        prev_close = c
        if pct is None:
            continue
        rows.append(dict(
            target=code,
            market=kind,
            api=api,
            date=day_iso,
            fetched_at=now,
            version='xueqiu-kline-v1',
            ts_code=ts_code,
            trade_date=day_iso.replace('-', ''),
            open=o,
            high=h,
            low=l,
            close=c,
            pre_close=round(pre, 6),
            pct_chg=pct,
            vol=_finite_num(rec.get('volume')),
            amount=_finite_num(rec.get('amount')),
            turnover_rate=_finite_num(rec.get('turnoverrate')),
        ))
    rows.sort(key=lambda r: r['date'])
    return rows


def collect_xueqiu_kline(tab, code, *, days=260, store_db=None, market_cache_dir=None):
    """Best-effort crawl of daily OHLC + volume + turnover via logged-in Xueqiu session."""
    xq_sym, _, _, _ = _kline_mapping(code)
    if not xq_sym:
        return []
    try:
        resp = tab.context.request.get(
            KLINE_ENDPOINT,
            params=dict(
                symbol=xq_sym,
                begin=int(time.time() * 1000),
                period='day',
                type='before',
                count=-int(days),
                indicator='kline',
            ),
            headers={'Referer': f'https://xueqiu.com/S/{code}'},
            timeout=15000,
        )
        if not resp or resp.status != 200:
            return []
        payload = resp.json()
        rows = parse_xueqiu_kline(code, payload)
        if rows:
            from sentiscope.storage import save_market_bars_cache
            if store_db is not None:
                save_market_bars_cache(store_db, 'xueqiu', rows)
            if market_cache_dir is not None:
                save_market_bars_cache(Path(market_cache_dir) / 'market_cache.db', 'xueqiu', rows)
        return rows
    except Exception:
        return []


def profile(user):
    """Keep public counters and the official-account marker, never a full biography."""
    fans = user.get('followers_count')
    verified = user.get('verified')
    description = user.get('verified_description')
    marker = None
    if verified is True and isinstance(description, str):
        description = re.sub(r'\s+', '', description)
        if not re.search(r'(?:非|不是|不属于|并非).*官方', description):
            marker = re.search(r'官方[账帐]号|官方发布', description)
    return dict(followers_count=fans if type(fans) is int and fans >= 0 else None,
                verified=verified if type(verified) is bool else None,
                verified_type=user.get('verified_type'),
                official_marker=marker.group() if marker else None)


def query(code, n, count):
    return dict(count=count, comment=0, symbol=code, hl=0, source="all",
                sort="time", page=n, q="", type=11)


def validate(data, code, n):
    if (data.get("key") != code or str(data.get("page")) != str(n)
            or not isinstance(data.get("list"), list)):
        raise ValueError(f"请求 {code} 第 {n} 页，响应 key={data.get('key')!r}、"
                         f"page={data.get('page')}，无法确认有效结果。请检查登录状态和权限。")
    if not data["list"]:
        raise ValueError(f"第 {n} 页为空，无法确认是否已到底")


def collect(tab, code, args, folder):
    url = "https://www.xueqiu.com/S/" + code
    limit = getattr(args, "limit", None)
    report = dict(symbol=code, source=url, params=query(code,args.page,args.count),
                  requested_pages=args.pages, limit=limit, pages=[], exported=0, stop="运行中")
    seen = set()
    # Without a configured shared secret, aliases are valid only inside this collection.
    salt = (os.environ.get("EFUNDS_AUTHOR_KEY") or secrets.token_hex(32)).encode()
    folder.mkdir(parents=True, exist_ok=False)
    print("输出目录",folder,flush=True)

    def save():
        save_report(folder,report)

    try:
        name = open_stock(tab,code)
        report["symbol_name"] = name if isinstance(name,str) else None
        client = Client(tab)
        for n in range(args.page,args.page+args.pages):
            report["last_requested_page"] = n
            if args.login and not logged_in(tab.context):
                raise ValueError(f"登录标志已失效，第 {n} 页尚未采集，请重新登录")
            data = client.get(ENDPOINT,query(code,n,args.count))
            validate(data,code,n)
            observed = datetime.now(CST).isoformat(timespec="seconds")
            rows,dates = [],[]
            old = len(seen)
            for item in data["list"]:
                if not isinstance(item,dict) or not item.get("id") or not item.get("created_at"):
                    raise ValueError(f"第 {n} 页存在缺少帖子 ID 或发帖时间的记录")
                row = normalize(code,item)
                row.pop("nickname",None)
                user = item.get('user') or {}
                uid = user.get('id') or item.get('user_id')
                author = None
                if re.fullmatch(r'[1-9][0-9]*', str(uid)):
                    author = hmac.new(salt, f'xueqiu:{uid}'.encode(), 'sha256').hexdigest()
                row.update(profile(user))
                linked=item.get("retweet_status_id")
                row.update(schema_version=2,source="xueqiu",kind="post",author_key=author,
                           linked_post_id=str(linked) if linked and str(linked)!="0" else None,
                           post_form="repost" if linked and str(linked)!="0" else "unknown",
                           edited_at_raw=item.get("edited_at"),fav_count=item.get("fav_count"))
                t = datetime.fromisoformat(row["time_cn"])
                dates.append(t)
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                row.update(symbol_name=report["symbol_name"],page=n,observed_at=observed,truncated=item.get("truncated"),
                           text_source="text" if item.get("text") else "description" if item.get("description") else None)
                rows.append(row)
            if len(seen)==old:
                raise ValueError(f"第 {n} 页全部重复，停止采集")
            if limit and report["exported"] + len(rows) > limit:
                rows = rows[:limit - report["exported"]]
            page_info = dict(page=n, received=len(dates), new=len(seen)-old,
                             kept=len(rows), oldest=min(dates).isoformat(),
                             newest=max(dates).isoformat(), maxPage=data.get("maxPage"))
            append_rows(folder, code, rows, page_info=page_info)
            report["exported"] += len(rows)
            report["pages"].append(page_info)
            save()
            print(f"{code} 第 {n} 页，返回 {len(dates)} 条，保留 {len(rows)} 条，累计 {report['exported']} 条",flush=True)
            if limit and report["exported"] >= limit:
                report["stop"]=f"已采集 {limit} 条，停止翻页"
                break
            if data.get("maxPage") and n>=int(data["maxPage"]):
                report["stop"]="到达接口报告的页数上限"
                break
        else:
            report["stop"]="到达指定请求页数"
    except (ValueError,Error,KeyboardInterrupt,EOFError) as exc:
        report["stop"]=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
        raise ValueError("采集停止，已保存之前的有效页。"+report["stop"]) from exc
    finally:
        save()
    print(report["stop"])


def run(context,args):
    if args.login:
        wait_for_login(context,args.login_timeout)
    now=datetime.now(CST)
    tab=context.new_page()
    for code in dict.fromkeys(args.stock):
        folder=args.out.resolve()/f"{code}_{now:%Y%m%d_%H%M%S_%f}"
        collect(tab,code,args,folder)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock",type=stock,nargs="+",help="一个或多个股票代码或雪球个股网址")
    parser.add_argument("--page",type=int,default=1,help="起始页")
    parser.add_argument("--pages",type=int,default=sys.maxsize,help="最多连续读取几页")
    parser.add_argument("--count",type=int,default=20,help="每页条数")
    parser.add_argument("--limit",type=int,default=1000,help="最多采集条数（0 表示不限）")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--login",action="store_true",default=True,help="等待登录后自动采集（默认）")
    mode.add_argument("--guest",dest="login",action="store_false",help="匿名测试，不等待登录")
    parser.add_argument("--login-timeout",type=int,default=600,help="登录等待秒数")
    parser.add_argument("--out",type=Path,default=Path("stock_feed_data"))
    args=parser.parse_args()
    if min(args.page,args.pages,args.count,args.login_timeout)<1 or args.limit<0:
        parser.error("页码、页数、条数、超时须为正数，采集上限不能为负数")
    if args.limit == 0:
        args.limit = None
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="msedge",headless=False)
            try:
                run(browser.new_context(),args)
            finally:
                browser.close()
    except (Error,ValueError) as exc:
        sys.exit(str(exc) if isinstance(exc,ValueError) else "浏览器操作失败，请检查 Edge 和连接。")


if __name__=="__main__":
    main()

"""雪球个股页讨论流。只读取 status.json，不调用文章评论接口。"""
import argparse
import hmac
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from sentiscope.collection.xueqiu import CST, normalize, stock
from sentiscope.collection.session import Client, Error, sync_playwright, open_stock, wait_for_login, logged_in
from sentiscope.collection.output import append_rows, save_report

ENDPOINT = "/query/v1/symbol/search/status.json"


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


def collect(tab, code, args, folder, start, end):
    url = "https://www.xueqiu.com/S/" + code
    report = dict(symbol=code, source=url, params=query(code,args.page,args.count),
                  start=start.isoformat() if start else None, end_exclusive=end.isoformat(),
                  requested_pages=args.pages, pages=[], exported=0, stop="运行中")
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
                if (start and t < start) or t >= end:
                    continue
                row.update(symbol_name=report["symbol_name"],page=n,observed_at=observed,truncated=item.get("truncated"),
                           text_source="text" if item.get("text") else "description" if item.get("description") else None)
                rows.append(row)
            if len(seen)==old:
                raise ValueError(f"第 {n} 页全部重复，停止采集")
            append_rows(folder,code,rows)
            report["exported"] += len(rows)
            report["pages"].append(dict(page=n, received=len(dates), new=len(seen)-old,
                                        kept=len(rows),oldest=min(dates).isoformat(),
                                        newest=max(dates).isoformat(),maxPage=data.get("maxPage")))
            save()
            print(f"{code} 第 {n} 页，返回 {len(dates)} 条，保留 {len(rows)} 条，累计 {report['exported']} 条",flush=True)
            if start and max(dates)<start:
                report["stop"]="整页早于时间窗口，按时间排序停止"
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


def window(args, now):
    midnight=now.replace(hour=0,minute=0,second=0,microsecond=0)
    def day(d):
        return datetime.combine(d,datetime.min.time(),tzinfo=CST)
    end=midnight if args.days else day(args.end)+timedelta(days=1) if args.end else now
    start=end-timedelta(days=args.days) if args.days else day(args.start) if args.start else None
    if start and start>=end:
        raise ValueError("请检查起止日期")
    return start,end


def run(context,args):
    if args.login:
        wait_for_login(context,args.login_timeout)
    now=datetime.now(CST)
    start,end=window(args,now)
    tab=context.new_page()
    for code in dict.fromkeys(args.stock):
        folder=args.out.resolve()/f"{code}_{now:%Y%m%d_%H%M%S_%f}"
        collect(tab,code,args,folder,start,end)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock",type=stock,nargs="+",help="一个或多个股票代码或雪球个股网址")
    parser.add_argument("--page",type=int,default=1,help="起始页")
    parser.add_argument("--pages",type=int,default=1,help="最多连续读取几页")
    parser.add_argument("--count",type=int,default=10,help="每页条数")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--login",action="store_true",default=True,help="等待登录后自动采集（默认）")
    mode.add_argument("--guest",dest="login",action="store_false",help="匿名测试，不等待登录")
    parser.add_argument("--login-timeout",type=int,default=600,help="登录等待秒数")
    parser.add_argument("--days",type=int,help="最近 N 个已结束的北京时间自然日")
    parser.add_argument("--start",type=date.fromisoformat,help="开始日期 YYYY-MM-DD，含")
    parser.add_argument("--end",type=date.fromisoformat,help="截至日期 YYYY-MM-DD，含")
    parser.add_argument("--out",type=Path,default=Path("stock_feed_data"))
    args=parser.parse_args()
    if min(args.page,args.pages,args.count,args.login_timeout)<1 or (args.days is not None and args.days<1):
        parser.error("页码、页数、条数、天数都须为正数")
    if args.days and (args.start or args.end):
        parser.error("--days 与 --start/--end 不能同时使用")
    try:
        window(args,datetime.now(CST))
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

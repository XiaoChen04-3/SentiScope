"""python xueqiu.py SH600009 SZ000001 --pages 2 --cookie"""
import argparse
import csv
import getpass
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

import requests

BASE = "https://www.xueqiu.com"
API = BASE + "/query/v1/symbol/search/status.json"
CST = timezone(timedelta(hours=8))


class Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")
        elif tag == "img":
            self.parts.append(dict(attrs).get("alt") or "")

    def handle_endtag(self, tag):
        if tag in ("p", "div"):
            self.parts.append("\n")


def clean(value):
    parser = Body()
    parser.feed(value or "")
    parser.close()
    return "".join(parser.parts).strip()


def symbol(value):
    value = value.strip().upper()
    if re.fullmatch(r"[60153]\d{5}", value):
        value = ("SH" if value.startswith(("6","5")) else "SZ") + value
    if not re.fullmatch(r"(SH|SZ|BJ)\d{6}", value):
        raise argparse.ArgumentTypeError("请输入带市场前缀的代码，如 SH600009、SZ000001、BJ920001")
    return value


def fetch(session, code, page, count):
    params = dict(count=count, comment=0, symbol=code, hl=0, source="all",
                  sort="time", q="", type=11)
    if page > 1:
        params["page"] = page
    if not isinstance(session, requests.Session):
        response = session.goto(API + "?" + urlencode(params), wait_until="domcontentloaded", timeout=30000)
        if not response or not response.url.startswith(API + "?"):
            raise RuntimeError("接口发生跳转，已停止。需要登录时请用 --login")
        return decode(code, response.status, response.headers.get("content-type", ""),
                      response.body() if response.status == 200 else b"")
    response = session.get(API, params=params, timeout=(8, 20),
                           headers={"Referer": BASE + "/S/" + code},
                           allow_redirects=False)
    return decode(code, response.status_code, response.headers.get('Content-Type', ''), response.content)


def decode(code, status, content_type, content):
    info = f"HTTP {status} {content_type}"
    if status == 567:
        raise RuntimeError(info + "，雪球安全策略拦截，已停止。请等待限制解除，勿连续重试")
    if status != 200:
        raise RuntimeError(info + "，已停止请求，请检查登录状态或访问限制")
    try:
        data = json.loads(content)
    except ValueError:
        raise RuntimeError(info + "，响应不是 JSON，请检查登录状态或访问限制") from None
    if not isinstance(data, dict) or not isinstance(data.get("list"), list) or data.get("error_code"):
        raise RuntimeError(info + "，接口未返回有效 list，请检查登录状态和参数")
    if data.get("key") and data["key"] != code:
        raise RuntimeError("响应股票代码与请求不一致")
    return data


def stock(value):
    m = re.fullmatch(r"https://(?:www\.)?xueqiu\.com/S/([a-zA-Z0-9]+)/?", value.strip(), re.I)
    code = (m[1] if m else value).strip().upper()
    return code if re.fullmatch(r"BK[0-9]{4}",code) else symbol(code)


def normalize(code, item):
    stamp = item.get("created_at")
    path = item.get("target") or ""
    return dict(symbol=code, id=str(item["id"]), created_at=stamp,
                time_cn=datetime.fromtimestamp(stamp / 1000, CST).isoformat() if stamp else "",
                nickname=(item.get("user") or {}).get("screen_name"),
                title=clean(item.get("title")), text=clean(item.get("text") or item.get("description")),
                like_count=item.get("like_count"), reply_count=item.get("reply_count"),
                retweet_count=item.get("retweet_count"),
                url="https://xueqiu.com" + path if re.fullmatch(r"/\d+/\d+", path) else "")


def safe_csv(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def crawl(session, codes, pages, count, folder, delay):
    first = True
    for code in dict.fromkeys(codes):
        seen = set()
        for page in range(1, pages + 1):
            if not first:
                time.sleep(delay)
            first = False
            data = fetch(session, code, page, count)
            rows = []
            for item in data["list"]:
                if not isinstance(item, dict) or not item.get("id"):
                    raise RuntimeError("帖子缺少 ID，已停止")
                key = str(item["id"])
                if key not in seen:
                    rows.append(normalize(code, item))
                    seen.add(key)
            print(f"{code} 第{page}页，返回 {len(data['list'])}，新增 {len(rows)}，累计 {len(seen)}", flush=True)
            if not rows:
                if data["list"]:
                    print("整页重复，page 参数可能无效，停止该股票翻页")
                break
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / f"{code}.jsonl").open("a", encoding="utf-8") as jf, \
                 (folder / f"{code}.csv").open("a", encoding="utf-8-sig", newline="") as cf:
                out = csv.writer(cf)
                if cf.tell() == 0:
                    out.writerow(rows[0].keys())
                for row in rows:
                    jf.write(json.dumps(row, ensure_ascii=False) + "\n")
                    out.writerow(map(safe_csv, row.values()))


def parse_cookie(raw):
    value = re.sub(r"^cookie:[ \t]*", "", raw.strip(), flags=re.I)
    if not value.isascii() or not value.isprintable() or not all(
        re.fullmatch(r"[!#$%&'*+.^_~|a-zA-Z0-9-]+=[^;]*", pair.strip())
        for pair in value.split(";")
    ):
        raise ValueError("请复制请求标头中 Cookie 一行的完整值")
    return value


def browser_crawl(args, folder):
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        sys.exit("请用 py -3.11 -m sentiscope.collection.xueqiu 运行，或在当前环境安装 playwright")
    profile = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "efunds" / "xueqiu-edge"
    try:
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(str(profile), channel="msedge", headless=False)
            try:
                tab = ctx.pages[0] if ctx.pages else ctx.new_page()
                if args.login:
                    tab.goto(BASE, wait_until="domcontentloaded")
                    input("在新开的独立 Edge 窗口完成雪球登录，保留窗口并在此按回车继续：")
                crawl(tab, args.symbols, args.pages, args.count, folder, args.delay)
            finally:
                ctx.close()
    except Error as exc:
        sys.exit("Edge 运行失败：" + str(exc).splitlines()[0])
    except RuntimeError as exc:
        sys.exit(str(exc))


def main():
    parser = argparse.ArgumentParser(description="按股票代码采集雪球讨论，输出 CSV 和 JSONL")
    parser.add_argument("symbols", nargs="+", type=symbol)
    parser.add_argument("--pages", type=int, default=1, help="每只股票最多请求页数")
    parser.add_argument("--count", type=int, default=10, help="每页请求条数")
    parser.add_argument("--delay", type=float, default=3, help="请求间隔秒数")
    parser.add_argument("--out", type=Path, default=Path("xueqiu_data"))
    parser.add_argument("--cookie", action="store_true", help="在终端隐藏输入 Cookie，仅本次使用")
    parser.add_argument("--browser", action="store_true", help="使用独立 Edge 会话自动采集")
    parser.add_argument("--login", action="store_true", help="先在独立 Edge 登录，再自动采集，包含 --browser")
    args = parser.parse_args()
    if min(args.pages, args.count) < 1 or args.delay < 1:
        parser.error("页数、条数和间隔至少为 1")
    folder = args.out.resolve() / datetime.now(CST).strftime("%Y%m%d_%H%M%S_%f")
    print("输出目录", folder)
    if args.browser or args.login:
        if args.cookie:
            parser.error("浏览器模式不需要 --cookie")
        return browser_crawl(args, folder)
    cookie = os.getenv("XUEQIU_COOKIE", "").strip()
    if args.cookie:
        if not sys.stdin.isatty():
            parser.error("请在交互终端输入 Cookie")
        cookie = getpass.getpass("雪球 Cookie（可含 Cookie: 前缀，输入不显示）: ").strip()
        if not cookie:
            parser.error("Cookie 为空")
    if cookie:
        try:
            cookie = parse_cookie(cookie)
        except ValueError as exc:
            parser.error(str(exc))
    with requests.Session() as session:
        session.headers.update({"Accept": "application/json", "Accept-Language": "zh-CN,zh;q=0.9"})
        if cookie:
            session.headers["Cookie"] = cookie
        try:
            crawl(session, args.symbols, args.pages, args.count, folder, args.delay)
        except requests.RequestException as exc:
            sys.exit(f"请求失败 {type(exc).__name__}，请检查网络连接")
        except RuntimeError as exc:
            sys.exit(str(exc))


if __name__ == "__main__":
    main()

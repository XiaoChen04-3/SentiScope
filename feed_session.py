"""Shared, rate-limited browser transport and Xueqiu login lifecycle."""
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent / ".work" / "xq_lib"))
from playwright.sync_api import sync_playwright, Error

BASE = "https://www.xueqiu.com"


def logged_in(context):
    # Only retain the boolean state, never serialize browser storage.
    return any(c["name"] == "xq_is_login" and c["value"] == "1"
               for c in context.cookies(BASE + "/"))


def wait_for_login(context, seconds):
    page = context.new_page()
    response = page.goto(BASE + "/", wait_until="domcontentloaded")
    if not response or response.status != 200:
        raise ValueError("雪球登录入口不可用，请检查访问权限")
    print(f"请在新开的 Edge 中登录雪球。检测到登录后自动开始，无需按回车。等待 {seconds} 秒。",flush=True)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if logged_in(context):
            print("已检测到登录标志，开始请求个股讨论并核验响应。", flush=True)
            return
        if not context.pages:
            raise ValueError("登录窗口已关闭")
        time.sleep(1)
    raise ValueError("未检测到雪球登录标志，等待超时。未开始采集。")


def open_stock(tab, code):
    response = tab.goto(BASE + "/S/" + code, wait_until="domcontentloaded")
    if not response or response.status != 200:
        raise ValueError(f"股票页面访问失败 HTTP {response.status if response else 'NA'}")
    loc = urlsplit(tab.url)
    if (loc.scheme != "https" or loc.hostname not in {"www.xueqiu.com","xueqiu.com"}
            or loc.path.rstrip("/") != "/S/"+code or code not in tab.title()):
        raise ValueError("未进入目标个股页，请检查访问状态")


class Client:
    def __init__(self, page):
        self.page = page
        self.last = time.monotonic()

    def get(self, path, query, body=None):
        time.sleep(max(0, self.last + 3 - time.monotonic()))
        start = time.monotonic()
        status, obj = self.page.evaluate("""async ([url,form])=>{
          const r=await fetch(url,{method:form?'POST':'GET',credentials:'same-origin',
            body:form?new URLSearchParams(form):undefined,signal:AbortSignal.timeout(20000),
            redirect:'error',headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'}});
          return [r.status,await r.json().catch(()=>null)]
        }""", [path + '?' + urlencode(query), body])
        self.last = time.monotonic()
        print(path, status, round(self.last-start, 2), 's', flush=True)
        if status != 200 or not isinstance(obj, dict) or obj.get('error_code') not in (None,0,'0'):
            code = obj.get('error_code') if isinstance(obj,dict) else 'non-JSON'
            raise ValueError(f'HTTP {status}, code={code}, stopped')
        return obj



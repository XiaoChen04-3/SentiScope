"""Resolve exact exchange-qualified symbols, keeping offline runs network free."""
import argparse
import re
from collections import Counter
import requests

NAME = re.compile(r'[\u3400-\u9fffA-Za-z0-9*.\-+&（）()· \u3000]{1,48}')


def clean(code, value):
    if not isinstance(value, str) or not NAME.fullmatch(value.strip()) or value.strip() == code:
        return None
    value = value.strip()
    return value+'板块' if code.startswith('BK') and not value.endswith('板块') else value


def from_title(code, title):
    if not isinstance(title, str):
        return None
    m = re.match(r'^(.+?)\s*[(（]\s*'+re.escape(code)+r'\s*[)）]', title.strip(), re.I)
    return clean(code, m[1]) if m else None


def lookup(code):
    if not re.fullmatch(r'(SH|SZ|BJ)\d{6}', code):
        return None
    symbol = code.lower()
    try:
        resp = requests.get('https://qt.gtimg.cn/q='+symbol, timeout=(4, 6), allow_redirects=False)
        if resp.status_code == 200:
            fields = resp.content.decode('gb18030').split('~')
            if (len(fields) >= 3 and fields[0].startswith('v_'+symbol+'="')
                    and fields[2] == code[2:] and clean(code, fields[1])):
                return clean(code, fields[1])
    except (requests.RequestException, ValueError):
        pass
    secid = ('1.' if code.startswith('SH') else '0.') + code[2:]
    try:
        resp = requests.get('https://push2.eastmoney.com/api/qt/stock/get',
                            params={'secid': secid, 'fields': 'f57,f58'},
                            timeout=(4, 6), allow_redirects=False)
        data = resp.json().get('data') if resp.status_code == 200 else None
        if isinstance(data, dict) and data.get('f57') == code[2:]:
            return clean(code, data.get('f58'))
    except (requests.RequestException, ValueError, AttributeError):
        pass
    return None


def resolve(code, rows, online=False):
    from sentiscope.messages import TAG
    rows = list(rows)
    saved = Counter(clean(code, r.get('symbol_name')) for r in rows if r.get('symbol') == code)
    saved.pop(None, None)
    if saved:
        return saved.most_common(1)[0][0]
    if online:
        official = lookup(code)
        if official:
            return official
    tags = Counter(name for r in rows for label, symbol in TAG.findall(r.get('text') or '')
                   if code == symbol.upper() and (name := clean(code, label)))
    return tags.most_common(1)[0][0] if tags else code


if __name__ == '__main__':
    from sentiscope.collection.xueqiu import stock
    p = argparse.ArgumentParser()
    p.add_argument('codes', type=stock, nargs='+')
    for symbol in p.parse_args().codes:
        print(symbol, lookup(symbol) or '未找到，请使用雪球采集页标题')

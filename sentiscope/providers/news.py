"""Bounded public news search. Never pass credentials to public search or model tools."""
from datetime import datetime
from html import unescape
import json
import re
from threading import Lock

import requests

from sentiscope.messages import CN, cn_datetime, redact
from sentiscope.providers.market import request_table


def _clean(value):
    return redact(unescape(re.sub(r'<[^>]*>', '', str(value or '')))).strip()


def _eastmoney(keyword):
    # Public article search, following AKShare stock_news_em field conventions.
    kind = 'cmsArticleWebOld'
    query = dict(uid='', keyword=keyword, type=[kind], client='web', clientType='web',
                 clientVersion='curr', param={kind: dict(searchScope='default', sort='time',
                 pageIndex=1, pageSize=100, preTag='<em>', postTag='</em>')})
    response = requests.get('https://search-api-web.eastmoney.com/search/jsonp',
                            params=dict(cb='newsResults', param=json.dumps(query, ensure_ascii=False)),
                            headers={'Referer': 'https://so.eastmoney.com/'},
                            timeout=(5, 12), allow_redirects=False)
    response.raise_for_status()
    raw = response.content.decode('utf-8-sig').strip().rstrip(';')
    if raw.startswith('newsResults(') and raw.endswith(')'):
        raw = raw[len('newsResults('):-1]
    articles = json.loads(raw)['result'][kind]
    if not isinstance(articles, list):
        raise ValueError('invalid news result')
    return [dict(datetime=r.get('date'), title=r.get('title'), content=r.get('content'),
                 source=r.get('mediaName') or '东方财富', code=r.get('code')) for r in articles]


def _sina(symbol, page=1):
    """Read the dated stock news index. Titles alone carry limited evidence."""
    url = f'https://vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllNewsStock/symbol/{symbol.lower()}.phtml'
    if page > 1:
        url = ('https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllNewsStock.php'
               f'?symbol={symbol.lower()}&Page={page}')
    response = requests.get(url, timeout=(5, 12), allow_redirects=False)
    response.raise_for_status()
    html = unescape(response.content.decode('gb18030', 'replace')).replace(chr(160), ' ')
    listing = html.partition('datelist')[2].partition('</ul>')[0]
    pattern = r"""(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s*<a[^>]*href=['"](https://[^'"]+)['"][^>]*>(.*?)</a>"""
    rows = [dict(datetime=f'{day} {hm}', title=title, url=href, source='新浪财经 · 标题')
            for day, hm, href, title in re.findall(pattern, listing, re.I | re.S)]
    if not rows:
        raise ValueError('missing dated headlines')
    return rows


def select_articles(rows, start, end, terms):
    first, last = cn_datetime(start), cn_datetime(end)
    selected = {}
    for row in rows:
        try:
            raw = str(row['datetime']).strip()
            if len(raw) < 16:
                continue
            stamp = datetime.fromisoformat(raw)
            published = stamp.astimezone(CN) if stamp.tzinfo else stamp.replace(tzinfo=CN)
        except (KeyError, TypeError, ValueError):
            continue
        if not first <= published < last:
            continue
        title, body = _clean(row.get('title')), _clean(row.get('content'))
        if not any(term and term in title + body for term in terms):
            continue
        code = str(row.get('code', ''))
        url = f'https://finance.eastmoney.com/a/{code}.html' if re.fullmatch(r'[0-9]{10,30}', code) else ''
        if re.fullmatch(r'https://[a-z0-9.-]+\.sina(?:\.com)?\.cn/[^\s]+', row.get('url', '')):
            url = row['url']
        key = re.sub(r'\s+', '', title or body[:80])
        selected.setdefault(key, dict(published_at=published.isoformat(timespec='seconds'),
                                      source=_clean(row.get('source'))[:60], title=(title or body)[:110],
                                      excerpt=body[:240], url=url))
    ordered = sorted(selected.values(), key=lambda item: item['published_at'], reverse=True)
    return [dict(news_id=f'N{i:03}', **item) for i, item in enumerate(ordered[:10], 1)]


class NewsSearch:
    """Cache search results and dated pages per run. Optional historical wire supplement per cycle."""
    def __init__(self, token=None):
        self.token = token
        self._results = {}
        self._lock = Lock()

    def _headlines(self, symbol, start, end):
        """Locate the requested cycle in a newest-first index, bounded per lookup."""
        start, end = (cn_datetime(t).strftime('%Y-%m-%d %H:%M') for t in (start, end))
        result = []
        low, page, high = 1, 1, None
        for _ in range(14):
            key = ('sina', symbol, page)
            if key not in self._results:
                try:
                    self._results[key] = _sina(symbol) if page == 1 else _sina(symbol, page)
                except (requests.RequestException, ValueError):
                    self._results[key] = []
            rows = self._results[key]
            if not rows and page == 1:
                break
            if rows and min(r['datetime'] for r in rows) >= end:
                low = page + 1
                if page >= 64:
                    break
                page = min(64, page * 2) if high is None else (low + high) // 2
            elif page > low:
                high = page
                page = (low + high) // 2
            else:
                result.extend(rows)
                if not rows or min(r['datetime'] for r in rows) < start or page >= 64:
                    break
                page += 1
                low = page
                high = None
        return result


    def __call__(self, symbol, name, start, end):
        name = re.sub(r'^(?:XD|DR|XR)', '', name or '').strip()
        code = re.sub(r'^(SH|SZ|BJ)', '', symbol)
        keyword = name if name and name != symbol else code
        with self._lock:
            if keyword not in self._results:
                try:
                    self._results[keyword] = _eastmoney(keyword)
                except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
                    self._results[keyword] = None
            public = self._results[keyword]
        rows = list(public or [])
        sources = {'eastmoney': 'unavailable' if public is None else 'recent_search'}
        if re.fullmatch(r'(SH|SZ|BJ)[0-9]{6}', symbol):
            with self._lock:
                sina = self._headlines(symbol, start, end)
            sources['sina'] = 'recent_search' if sina else 'unavailable'
            rows.extend(sina or [])
        if self.token:
            try:
                params = dict(src='cls', start_date=cn_datetime(start).strftime('%Y-%m-%d %H:%M:%S'),
                              end_date=cn_datetime(end).strftime('%Y-%m-%d %H:%M:%S'))
                wire = request_table('news', params, ('datetime', 'title', 'content'),
                                     token=self.token, timeout=(5, 12))
                rows.extend(dict(x, source='财联社 · Tushare') for x in wire)
                sources['tushare'] = 'limited' if len(wire) >= 1500 else 'wire'
            except (ValueError, RuntimeError, requests.RequestException) as exc:
                sources['tushare'] = getattr(exc, 'kind', 'unavailable')
        items = select_articles(rows, start, end, (keyword, code, symbol))
        available = any(x in ('recent_search', 'wire', 'limited') for x in sources.values())
        return dict(status='matched' if items else ('no_matches' if available else 'unavailable'),
                    start=start, end=end, sources=sources, items=items)

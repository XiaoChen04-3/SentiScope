"""Optional free market data adapters (Baostock and AKShare) normalized to SentiScope schemas."""
from datetime import date, datetime
import math
import re

from sentiscope.messages import CN


class MarketSourceUnavailable(RuntimeError):
    """Raised when an optional market provider is not installed or cannot serve the symbol."""


def _finite_float(value):
    if value in (None, ''):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def to_baostock_code(ts_code):
    if not ts_code or '.' not in ts_code:
        raise MarketSourceUnavailable(f'无效代码：{ts_code}')
    num, exch = ts_code.rsplit('.', 1)
    exch = exch.lower()
    if exch not in ('sh', 'sz'):
        raise MarketSourceUnavailable(f'Baostock 暂不支持交易所：{exch}')
    return f'{exch}.{num}'


def _market_kind(code):
    if code in ('000300.SH', '000905.SH', '000852.SH', '399001.SZ', '399006.SZ'):
        return 'index_daily', {
            '000300.SH': '沪深300指数', '000905.SH': '中证500指数',
            '000852.SH': '中证1000指数', '399001.SZ': '深证成指', '399006.SZ': '创业板指',
        }[code]
    if code == 'BK0088':
        return 'index_daily', '中证白酒指数（板块代理）'
    return 'daily', '个股'


def fetch_baostock_calendar(exchange, start, end):
    try:
        import baostock as bs
    except ImportError as exc:
        raise MarketSourceUnavailable('baostock 未安装') from exc
    lg = bs.login()
    if getattr(lg, 'error_code', '1') != '0':
        raise MarketSourceUnavailable('baostock 登录失败')
    try:
        rs = bs.query_trade_dates(start_date=start.isoformat(), end_date=end.isoformat())
        if getattr(rs, 'error_code', '1') != '0':
            raise MarketSourceUnavailable('baostock 日历查询失败')
        rows = []
        last_open = None
        now = datetime.now(CN).isoformat()
        while rs.next():
            day_str, is_open_raw = rs.get_row_data()
            opened = 1 if str(is_open_raw) == '1' else 0
            cal_date = day_str.replace('-', '')
            rows.append(dict(
                exchange=exchange,
                cal_date=cal_date,
                is_open=opened,
                pretrade_date=last_open,
                fetched_at=now,
                version='baostock-trade-cal-v1',
            ))
            if opened == 1:
                last_open = cal_date
        return rows
    finally:
        bs.logout()


def fetch_baostock_daily(code, ts_code, start, end):
    try:
        import baostock as bs
    except ImportError as exc:
        raise MarketSourceUnavailable('baostock 未安装') from exc
    bs_code = to_baostock_code(ts_code)
    api, kind = _market_kind(code)
    lg = bs.login()
    if getattr(lg, 'error_code', '1') != '0':
        raise MarketSourceUnavailable('baostock 登录失败')
    try:
        fields = 'date,code,open,high,low,close,preclose,volume,amount,pctChg'
        rs = bs.query_history_k_data_plus(
            bs_code, fields,
            start_date=start.isoformat(), end_date=end.isoformat(),
            frequency='d', adjustflag='3',
        )
        if getattr(rs, 'error_code', '1') != '0':
            raise MarketSourceUnavailable('baostock 日线查询失败')
        rows = []
        now = datetime.now(CN).isoformat()
        while rs.next():
            raw = dict(zip(rs.fields, rs.get_row_data()))
            o = _finite_float(raw.get('open'))
            h = _finite_float(raw.get('high'))
            l = _finite_float(raw.get('low'))
            c = _finite_float(raw.get('close'))
            pre = _finite_float(raw.get('preclose'))
            pct = _finite_float(raw.get('pctChg'))
            if None in (o, h, l, c, pre, pct):
                continue
            rows.append(dict(
                target=code,
                market=kind,
                api=api,
                date=raw['date'],
                fetched_at=now,
                version='baostock-daily-v1',
                ts_code=ts_code,
                trade_date=raw['date'].replace('-', ''),
                open=o,
                high=h,
                low=l,
                close=c,
                pre_close=pre,
                pct_chg=pct,
                vol=_finite_float(raw.get('volume')),
                amount=_finite_float(raw.get('amount')),
            ))
        rows.sort(key=lambda r: r['date'])
        return rows
    finally:
        bs.logout()


def fetch_baostock_intraday_60m(code, ts_code, start, end):
    """Fetch 60-minute bars via Baostock and aggregate into morning ('am') and afternoon ('pm')."""
    try:
        import baostock as bs
    except ImportError as exc:
        raise MarketSourceUnavailable('baostock 未安装') from exc
    bs_code = to_baostock_code(ts_code)
    lg = bs.login()
    if getattr(lg, 'error_code', '1') != '0':
        raise MarketSourceUnavailable('baostock 登录失败')
    try:
        fields = 'date,time,code,open,close,volume,amount'
        rs = bs.query_history_k_data_plus(
            bs_code, fields,
            start_date=start.isoformat(), end_date=end.isoformat(),
            frequency='60', adjustflag='3',
        )
        if getattr(rs, 'error_code', '1') != '0':
            raise MarketSourceUnavailable('baostock 60分钟线查询失败')
        grouped = {}
        while rs.next():
            raw = dict(zip(rs.fields, rs.get_row_data()))
            day = raw.get('date')
            tstr = str(raw.get('time') or '')
            # Baostock 60m time format: YYYYMMDDHHMMSS000 (e.g. 20261211103000000)
            hhmm = tstr[8:12] if len(tstr) >= 12 else ''
            if hhmm in ('1030', '1130'):
                half = 'am'
            elif hhmm in ('1400', '1500'):
                half = 'pm'
            else:
                continue
            o = _finite_float(raw.get('open'))
            c = _finite_float(raw.get('close'))
            if o is None or c is None or o <= 0:
                continue
            bucket = grouped.setdefault((day, half), [])
            bucket.append((hhmm, o, c, _finite_float(raw.get('volume')), _finite_float(raw.get('amount'))))
        now = datetime.now(CN).isoformat()
        rows = []
        for (day, half), bars in sorted(grouped.items()):
            bars.sort(key=lambda item: item[0])
            open_p = bars[0][1]
            close_p = bars[-1][2]
            if open_p <= 0:
                continue
            vols = [b[3] for b in bars if b[3] is not None]
            amts = [b[4] for b in bars if b[4] is not None]
            rows.append(dict(
                target=code,
                ts_code=ts_code,
                date=day,
                session_half=half,
                open=open_p,
                close=close_p,
                pct_chg=round(100.0 * (close_p / open_p - 1.0), 6),
                vol=sum(vols) if vols else None,
                amount=sum(amts) if amts else None,
                fetched_at=now,
                version='baostock-60m-v1',
            ))
        return rows
    finally:
        bs.logout()


def fetch_akshare_daily(code, ts_code, start, end):
    try:
        import akshare as ak
    except ImportError as exc:
        raise MarketSourceUnavailable('akshare 未安装') from exc
    api, kind = _market_kind(code)
    s_str = start.strftime('%Y%m%d')
    e_str = end.strftime('%Y%m%d')
    now = datetime.now(CN).isoformat()
    num = ts_code.split('.')[0]
    if api == 'index_daily':
        exch = ts_code.split('.')[1].lower()
        df = ak.stock_zh_index_daily_em(symbol=f'{exch}{num}', start_date=s_str, end_date=e_str)
    else:
        if not re.fullmatch(r'(SH|SZ|BJ)\d{6}', code):
            raise MarketSourceUnavailable(f'AKShare 暂不支持：{code}')
        df = ak.stock_zh_a_hist(symbol=num, period='daily', start_date=s_str, end_date=e_str, adjust='')
    if df is None or getattr(df, 'empty', True):
        return []
    rows = []
    prev_close = None
    for _, rec in df.iterrows():
        raw_date = str(rec.get('日期') or rec.get('date') or '')[:10]
        if not raw_date:
            continue
        day = date.fromisoformat(raw_date).isoformat()
        o = _finite_float(rec.get('开盘') if '开盘' in rec else rec.get('open'))
        h = _finite_float(rec.get('最高') if '最高' in rec else rec.get('high'))
        l = _finite_float(rec.get('最低') if '最低' in rec else rec.get('low'))
        c = _finite_float(rec.get('收盘') if '收盘' in rec else rec.get('close'))
        pct = _finite_float(rec.get('涨跌幅') if '涨跌幅' in rec else rec.get('pct_chg'))
        vol = _finite_float(rec.get('成交量') if '成交量' in rec else rec.get('volume'))
        amt = _finite_float(rec.get('成交额') if '成交额' in rec else rec.get('amount'))
        if None in (o, h, l, c):
            continue
        if pct is None and prev_close and prev_close > 0:
            pct = round(100.0 * (c / prev_close - 1.0), 6)
        pre = prev_close if prev_close is not None else (c / (1.0 + pct / 100.0) if pct is not None and (1.0 + pct / 100.0) > 0 else o)
        prev_close = c
        if pct is None:
            continue
        rows.append(dict(
            target=code,
            market=kind,
            api=api,
            date=day,
            fetched_at=now,
            version='akshare-daily-v1',
            ts_code=ts_code,
            trade_date=day.replace('-', ''),
            open=o,
            high=h,
            low=l,
            close=c,
            pre_close=round(pre, 6),
            pct_chg=pct,
            vol=vol,
            amount=amt,
        ))
    rows.sort(key=lambda r: r['date'])
    return rows

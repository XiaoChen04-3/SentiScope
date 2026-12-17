"""Read explicitly selected, reduced historical audit exports for offline replay."""
import argparse
import csv
import json
import math
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sentiscope.analysis.study import DEFAULT_CONFIG, build_study
from sentiscope.analysis.sentiment import uid
from sentiscope.messages import cn_datetime, read
from sentiscope.providers.market import series
from sentiscope.storage import load_report_table


SENTIMENT = {'积极', '消极', '中性', '混合', '无法判断', '无关', '待处理'}
PRICE = {'涨', '跌', '平', '混合', '无'}
ACTION = {'买入', '加仓', '持有', '减仓', '卖出', '观望', '无'}
ACTION_TIME = {'当前', '历史', '计划', '条件', '时间不明', '无'}
AUDIT_FIELDS = ('message_id', 'message_type', 'published_at', 'sentiment',
                'price', 'action', 'action_time')
BAR_FIELDS = ('target', 'ts_code', 'date', 'open', 'high', 'low', 'close',
              'pre_close', 'pct_chg')


@dataclass(frozen=True)
class FixtureInput:
    rows: list
    bars: list
    calendar: list
    calendar_source: str = 'fixture_dates'


def _enum(value, allowed, field, *, nullable=False):
    value = value.strip() if isinstance(value, str) else value
    if value in ('', None) and nullable:
        return None
    if value not in allowed:
        raise ValueError(f'audit {field} 枚举无效')
    return value


def _bars(path, symbol, expected_ts_code=None):
    api, ts_code, _ = series(symbol)
    if expected_ts_code is not None and ts_code != expected_ts_code:
        raise ValueError('标的行情映射不匹配')
    rows, seen = [], set()
    try:
        for row in read(path):
            if not isinstance(row, dict) or any(field not in row for field in BAR_FIELDS):
                raise ValueError('行情字段缺失')
            if row['target'] != symbol or row['ts_code'] != ts_code or row.get('api') != api:
                raise ValueError('行情标的、接口或 ts_code 不匹配')
            day = date.fromisoformat(row['date'])
            if day.isoformat() != row['date'] or day in seen:
                raise ValueError('行情日期或唯一性校验失败')
            seen.add(day)
            for field in ('open', 'high', 'low', 'close', 'pre_close', 'pct_chg'):
                value = float(row[field])
                if not math.isfinite(value):
                    raise ValueError('行情数值无效')
            rows.append(dict(row))
    except (OSError, json.JSONDecodeError, TypeError, KeyError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith(('行情', '标的')):
            raise
        raise ValueError('无法读取或校验指定行情文件') from None
    if not rows:
        raise ValueError('行情文件为空')
    return sorted(rows, key=lambda row: row['date'])


def load_fixture(symbol, audit, bars, *, expected_ts_code=None):
    """Load only the seven permitted audit columns and explicit local bars."""
    symbol = str(symbol).upper()
    audit, bars = Path(audit), Path(bars)
    is_sqlite = audit.suffix.lower() in ('.db', '.sqlite', '.sqlite3')
    if (not is_sqlite and audit.name.lower() != 'audit.csv') or audit.parent.name.upper() != symbol:
        raise ValueError('audit.csv 所在目录必须与请求标的一致')
    if not audit.is_file() or not bars.is_file():
        raise ValueError('指定的 audit.csv 或行情文件不存在')
    market = _bars(bars, symbol, expected_ts_code)
    rows, seen = [], set()
    if is_sqlite:
        source_rows = load_report_table(audit, 'audit')
        if not source_rows or not set(AUDIT_FIELDS) <= set(source_rows[0]):
            raise ValueError('audit.csv 缺少必要字段')
    else:
        with audit.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames or not set(AUDIT_FIELDS) <= set(reader.fieldnames):
                raise ValueError('audit.csv 缺少必要字段')
            source_rows = list(reader)
    for source_row in source_rows:
        message_id = source_row.get('message_id')
        kind = source_row.get('message_type')
        if not message_id or kind != 'post':
            raise ValueError('fixture 仅接受有 ID 的雪球主帖')
        published = source_row.get('published_at')
        when = cn_datetime(published)
        sentiment = _enum(source_row.get('sentiment'), SENTIMENT, 'sentiment')
        price = _enum(source_row.get('price'), PRICE, 'price', nullable=True)
        action = _enum(source_row.get('action'), ACTION, 'action', nullable=True)
        action_time = _enum(source_row.get('action_time'), ACTION_TIME,
                            'action_time', nullable=True)
        if (action is None) != (action_time is None):
            raise ValueError('action 与 action_time 必须同时缺失或有值')
        row = dict(symbol=symbol, message_id=str(message_id), namespace='post',
                   message_type='post', published_at=when.isoformat(timespec='seconds'),
                   sentiment=sentiment, price=price, action=action,
                   action_time=action_time, source='xueqiu')
        row['uid'] = uid(row)
        if row['uid'] in seen:
            raise ValueError('消息复合键重复')
        seen.add(row['uid'])
        rows.append(row)
    rows.sort(key=lambda row: (cn_datetime(row['published_at']), row['uid']))
    calendar = [dict(trade_date=bar['date'],
                     previous_trade_date=market[i-1]['date'] if i else None)
                for i, bar in enumerate(market)]
    return FixtureInput(rows=rows, bars=market, calendar=calendar)


def replay_fixture(symbol,audit,bars,out,*,segments=False,config=None):
    """Write a new, text-free fixture run without touching source or old runs."""
    fixture=load_fixture(symbol,audit,bars)
    config=config or DEFAULT_CONFIG
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    symbol=str(symbol).upper()
    target=out/symbol
    if target.exists():
        raise FileExistsError(f'fixture 目标目录已存在，保留原目录：{target}')
    api,ts_code,kind=series(symbol)
    market=dict(symbol=symbol,ts_code=ts_code,market=kind,status='ok',issues=[],
        sources={'target':'fixture_bars'},calendar=fixture.calendar,
        calendar_source=fixture.calendar_source,bars=fixture.bars,history=[],
        benchmarks={},optional={})
    staging=None
    try:
        staging=Path(tempfile.mkdtemp(prefix='.study-replay-',dir=out))
        staging_target=staging/symbol
        study=build_study(fixture.rows,market,out=staging_target,config=config,mode='fixture',
                          fixture_segments=segments)
        from sentiscope.reporting.report import render
        render([],staging_target,staging_target,market_data=study.get('market'),
            study=dict(manifest=study['manifest'],windows=study['windows'],
                events=study['events'],evidence=study['evidence'],local=study['local'],
                status='ready',agent_status='fixture facts only',agents={}))
        if target.exists():
            raise FileExistsError(f'fixture 目标目录已存在，保留原目录：{target}')
        staging_target.replace(target)
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging)
    return target/'study'/'windows.jsonl'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol', required=True)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--bars', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--segments', action='store_true')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    if not args.offline:
        parser.error('历史 fixture 入口必须显式使用 --offline')
    path=replay_fixture(args.symbol,args.audit,args.bars,args.out,segments=args.segments)
    print('fixture 窗口',path.resolve())


if __name__ == '__main__':
    main()

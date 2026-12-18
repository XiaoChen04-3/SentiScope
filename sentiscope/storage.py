"""Nine-table SQLite storage and rebuildable file-sidecar helpers."""
from contextlib import contextmanager
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from sentiscope.messages import CN


SCHEMA_VERSION = 1
BUSINESS_TABLES = frozenset({
    'stocks', 'comments', 'annotations', 'trading_calendar', 'market_daily',
    'analysis_runs', 'daily_reviews', 'period_reviews', 'research_evidence',
})
SCHEMA_PATH = Path(__file__).with_name('schema.sql')

_SENTIMENT_TO_DB = {
    '积极': 'positive', '消极': 'negative', '中性': 'neutral',
    '混合': 'mixed', '无法判断': 'unclear', '无关': 'unrelated',
}
_EXPECTATION_TO_DB = {'涨': 'up', '跌': 'down', '平': 'flat', '混合': 'mixed', '无': 'none'}
_BEHAVIOR_TO_DB = {
    '买入': 'buy', '加仓': 'add', '卖出': 'sell', '减仓': 'reduce',
    '持有': 'hold', '观望': 'wait', '无': 'none',
}
_BEHAVIOR_TIME_TO_DB = {
    '当前': 'current', '历史': 'historical', '计划': 'planned',
    '条件': 'conditional', '时间不明': 'unknown', '无': 'none',
}
_SENTIMENT_FROM_DB = {value: key for key, value in _SENTIMENT_TO_DB.items()}
_EXPECTATION_FROM_DB = {value: key for key, value in _EXPECTATION_TO_DB.items()}
_BEHAVIOR_FROM_DB = {value: key for key, value in _BEHAVIOR_TO_DB.items()}
_BEHAVIOR_TIME_FROM_DB = {value: key for key, value in _BEHAVIOR_TIME_TO_DB.items()}


class LegacyDatabaseError(RuntimeError):
    """Raised when a database does not use the new, empty-start schema."""


def _now():
    return _utc_iso(datetime.now(timezone.utc))


def _is_memory(path):
    return str(path) == ':memory:' or str(path).startswith('file::memory:')


def db_file(folder, name='sentiscope.db'):
    return Path(folder) / name


def _parse_datetime(value):
    if isinstance(value, datetime):
        result = value
    else:
        raw = str(value).strip()
        if raw.endswith('Z'):
            raw = raw[:-1] + '+00:00'
        try:
            result = datetime.fromisoformat(raw)
        except ValueError:
            result = datetime.combine(date.fromisoformat(raw), time.min)
    if result.tzinfo is None or result.utcoffset() is None:
        result = result.replace(tzinfo=CN)
    return result


def _utc_iso(value):
    result = _parse_datetime(value).astimezone(timezone.utc)
    return result.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _local_iso(value):
    if not value:
        return None
    result = _parse_datetime(value).astimezone(CN)
    precision = 'microseconds' if result.microsecond else 'seconds'
    return result.isoformat(timespec=precision)


def _normal_date(value):
    if isinstance(value, datetime):
        return value.astimezone(CN).date().isoformat() if value.tzinfo else value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raw = str(value).strip()
    if len(raw) == 8 and raw.isdigit():
        return datetime.strptime(raw, '%Y%m%d').date().isoformat()
    return date.fromisoformat(raw[:10]).isoformat()


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, set):
        return sorted((_json_safe(item) for item in value), key=str)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _dumps(value, *, sort_keys=False):
    return json.dumps(_json_safe(value), ensure_ascii=False, allow_nan=False,
                      sort_keys=sort_keys, separators=(',', ':'))


def _sha256_text(value):
    return hashlib.sha256(str(value).encode('utf8')).hexdigest()


def _sha256_json(value):
    return _sha256_text(_dumps(value, sort_keys=True))


def _schema_table_names(conn):
    return frozenset(row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))


def apply_migrations(conn):
    """Initialize the new schema once and reject databases from the old layout."""
    version = int(conn.execute('PRAGMA user_version').fetchone()[0])
    tables = _schema_table_names(conn)
    if version == SCHEMA_VERSION:
        if tables != BUSINESS_TABLES:
            raise LegacyDatabaseError(
                'SQLite 表结构与九表设计不一致，请删除该旧数据库后重新运行。'
            )
        return
    if version != 0 or tables:
        raise LegacyDatabaseError(
            '发现旧版 SQLite 数据库。本版本不迁移历史结构，请删除旧库后从空库重跑。'
        )
    if not SCHEMA_PATH.is_file():
        raise FileNotFoundError(f'缺少数据库结构文件 {SCHEMA_PATH}')
    script = SCHEMA_PATH.read_text(encoding='utf8')
    conn.executescript(
        'BEGIN IMMEDIATE;\n' + script +
        f'\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;'
    )
    actual = _schema_table_names(conn)
    if actual != BUSINESS_TABLES:
        raise RuntimeError(f'九表初始化不完整：{sorted(actual)}')


def open_db(path):
    """Open a fresh-schema SQLite database with WAL and enforced foreign keys."""
    target = str(path)
    if not _is_memory(target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA busy_timeout = 5000')
    if not _is_memory(target):
        conn.execute('PRAGMA journal_mode = WAL')
        conn.execute('PRAGMA synchronous = NORMAL')
    try:
        apply_migrations(conn)
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def connect_db(path):
    conn = open_db(path)
    try:
        yield conn
    finally:
        conn.close()


def _stock_key(symbol):
    symbol = str(symbol or '').strip().upper()
    match = re.fullmatch(r'(SH|SZ|BJ)(\d{6})', symbol)
    if match:
        exchange, code = match.groups()
        return exchange, code, 'index' if code.startswith(('000', '399', '899')) else 'stock'
    match = re.fullmatch(r'(\d{6})\.(SH|SZ|BJ)', symbol)
    if match:
        code, exchange = match.groups()
        return _stock_key(exchange + code)
    match = re.fullmatch(r'BK(\d{4})', symbol)
    if match:
        return 'BK', match.group(1), 'sector'
    if re.fullmatch(r'\d{6}', symbol):
        exchange = 'SH' if symbol.startswith(('5', '6', '9')) else 'BJ' if symbol.startswith(('4', '8')) else 'SZ'
        return _stock_key(exchange + symbol)
    raise ValueError(f'不支持的标的代码：{symbol}')


def _stock_symbol(exchange, code):
    return f'{exchange}{code}'


def _calendar_exchange(value):
    return {
        'SH': 'SH', 'SSE': 'SH', 'XSHG': 'SH',
        'SZ': 'SZ', 'SZSE': 'SZ', 'XSHE': 'SZ',
        'BJ': 'BJ', 'BSE': 'BJ', 'XBSE': 'BJ',
    }.get(str(value or '').upper())


def _ensure_stock(conn, symbol, name=None):
    exchange, code, asset_type = _stock_key(symbol)
    clean_name = str(name or '').strip() or str(symbol).upper()
    conn.execute(
        """INSERT INTO stocks(exchange,code,name,asset_type) VALUES(?,?,?,?)
           ON CONFLICT(exchange,code,asset_type) DO UPDATE SET
             name=CASE WHEN excluded.name IN (excluded.code, excluded.exchange || excluded.code)
                       THEN stocks.name ELSE excluded.name END""",
        (exchange, code, clean_name, asset_type),
    )
    row = conn.execute(
        'SELECT stock_id FROM stocks WHERE exchange=? AND code=? AND asset_type=?',
        (exchange, code, asset_type),
    ).fetchone()
    return int(row['stock_id'])


def _run_dates(start_date=None, end_date=None, dates=()):
    values = []
    for value in (start_date, end_date, *dates):
        if value:
            try:
                values.append(_normal_date(value))
            except (TypeError, ValueError):
                continue
    today = datetime.now(CN).date().isoformat()
    if not values:
        return today, today
    return min(values), max(values)


def _relative_output_dir(db_path, output_dir=None):
    if output_dir is None:
        return '.'
    output = Path(output_dir)
    if not output.is_absolute():
        return output.as_posix() or '.'
    try:
        return os.path.relpath(output.resolve(), Path(db_path).parent.resolve()).replace('\\', '/') or '.'
    except (OSError, ValueError):
        return output.name or '.'


def begin_analysis_run(db_path, symbol, *, config=None, start_date=None, end_date=None,
                       output_dir=None, name=None):
    """Reserve an increasing run id before work starts so late completions cannot win."""
    config = _json_safe(config or {})
    start, end = _run_dates(start_date, end_date)
    profile_id = _sha256_json(config)
    with connect_db(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        stock_id = _ensure_stock(conn, symbol, name)
        cursor = conn.execute(
            """INSERT INTO analysis_runs(
                   stock_id,profile_id,start_date,end_date,status,started_at_utc,
                   finished_at_utc,output_dir,config_json)
               VALUES(?,?,?,?,'running',?,NULL,?,?)""",
            (stock_id, profile_id, start, end, _now(),
             _relative_output_dir(db_path, output_dir), _dumps(config)),
        )
        run_id = int(cursor.lastrowid)
        conn.commit()
    return run_id


def finish_analysis_run(db_path, run_id, status='failed'):
    if status not in ('published', 'failed', 'cancelled', 'superseded'):
        raise ValueError('终态无效')
    with connect_db(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            """UPDATE analysis_runs SET status=?,finished_at_utc=?
               WHERE run_id=? AND status IN ('running','ready')""",
            (status, _now(), int(run_id)),
        )
        conn.commit()


def _row_symbol(row):
    return str(row.get('symbol') or row.get('target') or '').upper()


def _message_fields(row):
    symbol = _row_symbol(row)
    msg_type = str(row.get('message_type') or row.get('kind') or 'post').lower()
    scope = 'post' if msg_type == 'post' else 'reply'
    message_id = str(row.get('message_id') or row.get('reply_id') or row.get('id')
                     or row.get('post_id') or row.get('root_id') or '')
    if not symbol or not message_id:
        raise ValueError('comments 缺少 symbol 或 message_id')
    source = str(row.get('source') or 'xueqiu').strip()
    if not source:
        raise ValueError('comments 缺少来源')
    root = row.get('root_id')
    if root in (None, '') and scope == 'post':
        root = message_id
    parent = row.get('parent_id')
    if parent in (None, '', 0, '0', -1, '-1'):
        parent = row.get('in_reply_to_comment_id')
    if parent in (None, '', 0, '0', -1, '-1'):
        parent = None
    published = row.get('published_at') or row.get('time_cn')
    if not published:
        raise ValueError(f'comments 缺少发布时间：{symbol}/{message_id}')
    observed = row.get('observed_at') or row.get('last_observed_at') or _now()
    first_seen = row.get('first_observed_at') or observed
    last_seen = row.get('last_observed_at') or observed
    body = row.get('text')
    if body is None:
        title = str(row.get('title') or '').strip()
        body = str(row.get('description') or '')
        body = (title + '\n' + body).strip() if title else body
    body = str(body or '')
    excluded = {
        'source', 'symbol', 'symbol_name', 'message_id', 'id', 'reply_id', 'post_id',
        'root_id', 'parent_id', 'in_reply_to_comment_id', 'container_id',
        'message_type', 'kind', 'published_at', 'time_cn', 'observed_at',
        'first_observed_at', 'last_observed_at', 'text', 'description', 'url',
        'author_key', 'sentiment', 'evidence', 'action', 'action_time', 'action_quote',
        'price', 'price_quote', 'rules', 'input_hash', 'label_hash', 'labeled_at',
        'model', 'namespace', 'reason', 'label_status',
    }
    features = {key: value for key, value in row.items() if key not in excluded}
    return dict(
        symbol=symbol, name=row.get('symbol_name'), source=source, scope=scope,
        external_id=message_id, parent_external_id=None if parent is None else str(parent),
        root_external_id=None if root in (None, '') else str(root), body=body,
        body_sha256=_sha256_text(body), source_url=row.get('url'),
        published_at_utc=_utc_iso(published), first_seen_at_utc=_utc_iso(first_seen),
        last_seen_at_utc=_utc_iso(last_seen), author_key=row.get('author_key'),
        features_json=_dumps(features), message_type=msg_type,
    )


def canonical_content_hash(row):
    """Return a full SHA-256 over text and thread links."""
    raw = '|'.join((str(row.get('text') or ''),
                    str(row.get('parent_id') or row.get('in_reply_to_comment_id') or ''),
                    str(row.get('container_id') or '')))
    return _sha256_text(raw)


def _upsert_messages(conn, rows):
    rows = list(rows)
    if not rows:
        return 0, 0
    records = []
    existing = set()
    seen = set()
    for row in rows:
        record = _message_fields(row)
        stock_id = _ensure_stock(conn, record['symbol'], record['name'])
        key = (stock_id, record['source'], record['scope'], record['external_id'])
        if key not in seen:
            hit = conn.execute(
                'SELECT 1 FROM comments WHERE stock_id=? AND source=? AND scope=? AND external_id=?',
                key,
            ).fetchone()
            if hit:
                existing.add(key)
            seen.add(key)
        records.append((key, record))
    inserted = 0
    counted = set()
    for key, record in records:
        if key not in existing and key not in counted:
            inserted += 1
            counted.add(key)
        stock_id = key[0]
        conn.execute(
            """INSERT INTO comments(
                   stock_id,source,scope,external_id,parent_external_id,root_external_id,
                   body,body_sha256,source_url,published_at_utc,first_seen_at_utc,
                   last_seen_at_utc,author_key,features_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(stock_id,source,scope,external_id) DO UPDATE SET
                   parent_external_id=COALESCE(excluded.parent_external_id,comments.parent_external_id),
                   root_external_id=COALESCE(excluded.root_external_id,comments.root_external_id),
                   body=excluded.body,body_sha256=excluded.body_sha256,
                   source_url=COALESCE(excluded.source_url,comments.source_url),
                   published_at_utc=excluded.published_at_utc,
                   first_seen_at_utc=MIN(comments.first_seen_at_utc,excluded.first_seen_at_utc),
                   last_seen_at_utc=MAX(comments.last_seen_at_utc,excluded.last_seen_at_utc),
                   author_key=COALESCE(excluded.author_key,comments.author_key),
                   features_json=excluded.features_json""",
            (stock_id, record['source'], record['scope'], record['external_id'],
             record['parent_external_id'], record['root_external_id'], record['body'],
             record['body_sha256'], record['source_url'], record['published_at_utc'],
             record['first_seen_at_utc'], record['last_seen_at_utc'], record['author_key'],
             record['features_json']),
        )
    return len(rows), inserted


def upsert_canonical_messages(db_path, rows):
    """Upsert current comments by stock/source/scope/platform id."""
    if isinstance(db_path, sqlite3.Connection):
        return _upsert_messages(db_path, rows)
    with connect_db(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        result = _upsert_messages(conn, rows)
        conn.commit()
    return result


def _namespace_scope(namespace):
    return 'post' if namespace == 'post' else 'reply'


def load_canonical_messages(db_path, *, symbol=None, root_id=None, namespace=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    clauses, params = [], []
    if symbol is not None:
        exchange, code, asset_type = _stock_key(symbol)
        clauses.append('s.exchange=? AND s.code=? AND s.asset_type=?')
        params.extend((exchange, code, asset_type))
    if root_id is not None:
        clauses.append('c.root_external_id=?')
        params.append(str(root_id))
    if namespace is not None:
        clauses.append('c.scope=?')
        params.append(_namespace_scope(namespace))
    if cutoff is not None:
        clauses.append('c.first_seen_at_utc<=?')
        params.append(_utc_iso(cutoff))
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"""SELECT c.*,s.exchange,s.code,s.name,s.asset_type
                FROM comments c JOIN stocks s ON s.stock_id=c.stock_id
                {where} ORDER BY c.published_at_utc,c.comment_id""", params,
        ).fetchall()
    output = []
    for row in rows:
        extras = json.loads(row['features_json'])
        symbol_value = _stock_symbol(row['exchange'], row['code'])
        item = dict(extras)
        item.update(
            source=row['source'], symbol=symbol_value, symbol_name=row['name'],
            message_id=row['external_id'], root_id=row['root_external_id'],
            parent_id=row['parent_external_id'], message_type=extras.get('message_type') or
            ('post' if row['scope'] == 'post' else 'reply'), text=row['body'],
            published_at=_local_iso(row['published_at_utc']),
            observed_at=_local_iso(row['first_seen_at_utc']),
            first_observed_at=_local_iso(row['first_seen_at_utc']),
            last_observed_at=_local_iso(row['last_seen_at_utc']),
            author_key=row['author_key'], url=row['source_url'],
        )
        item.setdefault('namespace', 'post' if row['scope'] == 'post' else 'comment')
        item.setdefault('id', row['external_id'] if row['scope'] == 'post' else None)
        item.setdefault('reply_id', row['external_id'] if row['scope'] == 'reply' else None)
        item.setdefault('time_cn', item['published_at'])
        output.append(item)
    return output


def load_collection_rows(db_path, *, symbol=None, kind=None, run_id=None, root_id=None):
    rows = load_canonical_messages(db_path, symbol=symbol, root_id=root_id)
    if kind is None:
        return rows
    if kind == 'post':
        return [row for row in rows if row.get('message_type') == 'post']
    if kind in ('reply', 'comment'):
        return [row for row in rows if row.get('message_type') != 'post']
    return [row for row in rows if row.get('message_type') == kind]


def save_collection_rows(folder, code, rows, *, run_id='default', kind='post', source='xueqiu',
                         db_name='sentiscope.db'):
    normalized = []
    for row in rows:
        item = dict(row)
        item.setdefault('symbol', code)
        item.setdefault('source', source)
        if not item.get('message_type'):
            item['message_type'] = 'post' if kind == 'post' else kind
        if not item.get('message_id'):
            item['message_id'] = str(item.get('reply_id') or item.get('id') or
                                     item.get('post_id') or item.get('root_id') or '')
        if item.get('message_type') == 'post':
            item.setdefault('root_id', item['message_id'])
        if not item.get('published_at'):
            item['published_at'] = item.get('time_cn')
        normalized.append(item)
    return _upsert_path(db_file(folder, db_name), normalized)[1]


def _upsert_path(path, rows):
    with connect_db(path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        result = _upsert_messages(conn, rows)
        conn.commit()
    return result


def _thread_state_path(db_path):
    path = Path(db_path)
    if str(db_path) == ':memory:':
        return None
    return path.with_name(path.stem + '.threads.json')


def load_canonical_thread_state(db_path, symbol, root_id, *, source='xueqiu'):
    path = _thread_state_path(db_path)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text('utf8'))
        state = data.get(f'{source}|{str(symbol).upper()}|{root_id}')
    except (OSError, ValueError, TypeError):
        return None
    if not state:
        return None
    result = dict(state)
    result['done'] = bool(result.get('done'))
    result['filtered'] = bool(result.get('filtered'))
    result['mismatch'] = bool(result.get('mismatch'))
    cursor = result.get('next')
    if cursor is not None and str(cursor).isdigit():
        result['next'] = int(cursor)
    return result


def save_canonical_thread_state(db_path, symbol, root_id, info, *, source='xueqiu'):
    path = _thread_state_path(db_path)
    if path is None:
        return
    try:
        data = json.loads(path.read_text('utf8')) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        data = {}
    data[f'{source}|{str(symbol).upper()}|{root_id}'] = _json_safe(dict(info, updated_at=_now()))
    _atomic_json(path, data)


def _profile_id(config):
    return _sha256_json(config)


def _annotation_identity(label):
    return _sha256_text(f"{label['rules']}\n{label['model']}")


def load_annotation(conn, row, item, *, model=None, rules=None, rules_for_model=None):
    """Load only the current complete annotation for the same body and input."""
    fields = _message_fields(row)
    exchange, code, asset_type = _stock_key(fields['symbol'])
    stock = conn.execute(
        'SELECT stock_id FROM stocks WHERE exchange=? AND code=? AND asset_type=?',
        (exchange, code, asset_type),
    ).fetchone()
    if stock is None:
        return None
    comment = conn.execute(
        """SELECT comment_id,body_sha256 FROM comments
           WHERE stock_id=? AND source=? AND scope=? AND external_id=?""",
        (stock['stock_id'], fields['source'], fields['scope'], fields['external_id']),
    ).fetchone()
    if comment is None:
        return None
    hit = conn.execute('SELECT * FROM annotations WHERE comment_id=?',
                       (comment['comment_id'],)).fetchone()
    if hit is None or hit['body_sha256'] != fields['body_sha256']:
        return None
    if model is not None and hit['model'] != model:
        return None
    candidate_rules = rules if rules is not None and hit['model'] == model else None
    if candidate_rules is None and rules_for_model is not None:
        candidate_rules = rules_for_model(hit['model'])
    if candidate_rules is None:
        return None
    material = candidate_rules + json.dumps(item, ensure_ascii=False)
    input_sha = _sha256_text(material)
    if (hit['input_sha256'] != input_sha
            or hit['profile_id'] != _annotation_identity({'rules': candidate_rules, 'model': hit['model']})):
        return None
    try:
        sentiment = _SENTIMENT_FROM_DB[hit['sentiment']]
        expectation = _EXPECTATION_FROM_DB[hit['expectation']]
        behavior = _BEHAVIOR_FROM_DB[hit['behavior']]
        behavior_time = _BEHAVIOR_TIME_FROM_DB[hit['behavior_time']]
    except KeyError:
        return None
    return dict(
        symbol=fields['symbol'], namespace='post' if fields['scope'] == 'post' else 'comment',
        message_id=fields['external_id'], model=hit['model'], rules=candidate_rules,
        input_hash=hashlib.sha256(material.encode('utf8')).hexdigest()[:24],
        sentiment=sentiment, evidence=hit['s_quote'] or '', price=expectation,
        price_quote=hit['e_quote'] or '', action=behavior,
        action_time=behavior_time,
        action_quote=hit['b_quote'] or '', labeled_at=_local_iso(hit['labeled_at_utc']),
    )


def save_annotation(conn, row, item, label):
    """Persist a complete validated S/E/B result, never a pending placeholder."""
    required = ('symbol', 'message_id', 'model', 'rules', 'sentiment', 'price',
                'action', 'action_time')
    if (not isinstance(label, dict) or any(not label.get(key) for key in required)
            or label.get('sentiment') == '待处理'):
        return False
    fields = _message_fields(row)
    exchange, code, asset_type = _stock_key(fields['symbol'])
    stock = conn.execute(
        'SELECT stock_id FROM stocks WHERE exchange=? AND code=? AND asset_type=?',
        (exchange, code, asset_type),
    ).fetchone()
    if stock is None:
        _upsert_messages(conn, [row])
        stock = conn.execute(
            'SELECT stock_id FROM stocks WHERE exchange=? AND code=? AND asset_type=?',
            (exchange, code, asset_type),
        ).fetchone()
    comment = conn.execute(
        """SELECT comment_id,body_sha256 FROM comments
           WHERE stock_id=? AND source=? AND scope=? AND external_id=?""",
        (stock['stock_id'], fields['source'], fields['scope'], fields['external_id']),
    ).fetchone()
    if comment is None:
        _upsert_messages(conn, [row])
        comment = conn.execute(
            """SELECT comment_id,body_sha256 FROM comments
               WHERE stock_id=? AND source=? AND scope=? AND external_id=?""",
            (stock['stock_id'], fields['source'], fields['scope'], fields['external_id']),
        ).fetchone()
    if not comment or comment['body_sha256'] != fields['body_sha256']:
        return False
    try:
        sentiment = _SENTIMENT_TO_DB[label['sentiment']]
        expectation = _EXPECTATION_TO_DB[label['price']]
        behavior = _BEHAVIOR_TO_DB[label['action']]
        behavior_time = _BEHAVIOR_TIME_TO_DB[label['action_time']]
    except KeyError:
        return False
    material = label['rules'] + json.dumps(item, ensure_ascii=False)
    input_sha = _sha256_text(material)
    labeled_at = _utc_iso(label.get('labeled_at') or _now())
    conn.execute(
        """INSERT INTO annotations(
               comment_id,profile_id,body_sha256,input_sha256,model,labeled_at_utc,
               sentiment,expectation,behavior,behavior_time,s_quote,e_quote,b_quote)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(comment_id) DO UPDATE SET
               profile_id=excluded.profile_id,body_sha256=excluded.body_sha256,
               input_sha256=excluded.input_sha256,model=excluded.model,
               labeled_at_utc=excluded.labeled_at_utc,sentiment=excluded.sentiment,
               expectation=excluded.expectation,behavior=excluded.behavior,
               behavior_time=excluded.behavior_time,s_quote=excluded.s_quote,
               e_quote=excluded.e_quote,b_quote=excluded.b_quote""",
        (comment['comment_id'], _annotation_identity(label), fields['body_sha256'], input_sha,
         label['model'], labeled_at, sentiment, expectation, behavior, behavior_time,
         label.get('evidence') or None, label.get('price_quote') or None,
         label.get('action_quote') or None),
    )
    return True


def _market_symbol_from_row(row, fallback=None):
    value = row.get('target') or row.get('symbol') or fallback
    if value:
        try:
            _stock_key(value)
            return str(value).upper()
        except ValueError:
            pass
    ts_code = str(row.get('ts_code') or '')
    match = re.fullmatch(r'(\d{6})\.(SH|SZ|BJ)', ts_code.upper())
    if match:
        code, exchange = match.groups()
        return exchange + code
    return None


def _save_market_bar(conn, symbol, row, provider='market'):
    try:
        trade_date = _normal_date(row.get('date') or row.get('trade_date'))
    except (TypeError, ValueError):
        return False
    state = str(row.get('state') or '').lower()
    if state == 'suspended' or row.get('suspended') is True:
        state, close, pct_chg = 'suspended', None, None
    else:
        close = row.get('close')
        pct_chg = row.get('pct_chg')
        if close is None or float(close) <= 0:
            return False
        state = 'traded'
    source = str(row.get('source') or row.get('provider') or provider or 'market')
    basis = str(row.get('price_basis') or 'unadjusted')
    observed = _utc_iso(row.get('fetched_at') or row.get('observed_at') or _now())
    stock_id = _ensure_stock(conn, symbol, row.get('name'))
    values = (
        stock_id, trade_date, state, source, observed, basis,
        row.get('open'), row.get('high'), row.get('low'), close,
        row.get('pre_close'), pct_chg,
        row.get('volume') if row.get('volume') is not None else row.get('vol'),
        row.get('amount'),
    )
    conn.execute(
        """INSERT INTO market_daily(
               stock_id,trade_date,state,source,observed_at_utc,price_basis,
               open,high,low,close,pre_close,pct_chg,volume,amount)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(stock_id,trade_date) DO UPDATE SET
               state=excluded.state,source=excluded.source,
               observed_at_utc=excluded.observed_at_utc,open=excluded.open,
               high=excluded.high,low=excluded.low,close=excluded.close,
               pre_close=excluded.pre_close,pct_chg=excluded.pct_chg,
               volume=excluded.volume,amount=excluded.amount
           WHERE excluded.price_basis=market_daily.price_basis
             AND excluded.observed_at_utc>market_daily.observed_at_utc""",
        values,
    )
    return True


def _persist_market_dataset(conn, market_data, symbol):
    if not isinstance(market_data, dict):
        return
    groups = []
    for row in [*(market_data.get('history') or []), *(market_data.get('bars') or [])]:
        groups.append((row.get('target') or symbol, row, row.get('provider') or 'market'))
    for role, item in (market_data.get('benchmarks') or {}).items():
        if not isinstance(item, dict):
            continue
        fallback = item.get('symbol') or _market_symbol_from_row(item)
        for row in [*(item.get('history') or []), *(item.get('bars') or [])]:
            groups.append((row.get('target') or fallback, row,
                           row.get('provider') or item.get('source') or 'market'))
    for role, values in (market_data.get('optional') or {}).items():
        for row in values or []:
            groups.append((row.get('target') or _market_symbol_from_row(row), row,
                           row.get('provider') or 'market'))
    seen = set()
    for fallback, row, provider in groups:
        market_symbol = _market_symbol_from_row(row, fallback)
        if not market_symbol:
            continue
        stamp = (market_symbol, str(row.get('date') or row.get('trade_date') or ''),
                 str(row.get('api') or row.get('price_basis') or ''))
        if stamp in seen:
            continue
        seen.add(stamp)
        _save_market_bar(conn, market_symbol, row, provider)
    for row in market_data.get('calendar') or []:
        exchange = _calendar_exchange(row.get('exchange'))
        if exchange is None:
            continue
        try:
            session_date = _normal_date(row.get('session_date') or row.get('trade_date') or row.get('cal_date'))
        except (TypeError, ValueError):
            continue
        source = str(row.get('source') or row.get('provider') or market_data.get('calendar_source') or 'market')
        refreshed = _utc_iso(row.get('fetched_at') or row.get('refreshed_at') or _now())
        conn.execute(
            """INSERT INTO trading_calendar(exchange,session_date,is_open,source,refreshed_at_utc)
               VALUES(?,?,?,?,?)
               ON CONFLICT(exchange,session_date) DO UPDATE SET
                 is_open=excluded.is_open,source=excluded.source,
                 refreshed_at_utc=excluded.refreshed_at_utc
               WHERE excluded.refreshed_at_utc>trading_calendar.refreshed_at_utc""",
            (exchange, session_date, int(row.get('is_open') in (1, True, '1')), source, refreshed),
        )


def _store_report_annotations(conn, messages):
    messages = list(messages or [])
    if not messages:
        return
    from sentiscope.analysis.sentiment import uid, payload, validate_label_pair
    lookup = {uid(row): row for row in messages}
    _upsert_messages(conn, messages)
    for row in messages:
        key = uid(row)
        if row.get('sentiment') in (None, '待处理'):
            continue
        if not validate_label_pair(row, row, lookup):
            continue
        item = payload(row, lookup)
        save_annotation(conn, row, item, row)


def _market_rows_for_day(market_data, symbol, trade_date):
    rows = []
    if not isinstance(market_data, dict):
        return rows
    for row in [*(market_data.get('history') or []), *(market_data.get('bars') or [])]:
        if _market_symbol_from_row(row, symbol) == symbol and _normal_date(row.get('date') or row.get('trade_date')) == trade_date:
            rows.append(row)
    return rows


def _market_state(cycle, market_data, symbol, trade_date):
    rows = _market_rows_for_day(market_data, symbol, trade_date)
    if any(str(row.get('state') or '').lower() == 'suspended' or row.get('suspended') is True for row in rows):
        return 'suspended'
    if any(row.get('close') is not None and float(row['close']) > 0 for row in rows):
        return 'available'
    if cycle.get('close') is not None or cycle.get('pct_chg') is not None:
        return 'available'
    return 'missing'


def _finding_for_day(day, cycle, market_state, event_by_date):
    total = int(cycle.get('total') or 0)
    if total == 0:
        return 'no_discussion'
    if market_state == 'missing' and day and day.get('status') == 'missing_price':
        return 'blocked_by_market'
    pricing = (day or {}).get('pricing') or {}
    research = (day or {}).get('research') or {}
    direction = research.get('direction') or pricing.get('judgment')
    if direction in ('possible_underpricing', 'possible_overpricing', 'explained', 'insufficient'):
        return direction
    summary = (day or {}).get('final') or {}
    if summary and not summary.get('needs_research'):
        return 'not_needed'
    events = event_by_date.get(cycle.get('trade_date'), [])
    if events and all(event.get('eligibility') in ('blocked_by_market', 'blocked') for event in events):
        return 'blocked_by_market'
    if events and not day:
        return 'insufficient'
    if not events and not day:
        return 'not_needed'
    return 'insufficient'


def _daily_review_input_sha(study, profile_id, cycle, day, market_state):
    manifest = (study or {}).get('manifest') or {}
    return _sha256_json(dict(
        snapshot_id=manifest.get('snapshot_id'), input_hash=manifest.get('input_hash'),
        profile_id=profile_id, cycle=cycle, day=day, market_state=market_state,
    ))


def _calendar_dates(conn, stock_id, start, end):
    row = conn.execute('SELECT exchange FROM stocks WHERE stock_id=?', (stock_id,)).fetchone()
    if not row or row['exchange'] not in ('SH', 'SZ', 'BJ'):
        return None
    values = conn.execute(
        """SELECT session_date,is_open FROM trading_calendar
           WHERE exchange=? AND session_date BETWEEN ? AND ? ORDER BY session_date""",
        (row['exchange'], start, end),
    ).fetchall()
    if not values:
        return None
    return [item['session_date'] for item in values if item['is_open']]


def _comment_id_for_uid(conn, stock_id, uid_value):
    match = re.fullmatch(r'([A-Z0-9]+):/(post|comment)/(.+)', str(uid_value or ''))
    if not match:
        return None
    symbol, namespace, external_id = match.groups()
    exchange, code, asset_type = _stock_key(symbol)
    row = conn.execute(
        """SELECT c.comment_id FROM comments c JOIN stocks s ON s.stock_id=c.stock_id
           WHERE s.exchange=? AND s.code=? AND s.asset_type=? AND c.stock_id=?
             AND c.scope=? AND c.external_id=?""",
        (exchange, code, asset_type, stock_id, _namespace_scope(namespace), external_id),
    ).fetchone()
    return int(row['comment_id']) if row else None


def _insert_evidence(conn, run_id, stock_id, trade_date, evidence_key, kind, source,
                     quote, *, comment_id=None, source_url=None, source_time=None,
                     observed=None, context=None):
    if not quote or not str(quote).strip():
        return False
    observed_utc = _utc_iso(observed or _now())
    source_utc = _utc_iso(source_time) if source_time else None
    if source_utc and source_utc > observed_utc:
        observed_utc = source_utc
    conn.execute(
        """INSERT OR IGNORE INTO research_evidence(
               run_id,stock_id,trade_date,evidence_key,kind,comment_id,source,source_url,
               source_time_utc,observed_at_utc,quote,review_context_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (run_id, stock_id, trade_date, str(evidence_key), kind, comment_id, str(source or 'unknown'),
         source_url, source_utc, observed_utc, str(quote).strip(), _dumps(context or {})),
    )
    return conn.execute('SELECT changes()').fetchone()[0] > 0


def _persist_day_evidence(conn, *, run_id, stock_id, trade_date, study, day, cycle,
                          market_data, symbol):
    windows = {row.get('window_id'): row for row in (study.get('windows') or study.get('time_series') or [])}
    events = {row.get('event_id'): row for row in study.get('events') or []}
    event_dates = {event_id: event.get('trade_date') or
                   (windows.get(event.get('window_id')) or {}).get('trade_date')
                   for event_id, event in events.items()}
    local_map = {}
    for record in study.get('local') or []:
        local_map[(record.get('event_id'), record.get('evidence_id'))] = record
    for record in (day or {}).get('local') or []:
        local_map[(record.get('event_id'), record.get('evidence_id'))] = record

    evidence_items = list(study.get('evidence') or [])
    for event in study.get('events') or []:
        evidence_items.extend(event.get('evidence') or [])
    evidence_items.extend((day or {}).get('evidence') or [])
    for item in evidence_items:
        item_day = item.get('trade_date') or event_dates.get(item.get('event_id'))
        if not item_day and item.get('window_id'):
            item_day = (windows.get(item.get('window_id')) or {}).get('trade_date')
        if item_day != trade_date:
            continue
        evidence_key = item.get('evidence_id') or item.get('evidence_key') or item.get('id')
        if not evidence_key:
            continue
        local = local_map.get((item.get('event_id'), evidence_key)) or {}
        uid_value = item.get('uid') or local.get('uid')
        comment_id = _comment_id_for_uid(conn, stock_id, uid_value) if uid_value else None
        if comment_id is not None:
            quote = item.get('text') or item.get('quote') or local.get('text')
            _insert_evidence(
                conn, run_id, stock_id, trade_date, evidence_key, 'comment',
                item.get('source') or 'xueqiu', quote, comment_id=comment_id,
                source_url=item.get('source_url') or item.get('url') or local.get('url'),
                source_time=item.get('published_at') or item.get('source_time') or local.get('published_at'),
                observed=item.get('observed_at') or item.get('collected_at') or _now(),
                context={'event_id': item.get('event_id'), 'category': item.get('category')},
            )
        elif item.get('kind') == 'news' and (item.get('source_url') or item.get('url')):
            _insert_evidence(
                conn, run_id, stock_id, trade_date, evidence_key, 'news',
                item.get('source') or 'news', item.get('excerpt') or item.get('quote') or item.get('title'),
                source_url=item.get('source_url') or item.get('url'),
                source_time=item.get('published_at'), observed=item.get('observed_at') or _now(),
                context={'event_id': item.get('event_id'), 'title': item.get('title')},
            )

    sources = (day or {}).get('news_sources') or {}
    cited_news = set()
    for branch in ((day or {}).get('news_analysis') or {}, (day or {}).get('pricing') or {}):
        cited_news.update(branch.get('news_ids') or [])
    for item in sources.get('items') or []:
        evidence_key = item.get('news_id') or item.get('evidence_id')
        source_url = item.get('url') or item.get('source_url')
        if not evidence_key or not source_url or (cited_news and evidence_key not in cited_news):
            continue
        _insert_evidence(
            conn, run_id, stock_id, trade_date, evidence_key, 'news',
            item.get('source') or 'news', item.get('excerpt') or item.get('title'),
            source_url=source_url, source_time=item.get('published_at'),
            observed=item.get('observed_at') or item.get('collected_at') or _now(),
            context={'title': item.get('title'), 'news_id': evidence_key},
        )

    for index, bar in enumerate(_market_rows_for_day(market_data, symbol, trade_date), 1):
        quote = f"收盘={bar.get('close')}；涨跌幅={bar.get('pct_chg')}%"
        _insert_evidence(
            conn, run_id, stock_id, trade_date,
            f'MARKET-{trade_date}-{index}', 'market',
            bar.get('source') or bar.get('provider') or bar.get('api') or 'market_daily', quote,
            source_time=bar.get('date') or trade_date,
            observed=bar.get('fetched_at') or bar.get('observed_at') or _now(),
            context={'price_basis': bar.get('price_basis') or bar.get('api')},
        )


def _publish_daily_reviews(conn, *, run_id, stock_id, profile_id, symbol, study, market_data):
    if not isinstance(study, dict) or study.get('status') in ('error', 'failed'):
        return 0, 0
    windows = list(study.get('windows') or study.get('time_series') or [])
    cycles = [row for row in windows if row.get('kind') == 'cycle' and row.get('trade_date')]
    daily = {row.get('trade_date'): row for row in study.get('daily_judgments') or []}
    event_by_date = {}
    for event in study.get('events') or []:
        event_day = event.get('trade_date')
        if not event_day and event.get('window_id'):
            event_day = next((w.get('trade_date') for w in windows
                              if w.get('window_id') == event.get('window_id')), None)
        if event_day:
            event_by_date.setdefault(event_day, []).append(event)
    published, candidates = 0, 0
    for cycle in cycles:
        if (cycle.get('is_complete') is False or
                cycle.get('coverage_status') in ('partial', 'gap')):
            continue
        trade_date = _normal_date(cycle['trade_date'])
        day = daily.get(trade_date)
        market_state = _market_state(cycle, market_data, symbol, trade_date)
        total = max(0, int(cycle.get('total') or 0))
        s_n = max(0, min(total, int(cycle.get('scored') or 0)))
        e_n = max(0, min(total, int(cycle.get('E_n') or 0)))
        if e_n == 0:
            e_n = min(total, sum(int(cycle.get(key) or 0) for key in ('price_up', 'price_down', 'price_flat')))
        b_n = max(0, min(total, int(cycle.get('B_n') or 0)))
        if b_n == 0:
            b_n = min(total, sum(int(cycle.get(key) or 0) for key in ('buy', 'add', 'sell', 'reduce')))
        finding = _finding_for_day(day, cycle, market_state, event_by_date)
        initial = (day or {}).get('final') or {'status': (day or {}).get('status', 'not_run')}
        onsite = dict(status=(day or {}).get('stages', {}).get('local', {}).get('status', 'not_run'),
                      finding=(day or {}).get('local_analysis'),
                      evidence=(day or {}).get('evidence') or [])
        offsite = dict(status=(day or {}).get('stages', {}).get('news', {}).get('status', 'not_run'),
                       finding=(day or {}).get('news_analysis'),
                       sources=(day or {}).get('news_sources') or {})
        synthesis = dict(status=(day or {}).get('status', 'facts_only'),
                         finding=(day or {}).get('pricing'),
                         research=(day or {}).get('research'),
                         tool_trace=(day or {}).get('tool_trace') or [])
        input_sha = _daily_review_input_sha(study, profile_id, cycle, day, market_state)
        candidates += 1
        before = conn.total_changes
        conn.execute(
            """INSERT INTO daily_reviews(
                   stock_id,trade_date,run_id,profile_id,input_sha256,published_at_utc,
                   post_n,s_n,s,e_n,e,b_n,b,market_state,finding,
                   initial_json,onsite_json,offsite_json,synthesis_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(stock_id,trade_date) DO UPDATE SET
                   run_id=excluded.run_id,profile_id=excluded.profile_id,
                   input_sha256=excluded.input_sha256,published_at_utc=excluded.published_at_utc,
                   post_n=excluded.post_n,s_n=excluded.s_n,s=excluded.s,
                   e_n=excluded.e_n,e=excluded.e,b_n=excluded.b_n,b=excluded.b,
                   market_state=excluded.market_state,finding=excluded.finding,
                   initial_json=excluded.initial_json,onsite_json=excluded.onsite_json,
                   offsite_json=excluded.offsite_json,synthesis_json=excluded.synthesis_json
               WHERE excluded.run_id>daily_reviews.run_id
                 AND (excluded.market_state<>'missing' OR daily_reviews.market_state='missing')""",
            (stock_id, trade_date, run_id, profile_id, input_sha, _now(), total, s_n,
             cycle.get('S') if s_n else None, e_n, cycle.get('E') if e_n else None,
             b_n, cycle.get('B') if b_n else None, market_state, finding,
             _dumps(initial), _dumps(onsite), _dumps(offsite), _dumps(synthesis)),
        )
        if conn.total_changes > before:
            published += 1
            _persist_day_evidence(conn, run_id=run_id, stock_id=stock_id,
                                  trade_date=trade_date, study=study, day=day,
                                  cycle=cycle, market_data=market_data, symbol=symbol)
    return published, candidates


def _publish_period_review(conn, *, run_id, stock_id, profile_id, symbol, study, market_data):
    period = (study or {}).get('period')
    if not isinstance(period, dict) or period.get('status') not in ('complete', 'cached'):
        return False
    finding = period.get('finding')
    if not isinstance(finding, dict):
        return False
    days = sorted({_normal_date(row.get('date') or row.get('trade_date'))
                   for row in period.get('days') or [] if row.get('date') or row.get('trade_date')})
    start = _normal_date(period.get('start') or (days[0] if days else None)) if (period.get('start') or days) else None
    end = _normal_date(period.get('end') or (days[-1] if days else None)) if (period.get('end') or days) else None
    if not start or not end or not days or start > end:
        return False
    exchange, _, _ = _stock_key(symbol)
    if exchange not in ('SH', 'SZ', 'BJ'):
        return False
    calendar = _calendar_dates(conn, stock_id, start, end)
    if calendar is None or calendar != days:
        return False
    placeholders = ','.join('?' for _ in days)
    rows = conn.execute(
        f"""SELECT trade_date,run_id,input_sha256,profile_id FROM daily_reviews
            WHERE stock_id=? AND profile_id=? AND trade_date IN ({placeholders})
            ORDER BY trade_date""",
        (stock_id, profile_id, *days),
    ).fetchall()
    if [row['trade_date'] for row in rows] != days:
        return False
    windows = {row.get('trade_date'): row for row in (study.get('windows') or study.get('time_series') or [])
               if row.get('kind') == 'cycle' and row.get('trade_date')}
    daily = {row.get('trade_date'): row for row in study.get('daily_judgments') or []}
    for row in rows:
        cycle = windows.get(row['trade_date'])
        if (cycle is None or cycle.get('is_complete') is False
                or cycle.get('coverage_status') in ('partial', 'gap')):
            return False
        market_state = _market_state(cycle, market_data, symbol, row['trade_date'])
        expected = _daily_review_input_sha(study, profile_id, cycle,
                                           daily.get(row['trade_date']), market_state)
        if row['input_sha256'] != expected:
            return False
    basis = [dict(trade_date=row['trade_date'], run_id=row['run_id'],
                  input_sha256=row['input_sha256'], profile_id=row['profile_id']) for row in rows]
    basis_json = _dumps(basis, sort_keys=True)
    basis_hash = _sha256_text(basis_json)
    model = str(period.get('model') or '')
    if not model:
        return False
    cursor = conn.execute(
        """INSERT INTO period_reviews(
               stock_id,start_date,end_date,run_id,profile_id,basis_sha256,basis_json,
               conclusion_json,model,published_at_utc)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(stock_id,start_date,end_date) DO UPDATE SET
               run_id=excluded.run_id,profile_id=excluded.profile_id,
               basis_sha256=excluded.basis_sha256,basis_json=excluded.basis_json,
               conclusion_json=excluded.conclusion_json,model=excluded.model,
               published_at_utc=excluded.published_at_utc
           WHERE excluded.run_id>period_reviews.run_id""",
        (stock_id, start, end, run_id, profile_id, basis_hash, basis_json,
         _dumps(dict(status=period.get('status'), finding=finding,
                     counts=period.get('counts'), input_hash=period.get('input_hash'))),
         model, _now()),
    )
    return cursor.rowcount > 0


def _safe_run_key(run_id):
    value = str(run_id or 'default')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', value):
        raise ValueError('报告 run_id 格式无效')
    return value


def _report_bundle_path(db_path, run_id='default', report_dir=None):
    key = _safe_run_key(run_id)
    base = Path(report_dir) if report_dir is not None else Path(db_path).parent
    return base / '.sentiscope' / 'reports' / f'{key}.json'


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.ss-', suffix='.tmp', dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        temp.write_text(_dumps(value, sort_keys=True), encoding='utf8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _report_dates(summary_rows, daily_signals, audit_rows):
    dates = []
    for row in [*summary_rows, *daily_signals, *audit_rows]:
        value = row.get('day') or row.get('published_at')
        if value and str(value)[:10] not in ('全期', ''):
            try:
                dates.append(_normal_date(value))
            except (TypeError, ValueError):
                pass
    return _run_dates(dates=dates)


def save_report_bundle(db_path, *, run_id='default', payload=None, summary_rows=(),
                       daily_signals=(), actions=(), audit_rows=(), joint_rows=(),
                       author_rows=(), study=None, messages=(), market_data=None,
                       analysis_run_id=None, config=None, report_dir=None):
    """Publish normalized research to the nine tables and keep rebuildable report JSON on disk."""
    payload = dict(payload or {})
    study = study if study is not None else payload.get('study')
    code = payload.get('code') or (study or {}).get('manifest', {}).get('symbol') or ''
    if not code:
        raise ValueError('报告缺少标的代码')
    summary_rows, daily_signals = list(summary_rows), list(daily_signals)
    actions, audit_rows = list(actions), list(audit_rows)
    joint_rows, author_rows = list(joint_rows), list(author_rows)
    messages = list(messages or [])
    start, end = _report_dates(summary_rows, daily_signals, audit_rows)
    manifest = (study or {}).get('manifest') or {}
    effective_config = dict(config or manifest.get('config') or {})
    effective_config.update(
        source=effective_config.get('source', 'xueqiu'),
        study_schema=manifest.get('schema_version'),
        research_path=manifest.get('research_path'),
        mode=manifest.get('mode'),
        annotation_models=sorted({str(row.get('model')) for row in messages if row.get('model')}),
        annotation_rules=sorted({str(row.get('rules')) for row in messages if row.get('rules')}),
        price_basis=effective_config.get('price_basis', 'unadjusted'),
    )
    profile_id = _profile_id(effective_config)
    output_dir = Path(report_dir) if report_dir is not None else Path(db_path).parent
    if analysis_run_id is None:
        analysis_run_id = begin_analysis_run(
            db_path, code, config=effective_config, start_date=start, end_date=end,
            output_dir=output_dir, name=payload.get('name'),
        )
    analysis_run_id = int(analysis_run_id)
    bundle = {
        'schema': 1,
        'analysis_run_id': analysis_run_id,
        'payload': _json_safe(payload),
        'tables': {
            'summary': _json_safe(summary_rows), 'daily_signals': _json_safe(daily_signals),
            'actions': _json_safe(actions), 'audit': _json_safe(audit_rows),
            'joint': _json_safe(joint_rows), 'author_sensitivity': _json_safe(author_rows),
        },
    }
    bundle_path = _report_bundle_path(db_path, run_id, report_dir)
    previous_bundle = bundle_path.read_bytes() if bundle_path.exists() else None
    _atomic_json(bundle_path, bundle)
    try:
        with connect_db(db_path) as conn:
            conn.execute('BEGIN IMMEDIATE')
            run = conn.execute('SELECT * FROM analysis_runs WHERE run_id=?',
                               (analysis_run_id,)).fetchone()
            if run is None or run['status'] not in ('running', 'ready'):
                raise ValueError('分析运行不存在或已经结束')
            stock_id = _ensure_stock(conn, code, payload.get('name'))
            conn.execute(
                """UPDATE analysis_runs SET stock_id=?,profile_id=?,start_date=?,end_date=?,
                       output_dir=?,config_json=?,status='ready'
                   WHERE run_id=? AND status IN ('running','ready')""",
                (stock_id, profile_id, start, end, _relative_output_dir(db_path, output_dir),
                 _dumps(effective_config), analysis_run_id),
            )
            _store_report_annotations(conn, messages)
            _persist_market_dataset(conn, market_data, code)
            study_status = (study or {}).get('status')
            if study_status not in ('error', 'failed'):
                published, candidates = _publish_daily_reviews(
                    conn, run_id=analysis_run_id, stock_id=stock_id, profile_id=profile_id,
                    symbol=code, study=study or {}, market_data=market_data,
                )
                _publish_period_review(conn, run_id=analysis_run_id, stock_id=stock_id,
                                       profile_id=profile_id, symbol=code, study=study or {},
                                       market_data=market_data)
                status = 'superseded' if candidates and published == 0 else 'published'
            else:
                status = 'failed'
            conn.execute('UPDATE analysis_runs SET status=?,finished_at_utc=? WHERE run_id=?',
                         (status, _now(), analysis_run_id))
            conn.commit()
    except Exception:
        if previous_bundle is None:
            bundle_path.unlink(missing_ok=True)
        else:
            fd, name = tempfile.mkstemp(prefix='.ss-restore-', suffix='.tmp', dir=bundle_path.parent)
            os.close(fd)
            restore = Path(name)
            try:
                restore.write_bytes(previous_bundle)
                os.replace(restore, bundle_path)
            finally:
                restore.unlink(missing_ok=True)
        raise


def _load_report_bundle(db_path, run_id='default', report_dir=None):
    path = _report_bundle_path(db_path, run_id, report_dir)
    if path.is_file():
        try:
            obj = json.loads(path.read_text('utf8'))
            if obj.get('schema') == 1 and isinstance(obj.get('payload'), dict):
                return obj
        except (OSError, ValueError, TypeError):
            pass
    html = Path(report_dir or Path(db_path).parent) / 'index.html'
    if html.is_file():
        from sentiscope.reporting.rebuild import extract_report_data
        payload = extract_report_data(html)
        if isinstance(payload, dict):
            return {'schema': 1, 'payload': payload, 'tables': _derive_report_tables(payload)}
    raise ValueError(f'运行目录缺少报告数据：{db_path} ({run_id})')


def _derive_report_tables(payload):
    summary = []
    if payload.get('overall'):
        summary.append(payload['overall'])
    summary.extend(payload.get('days') or [])
    if payload.get('post_summary'):
        summary.append(payload['post_summary'])
    summary.extend(payload.get('post_days') or [])
    messages = payload.get('messages') or []
    actions = {}
    for row in messages:
        key = (row.get('action') or '待处理', row.get('action_time') or '无')
        actions[key] = actions.get(key, 0) + 1
    action_rows = [dict(action=key[0], time=key[1], count=count)
                   for key, count in sorted(actions.items(), key=lambda item: (-item[1], item[0]))]
    try:
        from sentiscope.analysis.timeline import joint
        joint_rows = list(joint(dict(day=(row.get('published_at') or '')[:10], **row)
                                for row in messages))
    except (KeyError, TypeError, ValueError):
        joint_rows = []
    return {
        'summary': summary,
        'daily_signals': [row for row in (payload.get('days') or []) if row.get('day')],
        'actions': action_rows,
        'audit': messages,
        'joint': joint_rows,
        'author_sensitivity': payload.get('author_comparisons') or [],
    }


def load_report_payload(db_path, *, run_id='default', report_dir=None):
    return _load_report_bundle(db_path, run_id, report_dir)['payload']


def load_report_table(db_path, table_name, *, run_id='default', report_dir=None):
    allowed = {'summary', 'daily_signals', 'actions', 'audit', 'joint', 'author_sensitivity'}
    if table_name not in allowed:
        raise ValueError(f'未知报告表：{table_name}')
    bundle = _load_report_bundle(db_path, run_id, report_dir)
    tables = bundle.get('tables') or _derive_report_tables(bundle['payload'])
    return list(tables.get(table_name) or [])


def _research_table_path(db_path, table_name, run_id='default'):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', str(table_name)):
        raise ValueError('研究表名称无效')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', str(run_id or 'default')):
        raise ValueError('研究 run_id 无效')
    return Path(db_path).parent / '.sentiscope' / 'research' / str(run_id or 'default') / f'{table_name}.jsonl'


def _atomic_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.ss-', suffix='.tmp', dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        with temp.open('w', encoding='utf8', newline='') as stream:
            for row in rows:
                stream.write(_dumps(row) + '\n')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save_research_table(db_path, table_name, rows, *, run_id='default'):
    rows = list(rows)
    with connect_db(db_path):
        pass
    _atomic_jsonl(_research_table_path(db_path, table_name, run_id), rows)


def load_research_table(db_path, table_name, *, run_id='default'):
    path = _research_table_path(db_path, table_name, run_id)
    if not path.is_file():
        return []
    try:
        return [json.loads(line) for line in path.read_text('utf8').splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def list_research_tables(db_path, *, run_id='default'):
    folder = Path(db_path).parent / '.sentiscope' / 'research' / str(run_id or 'default')
    if not folder.is_dir():
        return []
    return sorted(path.stem for path in folder.glob('*.jsonl') if path.is_file())


def export_table_csv(db_path, table_name, out_csv, *, run_id='default', kind='report'):
    """Create an explicitly requested CSV from a report or research sidecar."""
    from sentiscope.collection.xueqiu import safe_csv
    rows = (load_report_table(db_path, table_name, run_id=run_id)
            if kind == 'report' else load_research_table(db_path, table_name, run_id=run_id))
    out_csv = Path(out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else [])
        writer.writeheader()
        for row in rows:
            writer.writerow({key: safe_csv(value) for key, value in row.items()})
    return out_csv


def _market_intraday_path(db_path):
    path = Path(db_path)
    return path.with_name(path.stem + '.intraday.jsonl')


def _load_jsonl_rows(path):
    path = Path(path)
    if not path.is_file():
        return []
    try:
        return [json.loads(line) for line in path.read_text('utf8').splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def save_market_bars_cache(db_path, provider, rows):
    rows = list(rows)
    if not rows:
        return 0
    with connect_db(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        for row in rows:
            symbol = _market_symbol_from_row(row)
            if symbol:
                _save_market_bar(conn, symbol, row, provider)
        conn.commit()
    return len(rows)


def load_market_bars_cache(db_path, target, ts_code, *, api=None, start=None, end=None,
                           provider=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    exchange, code, asset_type = _stock_key(target)
    clauses = ['s.exchange=?', 's.code=?', 's.asset_type=?']
    params = [exchange, code, asset_type]
    if provider is not None:
        clauses.append('m.source=?')
        params.append(str(provider))
    if start is not None:
        clauses.append('m.trade_date>=?')
        params.append(_normal_date(start))
    if end is not None:
        clauses.append('m.trade_date<=?')
        params.append(_normal_date(end))
    if cutoff is not None:
        clauses.append('m.observed_at_utc<=?')
        params.append(_utc_iso(cutoff))
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"""SELECT m.*,s.exchange,s.code FROM market_daily m
                JOIN stocks s ON s.stock_id=m.stock_id
                WHERE {' AND '.join(clauses)} ORDER BY m.trade_date""", params,
        ).fetchall()
    return [dict(
        target=_stock_symbol(row['exchange'], row['code']), ts_code=ts_code,
        api=api or row['price_basis'], date=row['trade_date'], open=row['open'], high=row['high'],
        low=row['low'], close=row['close'], pre_close=row['pre_close'], pct_chg=row['pct_chg'],
        vol=row['volume'], amount=row['amount'], fetched_at=_local_iso(row['observed_at_utc']),
        source=row['source'], state=row['state'], price_basis=row['price_basis'],
        version=f"{row['source']}:{row['price_basis']}",
    ) for row in rows]


def save_market_intraday_cache(db_path, provider, rows):
    path = _market_intraday_path(db_path)
    existing = {(row.get('provider'), row.get('target'), row.get('ts_code'),
                 row.get('date'), row.get('session_half')): row for row in _load_jsonl_rows(path)}
    for row in rows:
        item = dict(row, provider=provider)
        key = (provider, item.get('target'), item.get('ts_code'), item.get('date'), item.get('session_half'))
        old = existing.get(key)
        if old is None or str(item.get('fetched_at') or '') > str(old.get('fetched_at') or ''):
            existing[key] = item
    _atomic_jsonl(path, sorted(existing.values(), key=lambda x: (x.get('target') or '', x.get('date') or '', x.get('session_half') or '')))
    return len(rows)


def load_market_intraday_cache(db_path, target, ts_code, *, start=None, end=None,
                               provider=None, cutoff=None):
    rows = _load_jsonl_rows(_market_intraday_path(db_path))
    output = []
    for row in rows:
        if row.get('target') != target or row.get('ts_code') != ts_code:
            continue
        if provider is not None and row.get('provider') != provider:
            continue
        day = _normal_date(row.get('date'))
        if start is not None and day < _normal_date(start):
            continue
        if end is not None and day > _normal_date(end):
            continue
        if cutoff is not None and _utc_iso(row.get('fetched_at')) > _utc_iso(cutoff):
            continue
        output.append(row)
    return sorted(output, key=lambda row: (row.get('date') or '', row.get('session_half') or ''))


def save_market_calendar_cache(db_path, provider, rows):
    rows = list(rows)
    if not rows:
        return 0
    with connect_db(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        for row in rows:
            exchange = _calendar_exchange(row['exchange'])
            if exchange is None:
                continue
            day = _normal_date(row.get('cal_date') or row.get('session_date') or row.get('trade_date'))
            fetched = _utc_iso(row.get('fetched_at') or _now())
            conn.execute(
                """INSERT INTO trading_calendar(exchange,session_date,is_open,source,refreshed_at_utc)
                   VALUES(?,?,?,?,?) ON CONFLICT(exchange,session_date) DO UPDATE SET
                   is_open=excluded.is_open,source=excluded.source,
                   refreshed_at_utc=excluded.refreshed_at_utc
                   WHERE excluded.refreshed_at_utc>trading_calendar.refreshed_at_utc""",
                (exchange, day, int(row.get('is_open') in (1, True, '1')), provider, fetched),
            )
        conn.commit()
    return len(rows)


def load_market_calendar_cache(db_path, exchange, *, start=None, end=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    normalized_exchange = _calendar_exchange(exchange)
    if normalized_exchange is None:
        return []
    clauses, params = ['exchange=?'], [normalized_exchange]
    if start is not None:
        clauses.append('session_date>=?')
        params.append(_normal_date(start))
    if end is not None:
        clauses.append('session_date<=?')
        params.append(_normal_date(end))
    if cutoff is not None:
        clauses.append('refreshed_at_utc<=?')
        params.append(_utc_iso(cutoff))
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM trading_calendar WHERE {' AND '.join(clauses)} ORDER BY session_date",
            params,
        ).fetchall()
    open_dates = [row['session_date'] for row in rows if row['is_open']]
    previous = {}
    for idx, day in enumerate(open_dates):
        previous[day] = open_dates[idx - 1] if idx else None
    return [dict(exchange=row['exchange'], cal_date=row['session_date'].replace('-', ''),
                 is_open=row['is_open'], pretrade_date=(previous.get(row['session_date']) or '').replace('-', '') or None,
                 fetched_at=_local_iso(row['refreshed_at_utc']), source=row['source'])
            for row in rows]

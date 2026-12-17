"""Unified SQLite storage layer with WAL mode, schema migrations, and repositories."""
from contextlib import contextmanager
import csv
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from sentiscope.messages import CN

_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    symbol_name TEXT,
    mode TEXT,
    source_run_id TEXT,
    status TEXT,
    cutoff TEXT,
    clock TEXT,
    config_json TEXT,
    meta_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_pages (
    run_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    page INTEGER NOT NULL,
    received INTEGER,
    new_count INTEGER,
    kept INTEGER,
    oldest TEXT,
    newest TEXT,
    max_page INTEGER,
    collected_at TEXT NOT NULL,
    PRIMARY KEY (run_id, symbol, page)
);

CREATE TABLE IF NOT EXISTS raw_posts (
    run_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'xueqiu',
    symbol TEXT NOT NULL,
    kind TEXT NOT NULL,
    post_id TEXT NOT NULL,
    reply_id TEXT NOT NULL DEFAULT '',
    root_id TEXT,
    parent_id TEXT,
    container_id TEXT,
    depth INTEGER,
    title TEXT,
    text TEXT,
    published_at TEXT,
    observed_at TEXT,
    author_key TEXT,
    like_count INTEGER,
    reply_count INTEGER,
    retweet_count INTEGER,
    fav_count INTEGER,
    url TEXT,
    page INTEGER,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, source, symbol, kind, post_id, reply_id)
);

CREATE INDEX IF NOT EXISTS idx_raw_posts_symbol_time
    ON raw_posts(run_id, symbol, published_at);
CREATE INDEX IF NOT EXISTS idx_raw_posts_root
    ON raw_posts(run_id, root_id);

CREATE TABLE IF NOT EXISTS thread_checkpoints (
    run_id TEXT NOT NULL,
    root_id TEXT NOT NULL,
    expected INTEGER,
    pages INTEGER NOT NULL DEFAULT 0,
    count INTEGER NOT NULL DEFAULT 0,
    next_cursor TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    filtered INTEGER NOT NULL DEFAULT 0,
    mismatch INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, root_id)
);

-- Legacy sentiment cache tables preserved for full backwards compatibility.
CREATE TABLE IF NOT EXISTS messages (
    run TEXT,
    uid TEXT,
    raw TEXT,
    PRIMARY KEY (run, uid)
);

CREATE TABLE IF NOT EXISTS labels (
    uid TEXT,
    hash TEXT,
    result TEXT,
    PRIMARY KEY (uid, hash)
);

CREATE TABLE IF NOT EXISTS report_meta (
    run_id TEXT PRIMARY KEY,
    report_schema TEXT,
    template_version TEXT,
    code TEXT NOT NULL,
    name TEXT,
    market TEXT,
    ts TEXT,
    posts INTEGER NOT NULL DEFAULT 0,
    replies INTEGER NOT NULL DEFAULT 0,
    flags INTEGER NOT NULL DEFAULT 0,
    logged INTEGER NOT NULL DEFAULT 0,
    model_json TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    limits_json TEXT NOT NULL,
    extra_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS report_summary (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    scope TEXT NOT NULL,
    day TEXT NOT NULL,
    delta REAL,
    total INTEGER NOT NULL,
    positive INTEGER NOT NULL,
    negative INTEGER NOT NULL,
    neutral INTEGER NOT NULL,
    mixed INTEGER NOT NULL,
    unknown INTEGER NOT NULL,
    unrelated INTEGER NOT NULL,
    pending INTEGER NOT NULL,
    identified INTEGER NOT NULL,
    scored INTEGER NOT NULL,
    coverage REAL,
    score_coverage REAL,
    S REAL,
    variance REAL,
    expressed INTEGER NOT NULL DEFAULT 0,
    ts_code TEXT,
    close REAL,
    pct_chg REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS report_daily_signals (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    scope TEXT NOT NULL,
    day TEXT NOT NULL,
    total INTEGER NOT NULL,
    scored INTEGER NOT NULL,
    S REAL,
    E_n INTEGER,
    E REAL,
    B_n INTEGER,
    B REAL,
    close REAL,
    pct_chg REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS report_actions (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    action TEXT NOT NULL,
    action_time TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS report_audit (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    uid TEXT,
    message_id TEXT NOT NULL,
    root_id TEXT,
    parent_id TEXT,
    message_type TEXT,
    published_at TEXT,
    sentiment TEXT,
    evidence TEXT,
    action TEXT,
    action_time TEXT,
    action_flag TEXT,
    action_candidate TEXT,
    candidate_quote TEXT,
    action_quote TEXT,
    price TEXT,
    price_quote TEXT,
    reason TEXT,
    text TEXT,
    url TEXT,
    is_truncated INTEGER,
    signs_json TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_report_audit_day
    ON report_audit(run_id, published_at);

CREATE TABLE IF NOT EXISTS report_joint (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    day TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS report_author_sensitivity (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    day TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS study_manifests (
    run_id TEXT PRIMARY KEY,
    snapshot_id TEXT,
    symbol TEXT,
    mode TEXT,
    status TEXT,
    agent_status TEXT,
    agent_error TEXT,
    pricing_note TEXT,
    error_title TEXT,
    error TEXT,
    market_warning TEXT,
    empty_reason TEXT,
    manifest_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS study_windows (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    window_id TEXT,
    kind TEXT,
    trade_date TEXT,
    start TEXT,
    end TEXT,
    total INTEGER,
    scored INTEGER,
    S REAL,
    E REAL,
    B REAL,
    close REAL,
    pct_chg REAL,
    is_complete INTEGER,
    coverage_status TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS study_events (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    symbol TEXT,
    window_id TEXT,
    trade_date TEXT,
    kind TEXT,
    eligibility TEXT,
    selection TEXT,
    review_required INTEGER,
    question TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS study_evidence (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    uid TEXT,
    sentiment TEXT,
    price TEXT,
    action TEXT,
    action_time TEXT,
    category TEXT,
    text TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS study_outcomes (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT,
    snapshot_id TEXT,
    horizon INTEGER,
    status TEXT,
    asset_return REAL,
    market_return REAL,
    excess_return REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS research_tables (
    run_id TEXT NOT NULL,
    table_name TEXT NOT NULL,
    seq INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, table_name, seq)
);

CREATE INDEX IF NOT EXISTS idx_research_tables_lookup
    ON research_tables(run_id, table_name);
"""

_MIGRATION_V2 = """
CREATE TABLE IF NOT EXISTS canonical_messages (
    source TEXT NOT NULL DEFAULT 'xueqiu',
    symbol TEXT NOT NULL,
    namespace TEXT NOT NULL,
    message_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    root_id TEXT,
    parent_id TEXT,
    container_id TEXT,
    depth INTEGER,
    message_type TEXT,
    published_at TEXT,
    first_observed_at TEXT NOT NULL,
    last_observed_at TEXT NOT NULL,
    author_key TEXT,
    followers_count INTEGER,
    verified INTEGER,
    official_marker TEXT,
    like_count INTEGER,
    reply_count INTEGER,
    retweet_count INTEGER,
    fav_count INTEGER,
    text TEXT,
    content_hash TEXT NOT NULL,
    url TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (source, symbol, namespace, message_id)
);

CREATE INDEX IF NOT EXISTS idx_canonical_symbol_time
    ON canonical_messages(symbol, published_at);
CREATE INDEX IF NOT EXISTS idx_canonical_root
    ON canonical_messages(symbol, root_id);

CREATE TABLE IF NOT EXISTS canonical_thread_state (
    source TEXT NOT NULL DEFAULT 'xueqiu',
    symbol TEXT NOT NULL,
    root_id TEXT NOT NULL,
    expected INTEGER,
    pages INTEGER NOT NULL DEFAULT 0,
    count INTEGER NOT NULL DEFAULT 0,
    next_cursor TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    filtered INTEGER NOT NULL DEFAULT 0,
    mismatch INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (source, symbol, root_id)
);

CREATE TABLE IF NOT EXISTS market_bars_cache (
    provider TEXT NOT NULL,
    target TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    api TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    pre_close REAL,
    pct_chg REAL,
    vol REAL,
    amount REAL,
    fetched_at TEXT NOT NULL,
    version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (provider, target, ts_code, api, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_market_bars_lookup
    ON market_bars_cache(target, ts_code, trade_date);

CREATE TABLE IF NOT EXISTS market_intraday_cache (
    provider TEXT NOT NULL,
    target TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    session_half TEXT NOT NULL,
    open REAL,
    close REAL,
    pct_chg REAL,
    vol REAL,
    amount REAL,
    fetched_at TEXT NOT NULL,
    version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (provider, target, ts_code, trade_date, session_half)
);

CREATE TABLE IF NOT EXISTS market_calendar_cache (
    provider TEXT NOT NULL,
    exchange TEXT NOT NULL,
    cal_date TEXT NOT NULL,
    is_open INTEGER NOT NULL,
    pretrade_date TEXT,
    fetched_at TEXT NOT NULL,
    version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (provider, exchange, cal_date)
);

CREATE TABLE IF NOT EXISTS daily_agent_judgments (
    snapshot_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    stage TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    trigger_reasons_json TEXT,
    tool_trace_json TEXT,
    finding_json TEXT,
    tokens INTEGER NOT NULL DEFAULT 0,
    http_calls INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, symbol, trade_date, stage, prompt_version, model)
);
"""

SCHEMA_VERSION = 2
MIGRATIONS = (_MIGRATION_V1, _MIGRATION_V2)


def _now():
    return datetime.now(CN).isoformat(timespec='seconds')


def _is_memory(path):
    return str(path) == ':memory:' or str(path).startswith('file::memory:')


def db_file(folder, name='sentiscope.db'):
    return Path(folder) / name


def apply_migrations(conn):
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    for idx, sql in enumerate(MIGRATIONS, start=1):
        if version < idx:
            with conn:
                conn.executescript(sql)
                conn.execute(f'PRAGMA user_version = {idx}')


def open_db(path):
    """Open a SQLite connection configured with WAL, foreign keys, and schema migrations."""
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
    apply_migrations(conn)
    return conn


@contextmanager
def connect_db(path):
    conn = open_db(path)
    try:
        yield conn
    finally:
        conn.close()


def _dumps(value):
    return json.dumps(value, ensure_ascii=False)


def upsert_run(conn, run_id, symbol, *, symbol_name=None, mode=None, source_run_id=None,
               status=None, cutoff=None, clock=None, config=None, meta=None):
    now = _now()
    conn.execute(
        """INSERT INTO runs(run_id, symbol, symbol_name, mode, source_run_id, status,
                            cutoff, clock, config_json, meta_json, created_at, updated_at)
           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(run_id) DO UPDATE SET
               symbol=excluded.symbol,
               symbol_name=COALESCE(excluded.symbol_name, runs.symbol_name),
               mode=COALESCE(excluded.mode, runs.mode),
               source_run_id=COALESCE(excluded.source_run_id, runs.source_run_id),
               status=COALESCE(excluded.status, runs.status),
               cutoff=COALESCE(excluded.cutoff, runs.cutoff),
               clock=COALESCE(excluded.clock, runs.clock),
               config_json=COALESCE(excluded.config_json, runs.config_json),
               meta_json=COALESCE(excluded.meta_json, runs.meta_json),
               updated_at=excluded.updated_at""",
        (run_id, symbol, symbol_name, mode, source_run_id, status, cutoff, clock,
         _dumps(config) if config is not None else None,
         _dumps(meta) if meta is not None else None, now, now),
    )


def save_collection_rows(folder, code, rows, *, run_id='default', kind='post', source='xueqiu',
                         db_name='sentiscope.db'):
    if not rows:
        return 0
    with connect_db(db_file(folder, db_name)) as conn, conn:
        upsert_run(conn, run_id, code, mode='collect', status='running')
        inserted = 0
        for row in rows:
            src = row.get('source', source)
            sym = row.get('symbol', code)
            row_kind = row.get('message_type') or row.get('kind') or kind
            post_id = str(row.get('root_id') or row.get('post_id') or row.get('requested_post_id')
                          or row.get('id') or row.get('message_id') or '')
            reply_id = str(row.get('reply_id') or (
                row.get('message_id') if row_kind != 'post' else ''
            ) or '')
            if not post_id:
                raise ValueError('raw_posts 缺少主帖 ID')
            cur = conn.execute(
                """INSERT OR REPLACE INTO raw_posts(
                       run_id, source, symbol, kind, post_id, reply_id, root_id, parent_id,
                       container_id, depth, title, text, published_at, observed_at, author_key,
                       like_count, reply_count, retweet_count, fav_count, url, page, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, src, sym, row_kind, post_id, reply_id,
                    str(row.get('root_id')) if row.get('root_id') is not None else post_id,
                    str(row.get('parent_id') or row.get('in_reply_to_comment_id'))
                    if (row.get('parent_id') or row.get('in_reply_to_comment_id')) is not None else None,
                    str(row.get('container_id')) if row.get('container_id') is not None else None,
                    row.get('depth'),
                    row.get('title'),
                    row.get('text'),
                    row.get('published_at') or row.get('time_cn'),
                    row.get('observed_at'),
                    row.get('author_key'),
                    row.get('like_count'),
                    row.get('reply_count'),
                    row.get('retweet_count'),
                    row.get('fav_count'),
                    row.get('url'),
                    row.get('page'),
                    _dumps(row),
                ),
            )
            inserted += cur.rowcount
        return inserted


def save_collection_page(folder, code, page_info, *, run_id='default', db_name='sentiscope.db'):
    with connect_db(db_file(folder, db_name)) as conn, conn:
        conn.execute(
            """INSERT OR REPLACE INTO collection_pages(
                   run_id, symbol, page, received, new_count, kept, oldest, newest, max_page, collected_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, code, int(page_info['page']), page_info.get('received'),
                page_info.get('new'), page_info.get('kept'), page_info.get('oldest'),
                page_info.get('newest'), page_info.get('maxPage'), _now(),
            ),
        )


def load_collection_rows(db_path, *, symbol=None, kind=None, run_id=None, root_id=None):
    if not Path(db_path).exists():
        return []
    clauses, params = [], []
    if run_id is not None:
        clauses.append('run_id = ?')
        params.append(run_id)
    if symbol is not None:
        clauses.append('symbol = ?')
        params.append(symbol)
    if kind is not None:
        clauses.append('kind = ?')
        params.append(kind)
    if root_id is not None:
        clauses.append('root_id = ?')
        params.append(str(root_id))
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f'SELECT payload_json FROM raw_posts {where} ORDER BY rowid ASC', params
        ).fetchall()
    return [json.loads(r['payload_json']) for r in rows]


def save_thread_checkpoint(db_path, run_id, root_id, info):
    with connect_db(db_path) as conn, conn:
        conn.execute(
            """INSERT OR REPLACE INTO thread_checkpoints(
                   run_id, root_id, expected, pages, count, next_cursor, done, filtered, mismatch, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, str(root_id), info.get('expected'), info.get('pages', 0),
                info.get('count', 0),
                None if info.get('next') is None else str(info.get('next')),
                int(bool(info.get('done'))),
                int(bool(info.get('filtered'))),
                int(bool(info.get('mismatch'))),
                _now(),
            ),
        )


def save_report_bundle(db_path, *, run_id='default', payload=None, summary_rows=(),
                       daily_signals=(), actions=(), audit_rows=(), joint_rows=(),
                       author_rows=(), study=None):
    """Persist all report tables and study artifacts atomically in SQLite."""
    payload = payload or {}
    code = payload.get('code') or (study or {}).get('manifest', {}).get('symbol') or ''
    with connect_db(db_path) as conn, conn:
        upsert_run(conn, run_id, code, symbol_name=payload.get('name'), mode='report', status='ready')
        for table_name in (
            'report_meta', 'report_summary', 'report_daily_signals', 'report_actions',
            'report_audit', 'report_joint', 'report_author_sensitivity',
            'study_manifests', 'study_windows', 'study_events', 'study_evidence', 'study_outcomes',
        ):
            conn.execute(f'DELETE FROM {table_name} WHERE run_id = ?', (run_id,))

        extra = {
            k: v for k, v in payload.items()
            if k not in (
                'report_schema', 'template_version', 'code', 'name', 'market', 'ts',
                'posts', 'replies', 'flags', 'logged', 'model', 'coverage', 'limits',
                'overall', 'days', 'post_summary', 'post_days', 'messages',
                'author_comparisons', 'study',
            )
        }
        conn.execute(
            """INSERT INTO report_meta(
                   run_id, report_schema, template_version, code, name, market, ts,
                   posts, replies, flags, logged, model_json, coverage_json,
                   limits_json, extra_json, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, payload.get('report_schema'), payload.get('template_version'),
                code, payload.get('name'), payload.get('market'), payload.get('ts'),
                int(payload.get('posts') or 0), int(payload.get('replies') or 0),
                int(payload.get('flags') or 0), int(bool(payload.get('logged'))),
                _dumps(payload.get('model') or []),
                _dumps(payload.get('coverage') or {}),
                _dumps(payload.get('limits') or {}),
                _dumps(extra), _now(),
            ),
        )

        for seq, row in enumerate(summary_rows):
            conn.execute(
                """INSERT INTO report_summary(
                       run_id, seq, scope, day, delta, total, positive, negative, neutral,
                       mixed, unknown, unrelated, pending, identified, scored, coverage,
                       score_coverage, S, variance, expressed, ts_code, close, pct_chg, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, seq, row['scope'], row['day'], row.get('delta'),
                    row['total'], row['positive'], row['negative'], row['neutral'],
                    row['mixed'], row['unknown'], row['unrelated'], row['pending'],
                    row['identified'], row['scored'], row.get('coverage'),
                    row.get('score_coverage'), row.get('S'), row.get('variance'),
                    row.get('expressed', 0), row.get('ts_code'), row.get('close'),
                    row.get('pct_chg'), _dumps(row),
                ),
            )

        for seq, row in enumerate(daily_signals):
            conn.execute(
                """INSERT INTO report_daily_signals(
                       run_id, seq, symbol, scope, day, total, scored, S, E_n, E,
                       B_n, B, close, pct_chg, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, seq, row.get('symbol', code), row.get('scope', '全部'),
                    row['day'], row['total'], row['scored'], row.get('S'),
                    row.get('E_n'), row.get('E'), row.get('B_n'), row.get('B'),
                    row.get('close'), row.get('pct_chg'), _dumps(row),
                ),
            )

        for seq, row in enumerate(actions):
            conn.execute(
                'INSERT INTO report_actions(run_id, seq, action, action_time, count) VALUES(?, ?, ?, ?, ?)',
                (run_id, seq, row['action'], row['time'], row['count']),
            )

        for seq, row in enumerate(audit_rows):
            conn.execute(
                """INSERT INTO report_audit(
                       run_id, seq, uid, message_id, root_id, parent_id, message_type,
                       published_at, sentiment, evidence, action, action_time, action_flag,
                       action_candidate, candidate_quote, action_quote, price, price_quote,
                       reason, text, url, is_truncated, signs_json, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, seq, row.get('uid'), str(row.get('message_id') or ''),
                    row.get('root_id'), row.get('parent_id'), row.get('message_type'),
                    row.get('published_at'), row.get('sentiment'), row.get('evidence'),
                    row.get('action'), row.get('action_time'), row.get('action_flag'),
                    row.get('action_candidate'), row.get('candidate_quote'),
                    row.get('action_quote'), row.get('price'), row.get('price_quote'),
                    row.get('reason'), row.get('text'), row.get('url'),
                    None if row.get('is_truncated') is None else int(bool(row.get('is_truncated'))),
                    _dumps(row.get('signs')) if 'signs' in row else None,
                    _dumps(row),
                ),
            )

        for seq, row in enumerate(joint_rows):
            conn.execute(
                'INSERT INTO report_joint(run_id, seq, day, payload_json) VALUES(?, ?, ?, ?)',
                (run_id, seq, row.get('day'), _dumps(row)),
            )

        for seq, row in enumerate(author_rows):
            conn.execute(
                'INSERT INTO report_author_sensitivity(run_id, seq, day, payload_json) VALUES(?, ?, ?, ?)',
                (run_id, seq, row.get('day'), _dumps(row)),
            )

        if study is not None:
            manifest = dict(study.get('manifest') or {})
            if study.get('period') is not None:
                manifest['_period'] = study['period']
            if study.get('daily_agent_status') is not None:
                manifest['_daily_agent_status'] = study.get('daily_agent_status')
            conn.execute(
                """INSERT INTO study_manifests(
                       run_id, snapshot_id, symbol, mode, status, agent_status,
                       agent_error, pricing_note, error_title, error, market_warning,
                       empty_reason, manifest_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, manifest.get('snapshot_id'), manifest.get('symbol') or code,
                    manifest.get('mode'), study.get('status'), study.get('agent_status'),
                    study.get('agent_error'), study.get('pricing_note'),
                    study.get('error_title'), study.get('error'),
                    study.get('market_warning'), study.get('empty_reason'),
                    _dumps(manifest),
                ),
            )
            for seq, w in enumerate(study.get('time_series') or study.get('windows') or []):
                conn.execute(
                    """INSERT INTO study_windows(
                           run_id, seq, window_id, kind, trade_date, start, end, total,
                           scored, S, E, B, close, pct_chg, is_complete, coverage_status, payload_json)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id, seq, w.get('window_id'), w.get('kind'), w.get('trade_date'),
                        w.get('start'), w.get('end'), w.get('total'), w.get('scored'),
                        w.get('S'), w.get('E'), w.get('B'), w.get('close'), w.get('pct_chg'),
                        None if w.get('is_complete') is None else int(bool(w.get('is_complete'))),
                        w.get('coverage_status'), _dumps(w),
                    ),
                )
            ev_seq = 0
            for seq, ev in enumerate(study.get('events') or []):
                conn.execute(
                    """INSERT INTO study_events(
                           run_id, seq, event_id, symbol, window_id, trade_date, kind,
                           eligibility, selection, review_required, question, payload_json)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id, seq, ev.get('event_id') or '', ev.get('symbol') or code,
                        ev.get('window_id'), ev.get('trade_date'), ev.get('kind'),
                        ev.get('eligibility'), ev.get('selection'),
                        int(bool(ev.get('review_required'))),
                        ev.get('question') or ev.get('research_question'), _dumps(ev),
                    ),
                )
                for item in ev.get('evidence') or []:
                    conn.execute(
                        """INSERT INTO study_evidence(
                               run_id, seq, event_id, evidence_id, uid, sentiment, price,
                               action, action_time, category, text, payload_json)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            run_id, ev_seq, ev.get('event_id') or '',
                            item.get('evidence_id') or '', item.get('uid'),
                            item.get('sentiment'), item.get('price'), item.get('action'),
                            item.get('action_time'), item.get('category'), item.get('text'),
                            _dumps(item),
                        ),
                    )
                    ev_seq += 1
            for seq, outcome in enumerate(study.get('outcomes') or []):
                conn.execute(
                    """INSERT INTO study_outcomes(
                           run_id, seq, event_id, snapshot_id, horizon, status,
                           asset_return, market_return, excess_return, payload_json)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id, seq, outcome.get('event_id'), outcome.get('snapshot_id'),
                        outcome.get('horizon'), outcome.get('status'),
                        outcome.get('asset_return'), outcome.get('market_return'),
                        outcome.get('excess_return'), _dumps(outcome),
                    ),
                )
            conn.execute(
                'DELETE FROM research_tables WHERE run_id = ? AND table_name = ?',
                (run_id, '_study_daily_judgments'),
            )
            for seq, dj in enumerate(study.get('daily_judgments') or []):
                conn.execute(
                    'INSERT INTO research_tables(run_id, table_name, seq, payload_json) VALUES(?, ?, ?, ?)',
                    (run_id, '_study_daily_judgments', seq, _dumps(dj)),
                )


def load_report_payload(db_path, *, run_id='default'):
    """Reconstruct the full report payload directly from SQLite tables."""
    with connect_db(db_path) as conn:
        meta = conn.execute('SELECT * FROM report_meta WHERE run_id = ?', (run_id,)).fetchone()
        if meta is None:
            raise ValueError(f'数据库中缺少报告元数据：{db_path} ({run_id})')
        summary_rows = [
            json.loads(r['payload_json']) for r in conn.execute(
                'SELECT payload_json FROM report_summary WHERE run_id = ? ORDER BY seq ASC',
                (run_id,),
            ).fetchall()
        ]
        messages = [
            json.loads(r['payload_json']) for r in conn.execute(
                'SELECT payload_json FROM report_audit WHERE run_id = ? ORDER BY seq ASC',
                (run_id,),
            ).fetchall()
        ]
        authors = [
            json.loads(r['payload_json']) for r in conn.execute(
                'SELECT payload_json FROM report_author_sensitivity WHERE run_id = ? ORDER BY seq ASC',
                (run_id,),
            ).fetchall()
        ]
        s_meta = conn.execute('SELECT * FROM study_manifests WHERE run_id = ?', (run_id,)).fetchone()
        study_page = None
        if s_meta is not None:
            windows = [
                json.loads(r['payload_json']) for r in conn.execute(
                    'SELECT payload_json FROM study_windows WHERE run_id = ? ORDER BY seq ASC',
                    (run_id,),
                ).fetchall()
            ]
            events = [
                json.loads(r['payload_json']) for r in conn.execute(
                    'SELECT payload_json FROM study_events WHERE run_id = ? ORDER BY seq ASC',
                    (run_id,),
                ).fetchall()
            ]
            outcomes = [
                json.loads(r['payload_json']) for r in conn.execute(
                    'SELECT payload_json FROM study_outcomes WHERE run_id = ? ORDER BY seq ASC',
                    (run_id,),
                ).fetchall()
            ]
            daily_judgments = [
                json.loads(r['payload_json']) for r in conn.execute(
                    'SELECT payload_json FROM research_tables WHERE run_id = ? AND table_name = ? ORDER BY seq ASC',
                    (run_id, '_study_daily_judgments'),
                ).fetchall()
            ]
            manifest_obj = json.loads(s_meta['manifest_json'])
            period = manifest_obj.pop('_period', None)
            daily_agent_status = manifest_obj.pop('_daily_agent_status', None)
            study_page = dict(
                status=s_meta['status'],
                agent_status=s_meta['agent_status'],
                agent_error=s_meta['agent_error'],
                manifest=manifest_obj,
                events=events,
                time_series=windows,
                outcomes=outcomes,
                period=period, daily_judgments=daily_judgments,
                daily_agent_status=daily_agent_status,
                pricing_note=s_meta['pricing_note'],
                error_title=s_meta['error_title'],
                error=s_meta['error'],
                market_warning=s_meta['market_warning'],
            )
            if s_meta['empty_reason']:
                study_page['empty_reason'] = s_meta['empty_reason']

    if summary_rows:
        overall = summary_rows[0]
    else:
        from sentiscope.reporting.report import stats
        overall = dict(scope='全部', day='全期', delta=None, **stats([]))
    post_rows = [r for r in summary_rows if r['scope'] == '列表']
    post_summary = next((r for r in post_rows if r['day'] == '全期'), None)
    if post_summary is None:
        from sentiscope.reporting.report import stats
        post_summary = dict(scope='列表', day='全期', delta=None, **stats([]),
                            ts_code=meta['ts'], close=None, pct_chg=None)
    post_days = [r for r in post_rows if r['day'] != '全期']
    extra = json.loads(meta['extra_json']) if meta['extra_json'] else {}
    payload = dict(
        report_schema=meta['report_schema'],
        template_version=meta['template_version'],
        code=meta['code'],
        name=meta['name'],
        market=meta['market'],
        ts=meta['ts'],
        posts=meta['posts'],
        replies=meta['replies'],
        flags=meta['flags'],
        logged=bool(meta['logged']),
        has_csv_files=bool(extra.pop('has_csv_files', False)),
        model=json.loads(meta['model_json']),
        overall=overall,
        days=[r for r in summary_rows if r['scope'] == '全部' and r['day'] != '全期'],
        post_summary=post_summary,
        post_days=post_days,
        coverage=json.loads(meta['coverage_json']),
        limits=json.loads(meta['limits_json']),
        messages=messages,
        author_comparisons=authors,
        study=study_page,
    )
    payload.update(extra)
    return payload


def load_report_table(db_path, table_name, *, run_id='default'):
    """Read a named report table (`summary`, `daily_signals`, `actions`, `audit`, `joint`, `author_sensitivity`)."""
    with connect_db(db_path) as conn:
        if table_name == 'actions':
            rows = conn.execute(
                'SELECT action, action_time AS time, count FROM report_actions WHERE run_id = ? ORDER BY seq ASC',
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        sql_table = {
            'summary': 'report_summary',
            'daily_signals': 'report_daily_signals',
            'audit': 'report_audit',
            'joint': 'report_joint',
            'author_sensitivity': 'report_author_sensitivity',
        }.get(table_name)
        if not sql_table:
            raise ValueError(f'未知报告表：{table_name}')
        rows = conn.execute(
            f'SELECT payload_json FROM {sql_table} WHERE run_id = ? ORDER BY seq ASC',
            (run_id,),
        ).fetchall()
        return [json.loads(r['payload_json']) for r in rows]


def save_research_table(db_path, table_name, rows, *, run_id='default'):
    rows = list(rows)
    with connect_db(db_path) as conn, conn:
        conn.execute(
            'DELETE FROM research_tables WHERE run_id = ? AND table_name = ?',
            (run_id, table_name),
        )
        for seq, row in enumerate(rows):
            conn.execute(
                'INSERT INTO research_tables(run_id, table_name, seq, payload_json) VALUES(?, ?, ?, ?)',
                (run_id, table_name, seq, _dumps(row)),
            )


def load_research_table(db_path, table_name, *, run_id='default'):
    if not Path(db_path).exists():
        return []
    with connect_db(db_path) as conn:
        rows = conn.execute(
            'SELECT payload_json FROM research_tables WHERE run_id = ? AND table_name = ? ORDER BY seq ASC',
            (run_id, table_name),
        ).fetchall()
    return [json.loads(r['payload_json']) for r in rows]


def list_research_tables(db_path, *, run_id='default'):
    if not Path(db_path).exists():
        return []
    with connect_db(db_path) as conn:
        rows = conn.execute(
            'SELECT DISTINCT table_name FROM research_tables WHERE run_id = ? ORDER BY table_name',
            (run_id,),
        ).fetchall()
    return [r['table_name'] for r in rows]


def export_table_csv(db_path, table_name, out_csv, *, run_id='default', kind='report'):
    """On-demand safe CSV export from SQLite for external spreadsheets."""
    from sentiscope.collection.xueqiu import safe_csv
    rows = (load_report_table(db_path, table_name, run_id=run_id)
            if kind == 'report' else load_research_table(db_path, table_name, run_id=run_id))
    out_csv = Path(out_csv)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else [])
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_csv(v) for k, v in r.items()})
    return out_csv


def canonical_content_hash(row):
    """Compute stable digest of message content and parent links for deduplication."""
    raw = '|'.join((
        str(row.get('text') or ''),
        str(row.get('parent_id') or row.get('in_reply_to_comment_id') or ''),
        str(row.get('container_id') or ''),
    ))
    return hashlib.sha256(raw.encode('utf8')).hexdigest()[:24]


def _canonical_fields(row):
    source = str(row.get('source') or 'xueqiu')
    symbol = str(row.get('symbol') or '').upper()
    msg_type = row.get('message_type') or row.get('kind') or 'post'
    namespace = 'post' if msg_type == 'post' else 'comment'
    msg_id = str(row.get('message_id') or row.get('reply_id') or row.get('id') or '')
    if not symbol or not msg_id:
        raise ValueError('canonical_messages 缺少 symbol 或 message_id')
    uid = row.get('uid') or f'{symbol}:/{namespace}/{msg_id}'
    root_id = str(row.get('root_id') or (msg_id if namespace == 'post' else '') or '')
    parent_raw = row.get('parent_id')
    if parent_raw is None:
        parent_raw = row.get('in_reply_to_comment_id')
    parent_id = str(parent_raw) if parent_raw not in (None, '', '0', '-1', 0, -1) else None
    container_raw = row.get('container_id')
    container_id = str(container_raw) if container_raw not in (None, '') else None
    published_at = row.get('published_at') or row.get('time_cn') or ''
    observed = row.get('observed_at') or _now()
    first_obs = row.get('first_observed_at') or observed
    last_obs = row.get('last_observed_at') or observed
    verified = None if row.get('verified') is None else int(bool(row.get('verified')))
    payload = dict(row)
    payload.setdefault('source', source)
    payload.setdefault('symbol', symbol)
    payload.setdefault('message_id', msg_id)
    payload.setdefault('message_type', msg_type)
    payload.setdefault('published_at', published_at)
    payload.setdefault('observed_at', first_obs)
    payload['first_observed_at'] = first_obs
    payload['last_observed_at'] = last_obs
    payload['uid'] = uid
    return (
        source, symbol, namespace, msg_id, uid, root_id or None, parent_id,
        container_id, row.get('depth'), msg_type, published_at, first_obs, last_obs,
        row.get('author_key'), row.get('followers_count'), verified,
        row.get('official_marker'), row.get('like_count'), row.get('reply_count'),
        row.get('retweet_count'), row.get('fav_count'), row.get('text') or '',
        canonical_content_hash(row), row.get('url'), _dumps(payload),
    )


def upsert_canonical_messages(db_path, rows):
    """Deduplicate and upsert canonical posts/comments into SQLite; returns (total, inserted_new)."""
    rows = list(rows)
    if not rows:
        return 0, 0
    with connect_db(db_path) as conn, conn:
        keys = []
        records = []
        for row in rows:
            rec = _canonical_fields(row)
            keys.append(rec[:4])
            records.append(rec)
        existing = set()
        for src, sym, ns, mid in keys:
            hit = conn.execute(
                'SELECT 1 FROM canonical_messages WHERE source=? AND symbol=? AND namespace=? AND message_id=?',
                (src, sym, ns, mid),
            ).fetchone()
            if hit:
                existing.add((src, sym, ns, mid))
        new_count = 0
        seen_batch = set()
        for rec in records:
            key = rec[:4]
            if key not in existing and key not in seen_batch:
                new_count += 1
            seen_batch.add(key)
            conn.execute(
                """INSERT INTO canonical_messages(
                       source, symbol, namespace, message_id, uid, root_id, parent_id,
                       container_id, depth, message_type, published_at, first_observed_at,
                       last_observed_at, author_key, followers_count, verified, official_marker,
                       like_count, reply_count, retweet_count, fav_count, text, content_hash,
                       url, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, symbol, namespace, message_id) DO UPDATE SET
                       root_id=COALESCE(excluded.root_id, canonical_messages.root_id),
                       parent_id=COALESCE(excluded.parent_id, canonical_messages.parent_id),
                       container_id=COALESCE(excluded.container_id, canonical_messages.container_id),
                       depth=COALESCE(excluded.depth, canonical_messages.depth),
                       message_type=CASE
                           WHEN canonical_messages.message_type IN ('post', 'comment', 'reply')
                                AND excluded.message_type = 'unknown'
                           THEN canonical_messages.message_type
                           ELSE excluded.message_type
                       END,
                       published_at=COALESCE(NULLIF(excluded.published_at, ''), canonical_messages.published_at),
                       first_observed_at=CASE
                           WHEN canonical_messages.first_observed_at <> '' AND excluded.first_observed_at <> ''
                           THEN MIN(canonical_messages.first_observed_at, excluded.first_observed_at)
                           ELSE COALESCE(NULLIF(canonical_messages.first_observed_at, ''), excluded.first_observed_at)
                       END,
                       last_observed_at=MAX(canonical_messages.last_observed_at, excluded.last_observed_at),
                       author_key=COALESCE(excluded.author_key, canonical_messages.author_key),
                       followers_count=COALESCE(excluded.followers_count, canonical_messages.followers_count),
                       verified=COALESCE(excluded.verified, canonical_messages.verified),
                       official_marker=COALESCE(excluded.official_marker, canonical_messages.official_marker),
                       like_count=COALESCE(excluded.like_count, canonical_messages.like_count),
                       reply_count=COALESCE(excluded.reply_count, canonical_messages.reply_count),
                       retweet_count=COALESCE(excluded.retweet_count, canonical_messages.retweet_count),
                       fav_count=COALESCE(excluded.fav_count, canonical_messages.fav_count),
                       text=CASE WHEN excluded.text <> '' THEN excluded.text ELSE canonical_messages.text END,
                       content_hash=CASE WHEN excluded.text <> '' THEN excluded.content_hash ELSE canonical_messages.content_hash END,
                       url=COALESCE(excluded.url, canonical_messages.url),
                       payload_json=excluded.payload_json""",
                rec,
            )
        return len(records), new_count


def load_canonical_messages(db_path, *, symbol=None, root_id=None, namespace=None, cutoff=None):
    """Load deduplicated canonical messages ordered by published_at and message_id."""
    if not Path(db_path).exists():
        return []
    clauses, params = [], []
    if symbol is not None:
        clauses.append('symbol = ?')
        params.append(str(symbol).upper())
    if root_id is not None:
        clauses.append('root_id = ?')
        params.append(str(root_id))
    if namespace is not None:
        clauses.append('namespace = ?')
        params.append(namespace)
    if cutoff is not None:
        clauses.append('first_observed_at <= ?')
        params.append(str(cutoff))
    where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f"""SELECT first_observed_at, last_observed_at, like_count, reply_count, depth,
                       message_type, payload_json
                FROM canonical_messages {where}
                ORDER BY published_at ASC, message_id ASC""",
            params,
        ).fetchall()
    output = []
    for row in rows:
        item = json.loads(row['payload_json'])
        item['first_observed_at'] = row['first_observed_at']
        item['last_observed_at'] = row['last_observed_at']
        if item.get('observed_at') is None:
            item['observed_at'] = row['first_observed_at']
        if row['like_count'] is not None:
            item['like_count'] = row['like_count']
        if row['reply_count'] is not None:
            item['reply_count'] = row['reply_count']
        if row['depth'] is not None:
            item['depth'] = row['depth']
        if row['message_type']:
            item['message_type'] = row['message_type']
        output.append(item)
    return output


def load_canonical_thread_state(db_path, symbol, root_id, *, source='xueqiu'):
    if not Path(db_path).exists():
        return None
    with connect_db(db_path) as conn:
        row = conn.execute(
            'SELECT * FROM canonical_thread_state WHERE source=? AND symbol=? AND root_id=?',
            (source, str(symbol).upper(), str(root_id)),
        ).fetchone()
    if not row:
        return None
    return dict(
        expected=row['expected'],
        pages=row['pages'],
        count=row['count'],
        next=int(row['next_cursor']) if str(row['next_cursor']).isdigit() else row['next_cursor'],
        done=bool(row['done']),
        filtered=bool(row['filtered']),
        mismatch=bool(row['mismatch']),
        updated_at=row['updated_at'],
    )


def save_canonical_thread_state(db_path, symbol, root_id, info, *, source='xueqiu'):
    with connect_db(db_path) as conn, conn:
        conn.execute(
            """INSERT OR REPLACE INTO canonical_thread_state(
                   source, symbol, root_id, expected, pages, count, next_cursor,
                   done, filtered, mismatch, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                source, str(symbol).upper(), str(root_id), info.get('expected'),
                int(info.get('pages') or 0), int(info.get('count') or 0),
                None if info.get('next') is None else str(info.get('next')),
                int(bool(info.get('done'))), int(bool(info.get('filtered'))),
                int(bool(info.get('mismatch'))), _now(),
            ),
        )


def save_market_bars_cache(db_path, provider, rows):
    rows = list(rows)
    if not rows:
        return 0
    with connect_db(db_path) as conn, conn:
        for r in rows:
            conn.execute(
                """INSERT OR REPLACE INTO market_bars_cache(
                       provider, target, ts_code, api, trade_date, open, high, low, close,
                       pre_close, pct_chg, vol, amount, fetched_at, version, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    provider, r['target'], r['ts_code'], r.get('api') or 'daily', r['date'],
                    r.get('open'), r.get('high'), r.get('low'), r.get('close'),
                    r.get('pre_close'), r.get('pct_chg'), r.get('vol'), r.get('amount'),
                    r.get('fetched_at') or _now(), r.get('version') or f'{provider}-v1',
                    _dumps(r),
                ),
            )
    return len(rows)


def load_market_bars_cache(db_path, target, ts_code, *, api=None, start=None, end=None,
                           provider=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    clauses = ['target = ?', 'ts_code = ?']
    params = [target, ts_code]
    if api is not None:
        clauses.append('api = ?')
        params.append(api)
    if provider is not None:
        clauses.append('provider = ?')
        params.append(provider)
    if start is not None:
        clauses.append('trade_date >= ?')
        params.append(start.isoformat() if hasattr(start, 'isoformat') else str(start))
    if end is not None:
        clauses.append('trade_date <= ?')
        params.append(end.isoformat() if hasattr(end, 'isoformat') else str(end))
    if cutoff is not None:
        clauses.append('fetched_at <= ?')
        params.append(cutoff.isoformat() if hasattr(cutoff, 'isoformat') else str(cutoff))
    where = ' AND '.join(clauses)
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f'SELECT payload_json FROM market_bars_cache WHERE {where} ORDER BY trade_date ASC',
            params,
        ).fetchall()
    return [json.loads(r['payload_json']) for r in rows]


def save_market_intraday_cache(db_path, provider, rows):
    rows = list(rows)
    if not rows:
        return 0
    with connect_db(db_path) as conn, conn:
        for r in rows:
            conn.execute(
                """INSERT OR REPLACE INTO market_intraday_cache(
                       provider, target, ts_code, trade_date, session_half, open, close,
                       pct_chg, vol, amount, fetched_at, version, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    provider, r['target'], r['ts_code'], r['date'], r['session_half'],
                    r.get('open'), r.get('close'), r.get('pct_chg'), r.get('vol'),
                    r.get('amount'), r.get('fetched_at') or _now(),
                    r.get('version') or f'{provider}-60m-v1', _dumps(r),
                ),
            )
    return len(rows)


def load_market_intraday_cache(db_path, target, ts_code, *, start=None, end=None,
                               provider=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    clauses = ['target = ?', 'ts_code = ?']
    params = [target, ts_code]
    if provider is not None:
        clauses.append('provider = ?')
        params.append(provider)
    if start is not None:
        clauses.append('trade_date >= ?')
        params.append(start.isoformat() if hasattr(start, 'isoformat') else str(start))
    if end is not None:
        clauses.append('trade_date <= ?')
        params.append(end.isoformat() if hasattr(end, 'isoformat') else str(end))
    if cutoff is not None:
        clauses.append('fetched_at <= ?')
        params.append(cutoff.isoformat() if hasattr(cutoff, 'isoformat') else str(cutoff))
    where = ' AND '.join(clauses)
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f'SELECT payload_json FROM market_intraday_cache WHERE {where} ORDER BY trade_date ASC, session_half ASC',
            params,
        ).fetchall()
    return [json.loads(r['payload_json']) for r in rows]


def save_market_calendar_cache(db_path, provider, rows):
    rows = list(rows)
    if not rows:
        return 0
    with connect_db(db_path) as conn, conn:
        for r in rows:
            conn.execute(
                """INSERT OR REPLACE INTO market_calendar_cache(
                       provider, exchange, cal_date, is_open, pretrade_date, fetched_at,
                       version, payload_json)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    provider, r['exchange'], r['cal_date'], int(r['is_open']),
                    r.get('pretrade_date'), r.get('fetched_at') or _now(),
                    r.get('version') or f'{provider}-cal-v1', _dumps(r),
                ),
            )
    return len(rows)


def load_market_calendar_cache(db_path, exchange, *, start=None, end=None, cutoff=None):
    if not Path(db_path).exists():
        return []
    clauses = ['exchange = ?']
    params = [exchange]
    if start is not None:
        s = start.strftime('%Y%m%d') if hasattr(start, 'strftime') else str(start).replace('-', '')
        clauses.append('cal_date >= ?')
        params.append(s)
    if end is not None:
        e = end.strftime('%Y%m%d') if hasattr(end, 'strftime') else str(end).replace('-', '')
        clauses.append('cal_date <= ?')
        params.append(e)
    if cutoff is not None:
        clauses.append('fetched_at <= ?')
        params.append(cutoff.isoformat() if hasattr(cutoff, 'isoformat') else str(cutoff))
    where = ' AND '.join(clauses)
    with connect_db(db_path) as conn:
        rows = conn.execute(
            f'SELECT payload_json FROM market_calendar_cache WHERE {where} ORDER BY cal_date ASC',
            params,
        ).fetchall()
    return [json.loads(r['payload_json']) for r in rows]


def save_daily_judgment(db_path, *, snapshot_id, symbol, trade_date, stage, prompt_version,
                        model, status, trigger_reasons=None, tool_trace=None, finding=None,
                        tokens=0, http_calls=0):
    with connect_db(db_path) as conn, conn:
        conn.execute(
            """INSERT OR REPLACE INTO daily_agent_judgments(
                   snapshot_id, symbol, trade_date, stage, prompt_version, model, status,
                   trigger_reasons_json, tool_trace_json, finding_json, tokens, http_calls, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot_id, str(symbol).upper(), trade_date, stage, prompt_version, model,
                status, _dumps(trigger_reasons or []), _dumps(tool_trace or []),
                _dumps(finding) if finding is not None else None,
                int(tokens or 0), int(http_calls or 0), _now(),
            ),
        )


def load_daily_judgment(db_path, *, snapshot_id, symbol, trade_date, stage, prompt_version, model):
    if not Path(db_path).exists():
        return None
    with connect_db(db_path) as conn:
        row = conn.execute(
            """SELECT * FROM daily_agent_judgments
               WHERE snapshot_id=? AND symbol=? AND trade_date=? AND stage=?
                 AND prompt_version=? AND model=?""",
            (snapshot_id, str(symbol).upper(), trade_date, stage, prompt_version, model),
        ).fetchone()
    if not row:
        return None
    return dict(
        status=row['status'],
        trigger_reasons=json.loads(row['trigger_reasons_json']) if row['trigger_reasons_json'] else [],
        tool_trace=json.loads(row['tool_trace_json']) if row['tool_trace_json'] else [],
        finding=json.loads(row['finding_json']) if row['finding_json'] else None,
        tokens=row['tokens'],
        http_calls=row['http_calls'],
        created_at=row['created_at'],
    )

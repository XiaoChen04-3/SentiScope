PRAGMA foreign_keys = ON;

CREATE TABLE stocks (
    stock_id INTEGER PRIMARY KEY,
    exchange TEXT NOT NULL CHECK(exchange IN ('SH','SZ','BJ','BK')),
    code TEXT NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    asset_type TEXT NOT NULL CHECK(asset_type IN ('stock','index','sector')),
    CHECK(
        (exchange IN ('SH','SZ','BJ') AND length(code)=6
         AND code NOT GLOB '*[^0-9]*' AND asset_type IN ('stock','index'))
        OR
        (exchange='BK' AND length(code)=4 AND code NOT GLOB '*[^0-9]*'
         AND asset_type='sector')
    ),
    UNIQUE(exchange, code, asset_type)
);

CREATE TABLE comments (
    comment_id INTEGER PRIMARY KEY,
    stock_id INTEGER NOT NULL REFERENCES stocks(stock_id) ON DELETE RESTRICT,
    source TEXT NOT NULL CHECK(length(trim(source)) > 0),
    scope TEXT NOT NULL CHECK(scope IN ('post','reply')),
    external_id TEXT NOT NULL CHECK(length(trim(external_id)) > 0),
    parent_external_id TEXT,
    root_external_id TEXT,
    body TEXT NOT NULL,
    body_sha256 TEXT NOT NULL CHECK(length(body_sha256)=64),
    source_url TEXT,
    published_at_utc TEXT NOT NULL,
    first_seen_at_utc TEXT NOT NULL,
    last_seen_at_utc TEXT NOT NULL,
    author_key TEXT,
    features_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(features_json) AND json_type(features_json)='object'),
    CHECK(first_seen_at_utc <= last_seen_at_utc),
    UNIQUE(stock_id, source, scope, external_id),
    UNIQUE(stock_id, comment_id)
);
CREATE INDEX comments_stock_time
    ON comments(stock_id, published_at_utc, comment_id);
CREATE INDEX comments_stock_thread
    ON comments(stock_id, source, root_external_id)
    WHERE root_external_id IS NOT NULL;

CREATE TABLE annotations (
    comment_id INTEGER PRIMARY KEY REFERENCES comments(comment_id) ON DELETE RESTRICT,
    profile_id TEXT NOT NULL CHECK(length(profile_id)=64),
    body_sha256 TEXT NOT NULL CHECK(length(body_sha256)=64),
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    model TEXT NOT NULL,
    labeled_at_utc TEXT NOT NULL,
    sentiment TEXT NOT NULL CHECK(sentiment IN ('positive','negative','neutral','mixed','unclear','unrelated')),
    expectation TEXT NOT NULL CHECK(expectation IN ('up','down','flat','mixed','none')),
    behavior TEXT NOT NULL CHECK(behavior IN ('buy','add','sell','reduce','hold','wait','none')),
    behavior_time TEXT NOT NULL CHECK(behavior_time IN ('current','historical','planned','conditional','unknown','none')),
    s_quote TEXT,
    e_quote TEXT,
    b_quote TEXT,
    CHECK((behavior='none' AND behavior_time='none')
       OR (behavior<>'none' AND behavior_time<>'none')),
    CHECK(sentiment NOT IN ('positive','negative','neutral')
       OR length(trim(coalesce(s_quote,'')))>0),
    CHECK(expectation NOT IN ('up','down','flat')
       OR length(trim(coalesce(e_quote,'')))>0),
    CHECK(behavior_time<>'current' OR behavior NOT IN ('buy','add','sell','reduce')
       OR length(trim(coalesce(b_quote,'')))>0)
);

CREATE TABLE trading_calendar (
    exchange TEXT NOT NULL CHECK(exchange IN ('SH','SZ','BJ')),
    session_date TEXT NOT NULL CHECK(date(session_date,'+0 days') IS session_date),
    is_open INTEGER NOT NULL CHECK(is_open IN (0,1)),
    source TEXT NOT NULL,
    refreshed_at_utc TEXT NOT NULL,
    PRIMARY KEY(exchange, session_date)
) WITHOUT ROWID;

CREATE TABLE market_daily (
    stock_id INTEGER NOT NULL REFERENCES stocks(stock_id) ON DELETE RESTRICT,
    trade_date TEXT NOT NULL CHECK(date(trade_date,'+0 days') IS trade_date),
    state TEXT NOT NULL CHECK(state IN ('traded','suspended')),
    source TEXT NOT NULL,
    observed_at_utc TEXT NOT NULL,
    price_basis TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    pre_close REAL,
    pct_chg REAL,
    volume REAL CHECK(volume IS NULL OR volume>=0),
    amount REAL CHECK(amount IS NULL OR amount>=0),
    CHECK((state='traded' AND close IS NOT NULL AND close>0)
       OR (state='suspended' AND close IS NULL AND pct_chg IS NULL)),
    CHECK(pre_close IS NULL OR pre_close>0),
    CHECK(high IS NULL OR low IS NULL OR high>=low),
    PRIMARY KEY(stock_id, trade_date)
) WITHOUT ROWID;

CREATE TABLE analysis_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id INTEGER NOT NULL REFERENCES stocks(stock_id) ON DELETE RESTRICT,
    profile_id TEXT NOT NULL CHECK(length(profile_id)=64),
    start_date TEXT NOT NULL CHECK(date(start_date,'+0 days') IS start_date),
    end_date TEXT NOT NULL CHECK(date(end_date,'+0 days') IS end_date),
    status TEXT NOT NULL DEFAULT 'running'
        CHECK(status IN ('running','ready','published','failed','cancelled','superseded')),
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT,
    output_dir TEXT NOT NULL,
    config_json TEXT NOT NULL
        CHECK(json_valid(config_json) AND json_type(config_json)='object'),
    CHECK(start_date <= end_date),
    CHECK((status IN ('running','ready') AND finished_at_utc IS NULL)
       OR (status NOT IN ('running','ready') AND finished_at_utc IS NOT NULL)),
    UNIQUE(run_id, stock_id),
    UNIQUE(run_id, stock_id, profile_id)
);
CREATE INDEX analysis_runs_stock_run ON analysis_runs(stock_id, run_id DESC);

CREATE TABLE daily_reviews (
    stock_id INTEGER NOT NULL REFERENCES stocks(stock_id) ON DELETE RESTRICT,
    trade_date TEXT NOT NULL CHECK(date(trade_date,'+0 days') IS trade_date),
    run_id INTEGER NOT NULL,
    profile_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    published_at_utc TEXT NOT NULL,
    post_n INTEGER NOT NULL CHECK(post_n>=0),
    s_n INTEGER NOT NULL CHECK(s_n BETWEEN 0 AND post_n),
    s REAL,
    e_n INTEGER NOT NULL CHECK(e_n BETWEEN 0 AND post_n),
    e REAL,
    b_n INTEGER NOT NULL CHECK(b_n BETWEEN 0 AND post_n),
    b REAL,
    market_state TEXT NOT NULL CHECK(market_state IN ('available','suspended','missing')),
    finding TEXT NOT NULL CHECK(finding IN (
        'no_discussion','not_needed','blocked_by_market','explained','insufficient',
        'possible_underpricing','possible_overpricing')),
    initial_json TEXT NOT NULL CHECK(json_valid(initial_json) AND json_type(initial_json)='object'),
    onsite_json TEXT NOT NULL CHECK(json_valid(onsite_json) AND json_type(onsite_json)='object'),
    offsite_json TEXT NOT NULL CHECK(json_valid(offsite_json) AND json_type(offsite_json)='object'),
    synthesis_json TEXT NOT NULL CHECK(json_valid(synthesis_json) AND json_type(synthesis_json)='object'),
    CHECK((post_n=0 AND finding='no_discussion') OR (post_n>0 AND finding<>'no_discussion')),
    CHECK((s_n=0 AND s IS NULL) OR (s_n>0 AND s IS NOT NULL AND s BETWEEN -1 AND 1)),
    CHECK((e_n=0 AND e IS NULL) OR (e_n>0 AND e IS NOT NULL AND e BETWEEN -1 AND 1)),
    CHECK((b_n=0 AND b IS NULL) OR (b_n>0 AND b IS NOT NULL AND b BETWEEN -1 AND 1)),
    PRIMARY KEY(stock_id, trade_date),
    FOREIGN KEY(run_id, stock_id, profile_id)
        REFERENCES analysis_runs(run_id, stock_id, profile_id) ON DELETE RESTRICT
) WITHOUT ROWID;
CREATE INDEX daily_run ON daily_reviews(run_id, trade_date);

CREATE TABLE period_reviews (
    stock_id INTEGER NOT NULL REFERENCES stocks(stock_id) ON DELETE RESTRICT,
    start_date TEXT NOT NULL CHECK(date(start_date,'+0 days') IS start_date),
    end_date TEXT NOT NULL CHECK(date(end_date,'+0 days') IS end_date),
    run_id INTEGER NOT NULL,
    profile_id TEXT NOT NULL,
    basis_sha256 TEXT NOT NULL CHECK(length(basis_sha256)=64),
    basis_json TEXT NOT NULL CHECK(json_valid(basis_json) AND json_type(basis_json)='array'),
    conclusion_json TEXT NOT NULL CHECK(json_valid(conclusion_json) AND json_type(conclusion_json)='object'),
    model TEXT NOT NULL,
    published_at_utc TEXT NOT NULL,
    CHECK(start_date <= end_date),
    PRIMARY KEY(stock_id, start_date, end_date),
    FOREIGN KEY(run_id, stock_id, profile_id)
        REFERENCES analysis_runs(run_id, stock_id, profile_id) ON DELETE RESTRICT
) WITHOUT ROWID;
CREATE INDEX period_run ON period_reviews(run_id);

CREATE TABLE research_evidence (
    run_id INTEGER NOT NULL,
    stock_id INTEGER NOT NULL,
    trade_date TEXT NOT NULL CHECK(date(trade_date,'+0 days') IS trade_date),
    evidence_key TEXT NOT NULL CHECK(length(trim(evidence_key))>0),
    kind TEXT NOT NULL CHECK(kind IN ('comment','news','market')),
    comment_id INTEGER,
    source TEXT NOT NULL,
    source_url TEXT,
    source_time_utc TEXT,
    observed_at_utc TEXT NOT NULL,
    quote TEXT NOT NULL CHECK(length(trim(quote))>0),
    review_context_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(review_context_json) AND json_type(review_context_json)='object'),
    CHECK((kind='comment' AND comment_id IS NOT NULL)
       OR (kind<>'comment' AND comment_id IS NULL)),
    CHECK(kind<>'news' OR source_url IS NOT NULL),
    CHECK(source_time_utc IS NULL OR source_time_utc <= observed_at_utc),
    PRIMARY KEY(run_id, trade_date, evidence_key),
    FOREIGN KEY(run_id, stock_id)
        REFERENCES analysis_runs(run_id, stock_id) ON DELETE RESTRICT,
    FOREIGN KEY(stock_id, comment_id)
        REFERENCES comments(stock_id, comment_id) ON DELETE RESTRICT
) WITHOUT ROWID;

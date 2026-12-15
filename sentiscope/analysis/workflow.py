"""Shared single-target analysis after collection."""
from pathlib import Path
import tempfile
import json

from sentiscope.analysis.sentiment import annotate, connect
from sentiscope.messages import atomic_path, write
from sentiscope.providers.instruments import resolve
from sentiscope.reporting.report import render


def fork_run(source):
    """Create a fresh sibling for a replay and retain the source unchanged."""
    source = Path(source).resolve()
    if not (source/'messages.jsonl').is_file():
        raise ValueError('恢复目录缺少消息')
    out = Path(tempfile.mkdtemp(prefix='replay-', dir=source.parent))
    write(out/'source-run.jsonl', [dict(source=str(source))])
    checkpoint = source/'report.json'
    if checkpoint.exists():
        data = json.loads(checkpoint.read_text('utf8'))
        threads = {k: {field: v.get(field) for field in ('filtered', 'mismatch', 'done')}
                   for k, v in data.get('threads', {}).items()}
        with atomic_path(out/'report.json') as temp:
            temp.write_text(json.dumps(dict(symbol=data.get('symbol'), threads=threads), ensure_ascii=False), 'utf8')
    return out


def analyze_target(code, rows, out, db_path, market, *, provider=None, key=None,
                   infer=True, online_name=True, resume=False, prices=None,
                   review=None, notify=lambda message: None, label_source=None):
    """Run the common stages with entry-point-specific market and review policies."""
    out, db_path, market = Path(out), Path(db_path), Path(market)
    if not rows or any(r['symbol'] != code for r in rows):
        raise ValueError('没有匹配的发言')
    name = resolve(code, rows, online=online_name)
    # Preserve the exact model input used by the source run during recovery.
    rows = [dict(r) if label_source is not None else dict(r, symbol_name=name) for r in rows]
    out.mkdir(parents=True, exist_ok=True)
    if not resume:
        write(out/'messages.jsonl', rows)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    notify(f'正在标注 {name} · {len(rows)} 条发言')
    db = connect(db_path)
    try:
        data = annotate(rows, db, out, infer=infer, provider=provider, key=key, label_source=label_source)
    finally:
        db.close()
    if prices:
        prices(code, rows, out, market)
    report = render(data, out, market)
    if review:
        review(out)
    return report

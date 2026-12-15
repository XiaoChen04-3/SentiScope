"""Shared single-target analysis after collection."""
from pathlib import Path

from sentiscope.analysis.sentiment import annotate, connect
from sentiscope.messages import write
from sentiscope.providers.instruments import resolve
from sentiscope.reporting.report import render


def analyze_target(code, rows, out, db_path, market, *, provider=None, key=None,
                   infer=True, online_name=True, resume=False, prices=None,
                   review=None, notify=lambda message: None):
    """Run the common stages with entry-point-specific market and review policies."""
    out, db_path, market = Path(out), Path(db_path), Path(market)
    if not rows or any(r['symbol'] != code for r in rows):
        raise ValueError('没有匹配的发言')
    name = resolve(code, rows, online=online_name)
    rows = [dict(r, symbol_name=name) for r in rows]
    out.mkdir(parents=True, exist_ok=True)
    if not resume:
        write(out/'messages.jsonl', rows)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    notify(f'正在标注 {name} · {len(rows)} 条发言')
    db = connect(db_path)
    try:
        data = annotate(rows, db, out, infer=infer, provider=provider, key=key)
    finally:
        db.close()
    if prices:
        prices(code, rows, out, market)
    report = render(data, out, market)
    if review:
        review(out)
    return report

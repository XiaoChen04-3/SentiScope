"""Offline re-renderer for existing SentiScope report directories."""
import argparse
import json
import math
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from sentiscope.messages import atomic_path, read
from sentiscope.reporting.report import (
    REPORT_SCHEMA,
    TEMPLATE_VERSION,
    build_report_payload,
    render_html,
)
from sentiscope.storage import db_file, load_report_payload, save_report_bundle


class _DataScriptParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self._in_data = False
        self._chunks = []
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag.lower() == 'script' and dict(attrs).get('id') == 'data':
            self._in_data = True
            self.found = True

    def handle_endtag(self, tag):
        if tag.lower() == 'script' and self._in_data:
            self._in_data = False

    def handle_data(self, data):
        if self._in_data:
            self._chunks.append(data)

    def payload(self):
        if not self.found:
            raise ValueError('源报告缺少 id="data" JSON 节点')
        return json.loads(''.join(self._chunks))


def extract_report_data(html_path: Path):
    """Read embedded JSON from index.html without executing any script."""
    html_path = Path(html_path)
    if not html_path.is_file():
        raise FileNotFoundError(f'源报告不存在：{html_path}')
    parser = _DataScriptParser()
    parser.feed(html_path.read_text('utf8'))
    parser.close()
    return parser.payload()


def _same_val(a, b):
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-5, abs_tol=1e-5)
    return a == b


def _check_window_match(embedded, disk, wid):
    for field in ('kind', 'trade_date', 'start', 'end', 'total', 'scored', 'S', 'E', 'E_n', 'B', 'B_n'):
        if field in embedded and field in disk and not _same_val(embedded[field], disk[field]):
            raise ValueError(f'窗口 {wid} 的字段 {field} 与 study/windows.jsonl 冲突')


def _reconstruct_study(source: Path, symbol: str, old_study):
    study_dir = source / 'study'
    has_study_files = study_dir.is_dir()

    if old_study is None and not has_study_files:
        return None, {}

    old_study = old_study or {}
    old_manifest = dict(old_study.get('manifest') or {})
    manifest = dict(old_manifest)

    manifest_file = study_dir / 'manifest.json'
    if manifest_file.is_file():
        disk_manifest = json.loads(manifest_file.read_text('utf8'))
        if disk_manifest.get('symbol') and disk_manifest['symbol'] != symbol:
            raise ValueError(f'study/manifest.json 标的不匹配：{disk_manifest.get("symbol")} != {symbol}')
        old_snap = old_manifest.get('snapshot_id')
        disk_snap = disk_manifest.get('snapshot_id')
        if old_snap and disk_snap and old_snap != disk_snap:
            raise ValueError(f'snapshot_id 不一致：{old_snap} != {disk_snap}')
        for k, v in disk_manifest.items():
            if k not in manifest or manifest[k] is None:
                manifest[k] = v

    disk_windows = []
    windows_file = study_dir / 'windows.jsonl'
    if windows_file.is_file():
        for w in read(windows_file):
            if w.get('symbol') and w['symbol'] != symbol:
                raise ValueError(f'study/windows.jsonl 包含不匹配标的：{w.get("symbol")}')
            disk_windows.append(w)
    disk_by_id = {w['window_id']: w for w in disk_windows if w.get('window_id')}

    for emb in old_study.get('time_series', []) or []:
        wid = emb.get('window_id')
        if wid and wid in disk_by_id:
            _check_window_match(emb, disk_by_id[wid], wid)

    disk_events_by_id = {}
    events_file = study_dir / 'events.jsonl'
    if events_file.is_file():
        for ev in read(events_file):
            if ev.get('symbol') and ev['symbol'] != symbol:
                raise ValueError(f'study/events.jsonl 包含不匹配标的：{ev.get("symbol")}')
            if ev.get('event_id'):
                disk_events_by_id[ev['event_id']] = ev

    rebuilt_events = []
    evidence_flat = []
    local_flat = []
    agents_map = {}
    extra_fields = (
        'rule_values', 'trigger_conditions', 'pre_window_id', 'previous_pct_chg',
        'pre_E', 'pre_E_n', 'prior_10_hourly_median', 'current_hourly_rate', 'overreaction',
    )

    for ev in old_study.get('events', []) or []:
        eid = ev.get('event_id')
        wid = ev.get('window_id')
        if wid and wid in disk_by_id and isinstance(ev.get('window'), dict):
            _check_window_match(ev['window'], disk_by_id[wid], wid)
        merged_ev = dict(ev)
        if eid and eid in disk_events_by_id:
            disk_ev = disk_events_by_id[eid]
            if disk_ev.get('trade_date') != ev.get('trade_date') or disk_ev.get('window_id') != wid:
                raise ValueError(f'事件 {eid} 与 study/events.jsonl 冲突')
            for f in extra_fields:
                if f in disk_ev and f not in merged_ev:
                    merged_ev[f] = disk_ev[f]
        ev_items = ev.get('evidence') or []
        merged_ev['evidence_ids'] = [item['evidence_id'] for item in ev_items if item.get('evidence_id')]
        if ev.get('question') and 'research_question' not in merged_ev:
            merged_ev['research_question'] = ev['question']
        for item in ev_items:
            evidence_flat.append(dict(
                item,
                event_id=eid,
                window_id=wid,
                symbol=symbol,
            ))
            if item.get('uid'):
                local_flat.append(dict(
                    evidence_id=item['evidence_id'],
                    event_id=eid,
                    uid=item['uid'],
                ))
        if ev.get('agents'):
            agents_map[eid] = ev['agents']
        rebuilt_events.append(merged_ev)

    # Merge windows: prefer disk_windows (supplemented), keeping embedded-only windows if disk missing
    if disk_windows:
        windows = disk_windows
    else:
        windows = list(old_study.get('time_series', []) or [])
        seen_ids = {w.get('window_id') for w in windows if w.get('window_id')}
        for ev in rebuilt_events:
            ew = ev.get('window')
            if isinstance(ew, dict) and ew.get('window_id') and ew['window_id'] not in seen_ids:
                windows.append(ew)
                seen_ids.add(ew['window_id'])

    pricing_note = old_study.get('pricing_note')
    if not windows_file.is_file() and old_study and not pricing_note:
        pricing_note = '仅使用源报告内嵌数据，未找到 study/windows.jsonl 明细'

    markets = {}
    for w in windows:
        if w.get('kind') == 'cycle' and w.get('trade_date') and w.get('close') is not None:
            markets[w['trade_date']] = dict(
                target=symbol,
                date=w['trade_date'],
                close=w.get('close'),
                pct_chg=w.get('pct_chg'),
            )

    study = dict(
        status=old_study.get('status', 'ready'),
        agent_status=old_study.get('agent_status'),
        agent_error=old_study.get('agent_error'),
        manifest=manifest,
        windows=windows,
        events=rebuilt_events,
        evidence=evidence_flat,
        local=local_flat,
        agents=agents_map,
        outcomes=old_study.get('outcomes', []),
        period=old_study.get('period'),
        daily_judgments=old_study.get('daily_judgments', []),
        daily_agent_status=old_study.get('daily_agent_status'),
        pricing_note=pricing_note,
        error_title=old_study.get('error_title'),
        error=old_study.get('error'),
        market_warning=old_study.get('market_warning'),
    )
    return study, markets


def build_rebuilt_payload(source: Path, *, has_csv_files=False):
    source = Path(source)
    html_path = source / 'index.html'
    if html_path.is_file():
        old = extract_report_data(html_path)
    else:
        old = load_report_payload(db_file(source))
    symbol = old.get('code')
    if not symbol:
        raise ValueError(f'源报告缺少标的：{source}')

    study, study_markets = _reconstruct_study(source, symbol, old.get('study'))
    markets = dict(study_markets)
    for d in old.get('days', []) or []:
        if d.get('day') and d.get('close') is not None and d['day'] not in markets:
            markets[d['day']] = dict(target=symbol, date=d['day'], close=d.get('close'), pct_chg=d.get('pct_chg'))

    rows = [dict(m, symbol=symbol, source='xueqiu') for m in (old.get('messages') or [])]
    return build_report_payload(
        rows,
        study=study,
        markets=markets,
        ts=old.get('ts'),
        market_name=old.get('market'),
        authors=old.get('author_comparisons'),
        name=old.get('name'),
        flags=old.get('flags'),
        logged=old.get('logged'),
        has_csv_files=has_csv_files,
    )


def rebuild_reports(sources, out: Path, *, combine=False):
    """Offline rebuild one or more run directories into a brand-new output directory."""
    out = Path(out)
    sources = [Path(s) for s in sources]
    if not sources:
        raise ValueError('至少需要指定一个 --source 目录')

    prepared = []
    seen_symbols = set()
    for src in sources:
        if not src.is_dir():
            raise FileNotFoundError(f'源目录不存在：{src}')
        payload = build_rebuilt_payload(src, has_csv_files=False)
        sym = payload['code']
        if combine and sym in seen_symbols:
            raise ValueError(f'存在重复标的 {sym}，多标的汇总请分别选择单次运行')
        seen_symbols.add(sym)
        if src.resolve() == (out / sym).resolve():
            raise FileExistsError(f'禁止覆盖源目录：{src}')
        if (out / sym).exists():
            raise FileExistsError(f'目标目录已存在，拒绝覆盖：{out / sym}')
        prepared.append((src, sym, payload))

    if combine and (out / 'index.html').exists():
        raise FileExistsError(f'目标汇总页已存在，拒绝覆盖：{out / "index.html"}')

    out.mkdir(parents=True, exist_ok=True)
    written = []
    staging = Path(tempfile.mkdtemp(prefix='.rebuild-', dir=out))
    try:
        for src, sym, payload in prepared:
            stage_sym = staging / sym
            stage_sym.mkdir(parents=True, exist_ok=True)
            payload['has_csv_files'] = False
            stage_db = db_file(stage_sym)
            save_report_bundle(
                stage_db,
                payload=payload,
                summary_rows=[payload['overall'], *payload.get('days', []),
                              *([payload['post_summary']] if payload.get('post_summary') else []),
                              *payload.get('post_days', [])] if payload.get('overall') else (),
                audit_rows=payload.get('messages') or (),
                author_rows=payload.get('author_comparisons') or (),
                study=payload.get('study'),
            )
            html = render_html(load_report_payload(stage_db))
            (stage_sym / 'index.html').write_text(html, 'utf8')

        for _, sym, _ in prepared:
            target_dir = out / sym
            if target_dir.exists():
                raise FileExistsError(f'目标目录已存在，拒绝覆盖：{target_dir}')
            (staging / sym).replace(target_dir)
            written.append(target_dir / 'index.html')

        if combine:
            combined_targets = [dict(p, has_csv_files=False) for _, _, p in prepared]
            combined_payload = dict(
                report_schema=REPORT_SCHEMA,
                template_version=TEMPLATE_VERSION,
                mode='combined',
                targets=combined_targets,
            )
            comb_html = render_html(combined_payload)
            comb_path = out / 'index.html'
            with atomic_path(comb_path) as temp:
                temp.write_text(comb_html, encoding='utf8')
            written.append(comb_path)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', action='append', type=Path, required=True, help='原始运行目录（只读）')
    parser.add_argument('--out', type=Path, required=True, help='全新输出目录')
    parser.add_argument('--combine', action='store_true', help='显式生成多标的汇总 index.html')
    args = parser.parse_args()
    outputs = rebuild_reports(args.source, args.out, combine=args.combine)
    for path in outputs:
        print('重渲染报告', path.resolve())


if __name__ == '__main__':
    main()

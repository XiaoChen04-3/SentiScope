"""Compare a single target's labels with a frozen independent reference CSV."""
import argparse
import csv
from collections import Counter
from pathlib import Path

from sentiscope.messages import cn_day, read

CLASSES = ('积极', '消极', '中性', '混合', '无法判断', '无关')
GROUPS = ('积极', '消极', '其他')


def group(label):
    if label in ('积极', '消极', '待处理'):
        return label
    if label not in CLASSES:
        raise ValueError(label)
    return '其他'


def index(rows):
    result = {}
    for row in rows:
        mid = '' if row.get('message_id') is None else str(row['message_id'])
        symbol = (row.get('symbol') or '').strip().upper()
        namespace = row.get('namespace')
        if not namespace and row.get('message_type'):
            namespace = 'post' if row['message_type'] == 'post' else 'comment'
        if bool(symbol) != bool(namespace) or namespace and namespace not in ('post', 'comment'):
            raise ValueError('参考数据需同时提供 symbol、namespace 和 message_id')
        key = (symbol, namespace, mid) if symbol else mid
        if not mid or key in result:
            raise ValueError('消息键重复或为空，请迁移参考集并补充 symbol、namespace')
        result[key] = row
    if any(isinstance(k, tuple) for k in result) and any(isinstance(k, str) for k in result):
        raise ValueError('参考数据混用了旧键和复合键，请补齐 symbol、namespace')
    return result


def align(reference, other):
    if reference.keys() == other.keys():
        return other
    def by_id(items):
        out = {}
        for key, value in items.items():
            mid = key[-1] if isinstance(key, tuple) else key
            if mid in out:
                raise ValueError('旧 message_id 存在歧义，请迁移参考集并补充 symbol、namespace')
            out[mid] = value
        return out
    # Only bridge a legacy ID-only set when both sides have unique IDs.
    if reference and other and isinstance(next(iter(reference)), tuple) == isinstance(next(iter(other)), tuple):
        raise ValueError('复合消息键不匹配')
    left, right = by_id(reference), by_id(other)
    if left.keys() != right.keys():
        raise ValueError('消息 ID 不匹配')
    return {key: right[key[-1] if isinstance(key, tuple) else key] for key in reference}


def compare(reference, predictions):
    predictions = align(reference, predictions)
    pairs = []
    for key, item in reference.items():
        if item['reference'] not in CLASSES:
            raise ValueError(item['reference'])
        pairs.append((item['reference'], predictions[key]['sentiment']))
    return pairs


def metrics(pairs):
    pairs = list(pairs)
    n = len(pairs)
    if not n:
        raise ValueError('empty evaluation')
    counts = Counter((group(a), group(b)) for a, b in pairs)
    f1 = {}
    for label in GROUPS:
        total = sum(((a == label) + (b == label)) * v for (a, b), v in counts.items())
        f1[label] = 2 * counts[label, label] / total if total else 0
    return dict(n=n, exact=sum(a == b for a, b in pairs),
                agreement=sum(counts[k, k] for k in GROUPS),
                macro=sum(f1.values()) / len(f1), f1=f1,
                reversed=counts['积极', '消极'] + counts['消极', '积极'],
                extra=counts['其他', '积极'] + counts['其他', '消极'],
                missed=counts['积极', '其他'] + counts['消极', '其他'],
                pending=sum(b == '待处理' for a, b in pairs))


def daily_metrics(pairs, days):
    """Equal weight per observed day. Skip unscorable days and report their count."""
    by_day = {}
    for pair, day in zip(pairs, days, strict=True):
        by_day.setdefault(day, []).append(pair)

    def score(labels):
        counts = Counter(labels)
        n = counts['积极'] + counts['消极'] + counts['中性']
        return (counts['积极'] - counts['消极']) / n if n else None

    errors = []
    for items in by_day.values():
        ref, pred = map(score, zip(*items))
        if ref is not None and pred is not None:
            errors.append(abs(ref - pred))
    return dict(days=len(errors), skipped=len(by_day) - len(errors),
                daily_mae=sum(errors) / len(errors) if errors else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path)
    parser.add_argument('labels', type=Path, nargs='+')
    parser.add_argument('--split', default='dev')
    parser.add_argument('--messages', type=Path, help='Original messages with publication timestamps')
    args = parser.parse_args()
    if args.reference.suffix.lower() in ('.db', '.sqlite', '.sqlite3'):
        from sentiscope.storage import load_report_table
        ref = index(load_report_table(args.reference, 'audit'))
    else:
        with args.reference.open(encoding='utf-8-sig', newline='') as f:
            ref = index(csv.DictReader(f))
    selected = [k for k in ref if args.split == 'all' or ref[k]['split'] == args.split]
    if args.messages:
        raw = align(ref, index(read(args.messages)))
        days = [cn_day(raw[k]['published_at']) for k in selected]
    for path in args.labels:
        results = dict(zip(ref, compare(ref, index(read(path)))))
        pairs = [results[k] for k in selected]
        report = metrics(pairs)
        if args.messages:
            report.update(daily_metrics(pairs, days))
        print(path, report)

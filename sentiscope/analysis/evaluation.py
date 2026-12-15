"""Compare a single target's labels with a frozen independent reference CSV."""
import argparse
import csv
from collections import Counter
from pathlib import Path

from sentiscope.messages import read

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
        key = row['message_id']
        if not key or key in result:
            raise ValueError(f'duplicate or empty ID {key}')
        result[key] = row
    return result


def compare(reference, predictions):
    if reference.keys() != predictions.keys():
        raise ValueError('ID mismatch')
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
    with args.reference.open(encoding='utf-8-sig', newline='') as f:
        ref = index(csv.DictReader(f))
    selected = [k for k in ref if args.split == 'all' or ref[k]['split'] == args.split]
    if args.messages:
        from datetime import datetime
        from sentiscope.messages import CN
        raw = index(read(args.messages))
        if raw.keys() != ref.keys():
            raise ValueError('message ID mismatch')
        days = [datetime.fromisoformat(raw[k]['published_at']).astimezone(CN).date() for k in selected]
    for path in args.labels:
        results = dict(zip(ref, compare(ref, index(read(path)))))
        pairs = [results[k] for k in selected]
        report = metrics(pairs)
        if args.messages:
            report.update(daily_metrics(pairs, days))
        print(path, report)

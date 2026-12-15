"""Publication-time series. Compare directions only within the same message."""
from collections import Counter
from itertools import combinations
from sentiscope.messages import cn_day

AXES = {
    'sent': {'积极': 1, '消极': -1},
    'price': {'涨': 1, '跌': -1},
    'trade': {'买入': 1, '加仓': 1, '卖出': -1, '减仓': -1},
}


def directions(row):
    if row.get('sentiment') == '待处理':
        return {}
    values = dict(sent=row.get('sentiment'), price=row.get('price'),
                  trade=row.get('action') if row.get('action_time') == '当前' else None)
    return {k: axis[values[k]] for k, axis in AXES.items() if values[k] in axis}


def signals(rows):
    prices, actions, counts = Counter(), Counter(), Counter()
    for r in rows:
        if r.get('sentiment') == '待处理':
            continue
        prices[r.get('price') or '无'] += 1
        if r.get('action_time') == '当前':
            actions[r.get('action')] += 1
        signs = directions(r)
        for a, b in combinations(signs, 2):
            counts[a+'_'+b, signs[a] == signs[b]] += 1
        if len(signs) == 3:
            counts['triple', len(set(signs.values())) == 1] += 1

    out = dict(price_up=prices['涨'], price_down=prices['跌'], price_flat=prices['平'],
               price_mixed=prices['混合'], price_none=prices['无'],
               buy=actions['买入'], add=actions['加仓'], sell=actions['卖出'],
               reduce=actions['减仓'], hold=actions['持有'], wait=actions['观望'])
    for key, pos, neg, neutral in [('E', prices['涨'], prices['跌'], prices['平']),
                                   ('B', actions['买入']+actions['加仓'], actions['卖出']+actions['减仓'], 0)]:
        n = pos + neg + neutral
        out[key+'_n'] = n
        out[key] = round((pos-neg)/n, 6) if n else None
    for pair in ['sent_price', 'sent_trade', 'price_trade', 'triple']:
        same, diff = counts[pair, True], counts[pair, False]
        out[pair+'_n'] = same + diff
        out[pair+'_same'] = same
        out[pair+'_diff'] = diff
    return out


def joint(rows):
    """Sparse four-way table, preserving planned, historical and conditional acts."""
    counts = Counter((cn_day(r.get('published_at') or r['day']).isoformat(), r['sentiment'], r.get('price'), r.get('action'),
                      r.get('action_time')) for r in rows)
    return [dict(day=d, sentiment=s, price=p, action=a, action_time=t, count=n)
            for (d, s, p, a, t), n in counts.items()]

"""Sensitivity of existing S to author participation in the Xueqiu stock feed."""
from collections import Counter, defaultdict
from math import fsum

from sentiscope.analysis.timeline import AXES
from sentiscope.messages import cn_day

SCORES = {**AXES['sent'], '中性': 0}
LONG_CHARS = 1000
MIN_FANS = 10000
LONG_WEIGHT = 0.8


def official(row):
    return row.get('verified') is True and row.get('official_marker') in ('官方账号', '官方帐号', '官方发布')


def long_reach(row):
    fans = row.get('followers_count')
    if type(fans) is not int or fans < MIN_FANS:
        return False
    own = (row.get('text') or '').partition('//@')[0]
    return len(''.join(own.split())) >= LONG_CHARS


def group(row):
    return row['symbol'], cn_day(row['published_at']), row.get('author_key')


def score(rows, power=0, discount=False):
    """Discount repeat posts within each Beijing day. Unknown authors keep unit weight."""
    counts = Counter(group(r) for r in rows if r.get('author_key')) if power else {}
    numerator, weights = [], []
    for r in rows:
        weight = counts.get(group(r), 1) ** -power if power else 1
        if discount and long_reach(r):
            weight *= LONG_WEIGHT
        numerator.append(SCORES[r['sentiment']] * weight)
        weights.append(weight)
    return round(fsum(numerator) / fsum(weights), 6) if weights else None


def summarize(symbol, day, posts):
    scored = [r for r in posts if r.get('sentiment') in SCORES]
    retained = [r for r in scored if not official(r)]
    counts = Counter(group(r) for r in scored if r.get('author_key'))
    return dict(
        symbol=symbol,
        day=day,
        posts=len(posts),
        scored=len(scored),
        keyed=sum(counts.values()),
        authors=len({k[2] for k in counts}),
        repeat_groups=sum(n > 1 for n in counts.values()),
        repeat_posts=sum(n for n in counts.values() if n > 1),
        max_per_day=max(counts.values(), default=0),
        verified_known=sum(type(r.get('verified')) is bool for r in posts),
        fans_known=sum(r.get('followers_count') is not None for r in posts),
        verified_scored=sum(type(r.get('verified')) is bool for r in scored),
        fans_scored=sum(r.get('followers_count') is not None for r in scored),
        profile_scored=sum(
            type(r.get('verified')) is bool and r.get('followers_count') is not None for r in scored
        ),
        official_posts=sum(map(official, posts)),
        official_scored=len(scored) - len(retained),
        long_posts=sum(long_reach(r) for r in posts if not official(r)),
        long_scored=sum(map(long_reach, retained)),
        S=score(scored),
        S_sqrt=score(scored, 0.5),
        S_equal_day=score(scored, 1),
        S_no_official=score(retained),
        S_no_official_sqrt=score(retained, 0.5),
        S_combined=score(retained, 0.5, True),
    )


def comparisons(rows):
    # A reply URL points to the parent. Do not infer any reply identity from it.
    posts = [r for r in rows if r.get('message_type') == 'post' and r.get('source') == 'xueqiu']
    if not posts:
        return
    symbol = posts[0]['symbol']
    daily = defaultdict(list)
    for row in posts:
        if row['symbol'] != symbol:
            raise ValueError('作者对照仅支持单标的')
        daily[cn_day(row['published_at'])].append(row)
    yield summarize(symbol, '全期', posts)
    for day, items in sorted(daily.items()):
        yield summarize(symbol, day.isoformat(), items)

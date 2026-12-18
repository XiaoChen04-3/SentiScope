"""Read-only local evidence queries scoped to a single Beijing trading cycle."""
from collections import defaultdict
import re

from sentiscope.messages import cn_datetime, redact


REDACT_CREDENTIALS = re.compile(
    r'(?i)\b(?:set-cookie|cookie|authorization|bearer|token|api[_-]?key|password)'
    r'\s*[:= ]\s*[^\s;,，。]+')


def _sanitize_text(text, max_len=140):
    cleaned = REDACT_CREDENTIALS.sub('[隐去]', redact(str(text or '')))
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned[:max_len]


def _segment_of(when, trade_date_iso):
    day_prefix = str(trade_date_iso)
    when_iso = when.isoformat(timespec='seconds')
    if when_iso[:10] < day_prefix:
        return 'pre'
    hm = when.hour * 60 + when.minute
    if hm < 9 * 60 + 30:
        return 'pre'
    if hm < 11 * 60 + 30:
        return 'half_am'
    if hm < 13 * 60:
        return 'lunch'
    if hm < 15 * 60:
        return 'half_pm'
    return 'post_close'


class DailyEvidenceRetriever:
    """Bounded, anonymized, point-in-time safe retriever over one trading cycle's messages."""

    def __init__(self, symbol, cycle_window, rows, *, mode='review', cutoff=None):
        self.symbol = str(symbol).upper()
        self.trade_date = cycle_window['trade_date']
        self.start = cn_datetime(cycle_window['start'])
        self.end = cn_datetime(cycle_window['end'])
        self.mode = mode
        self.cutoff_dt = cn_datetime(cutoff) if cutoff is not None else None
        self.items = []
        self.by_uid = {}
        self.by_ns_id = {}
        self.thread_aliases = {}
        self.pool = {}
        self.local = []
        self._like_blocked = self._init_rows(rows)

    def _init_rows(self, rows):
        like_blocked = self.mode == 'asof' and self.cutoff_dt is None
        candidates = []
        for row in rows:
            if row.get('symbol') != self.symbol or row.get('source', 'xueqiu') != 'xueqiu':
                continue
            try:
                when = cn_datetime(row['published_at'])
            except (KeyError, TypeError, ValueError):
                continue
            if self.cutoff_dt is not None and when > self.cutoff_dt:
                continue
            if self.mode == 'asof':
                obs = row.get('first_observed_at') or row.get('observed_at')
                try:
                    if not obs or cn_datetime(obs) > self.cutoff_dt:
                        continue
                except (TypeError, ValueError):
                    continue
                last_obs = row.get('last_observed_at') or obs
                try:
                    if not last_obs or cn_datetime(last_obs) > self.cutoff_dt:
                        like_blocked = True
                except (TypeError, ValueError):
                    like_blocked = True
            ns = 'post' if row.get('message_type') == 'post' else 'comment'
            mid = str(row.get('message_id') or row.get('id') or '')
            if not mid:
                continue
            rec = dict(row)
            rec['_when'] = when
            rec['_ns'] = ns
            rec['_mid'] = mid
            rec['_uid'] = row.get('uid') or f'{self.symbol}:/{ns}/{mid}'
            rec['_seg'] = _segment_of(when, self.trade_date)
            rec['_text'] = _sanitize_text(row.get('text') or '', 140)
            self.by_ns_id[(ns, mid)] = rec
            self.by_uid[rec['_uid']] = rec
            if self.start <= when < self.end and rec['_text']:
                candidates.append(rec)
        candidates.sort(key=lambda r: (r['_when'], r['_uid']))
        self.items = candidates
        return like_blocked

    def _alias(self, root_id):
        key = str(root_id or '')
        if not key:
            return 'T000'
        if key not in self.thread_aliases:
            self.thread_aliases[key] = f'T{len(self.thread_aliases) + 1:03d}'
        return self.thread_aliases[key]

    def _register(self, rec):
        uid_val = rec['_uid']
        for eid, existing in self.pool.items():
            if existing['_uid'] == uid_val:
                return existing['item']
        eid = f'Q{len(self.pool) + 1:03d}'
        root_id = str(rec.get('root_id') or rec['_mid'])
        item = dict(
            evidence_id=eid,
            message_type='post' if rec['_ns'] == 'post' else 'reply',
            segment=rec['_seg'],
            time_cn=rec['_when'].strftime('%m-%d %H:%M'),
            depth=rec.get('depth') or (0 if rec['_ns'] == 'post' else 1),
            thread_tag=self._alias(root_id),
            sentiment=rec.get('sentiment'),
            price=rec.get('price'),
            action=rec.get('action'),
            action_time=rec.get('action_time'),
            text=rec['_text'],
        )
        if not self._like_blocked and rec.get('like_count') is not None:
            item['like_count'] = int(rec['like_count'])
        self.pool[eid] = dict(_uid=uid_val, item=item)
        self.local.append(dict(
            evidence_id=eid,
            trade_date=self.trade_date,
            uid=uid_val,
            symbol=self.symbol,
            message_id=rec['_mid'],
            namespace=rec['_ns'],
            published_at=rec.get('published_at'),
            url=rec.get('url'),
            segment=rec['_seg'],
        ))
        return item

    def available_evidence_ids(self):
        return sorted(self.pool.keys())

    def snapshot_evidence_items(self):
        return [self.pool[eid]['item'] for eid in sorted(self.pool)]

    def execute(self, tool_name, args):
        args = args if isinstance(args, dict) else {}
        if tool_name == 'sample_day':
            return self._sample_day()
        if tool_name == 'fetch_segment_messages':
            return self._fetch_segment_messages(args)
        if tool_name == 'fetch_hot_threads':
            return self._fetch_hot_threads(args)
        if tool_name == 'fetch_divergent_replies':
            return self._fetch_divergent_replies(args)
        if tool_name == 'search_day_messages':
            return self._search_day_messages(args)
        raise ValueError(f'不支持的查询工具：{tool_name}')

    def _sample_day(self):
        """Interleave viewpoints and time segments without returning the entire feed."""
        groups = {}
        for row in self.items:
            groups.setdefault((row.get('sentiment'), row['_seg']), []).append(row)
        ordered = sorted(groups, key=lambda k: (k[0] not in ('积极', '消极'), -len(groups[k])))
        sample = []
        for offset in range(6):
            for group in ordered:
                if len(groups[group]) > offset:
                    sample.append(self._register(groups[group][offset]))
                if len(sample) == 6:
                    break
            if len(sample) == 6:
                break
        return dict(tool='sample_day', items=sample, matched_total=len(self.items))

    def _sort_rows(self, rows, sort_by):
        if sort_by == 'likes' and not self._like_blocked:
            return sorted(rows, key=lambda r: (-(r.get('like_count') or 0), r['_when'], r['_uid']))
        return sorted(rows, key=lambda r: (r['_when'], r['_uid']))

    def _fetch_segment_messages(self, args):
        segment = args.get('segment')
        if segment not in ('pre', 'half_am', 'lunch', 'half_pm'):
            return dict(tool='fetch_segment_messages', error='invalid_segment', items=[])
        scope = args.get('scope', 'all')
        sentiment = args.get('sentiment')
        sort_by = args.get('sort', 'likes')
        limit = max(1, min(6, int(args.get('limit') or 5)))
        matched = []
        for r in self.items:
            if r['_seg'] != segment:
                continue
            if scope == 'post' and r['_ns'] != 'post':
                continue
            if scope == 'reply' and r['_ns'] == 'post':
                continue
            if sentiment in ('积极', '消极', '中性', '混合') and r.get('sentiment') != sentiment:
                continue
            matched.append(r)
        ordered = self._sort_rows(matched, sort_by)[:limit]
        return dict(
            tool='fetch_segment_messages',
            segment=segment,
            matched_total=len(matched),
            like_asof_blocked=self._like_blocked,
            items=[self._register(r) for r in ordered],
        )

    def _fetch_hot_threads(self, args):
        segment = args.get('segment')
        limit = max(1, min(3, int(args.get('limit') or 2)))
        replies_per = max(1, min(4, int(args.get('replies_per_thread') or 4)))
        threads = defaultdict(list)
        for r in self.items:
            if segment in ('pre', 'half_am', 'lunch', 'half_pm') and r['_seg'] != segment:
                continue
            rid = str(r.get('root_id') or r['_mid'])
            threads[rid].append(r)
        ranked = sorted(
            threads.items(),
            key=lambda kv: (-len(kv[1]), -sum((x.get('like_count') or 0) for x in kv[1]) if not self._like_blocked else 0, kv[0]),
        )[:limit]
        out_threads = []
        for rid, members in ranked:
            root_msg = self.by_ns_id.get(('post', rid))
            root_item = self._register(root_msg) if root_msg and root_msg['_text'] else None
            reply_rows = [m for m in members if m['_ns'] != 'post']
            reply_rows = self._sort_rows(reply_rows, 'likes')[:replies_per]
            out_threads.append(dict(
                thread_tag=self._alias(rid),
                window_message_count=len(members),
                root=root_item,
                replies=[self._register(m) for m in reply_rows],
            ))
        return dict(tool='fetch_hot_threads', threads=out_threads)

    def _fetch_divergent_replies(self, args):
        direction = args.get('direction', 'counter_post')
        limit = max(1, min(6, int(args.get('limit') or 5)))
        matched = []
        for r in self.items:
            if r['_ns'] == 'post':
                continue
            rs = r.get('sentiment')
            if direction == 'high_like_negative':
                if rs == '消极':
                    matched.append((r, None))
            elif direction == 'high_like_positive':
                if rs == '积极':
                    matched.append((r, None))
            else:
                rid = str(r.get('root_id') or '')
                root_msg = self.by_ns_id.get(('post', rid))
                ps = root_msg.get('sentiment') if root_msg else None
                if rs in ('积极', '消极') and ps in ('积极', '消极') and rs != ps:
                    matched.append((r, root_msg))
        if not self._like_blocked:
            matched.sort(key=lambda pair: (-(pair[0].get('like_count') or 0), pair[0]['_when'], pair[0]['_uid']))
        else:
            matched.sort(key=lambda pair: (pair[0]['_when'], pair[0]['_uid']))
        items = []
        for r, root_msg in matched[:limit]:
            entry = self._register(r)
            if root_msg and root_msg['_text']:
                entry = dict(entry, root_sentiment=root_msg.get('sentiment'),
                             root_excerpt=root_msg['_text'][:60])
            items.append(entry)
        return dict(tool='fetch_divergent_replies', direction=direction,
                    matched_total=len(matched), items=items)

    def _search_day_messages(self, args):
        keyword = str(args.get('keyword') or '').strip()[:20]
        if not keyword:
            return dict(tool='search_day_messages', error='empty_keyword', items=[])
        scope = args.get('scope', 'all')
        limit = max(1, min(6, int(args.get('limit') or 5)))
        kw_lower = keyword.lower()
        matched = []
        for r in self.items:
            if scope == 'post' and r['_ns'] != 'post':
                continue
            if scope == 'reply' and r['_ns'] == 'post':
                continue
            if kw_lower in r['_text'].lower():
                matched.append(r)
        ordered = self._sort_rows(matched, 'likes')[:limit]
        return dict(tool='search_day_messages', keyword=keyword,
                    matched_total=len(matched), items=[self._register(r) for r in ordered])

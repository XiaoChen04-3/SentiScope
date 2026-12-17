"""Collect visible roots and nested replies with resumable thread checkpoints."""
import hmac
import json
import os
import sys
from datetime import datetime
from types import SimpleNamespace
from sentiscope.messages import CN, read
from sentiscope.analysis.sentiment import post, uid
from sentiscope.collection.output import save_report
from sentiscope.storage import (
    db_file,
    load_canonical_messages,
    load_canonical_thread_state,
    load_collection_rows,
    save_canonical_thread_state,
    save_collection_rows,
    save_thread_checkpoint,
    upsert_canonical_messages,
)


def _normalize_threads_mode(threads):
    if threads is True:
        return 'full'
    if threads in (False, None):
        return 'off'
    mode = str(threads).strip().lower()
    if mode not in ('off', 'smart', 'full'):
        raise ValueError(f'无效的评论抓取模式：{threads}')
    return mode


def _fill_depths(found):
    for r in found.values():
        parent = r['parent_id']
        path = {r['message_id']}
        while r['depth'] is None and parent in found and parent not in path:
            path.add(parent)
            higher = found[parent]
            if higher['depth'] is not None:
                r['depth'] = len(path) - 1 + higher['depth']
                break
            parent = higher['parent_id']


def expand(client, posts, out, state, *, threads_mode='full', store_db=None):
    from sentiscope.collection.replies import records
    mode = _normalize_threads_mode(threads_mode)
    if mode == 'off':
        return list(posts)
    if store_db is not None and posts:
        upsert_canonical_messages(store_db, posts)
    threads = state.setdefault('threads', {})
    db_path = db_file(out)
    cached_replies = {}
    for root in posts:
        pid = root['message_id']
        if not pid.isdigit():
            raise ValueError('invalid root ID')
        info = threads.setdefault(
            pid, dict(expected=root['reply_count'], pages=0, done=False, filtered=False))
        if info['done']:
            continue
        if info['expected'] == 0:
            info.update(done=True, count=0)
            save_thread_checkpoint(db_path, 'default', pid, info)
            if store_db is not None:
                save_canonical_thread_state(store_db, root['symbol'], pid, info)
            continue
        if mode == 'smart' and store_db is not None:
            prior_state = load_canonical_thread_state(store_db, root['symbol'], pid)
            if (prior_state and prior_state.get('done')
                    and prior_state.get('expected') is not None
                    and prior_state.get('expected') == root.get('reply_count')):
                reused = [
                    r for r in load_canonical_messages(
                        store_db, symbol=root['symbol'], root_id=pid, namespace='comment')
                    if r.get('message_type') != 'post'
                ]
                if reused or prior_state.get('count', 0) == 0:
                    info.update(prior_state)
                    cached_replies[pid] = reused
                    if reused:
                        save_collection_rows(out, root['symbol'], reused, kind='comment', source='xueqiu')
                    save_thread_checkpoint(db_path, 'default', pid, info)
                    continue
        existing = load_collection_rows(db_path, symbol=root['symbol'], root_id=pid)
        found = {r['message_id']: r for r in existing if r.get('message_type') != 'post'}
        if not found and store_db is not None:
            for r in load_canonical_messages(store_db, symbol=root['symbol'], root_id=pid, namespace='comment'):
                if r.get('message_type') != 'post':
                    found[r['message_id']] = r
        cursor = info.get('next', -1)
        visited = set()
        expected = root.get('reply_count')
        smart_cap = (4 if (expected is not None and expected >= 15) else 2) if mode == 'smart' else None
        pages_this_run = 0
        while True:
            if smart_cap is not None and pages_this_run >= smart_cap:
                _fill_depths(found)
                if found:
                    save_collection_rows(out, root['symbol'], list(found.values()), kind='comment', source='xueqiu')
                    if store_db is not None:
                        upsert_canonical_messages(store_db, list(found.values()))
                info.update(done=False, count=len(found), smart_capped=True)
                save_thread_checkpoint(db_path, 'default', pid, info)
                if store_db is not None:
                    save_canonical_thread_state(store_db, root['symbol'], pid, info)
                save_report(out, state)
                break
            if str(cursor) in visited:
                raise ValueError('重复游标 '+pid)
            visited.add(str(cursor))
            data = client.get('/statuses/v3/comments.json',
                              dict(id=pid, type=4, size=20, max_id=cursor))
            pages_this_run += 1
            items = data.get('comments')
            if not isinstance(items, list):
                raise ValueError('缺少回复列表 '+pid)
            now = datetime.now(CN).isoformat()
            before = len(found)
            parent_refs = {str(x.get("id")): x.get(
                "in_reply_to_comment_id") for x in items}
            fresh_batch = []
            for key, container, stamp, text, ref, reported, parent, author, likes in records(items, pid):
                if key in found:
                    continue
                if not stamp or stamp.tzinfo is None:
                    raise ValueError('缺少回复时间 '+key)
                salt = os.getenv('EFUNDS_AUTHOR_KEY')
                anon = hmac.new(salt.encode(), f'xueqiu:{author}'.encode(
                ), 'sha256').hexdigest() if author and salt else None
                parent = str(parent) if parent and str(
                    parent) not in ('0', '-1') else None
                direct = not container and not parent and str(
                    parent_refs.get(key)) in ('0', '-1')
                record = dict(source='xueqiu', symbol=root['symbol'], message_id=key, root_id=pid,
                              parent_id=pid if direct else parent, container_id=container, reported_root=reported,
                              message_type='comment' if direct else ('reply' if container or parent else 'unknown'), depth=1 if direct else None,
                              text=text, published_at=stamp.astimezone(CN).isoformat(), observed_at=now,
                              author_key=anon, like_count=likes, reply_count=None, is_truncated=None, is_repost=None, url=root['url'])
                found[key] = record
                fresh_batch.append(record)
            cursor = data.get('next_max_id')
            end = cursor in (None, -1, '-1', 0, '0')
            if not end and before == len(found):
                raise ValueError('回复页无新增 '+pid)
            if end:
                _fill_depths(found)
                save_collection_rows(out, root['symbol'], list(found.values()), kind='comment', source='xueqiu')
                if store_db is not None:
                    upsert_canonical_messages(store_db, list(found.values()))
            elif fresh_batch:
                save_collection_rows(out, root['symbol'], fresh_batch, kind='comment', source='xueqiu')
                if store_db is not None:
                    upsert_canonical_messages(store_db, fresh_batch)
            info.update(done=end, pages=info['pages']+1, count=len(found), next=cursor,
                        filtered=info['filtered'] or data.get(
                            'has_filtered') in (True, 1, '1', 'true'),
                        mismatch=info['expected'] is not None and info['expected'] != len(found))
            save_thread_checkpoint(db_path, 'default', pid, info)
            if store_db is not None:
                save_canonical_thread_state(store_db, root['symbol'], pid, info)
            save_report(out, state)
            if end:
                break
    save_report(out, state)
    rows = {uid(r): r for r in posts}
    for pid, info in threads.items():
        if pid in cached_replies:
            for r in cached_replies[pid]:
                rows.setdefault(uid(r), r)
        elif info.get('count'):
            for r in load_collection_rows(db_path, symbol=posts[0]['symbol'] if posts else None, root_id=pid):
                if r.get('message_type') != 'post':
                    rows.setdefault(uid(r), r)
    return list(rows.values())


def crawl(code, out, *, threads='off', store_db=None, limit=None, market_cache_dir=None):
    from sentiscope.collection import feed
    from sentiscope.collection.session import sync_playwright, Client, wait_for_login, open_stock
    mode = _normalize_threads_mode(threads)
    checkpoint = out/'report.json'
    state = json.loads(checkpoint.read_text(
        'utf8')) if checkpoint.exists() else dict(symbol=code, threads={})
    if state['symbol'] != code:
        raise ValueError('断点标的错误')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=False)
        try:
            context = browser.new_context()
            wait_for_login(context, 600)
            tab = context.new_page()
            if 'list_folder' not in state:
                now = datetime.now(CN)
                folder = out/('list_'+now.strftime('%H%M%S%f'))
                args = SimpleNamespace(
                    page=1, pages=sys.maxsize, count=20, limit=limit, login=True)
                feed.collect(tab, code, args, folder)
                state['list_folder'] = folder.name
                save_report(out, state)
            elif mode != 'off':
                open_stock(tab, code)
            kline_rows = feed.collect_xueqiu_kline(
                tab, code, store_db=store_db, market_cache_dir=market_cache_dir,
            )
            if kline_rows:
                state['kline_bars'] = len(kline_rows)
                save_report(out, state)
            list_dir = out / state['list_folder']
            list_db = db_file(list_dir)
            if list_db.exists():
                raw_posts = load_collection_rows(list_db, symbol=code, kind='post')
            else:
                raw_posts = list(read(list_dir / (code + '.jsonl')))
            posts = [post(x) for x in raw_posts]
            if store_db is not None and posts:
                upsert_canonical_messages(store_db, posts)
            if mode != 'off':
                state.update(posts=len(posts), stop='正在读取回复', threads_mode=mode)
                rows = expand(Client(tab), posts, out, state, threads_mode=mode, store_db=store_db)
                state.update(stop='已遍历可见列表与回复游标', messages=len(rows))
            else:
                rows = posts
                state.update(posts=len(posts), stop='已遍历可见列表', messages=len(rows))
            save_report(out, state)
            return rows
        except Exception as exc:
            state.update(stop='中断 '+type(exc).__name__)
            save_report(out, state)
            raise
        finally:
            browser.close()

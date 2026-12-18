"""Run SentiScope from collection through offline report export."""
import argparse
import os
from datetime import datetime
from pathlib import Path
from sentiscope.messages import CN, cn_range, inputs, read
from sentiscope.analysis.sentiment import post, uid
from sentiscope.analysis.workflow import analyze_target, fork_run
from sentiscope.collection.crawler import crawl
from sentiscope.providers import market as prices


def main():
    from sentiscope.collection.xueqiu import stock
    parser = argparse.ArgumentParser(prog="sentiscope", description=__doc__, allow_abbrev=False)
    parser.add_argument('symbol', nargs='?', type=stock)
    parser.add_argument('--input', type=Path, help='重新分析本地 JSONL')
    parser.add_argument('--resume', type=Path, help='已有采集目录')
    parser.add_argument('--offline', action='store_true', help='仅使用本地消息、标签和行情')
    parser.add_argument('--open', dest='open_report',
                        action='store_true', help='生成后用默认浏览器打开报告')
    parser.add_argument('--study-cutoff', help='按北京时间复算的决策截止时间')
    parser.add_argument('--threads', action='store_true', help='开启楼中楼回复全量读取与分析（默认关闭）')
    parser.add_argument('--threads-mode', choices=('off', 'smart', 'full'), default='off',
                        help='楼中楼回复抓取与分析模式（默认 off 关闭）')
    parser.add_argument('--refresh', action='store_true', help='忽略本地数据库已有数据，强制重新爬取')
    parser.add_argument('--limit', type=int, default=None, help='可选：限制最多采集主帖数（默认不限）')
    parser.add_argument('--no-news', action='store_true', help='关闭同期新闻核查')
    args = parser.parse_args()
    provider = key = None
    if not args.offline:
        from sentiscope.providers.settings import load, discover
        provider = load()
        key = provider.secret()
        provider = discover(provider, key)
    else:
        from sentiscope.providers.settings import load
        provider = load()
    code = args.symbol or stock(input('股票或板块代码：'))
    if args.input and args.resume:
        parser.error('输入和恢复不能同时使用')
    if args.offline and not (args.input or args.resume):
        parser.error('离线模式需要本地数据')
    out = fork_run(args.resume) if args.resume else Path(
        'runs')/(code+'_'+datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f'))
    if not args.resume:
        out.mkdir(parents=True)
    print('输出目录', out)
    file = (args.resume or out)/'messages.jsonl'
    threads_mode = 'full' if args.threads else args.threads_mode
    if args.input or file.exists():
        rows = {}
        source_rows = inputs([args.input]) if args.input else read(file)
        for r in source_rows:
            if r['symbol'] != code:
                continue
            x = r if 'message_id' in r else post(r)
            rows[uid(x)] = x
        rows = list(rows.values())
    elif args.offline:
        parser.error('无可用消息')
    else:
        db_path = Path('.work/sentiment.db')
        cached_rows = []
        if not args.refresh:
            from sentiscope.storage import load_canonical_messages
            cached_rows = load_canonical_messages(db_path, symbol=code)
        if cached_rows:
            print(f'数据库已存在 {code} 数据 {len(cached_rows)} 条，跳过爬虫直接分析')
            dedup = {}
            for r in cached_rows:
                x = r if 'message_id' in r else post(r)
                dedup[uid(x)] = x
            rows = list(dedup.values())
        else:
            rows = crawl(code, out, threads=threads_mode, store_db=db_path,
                         limit=args.limit, market_cache_dir=Path('market_daily'))
    if threads_mode == 'off':
        rows = [r for r in rows if r.get('message_type', 'post') == 'post']
    if not rows:
        raise ValueError('无该标的消息')
    def study_market_policy(code, rows, out, folder):
        return prices.load_market(code,*cn_range(rows),cache=folder,
            token=os.environ.get('TUSHARE_TOKEN'),
            offline=args.offline,cutoff=args.study_cutoff)
    report = analyze_target(code, rows, out, Path('.work/sentiment.db'), Path('market_daily'),
        provider=provider, key=key, infer=not args.offline, online_name=not args.offline,
        label_source=(args.resume/'labels.jsonl') if args.resume else None,
        prices=study_market_policy, review=None,
        study_mode='auto', enable_news=not args.no_news, news_token=os.environ.get('TUSHARE_TOKEN'),
        study_cutoff=args.study_cutoff,offline=args.offline,notify=print)
    print('离线报告', report.resolve())
    if args.open_report:
        import webbrowser
        webbrowser.open(report.resolve().as_uri())


if __name__ == '__main__':
    main()

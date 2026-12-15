"""Run SentiScope from collection through offline report export."""
import argparse
from datetime import datetime, date
from pathlib import Path
from sentiscope.messages import CN, cn_range, read, safe_error
from sentiscope.analysis.sentiment import post, uid
from sentiscope.analysis.workflow import analyze_target, fork_run
from sentiscope.collection.crawler import crawl
from sentiscope.providers import market as prices


def main():
    from sentiscope.collection.xueqiu import stock
    parser = argparse.ArgumentParser(prog="sentiscope", description=__doc__)
    parser.add_argument('symbol', nargs='?', type=stock)
    parser.add_argument('--input', type=Path, help='重新分析本地 JSONL')
    parser.add_argument('--resume', type=Path, help='已有采集目录')
    parser.add_argument('--offline', action='store_true', help='仅使用本地消息、标签和行情')
    parser.add_argument('--open', dest='open_report',
                        action='store_true', help='生成后用默认浏览器打开报告')
    parser.add_argument('--discussion', choices=['off','single','independent','debate'], default='single',
                        help='统计完成后的研究分析，默认单次分析，off 仅生成统计')
    args = parser.parse_args()
    provider = key = None
    if not args.offline:
        from sentiscope.providers.settings import load, discover
        provider = load()
        key = provider.secret()
        provider = discover(provider, key)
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
    if args.input or file.exists():
        rows = {}
        for r in read(args.input or file):
            if r['symbol'] != code:
                continue
            x = r if 'message_id' in r else post(r)
            rows[uid(x)] = x
        rows = list(rows.values())
    elif args.offline:
        parser.error('无可用消息')
    else:
        rows = crawl(code, out)
    if not rows:
        raise ValueError('无该标的消息')
    def market_policy(code, rows, out, folder):
        try:
            prices.download([code], *cn_range(rows), folder)
        except (ValueError, EOFError) as e:
            print('行情缺失', safe_error(e))
    def review_policy(out):
        from sentiscope.discussion import execute, freeze
        from sentiscope.providers.settings import load
        try:
            execute(out,freeze(out),provider or load(),key,mode=args.discussion,offline=args.offline)
        except (ValueError,OSError) as exc:
            print('讨论未发布',safe_error(exc, (key,)))
    report = analyze_target(code, rows, out, Path('.work/sentiment.db'), Path('market_daily'),
        provider=provider, key=key, infer=not args.offline, online_name=not args.offline,
        label_source=(args.resume/'labels.jsonl') if args.resume else None,
        prices=None if args.offline else market_policy,
        review=None if args.discussion == 'off' else review_policy, notify=print)
    print('离线报告', report.resolve())
    if args.open_report:
        import webbrowser
        webbrowser.open(report.resolve().as_uri())


if __name__ == '__main__':
    main()

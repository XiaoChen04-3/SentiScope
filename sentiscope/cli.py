"""Run SentiScope from collection through offline report export."""
import argparse
from datetime import datetime, date
from pathlib import Path
from sentiscope.messages import CN, read, write
from sentiscope.analysis.sentiment import post, uid, connect, annotate
from sentiscope.collection.crawler import crawl
from sentiscope.providers import market as prices


def main():
    from sentiscope.collection.xueqiu import stock
    from sentiscope.reporting.report import render
    parser = argparse.ArgumentParser(prog="sentiscope", description=__doc__)
    parser.add_argument('symbol', nargs='?', type=stock)
    parser.add_argument('--input', type=Path, help='重新分析本地 JSONL')
    parser.add_argument('--resume', type=Path, help='已有采集目录')
    parser.add_argument('--offline', action='store_true', help='仅使用本地消息、标签和行情')
    parser.add_argument('--open', dest='open_report',
                        action='store_true', help='生成后用默认浏览器打开报告')
    args = parser.parse_args()
    code = args.symbol or stock(input('股票或板块代码：'))
    if args.input and args.resume:
        parser.error('输入和恢复不能同时使用')
    if args.offline and not (args.input or args.resume):
        parser.error('离线模式需要本地数据')
    out = args.resume or Path(
        'runs')/(code+'_'+datetime.now(CN).strftime('%Y%m%d_%H%M%S_%f'))
    if not args.resume:
        out.mkdir(parents=True)
    print('输出目录', out)
    file = out/'messages.jsonl'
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
    write(file, rows)
    Path('.work').mkdir(exist_ok=True)
    db = connect('.work/sentiment.db')
    try:
        data = annotate(rows, db, out, infer=not args.offline)
    finally:
        db.close()
    folder = Path('market_daily')
    if not args.offline:
        days = [date.fromisoformat(r['published_at'][:10]) for r in rows]
        try:
            prices.download([code], min(days), max(days), folder)
        except (ValueError, EOFError) as e:
            print('行情缺失', e)
    report = render(data, out, folder)
    print('离线报告', report.resolve())
    if args.open_report:
        import webbrowser
        webbrowser.open(report.resolve().as_uri())


if __name__ == '__main__':
    main()

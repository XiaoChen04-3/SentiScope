"""Build a reproducible, local RQ1 + RQ2 research snapshot."""
import argparse,csv,hashlib,json,re,math
from datetime import datetime,timedelta
from pathlib import Path
from collections import Counter
import numpy as np
import jieba
import sentiscope.providers.opencode as flash
import sentiscope.research.topics as topics
import sentiscope.providers.market as prices
from sentiscope.messages import CN,build,read,write,timestamp,digest,TAG
from sentiscope.research.metrics import group,metrics,summary,overall,windows

def csvfile(out,name,rows):
    rows=list(rows)
    if not rows:return
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v)
                             for k,v in row.items()})

def screen(r):
    """Keep model output intact. Defer weak price evidence to review."""
    quote=r['quote']
    flags=[]
    if r['model_clipped'] or r.get('truncated'):flags.append('文本截断')
    if quote and '//@' in r['text'] and quote not in r['text'].split('//@')[0]:
        flags.append('可能为转述')
    competing=any(tag.upper()!=r['target'] for _,tag in TAG.findall(r['text']))
    if competing and not any(x in quote for x in (r['target'],r['name'].removesuffix('板块'))):
        flags.append('多标的指向不清')
    if r['stance'] in ('涨','跌') and not re.search(
        r'涨|跌|看好|看空|看多|看衰|反弹|反转|下行|上行|突破|见底|见顶|新高|新低|牛市|熊市|主升|起飞|拉升|走强|走弱|低估|高估|目标价|翻倍|上攻|回调|下探|冲高|做多|做空|表现一波|有行情|要飞|杀估值|底部|顶部|大顶|大底|估值修复|上车|上看|下看|\d+元',quote):
        flags.append('缺少明确价格用语')
    if not quote:flags.append('缺少引文')
    return flags

def prepare(tasks,cache):
    copies=set()
    for r in tasks:
        sig=r['target'],re.sub(r'\s+','',r['text'])
        label=cache.get(flash.key(r))
        r.update(cluster=None,match=None,stance=None,model=flash.MODEL,prompt=flash.VERSION,
                 model_clipped=False,input_chars=flash.budget([flash.payload(r)]),cache_id=flash.key(r))
        if label:
            r.update(label)
            r['stance']=overall(r)
            r['review_flags']=screen(r)
            r['screened']='未知' if r['review_flags'] else r['stance']
        if not r['text']:state='空白'
        elif r['form']=='pure_repost' or (len(sig[1])>=40 and sig in copies):state='传播'
        elif not label:state='待标注'
        else:state={'相关':'有效','纯转发':'传播','存疑':'存疑','无关':'无关'}[label['relevance']]
        if state=='有效':copies.add(sig)
        r['state']=state
    return [r for r in tasks if r['state']=='有效']

STOP=set('就是 什么 这个 那个 可以 我们 他们 还有 现在 已经 但是 没有 因为 一个 今天 还是 如果 不是 自己 这么 所以 这些 时候 看到 感觉 可能 觉得 今年 这里 明年 怎么 大家 这样 真的 目前 为什么 中国 这种 其实 那么 不会 一些 一直 比较 只有 还有 其中 一下 怎么样 进行 你们 不能 之后 多少 机会 以及 时候 目前 所有 出现 公司 以上 就是 一样 需要 主要 朋友 来说 起来 关注 投资 市场 股票 股市 板块 投资者'.split())
ALIASES={'市盈率':'市盈率','回购股票':'回购','股息率':'股息率','茅子':'茅台','五粮液':'五粮液'}

def terms(text):
    return {ALIASES.get(w,w) for w in jieba.lcut(text) if w not in STOP and re.fullmatch('[一-龥]{2,8}',w)}

def features(rows,vectors):
    jieba.setLogLevel(40)
    for w in ('股息率','白酒','去库存','五粮液','兴业银行','贵州茅台','茅子','动销','拔估值','净息差'):
        jieba.add_word(w)
    tokens={r['version']:terms(r['text']) for r in rows}
    heat=[]; examples=[]
    for (code,),sub in group(rows,['target']).items():
        totals=Counter(w for r in sub for w in tokens[r['version']])
        by_day=Counter((r['at'][:10],w) for r in sub for w in tokens[r['version']])
        days=set(d for d,w in by_day)
        for (d,w),n in by_day.most_common():
            prior=(datetime.fromisoformat(d)-timedelta(days=1)).date().isoformat()
            heat.append(dict(target=code,date=d,term=w,mentions=n,
                             change=n-by_day[prior,w] if prior in days else None))
        for (k,),items in group(sub,['cluster']).items():
            local=Counter(w for r in items for w in tokens[r['version']])
            top=sorted(local,key=lambda w:(-local[w]*math.log((len(sub)+1)/totals[w]),w))[:5]
            vec=np.stack([topics.vector(r,vectors) for r in items])
            scores=vec@topics.unit(vec.mean(axis=0))
            order=np.argsort(-scores,kind='stable')
            center=items[order[0]]
            result=dict(target=code,cluster=k,size=len(items),topic=center['topic'],terms=' / '.join(top))
            for label,ix in [('center',order[0]),('edge',order[-1])]+[
                (name,next((i for i in order if items[i]['stance']==s),None))
                for name,s in [('bull','涨'),('bear','跌')]]:
                r=items[ix] if ix is not None else None
                result[label+'_mid']=r['mid'] if r else None
                result[label+'_quote']=(r['quote'] or r['text'][:70]) if r else None
            examples.append(result)
    return sorted(heat,key=lambda r:(r['target'],r['date'],-r['mentions'],r['term'])),sorted(examples,key=lambda r:-r['size'])

def analyze(args):
    cutoff=datetime.fromisoformat(timestamp(args.cutoff))
    out=args.out
    out.mkdir(parents=True,exist_ok=False)
    files=args.inputs or [*Path('stock_feed_data').glob('*/*.jsonl'),*Path('reply_data').glob('*.csv')]
    if not files:raise ValueError('没有输入文件')
    cache_path=Path('.work/flash_labels')
    tasks=build(files,out,cutoff.isoformat(timespec='microseconds'),args.clock,args.target)
    if not tasks:raise ValueError('截点前没有可用消息')
    batches=[]
    if args.infer:
        batches=flash.annotate(tasks,cache_path,size=args.batch,workers=args.workers,
                               chars=args.batch_chars,single=args.single_chars)
    cache=flash.load_cache(cache_path)
    valid=prepare(tasks,cache)
    write(out/'pending.jsonl',[dict(version=t['version'],target=t['target'],input_chars=t['input_chars'],
                                   reason='超出单条预算，全文保留' if t['input_chars']>args.single_chars else '未通过校验或缺少缓存')
                               for t in tasks if t['state']=='待标注'])
    if not valid:raise ValueError('未获得有效标签，查看 pending.jsonl 和 messages.jsonl；未截断原文')
    vectors=topics.encode(valid+[dict(text=r['topic']) for r in valid])
    topics.assign(valid,vectors,args.threshold)
    heat,examples=features(valid,vectors)
    write(out/'labels.jsonl',tasks)
    csvfile(out,'keywords',heat)
    csvfile(out,'examples',examples)
    csvfile(out,'overview',summary(tasks,['target']))
    csvfile(out,'clusters',summary(valid,['target','cluster']))
    for r in tasks:r['day']=r['at'][:10]
    csvfile(out,'by_day',summary(tasks,['target','day']))
    if args.fetch_prices:
        targets=sorted({t['target'] for t in tasks})
        prices.download(targets,datetime.fromisoformat(min(t['day'] for t in tasks)).date(),
                        datetime.fromisoformat(max(t['day'] for t in tasks)).date(),Path('market_daily'))
    csvfile(out,'daily_market',prices.join_daily(out,Path('market_daily'),cutoff))
    csvfile(out,'timeline',(row for m in [5,15,60,1440] for row in windows(tasks,m,cutoff,False,args.clock)))
    csvfile(out,'topic_timeline',(row for m in [5,60,1440] for row in windows(valid,m,cutoff,True,args.clock)))
    csvfile(out,'emotion_intent',[dict(target=k[0],emotion=k[1],intent=k[2],n=len(v))
        for k,v in group(valid,['target','emotion','intent']).items()])
    lookup={r['version']:r['url'] for r in read(out/'trace.jsonl')}
    fields='mid version target name at state stance screened review_flags short long unspecified emotion intent cluster topic quote input_chars model_clipped'.split()
    review=[dict(**{f:r.get(f) for f in fields},text=r['text'],url=lookup.get(r['version'])) for r in tasks]
    csvfile(out,'audit',review)
    csvfile(out,'review_100',[dict(**r,human_stance='',notes='') for r in
            sorted(review,key=lambda x:digest(x['version']+x['target']))[:100]])
    from sentiscope.research.viewer import render
    metadata=dict(cutoff=cutoff.isoformat(),clock=args.clock,model=flash.MODEL,prompt=flash.VERSION,
        focus=args.target,batch_size=args.batch,batch_chars=args.batch_chars,single_chars=args.single_chars,batches=batches,
        topic_threshold=args.threshold,encoder=topics.BASE,targets=len(tasks),messages=len(set(r['mid'] for r in tasks)),
        states=dict(Counter(r['state'] for r in tasks)),
        files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()},
        inputs={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
    (out/'manifest.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf8')
    render(out)
    print(out,metadata['states'])

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('inputs',nargs='*',type=Path)
    p.add_argument('--cutoff',default=datetime.now(CN).isoformat())
    p.add_argument('--clock',choices=['published','observed'],default='published')
    p.add_argument('--out',type=Path,default=Path('reports')/datetime.now(CN).strftime('%Y%m%d_%H%M%S'))
    p.add_argument('--threshold',type=float,default=.76)
    p.add_argument('--infer',action='store_true',help='授权向 OpenCode 发送脱敏文本进行推理')
    p.add_argument('--batch',type=int,default=12)
    p.add_argument('--target',type=str.upper,default='BK0088',help='只分析该入口，不扩展正文股票标签')
    p.add_argument('--batch-chars',type=int,help='普通批次输入字符预算，含提示和 JSON，默认 8000')
    p.add_argument('--single-chars',type=int,help='长文独立请求上限，默认 16000；自定义批次预算时默认遵循该预算')
    p.add_argument('--fetch-prices',action='store_true',help='从 Tushare 补取指定目标日线，默认仅读本地缓存')
    p.add_argument('--workers',type=int,default=3)
    args=p.parse_args()
    if args.single_chars is None:args.single_chars=16000 if args.batch_chars is None else args.batch_chars
    if args.batch_chars is None:args.batch_chars=min(8000,args.single_chars)
    if not 0<args.batch_chars<=args.single_chars<=32000:p.error('需满足 0 < 批次预算 <= 单条上限 <= 32000')
    if not (1<=args.batch<=20 and 1<=args.workers<=4 and 0<args.threshold<1):p.error('参数超出范围')
    analyze(args)

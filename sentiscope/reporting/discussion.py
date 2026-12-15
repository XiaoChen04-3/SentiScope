"""Render only validated turns, link citations to local evidence."""
import re
from html import escape
from pathlib import Path


def h(value):
    return escape(str(value))


def preview(value, lines=2):
    return f'<div data-preview="{lines}">{h(value)}</div>'


def render(page, snap, result):
    turns = result['turns']
    final = turns.get('judge') or turns.get('draft') or {}
    answer = final.get('answer', {})
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SentiScope · 讨论审查</title><style>
body{background:#f4f7f7;color:#163441;font:15px/1.8 system-ui;margin:auto;padding:28px 4%;max-width:940px}
section,details,header{background:white;padding:18px 24px;border-radius:13px;margin:14px 0;overflow-wrap:anywhere}
header{background:#143f3c;color:#fff}h1,h2,p{margin:6px 0}h2{font-size:18px}
article{padding:12px 0;border-top:1px solid #d9e4e3}small{color:#58717d}
summary{cursor:pointer;font-weight:bold}a{color:#116558;margin-right:9px}
:target{background:#fff4ce}strong{font-size:17px}</style>
<a href="../../../index.html">← SentiScope · 时序报告</a>''']
    add=parts.append
    shared = Path(__file__).parent
    add('<style>html,body,section,article,header{min-width:0;overflow-wrap:anywhere}'
        + (shared/'text.css').read_text('utf8') + '</style>')
    add('<header>'+preview(snap['name'])+f'{h(snap["code"])} · {h(snap["mode"])} · 北京时间<br>{h(" 至 ".join(snap["window"]))}')
    add(f'<h1>{result["status"]}　{h(answer.get("decision",""))}</h1>'+preview(result['question'])+'</header>')
    add('<section><strong>'+h(answer.get('text','暂无可发布结论'))+'</strong>')
    if 'failed_stage' in result:
        add('<p>停止阶段 '+h(result['failed_stage'])+'，仅展示已完成初稿。'+h(result.get('error',''))+'</p>')
    add('<p>'+h(answer.get('reason',''))+'</p>')
    for line in answer.get('unresolved',[]):
        add('<p>待核</p>'+preview(line))
    if answer.get('excluded'):
        add('<details><summary>排除材料与理由</summary>')
    for item in answer.get('excluded',[]):
        add('<p>排除 '+h(item['id'])+' · '+h(item['reason'])+'</p>')
    if answer.get('excluded'):
        add('</details>')
    add('<p>'+('作者键缺失，不能判断独立人数共识。' if not snap['authors'] else '作者统计仅限有键子样本。')+
        '未引入已核验的外部事实，不做价格归因。各角色可能共用同一模型，引用语义仍需人工核实。</p>')
    add(f'<small>截止 {h(snap["cutoff"] or "回顾，采集可能晚于发布")} · 排除 {sum(snap["excluded"].values())} 条 · 待复核 {len(snap["review"])} 条 · 快照 {snap["snapshot_id"]}</small></section>')

    def links(ids):
        return ''.join(f'<a href="#{i}">{i}</a>' for i in ids)

    add('<section><h2>触发与依据</h2>')
    full=snap['metrics']['M1']
    add(f'<strong>全期净情绪 {full["numerator"]} / {full["denominator"]} = {full["value"] if full["denominator"] else "无计分样本"}</strong>')
    for t in result['trigger']:
        if t['reason']=='单日集中':
            m=snap['metrics'][t['ids'][-1]]
            add(f'<p>移除 {t["day"]} 后　{m["numerator"]} / {m["denominator"]} = <b>{m["value"]}</b></p>')
        add('<p>'+h(t['reason'])+' '+h(t.get('day',''))+' '+links(t.get('ids',[]))+'</p>')
    add(f'<small>单日净差降幅阈值 {snap["threshold"]:.0%}，只用于筛查。未触发或未启用讨论时保留单次分析。</small>')
    for label,key in [('统计','metric_ids'),('支持','support_ids'),('反例','counter_ids')]:
        add('<p>'+label+'　'+links(answer.get(key,[]))+'</p>')
    add('</section><details><summary>讨论记录与修改理由</summary>')
    for stage,r in turns.items():
        a=r['answer']
        add(f'<article><b>{r["role"]} · {stage} {h(a.get("revision",""))}</b>'+preview(a['text'], 3))
        add(links(r['metric_ids']+r['evidence_ids']))
        add(preview(r['model'], 1))
        add(f'<small>{r["seconds"]:.1f} s · {h(r["usage"].get("total_tokens"))} tokens</small></article>')
    add('</details><details id="metrics"><summary>指标复算 · 全部合格发言等权，按发布日分组</summary>')
    for i,m in snap['metrics'].items():
        add(f'<article id="{i}">{i}　{m["day"]} · {m["kind"]}　{m["numerator"]} / {m["denominator"]} = <b>{m["missing"] or m["value"]}</b></article>')
    add('</details><details id="quotes"><summary>分层抽取的原文 · 引文数量不代表观点占比</summary>')
    for i,e in snap['evidence'].items():
        local=snap['local'][i]
        add(f'<article id="{i}"><b>{i} · {e["label"]}</b>'+preview(local['uid'], 1))
        add('<div><div data-copy-source style="white-space:pre-wrap">'+h(e['text'])+'</div></div>')
        if re.fullmatch(r'https://(?:www\.)?xueqiu\.com/\d+/\d+',local['url'] or ''):
            add(f'<a href="{h(local["url"])}" rel="noreferrer" target="_blank">原帖</a>')
        add(f'<small>发布 {h(local["published"])} · 观测 {h(local["observed"])}</small></article>')
    add('</details><details><summary>分层取样与复核队列</summary>')
    for day,label,kind,total,n in snap['layers']:
        add(f'<div>{h(day)} · {h(label)} · {h(kind)}　选入 {n} / {total}</div>')
    for uid in snap['review']:
        add('<div>待复核 '+h(uid)+'</div>')
    add('</details><script>'+(shared/'text.js').read_text('utf8')+'</script>')
    add('<script>enhancePreviews();document.querySelectorAll(\'a[href^="#"]\').forEach(a=>a.onclick=()=>{const node=document.getElementById(a.hash.slice(1));if(node)node.parentElement.open=true})</script></html>')
    page.write_text(''.join(parts),'utf8')

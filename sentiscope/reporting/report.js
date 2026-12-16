const get = id => document.getElementById(id);
const data = JSON.parse(get('data').textContent);
const {overall, days, messages} = data;
const drawer = get('drawer');
const fmt = x => x == null ? '—' : (x > 0 ? '+' : '') + x.toFixed(3);
const tone = x => x > 0 ? 'up' : x < 0 ? 'down' : '';
const dateOf = r => r.published_at.slice(0,10);
const isTrade = r => r.action_time === '当前' && ['买入','加仓','卖出','减仓'].includes(r.action);
const hasAction = r => r.action && r.action !== '无';
function add(parent, tag, text = '', cls = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = cls;
  parent.append(node);
  return node;
}
function showAuthorComparison(rows) {
  const total = rows?.[0];
  if (!total || !(total.keyed || total.verified_scored || total.fans_scored)) return;
  get('authorComparison').hidden = false;
  const table = get('authorScores');
  const head = add(add(table, 'thead'), 'tr');
  for (const title of ['日期', '计分', '有作者', '资料齐全', '官方', '高粉长文', '原始 S', '仅降频', '仅排官方', '综合']) {
    add(head, 'th', title);
  }
  const body = add(table, 'tbody');
  for (const r of rows) {
    const tr = add(body, 'tr');
    const values = [
      r.day, r.scored, r.keyed, r.profile_scored,
      r.verified_scored ? r.official_scored : '—',
      r.fans_scored ? r.long_scored : '—',
      fmt(r.S), fmt(r.keyed ? r.S_sqrt : null),
      fmt(r.verified_scored ? r.S_no_official : null),
      fmt(r.keyed || r.verified_scored || r.fans_scored ? r.S_combined : null)
    ];
    for (const value of values) {
      add(tr, 'td', value);
    }
  }
}
showAuthorComparison(data.author_comparisons);

function button(parent, text, handler, cls) {
  const node = add(parent,'button',text,cls);
  node.onclick = handler;
  return node;
}
const dayLabel = day => !days.length ? String(day ?? '') :
  days[0].day.slice(0,4)===days.at(-1).day.slice(0,4) ? day.slice(5) : day;
const title = data.name + ' · 投资情绪';
document.title = title + ' | SentiScope';
previewText(get('title'), title, 2);
const dateRange=days.length ? days[0].day+' 至 '+days.at(-1).day+'（北京时间）' :
  data.study?.manifest?.mode==='fixture' ? '历史样例聚合数据' : '暂无自然日数据';
for(const value of ['雪球 · '+data.code,dateRange,'列表 '+data.posts+' 条 · 楼内回复 '+data.replies+' 条'])add(get('base'),'span',value);
get('market').textContent = data.market+' '+data.ts;
get('score').textContent = fmt(overall.S);
const peak = days.filter(d => d.S != null).sort((a,b) => b.S-a.S)[0];
const change = days.length ? days.at(-1).delta : null;
const headline = !peak ? '暂无可计分的发言' : (days.length === 1 ? '仅覆盖一个自然日' :
  dayLabel(peak.day)+' 净情绪最高（'+fmt(peak.S)+'）') +
  (change == null ? '' : '，'+dayLabel(days.at(-1).day)+' 较前日'+(change>0?'上升 '+fmt(change):change<0?'回落 '+Math.abs(change).toFixed(3):'持平'));
add(get('insight'),'strong',headline);
add(get('insight'),'span','可识别态度 '+overall.identified+' 条，其中 '+overall.mixed+' 条为混合评价。计分 '+overall.scored+' 条，占全部发言的 '+(overall.score_coverage*100).toFixed(1)+'%。');
const categories = [
  ['积极','positive','#ce6348'], ['消极','negative','#248477'],
  ['中性','neutral','#8297b4'], ['混合','mixed','#e6b559']
];
for (const [label,key,color] of categories) {
  const node = button(get('legend'),label+' '+overall[key],()=>openDrawer({sent:label}));
  const dot = add(node,'i','','dot');
  dot.style.background = color;
  node.prepend(dot);
}
const head = add(get('grid'),'div','','row head');
for(const name of ['日期','发言','当日分布','积 / 消 / 中 / 混','计分','净情绪 S','日变化','涨跌幅'])add(head,'span',name);
for(const d of days) {
  const row = add(get('grid'),'div','','row');
  const link = button(row,dayLabel(d.day),()=>openDrawer({day:d.day}),'link');
  link.title = d.day+' · 查看原文';
  add(row,'span',d.total);
  const bar = add(row,'div','','bar');
  for(const [label,key,color] of categories) {
    const node = add(bar,'i');
    node.title = label+' '+d[key]+' 条';
    node.style.width = (100*d[key]/d.total)+'%';
    node.style.background = color;
  }
  add(row,'span',categories.map(c=>d[c[1]]).join(' / '));
  add(row,'span',d.scored);
  add(row,'strong',fmt(d.S),tone(d.S));
  add(row,'span',fmt(d.delta),tone(d.delta));
  const pct = d.pct_chg;
  add(row,'span',pct==null ? '—' : (pct>0?'+':'')+pct.toFixed(2)+'%',tone(pct));
}
const trades = messages.filter(isTrade).length;
get('actions').textContent = '保留 '+overall.expressed+' 条行为候选，其中 '+trades+' 条涉及当前买卖或加减仓。自述不能确认为实际成交。';
for (const [label,val] of [['有行为','yes'],['当前买卖','trade'],['持有','持有'],['观望','观望']]) {
  const n = messages.filter(r=>matchAction(r,val)).length;
  if(n)button(get('actionList'),label+' '+n,()=>openDrawer({action:val}));
}
get('scope').textContent = messages.length ?
  [messages.at(-1),messages[0]].map(r=>r.published_at.slice(0,19).replace('T',' ')).join(' 至 ') +
  '，共 '+overall.total+' 条。无法判断 '+overall.unknown+' 条，无关 '+overall.unrelated+' 条，待处理 '+overall.pending+' 条。'+
  (data.logged?'过滤、计数不符或未结束的线程共 '+data.flags+' 个。':'本地样本，无法验证完整覆盖。') :
  '该历史样例仅含脱敏聚合，不包含原始发言与作者资料。';
previewText(get('method'), data.model.join('、'), 1);
add(get('method'),'p','按单一标的判断作者的投资态度、本人行为和价格预期。仅保留当前正文可定位的证据，按语义区分本人观点、转述与行情回顾。');
function matchAction(r,val) {
  if(val==='yes')return hasAction(r);
  if(val==='trade')return isTrade(r);
  return !val || r.action===val;
}
for(const d of days)get('day').add(new Option(d.day,d.day));
for(const [field,key] of [['sent','sentiment'],['action','action'],['price','price']]){
  for(const value of new Set(messages.map(r=>r[key])))if(value)get(field).add(new Option(value,value));
}
let limit=20;
let studyMessageFilter=null;
function openDrawer(values={}) {
  if(!values.preserveStudy)studyMessageFilter=null;
  for(const id of ['day','sent','action','price','relation','search'])get(id).value=values[id]||'';
  if(!drawer.open)drawer.showModal();
  refresh();
}
function refresh() {
  drawer.scrollTop=0;
  limit=20;
  show();
}
function show() {
  const term=get('search').value.trim().toLowerCase();
  const selected=messages.filter(r=>
    (!studyMessageFilter || (studyMessageFilter.uids.includes(r.uid) &&
      (!studyMessageFilter.start || Date.parse(r.published_at)>=Date.parse(studyMessageFilter.start)) &&
      (!studyMessageFilter.end || Date.parse(r.published_at)<Date.parse(studyMessageFilter.end)))) &&
    (!get('day').value || dateOf(r)===get('day').value) &&
    (!get('sent').value || r.sentiment===get('sent').value) &&
    (!get('price').value || r.price===get('price').value) &&
    (!get('relation').value || checks.get(get('relation').value)(r)) &&
    matchAction(r,get('action').value) &&
    (r.message_id+' '+r.text).toLowerCase().includes(term));
  get('matches').textContent='匹配 '+selected.length+' 条';
  const list=get('results');
  list.replaceChildren();
  for(const r of selected.slice(0,limit)){
    const a=add(list,'article');
    const meta=add(a,'div',r.published_at.slice(0,16).replace('T',' ')+' · '+r.message_type,'sub');
    previewText(meta, r.message_id, 1);
    add(a,'strong',r.sentiment+(hasAction(r)?' · '+r.action+'（'+r.action_time+'）':''));
    if(r.evidence)previewText(add(a,'p'),r.evidence,3);
    if(r.price && r.price!=='无')previewText(add(a,'p','预期 '+r.price+'　'),r.price_quote||'',3);
    if(r.action_quote)previewText(add(a,'p','行为证据　'),r.action_quote,3);
    if(r.action_flag || r.reason)previewText(add(a,'p','','sub'),r.action_flag || r.reason,2);
    const detail=add(a,'details');
    add(detail,'summary',r.is_truncated ? '查看原文 · 来源已截断' : '查看原文');
    add(detail,'div',r.text,'original-text');
    copyTextButton(detail,r.text);
    if(r.url)previewText(add(detail,'div'),r.url,1);
    if(/^https:\/\/xueqiu\.com\/\d+\/\d+$/.test(r.url)){
      const link=add(a,'a','雪球原帖');
      Object.assign(link,{href:r.url,target:'_blank',rel:'noreferrer'});
    }
  }
  get('more').hidden=limit>=selected.length;
}
get('browse').onclick=()=>openDrawer();
get('reset').onclick=()=>openDrawer();
get('close').onclick=()=>drawer.close();
drawer.onclick=e=>{if(e.target===drawer && e.clientX<drawer.getBoundingClientRect().left)drawer.close()};
for(const id of ['day','sent','action','price','relation','search'])get(id).oninput=refresh;
get('more').onclick=()=>{limit+=20;show()};

function metricValue(value, unit='') {
  if(value==null || !Number.isFinite(Number(value)))return '—';
  const number=Number(value);
  return (number>0?'+':'')+number.toFixed(3)+(unit==='percent'?'%':unit==='percentage_points'?' pp':'');
}
const metricNames={M001:'净情绪 S',M002:'净预期 E',M003:'自述交易倾向 B',
  M004:'标的日涨跌',M005:'开盘缺口',M006:'开盘至收盘',M007:'市场基准',
  M008:'相对市场变化',M009:'讨论条数'};
const marketNames={ok:'行情完整',missing_calendar:'缺少交易日历',missing_target:'缺少标的日线',
  missing_benchmark:'缺少比较基准',unsupported:'不支持的标的',not_ready:'行情未就绪',
  permission_denied:'行情权限不足',rate_limited:'行情接口限频',invalid:'行情数据无效'};
const reasonNames={insufficient_s:'情绪样本不足',insufficient_e:'预期样本不足',
  insufficient_b:'行为样本不足',small_author_count:'可识别作者较少',
  author_coverage_low:'作者键覆盖不足',single_author_concentration:'单一作者占比较高',
  benchmark_missing:'缺少市场或行业基准',fixture_only:'历史样例，仅展示事实',
  incomplete_window:'窗口不完整',time_unproven:'信息截止时间未证明'};
const agentStatusNames={facts_only:'仅确定性事实',no_reviewable_events:'没有满足条件的事件',
  complete:'研究员已完成',review_pending:'独立审查待完成',packet_too_large:'研究包超过字符预算',
  offline_cache_miss:'离线缓存未命中',facts_only_model_error:'模型不可用，仅保留事实',
  validation_failed:'模型结果未通过校验',request_budget_exhausted:'请求预算已用完',
  'fixture facts only':'历史样例：仅确定性事实'};
function addStudyText(parent,label,value,lines=2) {
  if(value==null || value==='')return;
  const row=add(parent,'div','','study-copy-row');
  add(row,'strong',label);
  previewText(add(row,'div'),value,lines);
}
function renderStudy(study) {
  if(!study)return;
  const section=get('studySection');
  section.hidden=false;
  const status=get('studyStatus'), meta=get('studyMeta'), root=get('studyEvents');
  const manifest=study.manifest||{};
  get('studyAgentStatus').textContent='研究状态 · '+
    (agentStatusNames[study.agent_status]||agentStatusNames[study.status]||study.agent_status||'仅确定性事实');
  if(study.status==='error'){
    add(status,'strong',study.error_title||'研究暂不可用');
    add(status,'p',study.error||'研究数据未通过校验');
  }
  const mode=manifest.mode==='fixture'?'历史样例':manifest.mode==='asof'?'按截止时间复算':'回顾模式';
  if(manifest.mode==='fixture')add(status,'strong','历史样例 · 仅聚合验收，不代表模型结论');
  const range=(manifest.coverage||[]).join(' 至 ')||'覆盖时间不可用';
  const target=(manifest.symbol||data.code)+(manifest.is_proxy?' · '+(manifest.ts_code||'')+' 指数代理':' · '+(manifest.ts_code||''));
  for(const value of [
    '数据覆盖 · '+range,
    '标的与映射 · '+target,
    '窗口粒度 · '+(manifest.granularity||'未确定'),
    '覆盖规模 · '+(manifest.window_count??0)+' 个窗口 · '+(manifest.event_count??0)+' 个候选事件',
    '行情与日历 · '+mode+' · '+(marketNames[manifest.market_status]||manifest.market_status||'状态未知')+
      ' · '+(manifest.calendar_source==='fixture_dates'?'本地样例日期':manifest.calendar_source||'来源未知'),
    '信息截止 · '+(manifest.decision_at||'回顾时点；未登记 asof 截止')])add(meta,'span',value);
  if(study.pricing_note)add(status,'p',study.pricing_note,'study-warning');
  if(study.market_warning)add(status,'p','行情说明 · '+study.market_warning,'study-warning');
  if(!study.events?.length){
    add(root,'p',study.empty_reason||'该窗口未发现满足条件的事件','study-empty');
    if(manifest.market_status && manifest.market_status!=='ok')
      add(root,'p','价格研究受限 · '+(marketNames[manifest.market_status]||manifest.market_status),
          'study-warning');
    return;
  }
  study.events.forEach((event,index)=>{
    const card=add(root,'details','','study-card');
    if(index===0)card.open=true;
    add(card,'summary',event.trade_date+' · '+(event.rules||[]).join(' / ')+' · '+
      (event.eligibility==='reviewable'?'可复核':event.eligibility==='blocked'?'已阻断':'仅描述共现'));
    const body=add(card,'div','','study-card-body');
    const marks=[...(event.reason_codes||[]),...(event.quality_flags||[])];
    const labels=[...new Set(marks.map(value=>reasonNames[value]||value))];
    if(event.eligibility==='blocked')labels.unshift('不满足正式研究条件');
    if(event.rules?.includes('pre_recovery'))labels.push('收盘后回顾，不能作为开盘前信号');
    if(labels.length)add(body,'p',labels.join(' · '),'study-flags');

    const facts=add(body,'section','','study-card-section');
    add(facts,'h3','事实与分母');
    for(const id of event.metric_ids||[]){
      const value=event.metric_facts?.[id];
      if(!value)continue;
      const row=add(facts,'div','','study-metric');
      add(row,'span',id+' · '+(metricNames[id]||id));
      add(row,'span',value.numerator==null || value.denominator==null ?
        '分母 —' : '分子 / 分母 '+value.numerator+' / '+value.denominator,'sub');
      add(row,'strong',metricValue(value.value,value.unit));
    }
    const window=event.window||{};
    const prices=add(body,'section','','study-card-section');
    add(prices,'h3','价格和基准');
    const priceValues=[['标的日涨跌',window.pct_chg,'percent'],['开盘缺口',window.gap_pct,'percent'],
      ['开盘至收盘',window.intraday_pct,'percent'],['市场基准',window.market_pct,'percent'],
      ['行业基准',window.industry_pct,'percent'],['相对市场变化',window.excess_market_pp,'percentage_points'],
      ['相对行业变化',window.excess_industry_pp,'percentage_points']];
    for(const [label,value,unit] of priceValues){
      if(value==null && label!=='市场基准' && label!=='行业基准')continue;
      const row=add(prices,'div','','study-price');
      add(row,'span',label);add(row,'strong',metricValue(value,unit));
    }
    if(window.market_status && window.market_status!=='ok')
      add(prices,'p','行情状态 · '+(marketNames[window.market_status]||window.market_status),'study-warning');
    const evidence=event.evidence||[];
    if(evidence.some(item=>item.uid))
      button(prices,'查看本窗证据',()=>openStudyWindow(event),'link');

    const roles=event.agents||{};
    const a=roles.researcher;
    const aFinding=a?.finding;
    const hypothesis=add(body,'section','','study-card-section');
    add(hypothesis,'h3','研究假设');
    if(aFinding){
      const modelLine=add(hypothesis,'p','','sub');
      add(modelLine,'span','由 ');
      previewText(modelLine,a.model||'已配置模型',1);
      add(modelLine,'span',' 生成 · '+(a.tokens||0)+' tokens');
      addStudyText(hypothesis,'解释',aFinding.hypothesis);
    }else add(hypothesis,'p','未运行研究模型 · '+(a?.status||study.agent_status||'仅确定性事实'));

    addStudyText(body,'另一种解释',aFinding?.alternative);
    const b=roles.reviewer;
    const bSection=add(body,'section','','study-card-section');
    add(bSection,'h3','独立审查');
    if(b?.finding){
      add(bSection,'p','独立模型 · '+(b.model||'已配置模型')+' · '+b.finding.concern,'sub');
      addStudyText(bSection,'反例与风险',b.finding.counter);
      addStudyText(bSection,'区分检验',b.finding.check);
    }else add(bSection,'p',b?.status==='review_pending'?'独立审查待完成':
      b?.status==='skipped'?'研究结果未通过校验，未启动独立审查':
      event.review_required?'需要独立审查 · '+(b?.status||'未执行'):'未触发独立审查');
    const missing=aFinding?.missing||[];
    if(missing.length)addStudyText(body,'待补证据',missing.map(value=>({market:'市场基准',
      industry:'行业基准',history:'历史样本',fundamentals:'基本面资料',timing:'时间顺序',
      authors:'作者覆盖',volume:'成交量',sample:'样本量',intraday:'盘中数据'}[value]||value)).join('、'));
    addStudyText(body,'对照设计',aFinding?.control);
    addStudyText(body,'反证条件',aFinding?.falsifier);
    if(event.question)addStudyText(body,'研究问题',event.question);
    if(evidence.length){
      const evidenceBox=add(body,'section','','study-card-section');
      add(evidenceBox,'h3','脱敏证据');
      for(const item of evidence){
        const row=add(evidenceBox,'div','','study-evidence');
        if(item.uid)button(row,item.evidence_id,()=>openStudyEvidence(item.uid),'link');
        else add(row,'span',item.evidence_id,'study-evidence-id');
        previewText(add(row,'div'),item.text,2);
      }
    }
    if(event.selection==='not_selected')add(body,'p','候选事件未进入本次模型调用队列','sub');
  });
  const outcomes=study.outcomes||[];
  if(outcomes.length){
    const details=get('studyOutcomes');
    details.hidden=false;
    const root=get('studyOutcomeRows');
    for(const item of outcomes){
      const row=add(root,'div','','study-outcome-row');
      const statusNames={observed:'已观察',pending:'待成熟',unavailable:'不可用'};
      const horizon=Number.isFinite(Number(item.horizon))?Number(item.horizon)+' 个交易日':'观察期';
      add(row,'strong',horizon+' · '+(statusNames[item.status]||item.status||'状态未知')+
        (item.revision?' · 修订 v'+item.revision:''));
      add(row,'span','事件 '+(item.event_id||'—')+' · 快照 '+(item.snapshot_id||'—')+
        ' · 决策 '+(item.decision_at||'—')+' · 入场 '+(item.entry_at||'—')+
        ' · 结束 '+(item.end_at||'—')+' · 观察 '+(item.observed_at||'—'));
      const percent=value=>value==null?null:Number(value)*100;
      add(row,'span','标的观察收益 '+metricValue(percent(item.asset_return),'percent')+
        ' · 基准参考 '+metricValue(percent(item.market_return),'percent')+
        ' · 差值 '+metricValue(percent(item.excess_return),'percentage_points'));
      add(row,'span','标的取价 '+metricValue(item.entry_open)+' → '+metricValue(item.exit_close)+
        ' · 复权因子 '+metricValue(item.entry_adj_factor)+' → '+metricValue(item.exit_adj_factor)+
        ' · 版本 '+(item.price_version||'—')+' / '+(item.adj_factor_version||'—'));
      if(item.market_return!=null)add(row,'span','基准指数参考价 '+
        metricValue(item.market_entry_open)+' → '+metricValue(item.market_exit_close)+
        ' · 版本 '+(item.market_version||'—'));
      if(item.reason_codes?.length)add(row,'span',item.reason_codes.join(' · '),'sub');
    }
  }
}
function openStudyEvidence(uid) {
  studyMessageFilter={uids:[uid]};
  openDrawer({preserveStudy:true});
}
function openStudyWindow(event) {
  const window=event.window||{};
  const uids=(event.evidence||[]).map(item=>item.uid).filter(Boolean);
  studyMessageFilter={start:window.start,end:window.end,uids};
  openDrawer({preserveStudy:true});
}
renderStudy(data.study);
const axes = {
  sent:['投资情绪','积极','消极'], price:['价格预期','看涨','看跌'], trade:['当前交易','买入或加仓','卖出或减仓']
};
const measures = [['S','scored','净情绪'],['E','E_n','净预期'],['B','B_n','净交易倾向']];
const checks = new Map();
const pairs = [['sent','price'],['sent','trade'],['price','trade']];
const period = get('period');
let active = 0;
function register(id,label,fn){
  checks.set(id,fn);
  get('relation').add(new Option(label,id));
}
function paired(r,a,b){return !!(r.signs[a] && r.signs[b])}
for(const [a,b] of pairs){
  const key=a+'_'+b, label=axes[a][0]+' × '+axes[b][0];
  register(key,label,r=>paired(r,a,b));
  register(key+'_diff',label+' · 反向',r=>paired(r,a,b) && r.signs[a]!==r.signs[b]);
  for(const x of [1,-1])for(const y of [1,-1]){
    register(key+x+','+y,axes[a][x>0?1:2]+' × '+axes[b][y>0?1:2],r=>r.signs[a]===x && r.signs[b]===y);
  }
}
register('triple','三项都有方向',r=>Object.keys(r.signs).length===3);
register('triple_diff','三项未完全同向',r=>checks.get('triple')(r) && new Set(Object.values(r.signs)).size>1);
function inspect(id){openDrawer({day:period.value,relation:id})}
function updateRelations(){
  const d=days.find(v=>v.day===period.value)||overall;
  for(const id of ['signals','pairs','matrix','reading'])get(id).replaceChildren();
  const detail=[
    '积极 '+d.positive+' · 消极 '+d.negative+' · 中性 '+d.neutral,
    '涨 '+d.price_up+' · 跌 '+d.price_down+' · 平 '+d.price_flat,
    '买入及加仓 '+(d.buy+d.add)+' · 卖出及减仓 '+(d.sell+d.reduce)
  ];
  measures.forEach(([key,n,name],i)=>{
    const cell=add(get('signals'),'div');
    add(cell,'span',name+' '+key);
    add(cell,'strong',fmt(d[key]),tone(d[key]));
    add(cell,'span',detail[i],'sub');
  });
  pairs.forEach(([a,b],i)=>{
    const tab=button(get('pairs'),axes[a][0]+' × '+axes[b][0]+'  '+d[a+'_'+b+'_n'],()=>{active=i;updateRelations()});
    tab.setAttribute('aria-pressed',i===active);
  });
  const [a,b]=pairs[active], key=a+'_'+b;
  const rows=messages.filter(r=>(!period.value || dateOf(r)===period.value) && checks.get(key)(r));
  const matrix=get('matrix'), narrative=get('reading');
  add(matrix,'span','单位 · 条','sub');
  for(const name of axes[b].slice(1))add(matrix,'span',name);
  for(const x of [1,-1]){
    const left=axes[a][x>0?1:2];
    add(matrix,'span',left);
    for(const y of [1,-1]){
      const id=key+x+','+y, count=rows.filter(checks.get(id)).length;
      const cell=button(matrix,count,()=>inspect(id),x===y?'aligned':'opposed');
      cell.disabled=!count;
      cell.setAttribute('aria-label',left+' × '+axes[b][y>0?1:2]+' '+count+' 条');
      cell.style.setProperty('--shade',count?0.09+0.42*count/rows.length:0.035);
    }
  }
  const n=d[key+'_n'], diff=d[key+'_diff'];
  add(narrative,'strong',n?'同向 '+(n-diff)+' 条 · 反向 '+diff+' 条':'暂无可配对发言');
  add(narrative,'div','共 '+d.total+' 条发言，'+n+' 条同时表达两个方向。','sub');
  if(n)button(narrative,'查看配对原文',()=>inspect(key),'link');
  if(diff)button(narrative,'查看反向原文',()=>inspect(key+'_diff'),'link');
  const triple=add(narrative,'div','','triple');
  add(triple,'span','三项都有方向 '+d.triple_n+' 条，完全同向 '+d.triple_same+' 条。');
  if(d.triple_n)button(triple,'查看原文',()=>inspect('triple'),'link');
  if(d.triple_diff)button(triple,'查看分歧 '+d.triple_diff+' 条',()=>inspect('triple_diff'),'link');
  for(const node of get('series').querySelectorAll('[data-date]'))node.classList.toggle('selected',node.dataset.date===period.value);
}
const timelineHead=add(get('series'),'div','','track labels');
for(const name of ['日期','净情绪 S','净预期 E','净交易倾向 B'])add(timelineHead,'span',name);
for(const d of days){
  period.add(new Option(d.day,d.day));
  const row=add(get('series'),'div','','track');
  row.dataset.date=d.day;
  button(row,dayLabel(d.day),()=>{
    period.value=d.day;updateRelations();
    get('relations').scrollIntoView({block:'start'});
  },'link');
  for(const [key,n] of measures){
    const v=d[key], cell=add(row,'div','','gauge');
    const line=add(cell,'div','','axis');
    if(v!=null){
      const bar=add(line,'i','',tone(v));
      bar.style.width=Math.abs(v)*50+'%';
      bar.style.left=(v<0?50+50*v:50)+'%';
    }
    add(cell,'b',fmt(v),tone(v));
    add(cell,'small',d[n]+' 条');
  }
}
period.onchange=updateRelations;
updateRelations();

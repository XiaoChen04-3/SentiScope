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
const dayLabel = day => days[0].day.slice(0,4)===days.at(-1).day.slice(0,4) ? day.slice(5) : day;
const title = data.name + ' · 投资情绪';
document.title = title + ' | SentiScope';
previewText(get('title'), title, 2);
for(const value of ['雪球 · '+data.code,days[0].day+' 至 '+days.at(-1).day+'（北京时间）','列表 '+data.posts+' 条 · 楼内回复 '+data.replies+' 条'])add(get('base'),'span',value);
get('market').textContent = data.market+' '+data.ts;
get('score').textContent = fmt(overall.S);
const peak = days.filter(d => d.S != null).sort((a,b) => b.S-a.S)[0];
const change = days.at(-1).delta;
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
get('scope').textContent = [messages.at(-1),messages[0]].map(r=>r.published_at.slice(0,19).replace('T',' ')).join(' 至 ') +
  '，共 '+overall.total+' 条。无法判断 '+overall.unknown+' 条，无关 '+overall.unrelated+' 条，待处理 '+overall.pending+' 条。'+
  (data.logged?'过滤、计数不符或未结束的线程共 '+data.flags+' 个。':'本地样本，无法验证完整覆盖。');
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
function openDrawer(values={}) {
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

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
function button(parent, text, handler, cls) {
  const node = add(parent,'button',text,cls);
  node.onclick = handler;
  return node;
}
const dayLabel = day => days[0].day.slice(0,4)===days.at(-1).day.slice(0,4) ? day.slice(5) : day;
const title = data.name + ' · 投资情绪';
document.title = title + ' | SentiScope';
get('title').textContent = title;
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
get('method').textContent = data.model.join('、')+' 按单一标的判断作者的投资态度、本人行为和价格预期。仅保留当前正文可定位的证据，中性与行为候选另做复核。';
function matchAction(r,val) {
  if(val==='yes')return hasAction(r);
  if(val==='trade')return isTrade(r);
  return !val || r.action===val;
}
for(const d of days)get('day').add(new Option(d.day,d.day));
for(const [field,key] of [['sent','sentiment'],['action','action']]){
  for(const value of new Set(messages.map(r=>r[key])))if(value)get(field).add(new Option(value,value));
}
let limit=20;
function openDrawer(values={}) {
  for(const id of ['day','sent','action','search'])get(id).value=values[id]||'';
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
    matchAction(r,get('action').value) &&
    (r.message_id+' '+r.text).toLowerCase().includes(term));
  get('matches').textContent='匹配 '+selected.length+' 条';
  const list=get('results');
  list.replaceChildren();
  for(const r of selected.slice(0,limit)){
    const a=add(list,'article');
    add(a,'div',r.published_at.slice(0,16).replace('T',' ')+'　'+r.message_id,'sub');
    add(a,'strong',r.sentiment+(hasAction(r)?' · '+r.action+'（'+r.action_time+'）':''));
    if(r.evidence)add(a,'p',r.evidence);
    if(r.action_quote)add(a,'p','行为证据　'+r.action_quote);
    if(r.action_flag || r.reason)add(a,'p',r.action_flag || r.reason,'sub');
    const detail=add(a,'details');
    add(detail,'summary','查看原文');
    detail.append(document.createTextNode(r.text));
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
for(const id of ['day','sent','action','search'])get(id).oninput=refresh;
get('more').onclick=()=>{limit+=20;show()};

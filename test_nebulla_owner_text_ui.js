const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('nebulla_owner_panel.html', 'utf8');
const start = source.indexOf('function renderTextAI(');
const end = source.indexOf('function renderPage(', start);
assert(start > 0 && end > start);
class Element {
  constructor(tag, cls, text) { this.tag=tag; this.cls=cls; this.text=text; this.children=[]; this.dataset={}; this.open=false; this.value=''; this.style={}; this.classList={add:()=>{},remove:()=>{}}; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
  setAttribute(name,value) { this[name]=value; }
  showModal() { this.open=true; }
  close() { this.open=false; }
  focus() {}
}
const el=(...args)=>new Element(...args);
const add=(parent,...nodes)=>{parent.append(...nodes);return parent};
const ctx={el,add,root:{querySelectorAll:()=>[]},card:(p)=>{const x=el('section');p.append(x);return x},
  metricGrid:(p,v)=>p.metrics=v,pairsTable:(p,v)=>p.pairs=v,statsTable:(p,h,v)=>{p.headers=h;p.rows=v},num:v=>v==null?'—':String(v),
  renderStats:()=>{},button:(text,fn,cls)=>Object.assign(el('button',cls,text),{onclick:fn}),run:()=>{},
  window:{scrollTo:()=>{},matchMedia:()=>({matches:true})},document:{body:el('body')},clearTimeout:()=>{},setTimeout:()=>{}};
vm.createContext(ctx);
vm.runInContext(source.slice(start,end),ctx);
const names=['SandBase GLM 5.3 Flash','SilvR DeepSeek V4 Pro','SandBase DeepSeek V4.1 Flash 1214','Vaaya DeepSeek V4 Flash','Groq 1'];
const data={text_ai:{day:'2026-12-20',models:names.map((name,i)=>({name,priority:i+1,quality_priority:5-i,model:'test',state:'configured',attempts:2,tokens:100,ok:1,errors:1,rate:50,latency:200,last:'HTTP 404',quota:'free'}))}};
data.text_ai.models.push({name:'Exa',model:'Вебпошук',kind:'external',state:'configured',attempts:3,tokens:0,ok:2,errors:1,rate:67,latency:125,monthly_attempts:15,total_attempts:27,quota:'Квота акаунта'});
names.push('Exa');
const renderPanel=()=>{const p=el('div');ctx.renderTextAI(p,data);return p};
const content=p=>p.children.find(n=>n.cls==='text-ai-section');
const render=()=>content(renderPanel()).children.find(n=>n.cls==='text-ai-list').children;
let rows=render();
assert.deepEqual(rows.map(r=>r.dataset.textModel),names);
assert(rows.every(r=>r.tag==='details'&&!r.open&&r.children[0].tag==='summary'));
assert(rows[0].children[1].pairs.some(([k,v])=>k==='Останній результат'&&v==='HTTP 404'));
assert(rows[0].children[1].pairs.some(([k,v])=>k==='Пріоритет звичайних запитів'&&v==='1'));
assert(rows[0].children[1].pairs.some(([k,v])=>k==='Пріоритет складних запитів'&&v==='5'));
assert(rows[5].children[1].pairs.some(([k,v])=>k==='Запитів за місяць'&&v==='15'));
assert(rows[5].children[1].pairs.some(([k,v])=>k==='Усього після оновлення'&&v==='27'));
assert(!rows[5].children[1].pairs.some(([k])=>k==='Токени'));
rows[0].open=true;rows[2].open=true;
ctx.root.querySelectorAll=()=>rows.filter(r=>r.open);
rows=render();
assert.deepEqual(rows.map(r=>r.open),[true,false,true,false,false,false]);
ctx.root.querySelectorAll=()=>[];
assert(render().every(r=>!r.open));
console.log('Text owner panel accordion render, ordered routes, stats and open-state restoration passed');

data.text_ai.aether_quota={day:'2026-12-21',base:1500000,carry:500000,limit:2000000,remaining:1000000,provider_daily:5000000,used:1000000,bank_remaining:1000000,carry_next:1000000,expiring:0,requests:20,month_used:2000000,month_limit:46500000,month_remaining:44500000,month_requests:40,month_reset:'2027-01-01',history:[{day:'2026-12-21',carry:500000,limit:2000000,used:1000000,carry_next:1000000}]};
const panel=el('div');ctx.renderTextAI(panel,data);
const quota=content(panel).children.find(n=>n.children?.some(c=>c.text==='AetherComputee — спільна квота'));
assert(quota.pairs.some(([k,v])=>k==='База + перенос'&&v==='1500000 + 500000'));
assert(quota.pairs.some(([k,v])=>k==='Перейде на наступний день'&&v==='1000000'));
assert(quota.children.find(n=>n.tag==='details').rows[0][0]==='2026-12-21');
console.log('AetherComputee shared quota table and carry history passed');

const trigger=panel.children.find(n=>n.cls==='provider-nav').children[0];
const dialog=panel.children.find(n=>n.tag==='dialog');
const sheet=dialog.children[0];
const options=sheet.children.find(n=>n.cls==='provider-options');
const search=sheet.children.find(n=>n.cls==='provider-search-wrap').children[1];
const select=value=>{trigger.onclick();options.children.find(n=>n.dataset.provider===value).onclick()};
assert.equal(dialog.open,false);
trigger.onclick();
assert.equal(dialog.open,true);
assert.equal(trigger['aria-expanded'],'true');
assert.deepEqual(options.children.map(o=>o.dataset.provider),['__priority','SandBase','SilvR','Vaaya','Groq','Exa']);
search.value='sil';search.oninput();
assert.deepEqual(options.children.map(o=>o.dataset.provider),['SilvR']);
search.value='missing';search.oninput();
assert.equal(options.children[0].text,'Нічого не знайдено');
search.value='';search.oninput();
options.children.find(n=>n.dataset.provider==='SandBase').onclick();
assert.equal(dialog.open,false);
assert.equal(trigger['aria-expanded'],'false');
let subset=content(panel).children.find(n=>n.cls==='text-ai-list').children;
assert.deepEqual(subset.map(r=>r.dataset.textModel),[names[0],names[2]]);
assert(!content(panel).children.some(n=>n.children?.some(c=>c.text==='AetherComputee — спільна квота')));
assert.deepEqual(render().map(r=>r.dataset.textModel),[names[0],names[2]]);
select('Exa');
subset=content(panel).children.find(n=>n.cls==='text-ai-list').children;
assert.deepEqual(subset.map(r=>r.dataset.textModel),['Exa']);
select('__priority');
assert.deepEqual(content(panel).children.find(n=>n.cls==='text-ai-list').children.map(r=>r.dataset.textModel),names);
trigger.onclick();
assert(ctx.renderTextAI.closeMenu());
assert.equal(dialog.open,false);
trigger.onclick();
dialog.onclick({target:dialog});
assert.equal(dialog.open,false);
assert(!ctx.renderTextAI.closeMenu);
console.log('Floating provider menu, search, filtering, refresh, dismissal and priority order passed');

data.text_ai.daily_quota={pools:[{provider:'Vaaya',label:'Спільна квота',limit:200000,used:1000,remaining:199000,ready:true,basis:'IST'},{provider:'Groq',label:'gpt-oss',limit:200000,used:2000,remaining:198000,ready:false,basis:'UTC'}],unknown:[{provider:'SandBase',reason:'200 запитів/добу',tokens:100,attempts:5}],inactive:[{provider:'SilvR',name:'SilvR DeepSeek',state:'test'}]};
const quotaPanel=renderPanel();
const findCard=(p,title)=>content(p).children.find(n=>n.children?.some(c=>c.text===title));
const budget=findCard(quotaPanel,'Добова квота токенів');
assert.deepEqual(Array.from(budget.metrics,x=>Array.from(x)),[['Максимум ≈','400000'],['Витрачено / резерв ≈','3000'],['Залишок ≈','397000'],['Квота готових API ≈','200000']]);
assert(findCard(quotaPanel,'API поза розрахунком').rows.some(r=>r[0].includes('SandBase')));
assert(findCard(quotaPanel,'Вимкнені / лише тест'));
const quotaTrigger=quotaPanel.children.find(n=>n.cls==='provider-nav').children[0];
quotaTrigger.onclick();
const quotaOptions=quotaPanel.children.find(n=>n.tag==='dialog').children[0].children.find(n=>n.cls==='provider-options');
quotaOptions.children.find(n=>n.dataset.provider==='Vaaya').onclick();
assert.equal(findCard(quotaPanel,'Добова квота токенів').metrics[0][1],'200000');
assert(!findCard(quotaPanel,'API поза розрахунком'));
console.log('Daily quota totals, unknown quota separation and provider filtering passed');

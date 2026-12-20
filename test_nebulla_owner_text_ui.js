const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('nebulla_owner_panel.html', 'utf8');
const start = source.indexOf('function renderTextAI(');
const end = source.indexOf('function renderPage(', start);
assert(start > 0 && end > start);
class Element {
  constructor(tag, cls, text) { this.tag=tag; this.cls=cls; this.text=text; this.children=[]; this.dataset={}; this.open=false; }
  append(...nodes) { this.children.push(...nodes); }
}
const el=(...args)=>new Element(...args);
const add=(parent,...nodes)=>{parent.append(...nodes);return parent};
const ctx={el,add,root:{querySelectorAll:()=>[]},card:(p)=>{const x=el('section');p.append(x);return x},
  metricGrid:(p,v)=>p.metrics=v,pairsTable:(p,v)=>p.pairs=v,num:v=>v==null?'—':String(v),
  renderStats:()=>{},button:(text,fn)=>({text,fn}),run:()=>{}};
vm.createContext(ctx);
vm.runInContext(source.slice(start,end),ctx);
const names=['SandBase GLM 5.3 Flash','SilvR DeepSeek V4 Pro','SandBase DeepSeek V4.1 Flash 1214','Vaaya DeepSeek V4 Flash','Groq 1'];
const data={text_ai:{day:'2026-12-20',models:names.map(name=>({name,model:'test',state:'configured',attempts:2,tokens:100,ok:1,errors:1,rate:50,latency:200,last:'HTTP 404',quota:'free'}))}};
const render=()=>{const p=el('div');ctx.renderTextAI(p,data);return p.children.find(n=>n.cls==='text-ai-list').children};
let rows=render();
assert.deepEqual(rows.map(r=>r.dataset.textModel),names);
assert(rows.every(r=>r.tag==='details'&&!r.open&&r.children[0].tag==='summary'));
assert(rows[0].children[1].pairs.some(([k,v])=>k==='Останній результат'&&v==='HTTP 404'));
rows[0].open=true;rows[2].open=true;
ctx.root.querySelectorAll=()=>rows.filter(r=>r.open);
rows=render();
assert.deepEqual(rows.map(r=>r.open),[true,false,true,false,false]);
ctx.root.querySelectorAll=()=>[];
assert(render().every(r=>!r.open));
console.log('Text owner panel accordion render, ordered routes, stats and open-state restoration passed');

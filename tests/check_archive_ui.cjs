const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
class Node {
  constructor(id) { Object.assign(this,{id,dataset:{},style:{},value:'',textContent:'',innerHTML:'',disabled:false,hidden:false,checked:true,listeners:{},classList:{toggle(){},remove(){},add(){}},previousElementSibling:{textContent:''}}); }
  addEventListener(name, fn) { this.listeners[name]=fn; }
  replaceChildren(...items) { this.items=items; }
  setAttribute(name,value) { this[name]=value; }
  removeAttribute(name) { delete this[name]; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  contains() { return false; }
  fire(name,value) { if(value!==undefined)this.value=value; return this.listeners[name]?.({target:this}); }
}
const nodes=new Map(), requests=[];
const get=id=>{if(!nodes.has(id))nodes.set(id,new Node(id));return nodes.get(id);};
const node=id=>get('oi-replay-'+id);
const context={document:{getElementById:get,addEventListener(){},activeElement:null},window:{addEventListener(){},innerWidth:1400,innerHeight:900},Option:function(text,value){this.text=text;this.value=value;},URLSearchParams,Date,Number,Math,JSON,Set,setTimeout,clearTimeout,view:'options',fmt:v=>v??'—',integer:v=>v??'—',signed:v=>v??'—',pct:v=>v??'—',compact:v=>v,escapeHTML:v=>String(v),timeLabel:v=>v??'—',api:url=>new Promise((resolve,reject)=>requests.push({url,resolve,reject}))};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../src/fo_intelligence/web/oi-range.js'),'utf8')+'\nglobalThis.replay = oiReplay;',context);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const fixture={symbol:'ARCHIVECO',expiry:'2026-12-29',session:'2026-11-20',sessions:['2026-11-20'],first_minute:100,start_minute:100,last_minute:105,end_minute:105,rows:[],totals:{strikes:1,reported_call_oi:0,reported_put_oi:10,covered_calls:1,covered_puts:1,call_range:{change:0,change_pct:0,strikes:1},put_range:{change:2,change_pct:25,strikes:1}},archive:{files:2,completeness:'expected_files_present'}};
(async()=>{
  context.replay.sync({mode:'live',selected:'TCS',expiry:'2026-12-29',authenticated:true});
  const old=requests.slice(); assert.equal(old.length,2);
  node('source').fire('change','archive');
  const inventory=requests.at(-1); assert.equal(inventory.url,'/api/recording-archive/catalog');
  old[0].resolve({symbols:['STALE'],expiries:{STALE:['2026-12-29']}});
  old[1].resolve({...fixture,symbol:'STALE'});
  inventory.resolve({sessions:[{session:'2026-11-20',files:2,completeness:'expected_files_present'},{session:'2026-11-19',files:1,completeness:'inventory_only'}]});
  await tick(); assert.equal(requests.length,3); assert.equal(node('call').textContent,'—');
  node('archive-session').fire('change','2026-11-19'); const earlier=requests.at(-1);
  node('archive-session').fire('change','2026-11-20'); const current=requests.at(-1);
  earlier.resolve({symbols:['WRONGDAY'],expiries:{WRONGDAY:['2026-12-29']}});
  current.resolve({symbols:['ARCHIVECO'],expiries:{ARCHIVECO:['2026-12-29']},archive:fixture.archive});
  await tick(); const range=requests.at(-1);
  assert.match(range.url,/source=archive/); assert.match(range.url,/session=2026-11-20/); assert.match(range.url,/symbol=ARCHIVECO/);
  range.resolve(fixture); await tick(); assert.equal(node('call').textContent,0); assert.match(node('context').textContent,/Saved archive.*ARCHIVECO/);
  const count=requests.length;
  for(let i=0;i<5;i++)context.replay.sync({mode:'live',selected:'UNRELATED',expiry:'2027-01-28',authenticated:true});
  assert.equal(requests.length,count); assert.equal(node('stock').value,'ARCHIVECO');
  node('start').fire('input','101');
  assert.equal(node('call').textContent,'—');
  assert.equal(node('overlay').disabled,true);
  node('presets').listeners.click({target:{closest:()=>({dataset:{minutes:'2'}})}});
  assert.equal(node('call').textContent,'—'); requests.at(-1).reject(new Error('Archive verification failed.'));
  await tick(); assert.equal(node('call').textContent,'—'); assert.equal(node('start').disabled,true); assert.match(node('provenance').textContent,/No working recordings/);
  console.log('PASS: source isolation, stale responses, explicit sessions, date races, true zero, no archive polling, slider clearing before debounce, safe failure clearing.');
})().catch(error=>{console.error(error);process.exitCode=1;});

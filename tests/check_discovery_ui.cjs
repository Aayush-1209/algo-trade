// Discovery UI checks use synthetic, offline payloads; no live broker access.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const nodes=new Map(),calls=[];
let now=100000;
class Clock extends Date{static now(){return now;}}
const get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',innerHTML:'',textContent:'',hidden:false,disabled:false});return nodes.get(id);};
const context={window:{},document:{getElementById:get},URLSearchParams,Date:Clock,Number,JSON};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/fo_intelligence/web/oi-discovery.js'),'utf8'),context);
const ui=context.window.OIDiscovery;
const deps={fmt:v=>String(v),integer:v=>String(v),pct:v=>`${v}%`,timeLabel:()=>'<clock>',api:(url,method='GET',body)=>new Promise((resolve,reject)=>calls.push({url,method,body,resolve,reject}))};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const reload=()=>get('oi-discovery-reload').onclick();
const session=value=>{get('oi-discovery-session').value=value;get('oi-discovery-session').onchange();};
const symbol=value=>{get('oi-discovery-symbol').value=value;get('oi-discovery-symbol').oninput();};
const row={symbol:'TESTCO',company:'Test Company',expiry:'2026-12-29',status:'provisional',previous_close:100,total_expiry_oi_units:null,observed_call_oi_raw:0,observed_put_oi_raw:0,mean_cash_turnover_inr:null,issues:['expiry_inventory_unverified_or_incomplete'],oi_unit:'unknown',levels:[{side:'CE',strike:105,raw_oi:40,reference_reasons:['global_top_oi'],distance_pct:-4.76},{side:'CE',strike:101,raw_oi:30,reference_reasons:['nearby_above'],distance_pct:-.99},{side:'PE',strike:95,raw_oi:25,reference_reasons:['global_top_oi'],distance_pct:5.26}]};
const event={symbol:'TESTCO',side:'CE',level:105,state:'rejection',price:100,confirmed_at:'2026-12-04T10:00:00+05:30',reason:'Two comparable observations',oi:0,oi_change:0,oi_change_pct:0,eligibility:'provisional',direction:'bearish',outcomes:{5:{directional_pct:0,status:'available'},15:{directional_pct:99,status:'unavailable',reason:'Missing minutes'},30:{directional_pct:.4,status:'partial',reason:'Interrupted path'}}};
const payload=(overrides={})=>({status:'recording',message:'Prepared automatically',prepared_at:'2026-12-04T09:30:00+05:30',report:{id:'report',target_session:'2026-12-04',source_session:'2026-12-03',as_of:'2026-12-04T09:29:00+05:30',counts:{eligible:0,provisional:1,excluded:0},results:[row]},monitoring:{cash_symbols:['TESTCO'],option_symbols:[],capacity_waiting:['TESTCO'],token_count:0,limit:3000,active_session:'2026-12-04',quotes:{TESTCO:{price:0,quality:'fresh',source_time:'2026-12-04T10:00:00+05:30'}}},encounters:{session:'2026-12-04',sessions:['2026-12-03','2026-12-04'],parents:[{}],events:[event],status:'observing'},...overrides});
(async()=>{
  ui.init({},deps);ui.update({now:'2026-12-04'});
  assert.equal(calls.length,0);assert.equal(get('oi-discovery-panel').hidden,true);
  ui.init({oi_discovery:true},deps);assert.equal(calls.length,0,'initialization does not start background polling');
  ui.update({rows:[]});assert.equal(calls.length,1);assert.equal(calls[0].url,'/api/oi-discovery');assert.equal(calls[0].method,'GET');
  ui.update({rows:[]});assert.equal(calls.length,1,'in-flight update is deduplicated');
  const old=calls[0];session('2026-12-03');const fresh=calls.at(-1);assert.match(fresh.url,/session=2026-12-03/);
  fresh.resolve(payload());await tick();old.resolve(payload({report:{...payload().report,results:[{...row,symbol:'STALE'}]}}));await tick();
  assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/STALE/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/Test Company/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/<strong>0<\/strong>/,'true zero cash is preserved');
  assert.match(get('oi-discovery-opportunities').innerHTML,/Observed CE 0 · PE 0 source OI/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/Full-expiry CE \+ PE total unavailable/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/Provisional · unverified/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/Nearby reference ₹101/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/₹105/);
  assert.match(get('oi-discovery-counts').innerHTML,/0 qualified · 1 provisional · 0 excluded/);
  assert.match(get('oi-discovery-counts').innerHTML,/1 cash stocks · 0 option-covered stocks · 1 waiting for capacity/);
  assert.match(get('oi-discovery-events').innerHTML,/0%/);
  assert.doesNotMatch(get('oi-discovery-events').innerHTML,/99%/,'unavailable outcomes are not presented as measured');
  assert.match(get('oi-discovery-events').innerHTML,/0.4% · partial/);
  assert.match(get('oi-discovery-panel').innerHTML,/not option P&amp;L or trade wins/);
  assert.match(get('oi-discovery-source').textContent,/active session 2026-12-04/);
  const countBefore=calls.length;now+=14999;ui.update({});assert.equal(calls.length,countBefore);
  now+=1;ui.update({});assert.equal(calls.length,countBefore+1,'automatic checks rate-limited to 15 seconds');
  calls.at(-1).resolve(payload());await tick();
  symbol('NO_MATCH');assert.equal(calls.length,countBefore+1,'stock filter is client side');assert.match(get('oi-discovery-events').innerHTML,/No events match/);
  symbol('test');assert.match(get('oi-discovery-events').innerHTML,/TESTCO/);
  session('2026-12-02');assert.equal(get('oi-discovery-events').innerHTML,'');symbol('test');assert.doesNotMatch(get('oi-discovery-events').innerHTML,/Rejection observed/,'filter cannot resurrect events from a different session');
  calls.at(-1).resolve(payload({encounters:{session:'2026-12-02',sessions:[],events:[],parents:[]}}));await tick();symbol('');
  assert.match(get('oi-discovery-events').innerHTML,/No saved encounters/);
  assert.match(get('oi-discovery-events').innerHTML,/not reconstructed/);

  // All remote strings, including evidence, timestamps, states, symbols and attributes, stay escaped.
  const bad='<img src=x onerror="evil()">';reload();
  calls.at(-1).resolve(payload({report:{...payload().report,results:[{...row,symbol:bad,company:bad,expiry:bad,issues:[bad],levels:[{side:'CE',strike:100,raw_oi:1,reference_reasons:[bad],distance_pct:0}]}]},encounters:{session:bad,sessions:[bad],events:[{...event,symbol:bad,side:bad,state:bad,reason:bad,direction:bad,outcomes:{5:{status:'unavailable',reason:bad}}}]}}));await tick();
  for(const id of ['oi-discovery-opportunities','oi-discovery-events','oi-discovery-session'])assert.doesNotMatch(get(id).innerHTML,/<img|<clock>|onerror="evil/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/&lt;img/);assert.match(get('oi-discovery-events').innerHTML,/&lt;img/);
  assert.match(get('oi-discovery-events').innerHTML,/&lt;clock&gt;/);

  // Missing and malformed fields never become a known zero or a qualification pass.
  reload();calls.at(-1).resolve(payload({report:{results:[{symbol:'UNKNOWN',status:'unknown',previous_close:null,observed_call_oi_raw:null,observed_put_oi_raw:null,levels:[]}]},monitoring:{},encounters:{events:[{symbol:'UNKNOWN',price:null,oi:null,oi_change:null,oi_change_pct:null}]}}));await tick();
  assert.match(get('oi-discovery-opportunities').innerHTML,/Qualification unavailable/);assert.match(get('oi-discovery-opportunities').innerHTML,/Observed CE — · PE —/);assert.match(get('oi-discovery-counts').innerHTML,/— qualified/);assert.match(get('oi-discovery-events').innerHTML,/Δ — · —/);
  reload();calls.at(-1).resolve(payload({report:{...payload().report,results:[{...row,status:'eligible',total_expiry_oi_units:1000001,issues:[]}]}}));await tick();
  assert.match(get('oi-discovery-opportunities').innerHTML,/Qualified · complete/);assert.match(get('oi-discovery-opportunities').innerHTML,/Verified full-expiry CE \+ PE: 1000001 underlying units/);

  // Explicit refresh is the only POST; an older GET cannot overwrite its status.
  reload();const obsolete=calls.at(-1);get('oi-discovery-refresh').onclick();const post=calls.at(-1);
  assert.equal(post.method,'POST');assert.equal(post.url,'/api/oi-discovery/refresh');assert.equal(JSON.stringify(post.body),'{}');assert.equal(get('oi-discovery-refresh').disabled,true);
  const duringPost=calls.length;ui.update({});get('oi-discovery-refresh').onclick();assert.equal(calls.length,duringPost);
  obsolete.resolve(payload({message:'OBSOLETE RESPONSE'}));await tick();assert.doesNotMatch(get('oi-discovery-status').textContent,/OBSOLETE/);
  session('2026-12-01');const duringRefresh=calls.at(-1);post.resolve({status:'ready'});await tick();
  assert.equal(calls.at(-1).method,'GET');assert.match(calls.at(-1).url,/2026-12-01/);
  calls.at(-1).resolve(payload({message:'Fresh preparation'}));await tick();duringRefresh.resolve(payload({message:'OUTDATED PREPARATION'}));await tick();
  assert.match(get('oi-discovery-status').textContent,/Fresh preparation/);assert.equal(get('oi-discovery-refresh').disabled,false);
  assert.equal(calls.filter(c=>c.method==='POST').length,1);
  reload();calls.at(-1).reject(new Error('Not Found'));await tick();assert.match(get('oi-discovery-status').textContent,/predates this feature/);
  reload();calls.at(-1).resolve({status:'waiting_for_imports'});await tick();assert.match(get('oi-discovery-opportunities').innerHTML,/Waiting for discovery inputs/);
  reload();const disabled=calls.at(-1);ui.init({oi_discovery:false},deps);const lastStatus=get('oi-discovery-status').textContent;disabled.resolve(payload({message:'DISABLED'}));await tick();ui.update({});assert.equal(get('oi-discovery-panel').hidden,true);assert.equal(get('oi-discovery-status').textContent,lastStatus);

  ui.init({oi_discovery:true},deps);get('oi-discovery-symbol').value='';ui.update({});
  calls.at(-1).resolve(payload({encounters:{session:'2026-12-04',events:Array.from({length:205},(_,i)=>({...event,symbol:`STOCK${i}`,state:'retest'}))}}));await tick();
  assert.match(get('oi-discovery-history-status').textContent,/200 displayed of 205 returned events/);
  assert.doesNotMatch(get('oi-discovery-events').innerHTML,/STOCK0 ·/);assert.match(get('oi-discovery-events').innerHTML,/STOCK204/);assert.match(get('oi-discovery-events').innerHTML,/Retest observed/);
  console.log('OI discovery UI checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// Discovery UI checks use synthetic, offline payloads; no live broker access.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const nodes=new Map(),calls=[];
let now=100000;
class Clock extends Date{static now(){return now;}}
class Node {
  constructor(id){this.id=id;this.value='';this.textContent='';this.hidden=false;this.disabled=false;this.checked=false;this.markup='';}
  set innerHTML(value){
    this.markup=value;
    if(this.id==='oi-discovery-panel'){
      nodes.clear();nodes.set(this.id,this);
      for(const match of value.matchAll(/\bid="([^"]+)"/g))nodes.set(match[1],new Node(match[1]));
    }
  }
  get innerHTML(){return this.markup;}
}
nodes.set('oi-discovery-panel',new Node('oi-discovery-panel'));
const get=id=>nodes.get(id)||null;
const context={window:{},document:{getElementById:get},URLSearchParams,Date:Clock,Number,JSON};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/fo_intelligence/web/oi-discovery.js'),'utf8'),context);
const ui=context.window.OIDiscovery;
const deps={fmt:v=>String(v),integer:v=>String(v),pct:v=>`${v}%`,timeLabel:()=>'<clock>',api:(url,method='GET',body)=>new Promise((resolve,reject)=>calls.push({url,method,body,resolve,reject}))};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const reload=()=>get('oi-discovery-reload').onclick();
const session=value=>{get('oi-discovery-session').value=value;get('oi-discovery-session').onchange();};
const symbol=value=>{get('oi-discovery-symbol').value=value;get('oi-discovery-symbol').oninput();};
const pattern=value=>{get('oi-discovery-pattern').checked=value;get('oi-discovery-pattern').onchange();};
const row={symbol:'TESTCO',company:'Test Company',expiry:'2026-12-29',status:'provisional',previous_close:100,total_expiry_oi_units:null,observed_call_oi_raw:0,observed_put_oi_raw:0,mean_cash_turnover_inr:null,issues:['expiry_inventory_unverified_or_incomplete'],oi_unit:'unknown',levels:[{side:'CE',strike:105,raw_oi:40,reference_reasons:['global_top_oi'],distance_pct:-4.76},{side:'CE',strike:101,raw_oi:30,reference_reasons:['nearby_above'],distance_pct:-.99},{side:'PE',strike:95,raw_oi:25,reference_reasons:['global_top_oi'],distance_pct:5.26}]};
const event={symbol:'TESTCO',side:'CE',level:105,state:'rejection',price:100,confirmed_at:'2026-12-04T10:00:00+05:30',reason:'Two comparable observations',oi:0,oi_change:0,oi_change_pct:0,eligibility:'provisional',direction:'bearish',outcomes:{5:{directional_pct:0,status:'available'},15:{directional_pct:99,status:'unavailable',reason:'Missing minutes'},30:{directional_pct:.4,status:'partial',reason:'Interrupted path'}}};
const payload=(overrides={})=>({status:'recording',message:'Prepared automatically',prepared_at:'2026-12-04T09:30:00+05:30',report:{id:'report',target_session:'2026-12-04',source_session:'2026-12-03',as_of:'2026-12-04T09:29:00+05:30',counts:{eligible:0,provisional:1,excluded:0},results:[row]},monitoring:{cash_symbols:['TESTCO'],option_symbols:[],capacity_waiting:['TESTCO'],token_count:0,limit:3000,active_session:'2026-12-04',quotes:{TESTCO:{price:0,quality:'fresh',source_time:'2026-12-04T10:00:00+05:30'}}},encounters:{session:'2026-12-04',sessions:['2026-12-03','2026-12-04'],parents:[{}],events:[event],status:'observing'},...overrides});
(async()=>{
  ui.init({},deps);ui.update({now:'2026-12-04'});
  assert.equal(calls.length,0);assert.equal(get('oi-discovery-panel').hidden,true);
  ui.init({oi_discovery:true},deps);assert.equal(calls.length,0,'initialization does not start background polling');
  for(const id of ['oi-discovery-monitoring','oi-discovery-refresh-status','oi-discovery-pattern'])assert.ok(get(id),`${id} must exist in actual rendered markup`);
  assert.match(get('oi-discovery-panel').innerHTML,/type="checkbox">My OI-rejection pattern/);
  ui.update({rows:[]});assert.equal(calls.length,1);assert.equal(calls[0].url,'/api/oi-discovery');assert.equal(calls[0].method,'GET');
  ui.update({rows:[]});assert.equal(calls.length,1,'in-flight update is deduplicated');
  const old=calls[0];session('2026-12-04');const fresh=calls.at(-1);assert.match(fresh.url,/session=2026-12-04/);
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
  assert.match(get('oi-discovery-counts').innerHTML,/1 cash stocks · 0 stocks with option-reference subscriptions · 1 waiting for capacity/);
  assert.match(get('oi-discovery-events').innerHTML,/0%/);
  assert.doesNotMatch(get('oi-discovery-events').innerHTML,/99%/,'unavailable outcomes are not presented as measured');
  assert.match(get('oi-discovery-events').innerHTML,/0.4% · partial/);
  assert.match(get('oi-discovery-panel').innerHTML,/not option P&amp;L or trade wins/);
  assert.match(get('oi-discovery-source').textContent,/active session 2026-12-04/);
  const countBefore=calls.length;now+=14999;ui.update({});assert.equal(calls.length,countBefore);
  const stableStatus=get('oi-discovery-status').textContent;
  now+=1;ui.update({});assert.equal(calls.length,countBefore+1,'automatic checks rate-limited to 15 seconds');
  assert.equal(get('oi-discovery-status').textContent,stableStatus,'background polling preserves the useful preparation status');
  assert.match(get('oi-discovery-refresh-status').textContent,/Checking/);
  calls.at(-1).resolve(payload());await tick();
  assert.equal(get('oi-discovery-refresh-status').textContent,'');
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

  // Current quotes never leak into historical, stale, demo or mismatched reports.
  ui.init({oi_discovery:true},deps);ui.update({now:'2026-12-04T10:05:00+05:30',discovery_rows:[{symbol:'TESTCO',equity:{price:12345,quality:'fresh',source_time:'2026-12-04T10:04:00+05:30'}}]});
  calls.at(-1).resolve(payload());await tick();assert.match(get('oi-discovery-opportunities').innerHTML,/<strong>12345<\/strong>/);
  session('2026-12-03');calls.at(-1).resolve(payload());await tick();assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/12345/);assert.match(get('oi-discovery-opportunities').innerHTML,/Live cash hidden/);
  session('');calls.at(-1).resolve(payload({stale:true}));await tick();assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/12345/);
  reload();calls.at(-1).resolve(payload({mode:'demo'}));await tick();assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/12345/);
  reload();calls.at(-1).resolve(payload());await tick();ui.update({now:'2026-12-05T10:00:00+05:30'});assert.match(get('oi-discovery-opportunities').innerHTML,/Live cash hidden/);
  ui.update({now:'2026-12-04T10:05:00+05:30',rows:[{symbol:'TESTCO',equity:{price:88888,source_time:'2026-12-03T10:00:00+05:30'}}]});assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/88888/);

  // Today's prepared list is not historical when activation fails. Display the
  // failure independently of an observer that continues evaluating minutes.
  reload();calls.at(-1).resolve(payload({current_session:'2026-12-04',monitoring:{active_session:null,cash_symbols:[],option_symbols:[],observer_status:'Observing completed cash minutes',activation:{state:'failed',target_session:'2026-12-04',checked_at:'2026-12-04T10:01:00+05:30',reason:'Reference installation failed <details>'}},encounters:{session:'2026-12-04',parents:[],events:[]}}));await tick();
  assert.match(get('oi-discovery-monitoring').innerHTML,/Monitoring activation failed/);
  assert.match(get('oi-discovery-monitoring').innerHTML,/Reference installation failed &lt;details&gt;/);
  assert.match(get('oi-discovery-monitoring').innerHTML,/Observer: Observing completed cash minutes/);
  assert.match(get('oi-discovery-opportunities').innerHTML,/Current session · monitoring inactive/);
  assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/Historical report/);
  assert.match(get('oi-discovery-events').innerHTML,/monitoring is inactive/);
  assert.match(get('oi-discovery-events').innerHTML,/not evidence that no stock met/);
  const failedStatus=get('oi-discovery-status').textContent;now+=15000;ui.update({now:'2026-12-04T10:05:00+05:30'});
  assert.equal(get('oi-discovery-status').textContent,failedStatus);
  assert.match(get('oi-discovery-monitoring').innerHTML,/Monitoring activation failed/);
  calls.at(-1).resolve(payload({current_session:'2026-12-04',monitoring:{...payload().monitoring,activation:{state:'active',target_session:'2026-12-04',reason:'References installed'}}}));await tick();
  assert.match(get('oi-discovery-monitoring').innerHTML,/References active/);
  assert.doesNotMatch(get('oi-discovery-monitoring').innerHTML,/Reference installation failed/);
  reload();calls.at(-1).resolve(payload({monitoring:{...payload().monitoring,activation:{state:'session_closed',target_session:'2026-12-04',reason:'Cash session ended'}}}));await tick();
  assert.match(get('oi-discovery-monitoring').innerHTML,/Session closed · saved observations/);
  assert.doesNotMatch(get('oi-discovery-monitoring').innerHTML,/References active/);
  session('2026-12-03');calls.at(-1).resolve(payload({report:{...payload().report,target_session:'2026-12-03'},monitoring:{activation:{state:'failed',target_session:'2026-12-04',reason:'TODAY FAILURE'},observer_status:'TODAY OBSERVER'}}));await tick();
  assert.match(get('oi-discovery-monitoring').innerHTML,/Historical session/);
  assert.doesNotMatch(get('oi-discovery-monitoring').innerHTML,/TODAY FAILURE|TODAY OBSERVER/);

  // Visible controls must exist in rendered markup; 20 stocks and 10 events fit per page.
  ui.init({oi_discovery:true},deps);ui.update({});
  const rows=Array.from({length:43},(_,i)=>({...row,symbol:`POOL${String(i).padStart(2,'0')}`,status:i<3?'eligible':'provisional'}));
  const events=Array.from({length:205},(_,i)=>({...event,id:`event${i}`,symbol:`STOCK${i}`,state:i===0?'interrupted':'retest'}));
  const batch=(offset)=>payload({report:{...payload().report,results:rows},encounters:{session:'2026-12-04',events:events.slice(Math.max(0,205-offset-200),205-offset),parents:[{id:'parent1',symbol:'TESTCO',side:'CE',level:105,state:'retest',latest:event}],offset,limit:200,event_count:205,parent_count:1,has_more:offset<200,total_pages:2}});
  calls.at(-1).resolve(batch(0));await tick();
  assert.equal((get('oi-discovery-opportunities').innerHTML.match(/<tr>/g)||[]).length,21);assert.match(get('oi-discovery-pool-range').textContent,/1–20 of 43/);
  get('oi-discovery-pool-next').onclick();assert.match(get('oi-discovery-pool-range').textContent,/21–40 of 43/);assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/POOL00/);
  get('oi-discovery-pool-next').onclick();assert.match(get('oi-discovery-pool-range').textContent,/41–43 of 43/);assert.equal(get('oi-discovery-pool-next').disabled,true);
  get('oi-discovery-qualification').value='eligible';get('oi-discovery-qualification').onchange();assert.match(get('oi-discovery-pool-range').textContent,/1–3 of 3/);
  get('oi-discovery-qualification').value='all';get('oi-discovery-qualification').onchange();symbol('POOL42');assert.match(get('oi-discovery-pool-range').textContent,/1–1 of 1/);symbol('');
  assert.match(get('oi-discovery-states').innerHTML,/Retest observed/);
  assert.match(get('oi-discovery-history-status').textContent,/200 matching of 200 returned \/ 205 retained events/);
  assert.match(get('oi-discovery-event-range').textContent,/1–10 of 200/);assert.equal((get('oi-discovery-events').innerHTML.match(/<tr>/g)||[]).length,11);
  assert.doesNotMatch(get('oi-discovery-events').innerHTML,/STOCK0 ·/);assert.match(get('oi-discovery-events').innerHTML,/STOCK204/);
  const beforePaging=calls.length;
  for(let i=0;i<19;i++)get('oi-discovery-event-next').onclick();
  assert.equal(calls.length,beforePaging,'local event pages do not fetch');assert.match(get('oi-discovery-event-range').textContent,/191–200 of 200/);assert.match(get('oi-discovery-events').innerHTML,/STOCK5 ·/);
  get('oi-discovery-event-next').onclick();assert.match(calls.at(-1).url,/offset=200/);assert.equal(get('oi-discovery-event-next').disabled,true);
  calls.at(-1).resolve(batch(200));await tick();assert.match(get('oi-discovery-events').innerHTML,/STOCK0 ·/);assert.match(get('oi-discovery-event-range').textContent,/1–5 of 5/);assert.equal(get('oi-discovery-event-next').disabled,true);
  assert.match(get('oi-discovery-history-status').textContent,/batch 201–205/);
  get('oi-discovery-event-previous').onclick();assert.equal(calls.at(-1).url,'/api/oi-discovery');calls.at(-1).resolve(batch(0));await tick();assert.match(get('oi-discovery-event-range').textContent,/191–200 of 200/);

  // A filter with no matches can still reach matching events in older remote batches.
  get('oi-discovery-event-state').value='interrupted';get('oi-discovery-event-state').onchange();assert.match(get('oi-discovery-events').innerHTML,/No events match/);assert.equal(get('oi-discovery-event-next').disabled,false);
  get('oi-discovery-event-next').onclick();calls.at(-1).resolve(batch(200));await tick();assert.match(get('oi-discovery-events').innerHTML,/Observation interrupted/);
  get('oi-discovery-refresh').onclick();assert.equal(get('oi-discovery-event-previous').disabled,true);calls.at(-1).reject(new Error('Refresh failed'));await tick();assert.match(get('oi-discovery-history-status').textContent,/batch 201–205/);assert.equal(get('oi-discovery-event-previous').disabled,false);
  get('oi-discovery-event-previous').onclick();const failedPage=calls.at(-1);failedPage.reject(new Error('Offline'));await tick();assert.match(get('oi-discovery-history-status').textContent,/batch 201–205/);assert.match(get('oi-discovery-events').innerHTML,/STOCK0 ·/);assert.match(get('oi-discovery-status').textContent,/Offline/);
  get('oi-discovery-event-previous').onclick();const oldPage=calls.at(-1);session('2026-12-03');assert.doesNotMatch(calls.at(-1).url,/offset=/);calls.at(-1).resolve(payload({encounters:{session:'2026-12-03',events:[]}}));await tick();oldPage.resolve(batch(0));await tick();assert.match(get('oi-discovery-events').innerHTML,/No events match/);assert.doesNotMatch(get('oi-discovery-events').innerHTML,/STOCK204/);

  // Full-session filtering asks the server before pagination: older matches
  // must not require searching through hundreds of newer routine events.
  ui.init({oi_discovery:true},deps);ui.update({});
  const matched={...event,symbol:'OLDER_MATCH',strategy_match:{status:'observed_match',label:'Call-level rejection + OI addition',reason:'Frozen evidence <script>'}};
  calls.at(-1).resolve(payload({encounters:{events:Array(200).fill(event),event_count:900,has_more:true}}));await tick();
  pattern(true);assert.match(calls.at(-1).url,/pattern_only=true/);assert.doesNotMatch(calls.at(-1).url,/offset=/);
  calls.at(-1).resolve(payload({encounters:{events:[matched],pattern_only:true,event_count:1,total_event_count:901,has_more:false}}));await tick();
  assert.match(get('oi-discovery-events').innerHTML,/OLDER_MATCH/);
  assert.match(get('oi-discovery-history-status').textContent,/1 pattern matches across 901 retained/);
  assert.match(get('oi-discovery-history-status').textContent,/whole saved session/);
  assert.match(get('oi-discovery-events').innerHTML,/Frozen evidence &lt;script&gt;/);
  assert.equal(get('oi-discovery-event-next').disabled,true);
  pattern(false);const obsoleteFilter=calls.at(-1);pattern(true);const newestFilter=calls.at(-1);
  newestFilter.resolve(payload({encounters:{events:[matched],pattern_only:true,event_count:1,total_event_count:901}}));await tick();
  obsoleteFilter.resolve(payload({encounters:{events:[{...event,symbol:'OBSOLETE'}],pattern_only:false}}));await tick();
  assert.doesNotMatch(get('oi-discovery-events').innerHTML,/OBSOLETE/);
  reload();calls.at(-1).resolve(payload({encounters:{events:[]}}));await tick();
  assert.match(get('oi-discovery-history-status').textContent,/next normal app restart/,'older running servers cannot imply full-session search');

  // Only liquid/OI-screened stocks enter the nearby view. CE/PE ranks stay
  // separate; a large combined quantity at another level cannot create a peak.
  ui.init({oi_discovery:true,oi_discovery_pattern_filter:true},deps);
  ui.update({now:'2026-12-04T10:05:00+05:30'});
  assert.match(calls.at(-1).url,/pattern_only=true/);
  const nearRow={...row,levels:[{side:'CE',strike:100,raw_oi:900000,rank:1,reference_reasons:['global_top_oi']},{side:'PE',strike:100,raw_oi:1000,rank:8,reference_reasons:[]}]};
  calls.at(-1).resolve(payload({report:{...payload().report,results:[nearRow,{...nearRow,symbol:'ILLIQUID'}]},monitoring:{...payload().monitoring,candidate_filters:{TESTCO:{status:'passed'},ILLIQUID:{status:'not_passed'}},quotes:{TESTCO:{price:99.5,quality:'fresh',source_time:'2026-12-04T10:04:50+05:30'}}}}));await tick();
  assert.match(get('oi-discovery-near').innerHTML,/Near top call OI · 1/);
  assert.match(get('oi-discovery-near').innerHTML,/Near top put OI · 0/);
  assert.match(get('oi-discovery-near').innerHTML,/0.50% below/);
  assert.doesNotMatch(get('oi-discovery-opportunities').innerHTML,/ILLIQUID/);
  console.log('OI discovery UI checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

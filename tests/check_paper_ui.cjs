// Isolated asynchronous UI harness. No browser, broker, or real data writes.
const fs=require('node:fs'), vm=require('node:vm'), path=require('node:path'), assert=require('node:assert/strict');
class Node {
  constructor(id){this.id=id;this.innerHTML='';this.textContent='';this.value='';this.dataset={};this.values={};this.children=[];this.queries={};this.elements=new Proxy({}, {get:(target,key)=>target[key]||(target[key]={value:'',disabled:false})});}
  append(child){this.children.push(child);}
  replaceChildren(...children){this.children=children;}
  prepend(child){this.children.unshift(child);}
  insertBefore(child){this.children.push(child);}
  querySelector(selector){return this.queries[selector]||(this.queries[selector]=new Node(selector));}
  querySelectorAll(){return [];}
  focus(){this.focused=true;}
  scrollIntoView(){this.scrolled=true;}
}
const nodes=new Map(), calls=[], handlers={};
const get=id=>{if(!nodes.has(id))nodes.set(id,new Node(id));return nodes.get(id);};
const escape=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const context={window:{},document:{getElementById:get,createElement:tag=>new Node(tag),querySelector:get,addEventListener:(type,fn)=>handlers[type]=fn},URLSearchParams,Date,Number,JSON,Set,Option:function(){},FormData:class{constructor(form){this.values=form.values;}[Symbol.iterator](){return Object.entries(this.values)[Symbol.iterator]();}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/fo_intelligence/web/paper-workspace.js'),'utf8'),context);
const workspace=context.window.PaperWorkspace;
const deps={api:(url,method='GET',body)=>new Promise((resolve,reject)=>calls.push({url,method,body,resolve,reject})),escape,fmt:v=>v??'—',integer:v=>v??'—',signed:v=>v??'—',pct:v=>v??'—',toast:()=>{},navigate:()=>{},rerender:()=>{}};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const clickSource=id=>handlers.click({target:{closest:selector=>selector==='[data-paper-source]'?{dataset:{paperSource:id}}:null},preventDefault(){},stopPropagation(){}});
const event={id:'a'.repeat(64),symbol:'CDSL',direction:'bullish',session:'2026-11-27',as_of:'2026-11-27T12:43:40+05:30',confirmed_at:'2026-11-27T12:43:42+05:30',state:'Observed change',window_minutes:5,rule_version:'observed-change-0.1',event:{price_change_pct:.2,oi_change:0,oi_change_pct:0,evidence:['<unsafe>']},limitations:[]};
(async()=>{
  await workspace.init({paper_journal:true},deps);
  assert.equal(workspace.eventButton({source_event_id:event.id}),'');assert.equal(calls.length,0);
  await workspace.init({paper_journal:true,paper_event_links:true},deps);
  assert.match(workspace.eventButton({source_event_id:event.id}),/Plan from saved event/);
  assert.equal(workspace.eventButton({}),'');assert.equal(workspace.eventButton({source_event_id:'bad"id'}),'');
  get('paper-source-symbol').value='CDSL';get('paper-source-filter').onsubmit({preventDefault(){}});const old=calls.at(-1);
  get('paper-source-symbol').value='TCS';get('paper-source-symbol').oninput();assert.equal(get('paper-source-results').innerHTML,'');
  get('paper-source-filter').onsubmit({preventDefault(){}});const latest=calls.at(-1);
  latest.resolve({sources:[{...event,symbol:'TCS'}]});await tick();old.resolve({sources:[event]});await tick();
  assert.match(get('paper-source-results').innerHTML,/TCS/);assert.doesNotMatch(get('paper-source-results').innerHTML,/CDSL/);
  get('.paper-sources').open=true;
  clickSource('b'.repeat(64));const oldPlan=calls.at(-1);clickSource(event.id);const newPlan=calls.at(-1);
  newPlan.resolve(event);await tick();oldPlan.resolve({...event,symbol:'WRONG'});await tick();
  assert.match(get('paper-detail').innerHTML,/Saved discovery · CDSL/);assert.doesNotMatch(get('paper-detail').innerHTML,/WRONG/);
  assert.match(get('paper-detail').innerHTML,/&lt;unsafe&gt;/);assert.match(get('paper-detail').innerHTML,/option value="" selected>Choose your direction/);
  assert.equal(get('paper-create').elements.symbol.readOnly,true);
  assert.equal(get('.paper-sources').open,false);assert.equal(get('paper-detail').querySelector('h2').focused,true);assert.equal(get('paper-detail').scrolled,true);
  const pendingList=calls.at(-1);assert.equal(pendingList.url,'/api/journal');pendingList.resolve({entries:[]});await tick();
  const form=get('paper-create');form.values={symbol:'CDSL',setup:'call_resistance_rejection',bias:'bearish',side:'buy',quantity:'475',level:'1480',planned_entry:'',target_session:'',option_expiry:'',option_strike:'',option_kind:'PE',record_type:'prospective',trigger:'Rejection',invalidation:'Above level',target:'Time exit',gap_plan:'',notes:''};
  form.onsubmit({target:form,preventDefault(){}});const save=calls.at(-1);
  assert.equal(save.method,'POST');assert.equal(save.body.plan.source_event_id,event.id);assert.equal(save.body.plan.bias,'bearish');assert.equal(save.body.plan.symbol,'CDSL');assert.equal(Object.hasOwn(save.body.plan,'evidence'),false);
  const record={id:'decision',state:'planned',record_type:'prospective',created_at:event.confirmed_at,revision:0,current_plan:save.body.plan,original_plan:save.body.plan,evidence:{discovery:event,limitations:[]},events:[]};
  save.resolve(record);await tick();calls.at(-1).resolve({entries:[record]});await tick();
  const inserted=get('paper-detail').children.at(-1).innerHTML;assert.match(inserted,/Alert direction: bullish/);assert.match(inserted,/Your plan: bearish/);assert.match(inserted,/OI change 0 \(0\)/);
  clickSource(event.id);const rejected=calls.at(-1);get('paper-new').onclick();rejected.reject(new Error('Old failure'));await tick();assert.doesNotMatch(get('paper-detail').textContent,/Old failure/);
  const preview={id:'preview',target_session:'2026-12-14',signal_session:'2026-12-11',publication_state:'unpublished',
    strategy_version:'evening-oi-reversal-1',rows:[{symbol:'NEWCO',rank:1,setup:'put_bounce_watch',put_level:200}]};
  const board={lists:[preview],default_list_id:'preview',favorites:[]};
  const initial=workspace.init({watch_research:true},deps);
  calls.at(-1).resolve(board);await initial;
  const publication={state:'active',run_id:'published',target_session:preview.target_session,symbols:['OLDCO']};
  workspace.syncPublication(publication);
  const live=calls.at(-1);
  assert.equal(live.url,'/api/research/runs/published');
  workspace.syncPublication({...publication});assert.equal(calls.at(-1),live);
  live.resolve({id:'published',session:preview.signal_session,next_session:preview.target_session,strategy_version:preview.strategy_version,
    results:[{status:'selected',rank:1,symbol:'OLDCO',analysis:{setup:'call_rejection_watch',metrics:{call_oi_concentration:105}}}]});
  await tick();
  assert.equal(get('research-watch-date').value,'published');
  assert.match(get('research-watch-rows').innerHTML,/OLDCO.*105.*Call rejection/);
  assert.doesNotMatch(get('research-watch-rows').innerHTML,/NEWCO/);
  get('research-watch-date').onchange({target:{value:'preview'}});
  const reload=workspace.refreshBoard(true);calls.at(-1).resolve(board);await reload;
  assert.match(get('research-watch-feedback').textContent,/Research preview/);
  assert.match(get('research-watch-rows').innerHTML,/NEWCO.*200.*Put bounce/);
  assert.doesNotMatch(get('research-watch-rows').innerHTML,/OLDCO/);
  console.log('PASS: feature gating, saved-event selection, filter and plan races, frozen discoveries, active ranking and separate rescan preview, safe escaping.');
})().catch(error=>{console.error(error);process.exitCode=1;});

// Check feature gating, request races, zero values and escaping without live data.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const nodes=new Map(),calls=[];
const get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',innerHTML:'',textContent:'',hidden:false});return nodes.get(id);};
const context={window:{},document:{getElementById:get},URLSearchParams,Date,Number,JSON};
vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/fo_intelligence/web/level-research.js'),'utf8'),context);
const ui=context.window.LevelResearch;
const escape=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const deps={escape,fmt:v=>typeof v==='number'?String(v):'—',integer:v=>typeof v==='number'?String(v):'—',signed:v=>String(v),pct:v=>typeof v==='number'?`${v}%`:'—',api:url=>new Promise((resolve,reject)=>calls.push({url,resolve,reject}))};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const submit=()=>get('level-filters').onsubmit({preventDefault(){}});
const id='a'.repeat(64), row={id,symbol:'TESTCO',family:'oi_concentration',side:'CE',level:100,expiry:'2026-12-29',created_at:'2026-12-02T10:01:05+05:30',frozen_oi_share:.3,paired_strikes:8,expected_strikes:11,live:false,previous_capture:false,latest:{stage:'reaction',recorded_at:'2026-12-02T10:05:05+05:30',cash:{price:99.5},option:{oi:0},distance_pct:.5,oi_windows:{5:{available:true,change:0,change_pct:0,start_time:'2026-12-02T10:00:45+05:30',end_time:'2026-12-02T10:05:45+05:30',elapsed_seconds:300}}}};
const result=r=>({rows:[r],sessions:['2026-12-02'],status:'Recording',count:1,limit:200});
const click=()=>get('level-rows').onclick({target:{closest:()=>({dataset:{levelEvidence:id}})}});
(async()=>{
 ui.init({},deps);ui.update({now:'2026-12-02T10:05:00+05:30'});assert.equal(calls.length,0);assert.equal(get('level-research-panel').hidden,true);
 ui.init({level_research:true},deps);get('level-family').value='oi_concentration';ui.update({now:'2026-12-02T10:05:00+05:30'});
 const old=calls.at(-1);get('level-symbol').value='CDSL';get('level-symbol').oninput();ui.update({now:'2026-12-02T10:05:02+05:30'});assert.equal(calls.length,1);
 submit();const fresh=calls.at(-1);assert.match(fresh.url,/symbol=CDSL/);assert.match(fresh.url,/family=oi_concentration/);
 fresh.resolve(result({...row,symbol:'CDSL <unsafe>'}));await tick();old.resolve(result({...row,symbol:'WRONG'}));await tick();
 assert.match(get('level-rows').innerHTML,/CDSL &lt;unsafe&gt;/);assert.doesNotMatch(get('level-rows').innerHTML,/WRONG|<unsafe>/);assert.match(get('level-rows').innerHTML,/0%/);assert.match(get('level-rows').innerHTML,/Recorded/);
 click();const oldDetail=calls.at(-1);get('level-family').value='price_only';get('level-family').onchange();
 calls.at(-1).resolve(result({...row,family:'price_only',expiry:null}));await tick();oldDetail.resolve(result({...row,definition:{},history:[]}));await tick();assert.equal(get('level-detail').hidden,true);assert.match(get('level-rows').innerHTML,/Not used/);
 get('level-family').value='oi_concentration';submit();calls.at(-1).resolve(result(row));await tick();click();
 calls.at(-1).resolve(result({...row,definition:{version:'level-sequence-1',baseline_cash:{price:99.5},config:{zone_pct:.15,approach_pct:.05,reaction_pct:.15,confirm_minutes:2,lifetime_minutes:30}},history:[row.latest]}));await tick();
 assert.match(get('level-detail').innerHTML,/Selected OI/);assert.match(get('level-detail').innerHTML,/<td>0<\/td>/);assert.match(get('level-detail').innerHTML,/not full-expiry/);
 submit();calls.at(-1).resolve({rows:[],sessions:[],status:'Waiting',count:0,limit:200});await tick();assert.match(get('level-rows').innerHTML,/No saved sequences/);
 console.log('Level research UI checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

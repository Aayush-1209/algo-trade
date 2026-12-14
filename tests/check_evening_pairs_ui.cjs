const fs=require("node:fs"), vm=require("node:vm"), path=require("node:path"), assert=require("node:assert/strict");
const nodes=new Map();
class Element {
  constructor(value=""){this.value=value;this.textContent="";}
  addEventListener(type,fn){this[type]=fn;}
  set innerHTML(html){
    this.html=html;
    for(const m of html.matchAll(/id="(pair-[a-z]+)"/g)) nodes.set(m[1],new Element());
  }
}
nodes.set("evening-pairs",new Element());
nodes.set("pair-info",new Element());
const ctx={URLSearchParams,window:{},document:{getElementById:id=>nodes.get(id)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../src/fo_intelligence/web/evening-pairs.js"),"utf8"),ctx);
const tab=ctx.window.EveningPairs, el=id=>nodes.get("pair-"+id);
const basket={version:"v",picks:[{rank:1,symbol:"<ABC>",score:75,bias:"bearish",net_pct:0}]};
const day={signal_session:"2026-12-01",target_session:"2026-12-02",saved_at:"2026-12-01T18:31:00+05:30",
  momentum:basket,oi_reversal:basket,reason:"Awaiting target Bhavcopy"};
const summary={compounded_pct:1,mean_net_pct:1,positive_days:1,days:1,drawdown_pct:0};
(async()=>{
  tab.init({},()=>assert.fail());await tab.load();
  let urls=[], posts=[];
  tab.init({evening_pairs:true},async(url,method,body)=>{
    if(method==="POST"){posts.push(body);return {};}
    if(url.endsWith("/dates"))return {dates:["2026-11-30","2026-12-01"],missing_recordings:8};
    urls.push(url);
    const replay=url.includes("study=replay");
    return {days:[day],limit:url.includes("limit=15")?15:20,latest_limit:20,
      matched:replay?1:0,summary:replay?{momentum:summary,oi_reversal:{...summary,compounded_pct:-1}}:{}};
  });
  el("study").value="forward";el("limit").value="15";el("cost").value="0";el("rules").value="dominant";
  await tab.load();
  assert.equal(el("limit").value,"20");assert.equal(el("build").hidden,true);
  assert.match(el("days").html,/Awaiting target Bhavcopy/);
  assert.match(el("days").html,/&lt;ABC&gt;/);assert.doesNotMatch(el("days").html,/<ABC>/);
  assert.match(el("days").html,/0\.00%/);
  assert.match(el("stats").html,/No complete/);
  el("study").value="replay";el("cost").value="10";el("start").value="2026-12-01";
  await el("study").change();
  assert.equal(el("build").hidden,false);
  assert.match(el("stats").html,/-2\.00 pp/);
  assert.match(urls.at(-1),/cost_bps=10/);
  assert.match(urls.at(-1),/dominant=true/);
  el("rules").value="original";await el("rules").change();
  assert.match(urls.at(-1),/dominant=false/);
  await el("build").click();
  assert.equal(posts.length,1);assert.equal(posts[0].session,"2026-12-01");
  assert.equal(el("limit").disabled,false);
  console.log("Evening comparison controls, pending results, cost and replay passed");
})().catch(err=>{console.error(err);process.exitCode=1;});

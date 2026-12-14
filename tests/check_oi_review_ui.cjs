// Local fixtures, including incomplete paths and overlapping alerts.
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path"),assert=require("node:assert/strict");
const nodes=new Map();
class Node {
  addEventListener(type,fn){this[type]=fn;}
  constructor(id) {this.id=id;this.value="";this.hidden=false;this.textContent="";}
  set innerHTML(s) {
    this.html=s;
    if (this.id==="oi-review") for (const m of s.matchAll(/id="([^"]+)"/g)) nodes.set(m[1],new Node(m[1]));
  }
  get innerHTML(){return this.html;}
}
nodes.set("oi-review",new Node("oi-review"));
const get=id=>nodes.get("oir-"+id);
const ctx={window:{},document:{getElementById:id=>nodes.get(id)}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../src/fo_intelligence/web/oi-review.js"),"utf8"),ctx);
const review=ctx.window.OIReview;
const at="2026-12-14T10:00:00+05:30";
const point={price:99,pct:1,time:at,seconds:60,half:"first"};
const complete={status:"available",directional_pct:1,start:100,end:99,best:point,worst:point,
  start_time:at,end_time:at,seconds:300,paper:{status:"priced",gross_inr:20,identity:"NFO:X:2026-12-29:PE:100",lot:10,bid:4,ask:2}};
const event={state:"rejection",symbol:"<A>",session:"2026-12-14",side:"CE",level:100,rank:2,observed:true,
  gate:"passed",aligned:true,pattern:true,half:"first",outcomes:{5:complete,15:{status:"pending"}}};
const day={session:event.session,midpoint:at,rows:[
  {...event,half:"second",outcomes:{5:{...complete,directional_pct:-1,paper:{status:"missing_quote"}},15:{status:"partial"}}},
  event,{...event,symbol:"B",outcomes:{5:{status:"partial",directional_pct:90},15:{status:"pending"}}},
  {...event,symbol:"UNVERIFIED",gate:"unknown"},{...event,rank:4,symbol:"LOWRANK"},
  {...event,state:"touch",symbol:"C",aligned:false,pattern:false,outcomes:{5:{status:"pending"}}}]};
(async()=>{
  review.init({},()=>assert.fail());await review.load();
  assert.match(nodes.get("oi-review").html,/next normal server restart/);
  const urls=[];
  review.init({oi_review:true},async url=>{urls.push(url);return {days:[day],sessions:[day.session]};});
  for(const [key,value] of Object.entries({horizon:"5",basis:"pattern",count:"1",scope:"screened",cost:"0"}))get(key).value=value;
  await review.load();
  assert.match(get("stats").html,/1\/2 · 50.0%/);
  assert.match(get("stats").html,/₹20.00/);
  assert.match(get("note").textContent,/1 incomplete/);
  assert.match(get("detail").html,/&lt;A&gt;/);
  assert.doesNotMatch(get("detail").html,/<A>|UNVERIFIED|LOWRANK|90.00%/);
  assert.match(get("detail").html,/missing quote/);
  get("repeat").value="first";get("repeat").onchange();
  assert.match(get("stats").html,/1\/1 · 100.0%/);
  get("cost").value="25";get("cost").oninput();
  assert.match(get("stats").html,/₹-5.00/);
  get("horizon").value="15";get("horizon").onchange();
  assert.doesNotMatch(get("stats").html,/₹/);
  assert.match(get("note").textContent,/2 pending/);
  get("cost").value="-1";get("cost").oninput();
  assert.equal(get("stats").html,"");
  get("cost").value="0";get("basis").value="touch";get("horizon").value="5";get("basis").onchange();
  assert.match(get("detail").html,/C · CE/);
  get("stock").value="z";get("stock").oninput();
  assert.match(get("detail").html,/No saved events/);
  get("count").value="5";get("session").value=day.session;await get("count").onchange();
  assert.equal(urls.at(-1),"/api/oi-review?count=5&session=2026-12-14");
  const minuteDay={...day,rows:[{...event,outcomes:{5:{...complete,paper:undefined,strict_status:"unavailable"}}}]};
  review.init({oi_review:true,oi_review_minute:true},async url=>{
    urls.push(url);
    return {timing:"minute",days:[minuteDay],sessions:[day.session]};
  });
  for (const [key,value] of Object.entries({timing:"minute",scope:"screened",horizon:"5",basis:"pattern",count:"1",cost:"-1"}))get(key).value=value;
  await get("timing").onchange();
  assert.equal(urls.at(-1),"/api/oi-review?count=1&timing=minute");
  assert.match(get("note").textContent,/0 complete under strict timing · 1 additional/);
  assert.match(get("detail").html,/strict timing was unavailable/);
  assert.doesNotMatch(get("stats").html,/₹/);
  assert.equal(get("table").className,"oir-cash-only");
  assert.equal(get("cost-label").hidden,true);
  assert.match(get("stats").html,/1\/1 · 100.0%/);
  console.log("OI review filters, costs, timing, incomplete samples and escaping passed");
})().catch(err=>{console.error(err);process.exitCode=1;});

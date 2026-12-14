/* Read-only review of saved events. Never send an order or infer a missing price. */
window.OIReview = (() => {
  const el = id => document.getElementById("oir-" + id);
  const escape = value => String(value ?? "").replace(/[&<>"']/g, c =>
    ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
  const num = (value, digits=2) => Number.isFinite(value)
    ? value.toLocaleString("en-IN", {minimumFractionDigits:digits,maximumFractionDigits:digits}) : "—";
  const signed = value => Number.isFinite(value) ? (value>0?"+":"") + num(value) : "—";
  const pct = value => Number.isFinite(value) ? signed(value)+"%" : "—";
  const rupees = value => Number.isFinite(value) ? "₹"+num(value) : "—";
  const clock = value => value ? escape(String(value).slice(11,19)) : "—";
  const duration = seconds => {
    if (!Number.isFinite(seconds)) return "time unavailable";
    const s = Math.round(seconds);
    return Math.floor(s/60)+"m "+String(s%60).padStart(2,"0")+"s";
  };
  const label = code => escape(code || "unknown").replaceAll("_"," ");
  const tone = x => x>0 ? "positive" : x<0 ? "negative" : "";
  const sum = values => values.reduce((a,b)=>a+b,0);
  const mean = values => values.length ? sum(values)/values.length : null;
  const contacts = ["touch","opening_zone","retest"];
  const size = 8;
  let api, data, enabled=false, busy=false, page=0, refreshed=0;
  function init(features, request) {
    const panel = document.getElementById("oi-review");
    if (!panel) return;
    enabled = !!features?.oi_review;
    panel.hidden = false;
    if (!enabled) {
      panel.innerHTML = '<p class="panel-foot">OI reaction review will be available after the next normal server restart. Current recording can continue.</p>';
      return;
    }
    api = request;
    panel.innerHTML = `
      <div class="panel-head"><div><h2>OI reaction review</h2>
        <p>Did price fall from a call level or bounce from a put level? Compare what happened after the alert.</p></div>
        <button class="button secondary" id="oir-refresh">Refresh review</button></div>
      <div class="oir-controls">
        <label>Through session<select id="oir-session"><option value="">Latest recorded</option></select></label>
        <label>Recorded sessions<select id="oir-count"><option>1</option><option>5</option><option>20</option></select></label>
        <label ${features.oi_review_minute?"":"hidden"}>Timing<select id="oir-timing">
          <option value="strict">Strict · cash and options</option>
          <option value="minute">Recorded minutes · cash only</option>
        </select></label>
        <label>References<select id="oir-scope"><option value="screened">Screened · top 3 per side</option><option value="all">All monitored · includes unverified</option></select></label>
        <label>Stock<input type="search" id="oir-stock" maxlength="40" placeholder="All stocks" autocomplete="off"></label>
        <label>Level<select id="oir-side"><option value="">Calls &amp; puts</option><option value="CE">Calls</option><option value="PE">Puts</option></select></label>
      </div>
      <p class="oir-message" role="status" id="oir-status"></p>
      <div id="oir-results" hidden>
        <div id="oir-funnel" class="oir-funnel"></div>
        <div class="oir-controls">
          <label>Study from<select id="oir-basis">
            <option value="pattern">Reaction + rising 5m OI</option>
            <option value="aligned">All aligned reactions</option>
            <option value="flat">Reaction + flat or falling OI</option>
            <option value="touch">Contact · includes retests</option>
            <option value="near">First minute within 1%</option>
            <option value="break">Accepted breaks</option>
            <option value="other">Opposite reactions</option>
          </select></label>
          <label>Measure after<select id="oir-horizon"><option value="5">5 minutes</option><option value="15">15 minutes</option><option value="30">30 minutes</option></select></label>
          <label>Events<select id="oir-repeat"><option value="all">Every event</option><option value="first">First per stock per day</option></select></label>
          <label id="oir-cost-label">Round-trip cost · ₹ per lot<input id="oir-cost" type="number" min="0" step="0.01" value="0"></label>
        </div>
        <div class="table-scroll"><table id="oir-table" aria-label="Cash and paper results by alert time">
          <thead><tr><th>Alert time · IST</th><th>Events</th><th>Complete cash</th><th>In favour</th><th>Avg move</th>
            <th>Options priced</th><th>Profitable</th><th>Mean P&amp;L</th><th>Sum P&amp;L</th></tr></thead>
          <tbody id="oir-stats"></tbody></table></div>
        <p class="oir-message" id="oir-note"></p>
        <details class="oir-explain"><summary>How to read these results</summary>
          <p>Screened means the saved liquidity check passed with over 10 lakh combined calls and puts for one expiry and a prior-close top-three strike on that side. Earlier events without a saved screen appear only under All monitored. Near alerts start with this upgrade. Contacts and reactions can repeat, skip stages or be interrupted.</p>
          <p>Alerts use completed minutes. The direction studied is down for calls and up for puts, including failed setups. A reaction requires observed contact and two confirming closes. Half refers to the alert time. The best and worst prices are sampled observations after the first fresh post-alert cash price. Only complete paths count. The observed best move is never used as an exit.</p>
          <p>Strict timing looks for an observation after the exact target and allows 60 seconds for it to arrive. Recorded minutes compares the same starting price to the sample 5, 15 or 30 exchange minutes later. Actual seconds vary. Every intervening minute must be present on the same connection. Only strict timing provides option estimates.</p>
          <p>Paper estimates use one opposite option at the level’s strike and expiry, buying at ask and selling at bid in the sampled cash entry and exit minutes. Only aligned reactions can qualify. Quotes need matching timing and continuity. No depth, fills or extra slippage are assumed. Costs are your scenario per round trip. Missing quotes can bias results. Overlapping events are separate observations, so totals do not represent a portfolio.</p>
        </details>
        <div class="oir-pager"><strong id="oir-range"></strong><button class="button secondary" id="oir-prev">Previous</button><button class="button secondary" id="oir-next">Next</button></div>
        <div id="oir-detail"></div>
      </div>`;
    el("refresh").onclick=()=>load(true);
    for (const key of ["session","count","timing"]) el(key).onchange=()=>load(true);
    for (const key of ["scope","side","horizon","basis","repeat"]) el(key).onchange=()=>{ page=0; render(); };
    el("stock").oninput=()=>{ page=0; render(); };
    el("cost").oninput=render;
    el("prev").onclick=()=>{ page--; render(); };
    el("next").onclick=()=>{ page++; render(); };
    el("detail").addEventListener("toggle", async e=>{
      const item=e.target;
      if (!item.open || !item.dataset.event || item.dataset.busy) return;
      const output=item.querySelector("div");
      item.dataset.busy="yes";
      output.textContent="Reading the saved cash path…";
      try {
        const trail=await api("/api/oi-review/path?event="+encodeURIComponent(item.dataset.event));
        output.innerHTML=trailMarkup(trail);
      } catch {
        output.textContent="Path unavailable. Reopen to retry.";
      } finally {
        delete item.dataset.busy;
      }
    },true);
  }

  function trailMarkup(trail) {
    if (!trail?.halves?.length) return "Cash path unavailable · "+label(trail?.status);
    const value=p=>`${rupees(p.price)} · ${pct(p.pct)}<small>${clock(p.time)} · +${duration(p.seconds)}</small>`;
    const segments=trail.halves.map(part=>`<div class="oir-path">
        <div><small>${label(part.half)} half · ${part.count} samples</small>Start ${value(part.first)}</div>
        <div><small>Highest directional return</small>${value(part.best)}</div>
        <div><small>Lowest directional return</small>${value(part.worst)}</div>
        <div><small>Last observed</small>${value(part.last)}</div></div>`);
    return `<p>${label(trail.status)} · ${trail.samples} samples · continuous path from ${rupees(trail.start.price)} at ${clock(trail.start.time)} IST. All percentages and times use this same starting point. Tracking stops at a gap or reconnect.</p>`+segments.join("");
  }

  async function load(force=false) {
    if (!enabled || busy || (!force && data && Date.now()-refreshed<60000)) return;
    busy=true;
    for (const key of ["session","count","timing","refresh"]) el(key).disabled=true;
    const session=el("session").value;
    const minute=el("timing").value==="minute";
    el("status").textContent=minute?"Checking consecutive cash minutes…":"Reading recorded events and verifying any older option archives…";
    el("results").hidden=true;
    data=null;
    try {
      data=await api("/api/oi-review?count="+Number(el("count").value||1)+(session?"&session="+encodeURIComponent(session):"")+(minute?"&timing=minute":""));
      if (minute && data.timing!=="minute") throw new Error("Recorded-minute comparison needs the updated server.");
      el("session").innerHTML='<option value="">Latest recorded</option>'+data.sessions.map(s=>'<option>'+escape(s)+'</option>').join("");
      el("session").value=session;
      refreshed=Date.now();
      page=0;
      render();
    } catch (err) {
      data=null;
      el("results").hidden=true;
      el("status").textContent=err.message || "Review unavailable. Try refreshing.";
    } finally {
      busy=false;
      for (const key of ["session","count","timing","refresh"]) el(key).disabled=false;
    }
  }
  function stats(name, events, horizon, fee) {
    const complete=events.map(r=>r.outcomes[horizon]).filter(v=>v.status==="available");
    const cash=complete.map(v=>v.directional_pct);
    const paper=complete.filter(v=>v.paper?.status==="priced").map(v=>Math.round(v.paper.gross_inr*100)-fee);
    const wins=a=>a.length ? a.filter(v=>v>0).length+"/"+a.length+" · "+num(100*a.filter(v=>v>0).length/a.length,1)+"%" : "—";
    const total=paper.length ? sum(paper)/100 : null;
    return `<tr><td>${name}</td><td>${events.length}</td><td>${complete.length}/${events.length}</td>
      <td>${wins(cash)}</td><td class="${tone(mean(cash))}">${pct(mean(cash))}</td>
      <td>${paper.length}</td><td>${wins(paper)}</td><td>${rupees(paper.length ? mean(paper)/100 : null)}</td>
      <td class="${tone(total)}">${rupees(total)}</td></tr>`;
  }
  function eventLabel(row) {
    if (row.aligned) return row.side==="CE"?"Call rejection":"Put bounce";
    if (row.state==="near_level") return "Within 1%";
    if (["rejection","opening_reaction"].includes(row.state)) return row.observed?"Opposite reaction":"Unobserved contact";
    return label(row.state);
  }
  function card(r,h,fee) {
    const v=r.outcomes[h], p=v.paper, resolved=r.resolution;
    const link=r.contact ? "Contact "+rupees(r.contact.price)+" at "+clock(r.contact.time) : "";
    const trail=[r.near?"Near "+clock(r.near.time):"",link,
      Number.isFinite(r.contact_seconds)?duration(r.contact_seconds)+" to confirmation":"",
      resolved?eventLabel({...resolved,side:r.side,observed:true})+" at "+clock(resolved.confirmed):
      contacts.includes(r.state)||r.state==="near_level"?"No linked confirmation":""
    ].filter(Boolean).join(" · ");
    const point=(name,pt)=>`<div><small>${name}</small><b>${rupees(pt.price)} · ${pct(pt.pct)}</b>
      <small>${clock(pt.time)} · ${duration(pt.seconds)}${pt.half?" · "+label(pt.half)+" half":""}</small></div>`;
    const path=v.status==="available" ? `<div class="oir-path">
      <div><small>First post-alert cash</small><b>${rupees(v.start)}</b><small>${clock(v.start_time)} IST</small></div>
      ${point("Best in favour",v.best)}${point("Worst against",v.worst)}
      <div><small>${h}m cash outcome</small><b class="${tone(v.directional_pct)}">${rupees(v.end)} · ${pct(v.directional_pct)}</b>
      <small>${clock(v.end_time)} · ${duration(v.seconds)} elapsed</small></div></div>`
      : `<p>${h}m cash path · ${label(v.status)}${v.expected?" · "+num(v.samples,0)+"/"+num(v.expected,0)+" minutes":""} · excluded from results</p>`;
    const paper=p?.status==="priced" ? `<p>Paper ${escape(p.identity.split(":")[3])} · ${p.lot} × (bid ${rupees(p.bid)} at ${clock(p.exit)} − ask ${rupees(p.ask)} at ${clock(p.entry)}) · ${duration(p.seconds)}
      · ${rupees(p.gross_inr)} before costs (${pct(p.premium_pct)})${fee?" · "+rupees(p.gross_inr-fee/100)+" after assumed cost":""}</p>`
      : p?"<p>Option unpriced · "+label(p.status)+"</p>":"";
    return `<section class="oir-card"><div class="oir-title"><strong>${escape(r.symbol)} · ${escape(r.side)} ${rupees(r.level)} · #${num(r.rank,0)}</strong>
      <span>${eventLabel(r)} · ${escape(r.session)} ${clock(r.confirmed)} IST · ${label(r.half)} half</span></div>
      <p>${escape(r.expiry)} expiry · cash ${rupees(r.price)} at ${clock(r.time)} · strike OI ${num(r.oi,0)} · 5m Δ ${Number.isFinite(r.oi_change)&&r.oi_change>0?"+":""}${num(r.oi_change,0)} (${pct(r.oi_change_pct)}) · screen ${label(r.gate)} · combined OI ${num(r.combined_oi,0)}</p>
      ${trail?"<p>"+trail+"</p>":""}${path}${paper}
      ${v.strict_status?"<p>Cash minutes · strict timing was "+label(v.strict_status)+"</p>":""}
      <details data-event="${escape(r.id)}"><summary>Follow cash through the session</summary><div></div></details></section>`;
  }
  function render() {
    if (!data) return;
    const days=data.days;
    el("results").hidden=!days.length;
    if (!days.length) {
      el("status").textContent="No recorded OI sessions in this period.";
      return;
    }
    const scope=el("scope").value, basis=el("basis").value, stock=el("stock").value.trim().toUpperCase();
    const minute=data.timing==="minute";
    el("table").className=minute?"oir-cash-only":"";
    el("cost-label").hidden=minute;
    const side=el("side").value, horizon=el("horizon").value, cost=minute?0:Number(el("cost").value);
    const fee=Math.round(cost*100);
    if (!minute && (cost<0 || !Number.isSafeInteger(fee) || el("cost").validity?.badInput)) {
      el("status").textContent="Enter a non-negative round-trip cost.";
      for (const key of ["stats","detail","range","note","funnel"]) el(key).innerHTML="";
      el("next").disabled=el("prev").disabled=true;
      return;
    }
    const rows=days.flatMap(d=>d.rows).filter(r=>
      (scope==="all" || (r.gate==="passed" && r.rank>=1 && r.rank<=3)) &&
      (!side||r.side===side) && r.symbol.includes(stock));
    const missing=days.some(d=>d.quote_replay==="archive_unverified");
    const halves=[...new Set(days.map(d=>clock(d.midpoint)))].join(" / ");
    el("status").textContent=(data.mode==="demo"?"Demo · ":"")+days.length+" session(s) · "+days.at(-1).session+" to "+days[0].session+
      " · halves split at "+halves+" IST"+(missing?" · Archive verification failed. Affected option estimates are excluded.":"");
    const groups={near:r=>r.state==="near_level",touch:r=>contacts.includes(r.state),
      aligned:r=>r.aligned,pattern:r=>r.pattern,flat:r=>r.aligned&&Number.isFinite(r.oi_change_pct)&&r.oi_change_pct<=0,
      break:r=>r.state==="accepted_break",other:r=>r.observed&&!r.aligned&&["rejection","opening_reaction"].includes(r.state)};
    el("funnel").innerHTML=[["near","Near alerts"],["touch","Contacts"],["aligned","Aligned reactions"],["pattern","With OI rise"],["break","Accepted breaks"]]
      .map(([key,name])=>`<div><small>${name}</small><b>${key==="near"&&!days.some(d=>d.rows.some(groups.near))?"—":rows.filter(groups[key]).length}</b></div>`).join("");
    let chosen=rows.filter(groups[basis]);
    if (el("repeat").value==="first") {
      const first=new Map();
      for (const r of chosen) first.set(r.session+"|"+r.symbol,r);
      chosen=chosen.filter(r=>first.get(r.session+"|"+r.symbol)===r);
    }
    el("stats").innerHTML=stats("Both halves",chosen,horizon,fee)+
      stats("First half",chosen.filter(r=>r.half==="first"),horizon,fee)+
      stats("Second half",chosen.filter(r=>r.half==="second"),horizon,fee);
    const pending=chosen.filter(r=>r.outcomes[horizon].status==="pending").length;
    const excluded=chosen.filter(r=>!["pending","available"].includes(r.outcomes[horizon].status)).length;
    const extra=chosen.filter(r=>r.outcomes[horizon].strict_status==="unavailable" && r.outcomes[horizon].status==="available").length;
    const strict=chosen.filter(r=>r.outcomes[horizon].strict_status==="available").length;
    const description=minute?"Cash only · "+strict+" complete under strict timing · "+extra+" additional paths using recorded minutes. Actual seconds vary.":
      (fee?"After assumed cost of "+rupees(fee/100)+" per lot":"Before fees and slippage")+" · One-lot quote estimates only.";
    el("note").textContent=description+" · "+pending+" pending · "+excluded+" incomplete · Repeated events can overlap.";
    const last=Math.max(0,Math.ceil(chosen.length/size)-1);
    page=Math.max(0,Math.min(page,last));
    el("prev").disabled=page===0;
    el("next").disabled=page===last;
    el("range").textContent=chosen.length ? "Events "+(page*size+1)+"–"+Math.min((page+1)*size,chosen.length)+" of "+chosen.length : "No matching events";
    el("detail").innerHTML=chosen.length ? chosen.slice(page*size,(page+1)*size).map(r=>card(r,horizon,fee)).join("") :
      '<p class="oir-message">No saved events meet these filters. Try all aligned reactions or contacts. Older sessions may lack the saved screen or the new near alerts.</p>';
  }
  return {init, load};
})();

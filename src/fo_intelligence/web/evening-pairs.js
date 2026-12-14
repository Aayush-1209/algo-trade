/* Compare two independent research portfolios without publishing a list. */
window.EveningPairs = (() => {
  const el = id => document.getElementById("pair-" + id);
  const sides = ["momentum", "oi_reversal"];
  const title = side => side === "momentum" ? "Momentum" : "OI reversal";
  const escape = s => String(s ?? "").replace(/[&<>"']/g, c =>
    ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
  const amount = x => Number.isFinite(x) ? x.toLocaleString("en-IN", {minimumFractionDigits:2,maximumFractionDigits:2}) : "—";
  const rate = (x, unit="%") => Number.isFinite(x)
    ? `<span class="${x > 0 ? "positive" : x < 0 ? "negative" : ""}">${x > 0 ? "+" : ""}${amount(x)}${unit}</span>` : "—";
  let api, request=0, running=false, initial=true;
  function init(features, client) {
    if (!features?.evening_pairs) return;
    api=client;
    const panel=document.getElementById("evening-pairs");
    panel.hidden=false;
    el("info").hidden=false;
    panel.innerHTML=`<div class="panel-head chain-head">
      <div><h2>Evening strategy comparison</h2><p>Momentum and OI reversal · next session's directional stock return</p></div>
      <div class="chain-controls">
        <label>Study<select id="pair-study"><option value="forward">Forward test</option><option value="replay">Historical replay</option></select></label>
        <label>Reversal rules<select id="pair-rules"><option value="dominant">Same strike · 1.5×</option><option value="original">Original · side rank</option></select></label>
        <label>Stock limit<select id="pair-limit"><option>15</option><option>20</option></select></label>
        <label>Round-trip cost · bps<input type="number" min="0" max="1000" value="0" step="any" id="pair-cost"></label>
        <button class="button secondary" id="pair-refresh">Refresh</button>
      </div></div>
      <div class="pair-filters"><label>First evening<input type="date" id="pair-start"></label><label>Last evening<input type="date" id="pair-end"></label>
        <button class="button secondary" id="pair-clear">All dates</button>
        <button class="button primary" id="pair-build" hidden>Replay recorded dates</button>
        <span id="pair-status" role="status"></span></div>
      <div id="pair-stats"></div>
      <div id="pair-days"></div>
      <details class="panel-foot"><summary>How returns and missing dates are handled</summary>
      <p>Each list splits equal capital across its own stocks. A bullish pick follows the next cash open to close. A bearish pick uses the opposite percentage move. Cost applies once per stock. 10 bps = 0.10%. Daily returns compound over the same complete dates for both lists.</p>
      <p>Forward lists freeze before the target date. Replay uses the first imported daily files and saved closing OI. Each study keeps the first data-ready pair per date and stock limit. Empty lists, incomplete outcomes and missing recordings are excluded. The two lists can hold the same stock, even with opposite directions.</p>
      <p>The original rule ranks calls and puts separately. Same strike also requires at least 1.5× the opposite OI at that price and expiry. Recent additions rank first. Check that matched dates agree when switching rules.</p>
      <p>These are paper stock returns. Option premiums, intraday entry triggers, leverage and actual fills are outside this comparison.</p></details>`;
    for(const id of ["study","rules","limit","cost","start","end"]) el(id).addEventListener("change",load);
    el("refresh").addEventListener("click",load);
    el("clear").addEventListener("click",()=>{el("start").value=el("end").value="";return load();});
    el("build").addEventListener("click",build);
  }

  function stocks(day,side) {
    const basket=day[side];
    const rows=basket.picks.map(p=>`<tr><td>${p.rank}</td><td><strong>${escape(p.symbol)}</strong>
      <span class="symbol-sub">${escape(p.bias)}${p.side ? " · "+escape(p.side)+" "+amount(p.strike) : ""}</span>
      ${p.dominance ? `<span class="symbol-sub">${p.dominance.opposite_zero?"Opposite zero":amount(p.dominance.ratio)+"×"} · ${escape(p.dominance.trend)}</span>` : ""}</td>
      <td>${amount(p.score)}</td><td>${amount(p.next_open)}</td><td>${amount(p.next_close)}</td>
      <td>${Number.isFinite(p.net_pct) ? rate(p.net_pct) : escape(p.outcome_status).replaceAll("_"," ")}</td></tr>`).join("");
    return `<section><h3>${title(side)} · ${basket.picks.length} stocks</h3>
      <div class="table-scroll"><table><thead><tr><th>#</th><th>Stock / bias</th><th>Score</th>
      <th>Open ₹</th><th>Close ₹</th><th>Net move</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6">No qualifying picks recorded</td></tr>'}</tbody></table></div></section>`;
  }

  function render(data) {
    const summary=data.summary;
    const both=Number.isFinite(summary.momentum?.compounded_pct) && Number.isFinite(summary.oi_reversal?.compounded_pct);
    const gap=both ? summary.oi_reversal.compounded_pct-summary.momentum.compounded_pct : null;
    const description=data.matched
      ? `${data.matched} matched days · ${data.days.length-data.matched} excluded or pending`
      : "No complete matched dates yet";
    el("stats").innerHTML=`<div class="pair-cards">${sides.map(side=>{
      const s=summary[side];
      return `<div><span>${title(side)} · compounded</span><strong>${rate(s?.compounded_pct)}</strong>
        <small>${s ? "Mean day "+rate(s.mean_net_pct)+" · median "+rate(s.median_net_pct)+"<br>"+s.positive_days+"/"+s.days+" positive · drawdown "+rate(s.drawdown_pct) : "Waiting for both lists"}</small></div>`;
    }).join("")}<div><span>Reversal minus momentum</span><strong>${rate(gap," pp")}</strong>
        <small>${description}</small></div></div>`;
    if(!data.days.length) {
      el("days").innerHTML='<p class="panel-foot">'+(data.study==="forward" ?
        "No paired evenings for this filter. Run a real evening scan before the target date or check the other stock limit." :
        "Choose Replay recorded dates to test past sessions with saved closing OI.")+'</p>';
      return;
    }
    el("days").innerHTML=`<details class="pair-history" open><summary>Daily results and stock lists · ${data.days.length} evenings</summary>
      <div class="pair-scroll">${data.days.map(d=>`<details class="pair-day"><summary>
        <span>${escape(d.signal_session)} → ${escape(d.target_session)}</span>
        ${sides.map(s=>`<span>${title(s)} (${d[s].picks.length}) <b>${rate(d[s].net_pct)}</b></span>`).join("")}
        <span>${escape(d.reason)||"Gap "+rate(d.difference_pp," pp")}</span></summary>
        <div class="pair-meta">Saved ${escape(d.saved_at.slice(0,19).replace("T"," "))} IST · ${d.target_import_id ? "Target import #"+d.target_import_id : "Target file pending"} · ${escape(d.momentum.version)} / ${escape(d.oi_reversal.version)}</div>
        <div class="pair-baskets">${sides.map(s=>stocks(d,s)).join("")}</div></details>`).join("")}</div></details>`;
  }

  async function load() {
    if(!api || running) return;
    const id=++request;
    const study=el("study").value;
    el("build").hidden=study!=="replay";
    const start=el("start").value,end=el("end").value;
    const cost=Number(el("cost").value);
    const params=new URLSearchParams({study,limit:el("limit").value,cost_bps:String(cost),dominant:String(el("rules").value==="dominant")});
    if(start)params.set("start",start);
    if(end)params.set("end",end);
    el("status").textContent="Reading saved comparisons…";
    try {
      if((start && end && end<start) || !Number.isFinite(cost) || cost<0 || cost>1000)
        throw new Error("Check the date range and cost (0–1,000 bps).");
      const data=await api("/api/evening-pairs?"+params);
      if(id!==request)return;
      if(initial && study==="forward") {
        initial=false;
        if([15,20].includes(data.latest_limit) && data.latest_limit!==data.limit) {
          el("limit").value=String(data.latest_limit);
          return load();
        }
      }
      render(data);
      el("status").textContent=study==="forward" ? "Lists saved before the target date" : "Reconstructed from saved files and recordings";
    }catch(e){
      if(id!==request)return;
      el("stats").innerHTML=el("days").innerHTML="";
      el("status").textContent=e.message;
    }
  }

  async function build(){
    if(running || !api)return;
    const start=el("start").value, end=el("end").value, limit=Number(el("limit").value);
    if(start && end && end<start){el("status").textContent="Check the selected dates.";return;}
    running=true;
    ++request;
    const controls=["build","study","rules","start","end","limit","refresh","clear","cost"];
    controls.forEach(id=>el(id).disabled=true);
    let message="";
    try{
      el("status").textContent="Checking recorded sessions…";
      const available=await api("/api/evening-pairs/dates");
      const days=available.dates.filter(d=>(!start||d>=start)&&(!end||d<=end)).reverse();
      let failed=0;
      for(const [i,session] of days.entries()){
        el("status").textContent=`Replaying ${session} · ${i+1} of ${days.length}. Each completed date is saved.`;
        try{await api("/api/evening-pairs/replay","POST",{session,limit,dominant:el("rules").value==="dominant"});}catch{failed++;}
      }
      message=`${days.length-failed} dates reviewed · ${failed} failed`+
        (!start&&!end ? ` · ${available.missing_recordings} other dates without recordings` : "");
    }catch(e){message=e.message;}
    finally{
      running=false;
      controls.forEach(id=>el(id).disabled=false);
      await load();
      if(message)el("status").textContent+=" · "+message;
    }
  }
  return {init,load};
})();

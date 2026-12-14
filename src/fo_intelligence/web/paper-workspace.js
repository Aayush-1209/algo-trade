"use strict";
window.PaperWorkspace = (() => {
  let enabled=false, journalEnabled=false, linksEnabled=false, board=null, favorites=new Set(), selectedList=null;
  let deps, loading=false, lastLoad=0, entries=[], current=null, busy=false, request=0, favoriteVersion=0;
  let sourceRequest=0;
  let publication=null, activeList=null, activeRequested=false;
  // A same-day rescan can have different names, levels and ranks. Never
  // reconstruct yesterday's publication by truncating the newer preview.
  function listsForDisplay() {
    const lists=board?.lists||[];
    if(!activeList || lists.some(item=>item.id===activeList.id))return lists;
    return [activeList,...lists].sort((a,b)=>b.target_session.localeCompare(a.target_session));
  }
  function syncPublication(next) {
    if(!enabled || !board)return;
    const changed=publication?.run_id!==next?.run_id;
    if(changed){
      publication=next;
      activeList=null;
      activeRequested=false;
      if(!board.lists.some(item=>item.id===selectedList))selectedList=board.default_list_id;
      renderBoard();
    }
    if(!next?.run_id || next.state!=="active" || !next.symbols?.length || activeRequested ||
        board.lists.some(item=>item.id===next.run_id))return;
    activeRequested=true;
    deps.api("/api/research/runs/"+encodeURIComponent(next.run_id)).then(run=>{
      if(publication?.run_id!==next.run_id)return;
      const rows=run.results.filter(r=>r.status==="selected").sort((a,b)=>a.rank-b.rank);
      if(run.id!==next.run_id || run.next_session!==next.target_session ||
         rows.length!==next.symbols.length || rows.some((r,i)=>r.symbol!==next.symbols[i]))throw Error("Active list mismatch");
      activeList={id:run.id,run_id:run.id,signal_session:run.session,target_session:run.next_session,
        publication_state:"active",strategy_version:run.strategy_version,current_rules:true,
        rows:rows.map(r=>{
          const a=r.analysis, m=a.metrics;
          return {symbol:r.symbol,company:r.company_name,rank:r.rank,bias:a.bias,score:a.score,
            close:m.close,day_pct:m.day_change_pct,futures_oi:m.future_oi,oi_change:m.future_oi_change,
            oi_change_pct:m.future_oi_change_pct,pcr:m.pcr,pcr_scope:m.pcr_scope,
            call_level:m.call_oi_concentration,put_level:m.put_oi_concentration,
            reasons:a.evidence,conflicts:a.conflicts,setup:a.setup,next_day:a.next_day};
        })};
      if(selectedList===board.default_list_id && listsForDisplay()[0].id===run.id)selectedList=run.id;
      renderBoard();
    }).catch(()=>{
      if(publication?.run_id===next.run_id)deps.toast("Could not load the active ranking. Check the monitored stocks below or refresh the lists.");
    });
  }
  const e = value => deps.escape(value);
  const money = value => deps.fmt(value);
  const stamp = value => value ? new Date(value).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"})+" IST" : "—";
  const node = id => document.getElementById(id);
  function heart(symbol) {
    return enabled ? `<button type="button" class="favourite-button" data-favourite="${e(symbol)}" aria-label="Favourite ${e(symbol)}" aria-pressed="${favorites.has(symbol)}">${favorites.has(symbol)?"♥":"♡"}</button>` : "";
  }
  function sort(rows) { return enabled ? [...rows].sort((a,b)=>Number(favorites.has(b.symbol))-Number(favorites.has(a.symbol))) : rows; }
  function eventButton(event) {
    return linksEnabled && /^[a-f0-9]{64}$/.test(event?.source_event_id||"") ? `<button type="button" class="text-button paper-event-button" data-paper-source="${e(event.source_event_id)}">Plan from saved event</button>` : "";
  }
  function discovery(source,bias=null) {
    if(!source)return "";
    const event=source.event||{}, comparison=event.comparison||{};
    const reasons=Array.isArray(event.evidence)?event.evidence:[], limitations=Array.isArray(source.limitations)?source.limitations:[];
    const endpoints=event.rule_version==="option-level-1" ? `<p>${e(event.side||"Option")} ₹${money(event.strike)} · expiry ${e(event.expiry||"—")}<br>OI ${deps.integer(event.baseline_oi)} → ${deps.integer(event.end_oi)}<br>Cash ₹${money(event.baseline_spot)} → ₹${money(event.end_spot)}<br>Compared strikes ${e(event.compared_strikes??"—")} / ${e(event.expected_strikes??"—")}</p>` : `<p>${e(comparison.identity||"Same-contract futures observation")}<br>Baseline ${stamp(event.baseline_time||comparison.baseline_time)}</p>`;
    return `<section class="paper-discovery"><h3>Saved discovery · ${e(source.symbol)}</h3><p><strong>Alert direction: ${e(source.direction)}</strong>${bias?` · <strong>Your plan: ${e(bias)}</strong>`:" · Choose your own direction below."}<br>${e(source.state)} · ${e(source.window_minutes)} min · ${e(source.rule_version)}</p><p>Observed ${stamp(source.as_of)}<br>Confirmed ${stamp(source.confirmed_at)}</p>${endpoints}<p>Price change ${deps.pct(event.price_change_pct)} · OI change ${deps.signed(event.oi_change)} (${deps.pct(event.oi_change_pct)})</p>${reasons.map(text=>`<p>${e(text)}</p>`).join("")}<p>${limitations.map(e).join(" ")}</p><p class="paper-discovery-note">This is the saved alert that led to research. It does not confirm your entry condition or establish the outcome of a trade. Your plan is recorded now; linking an older alert does not backdate it.</p><details><summary>Frozen event evidence</summary><pre>${e(JSON.stringify(event,null,2))}</pre></details></section>`;
  }
  function clearSources() {
    sourceRequest++;
    node("paper-source-results").innerHTML="";
    node("paper-source-status").textContent="Filters changed. Load saved events to view matching discoveries.";
  }
  async function loadSources() {
    if(!linksEnabled)return;
    const serial=++sourceRequest, params=new URLSearchParams();
    const symbol=node("paper-source-symbol").value.trim().toUpperCase(), session=node("paper-source-session").value;
    if(symbol)params.set("symbol",symbol);if(session)params.set("session",session);
    node("paper-source-results").innerHTML="";
    node("paper-source-status").textContent="Loading saved events…";
    try{
      const result=await deps.api(`/api/journal/sources${params.size?`?${params}`:""}`);
      if(serial!==sourceRequest)return;
      const sources=result.sources||[];
      node("paper-source-status").textContent=sources.length?`${sources.length} saved events shown, newest first (up to 100). These are recorded alerts, not unconfirmed candidates.`:"No saved alerts match these filters. Unconfirmed observations are not included.";
      node("paper-source-results").innerHTML=sources.map(source=>`<article class="paper-source-card"><div><strong>${e(source.symbol)} · ${e(source.direction)}</strong><span>${e(source.state)} · ${e(source.window_minutes)} min</span><small>${stamp(source.as_of)} · ${e(source.rule_version)}</small></div><button type="button" class="button secondary" data-paper-source="${e(source.id)}">Use as discovery</button></article>`).join("");
    }catch(error){if(serial===sourceRequest)node("paper-source-status").textContent=error.message;}
  }
  async function planFromEvent(id) {
    if(!linksEnabled||busy)return;
    const serial=++request; current=null;deps.navigate("journal");
    node("paper-detail").innerHTML='<p role="status">Loading the saved discovery…</p>';
    try{
      const source=await deps.api(`/api/journal/sources/${encodeURIComponent(id)}`);
      if(serial!==request)return;
      newPlan(null,null,source);loadEntries().catch(error=>deps.toast(error.message));
    }catch(error){if(serial===request)node("paper-detail").textContent=error.message;}
  }
  async function refreshBoard(force=false) {
    if(!enabled||loading||(!force&&Date.now()-lastLoad<60000))return;
    loading=true; const savedFavoriteVersion=favoriteVersion;
    try {
      const previousDefault=listsForDisplay()[0]?.id;
      board=await deps.api("/api/watch-research"); if(savedFavoriteVersion===favoriteVersion)favorites=new Set(board.favorites||[]); lastLoad=Date.now();
      const lists=listsForDisplay();
      if(!selectedList || selectedList===previousDefault || !lists.some(item=>item.id===selectedList))selectedList=lists[0]?.id;
      renderBoard(); deps.rerender();
    } catch(error) { node("research-watch-feedback").textContent=error.message; }
    finally { loading=false; }
  }
  function renderBoard() {
    const lists=listsForDisplay(), selected=lists.find(item=>item.id===selectedList);
    const isActive=item=>item.id===publication?.run_id;
    const label=item=>isActive(item)?"Active":item.publication_state==="pending"?"Queued":item.publication_state==="active"?"Published":"Research";
    node("research-watch-date").replaceChildren(...lists.map(item=>new Option(`${item.target_session} · ${label(item)} · ${item.rows.length} stocks`,item.id)));
    node("research-watch-date").value=selectedList||"";
    node("research-watch-date").disabled=!lists.length;
    const oiWatch=selected?.strategy_version?.startsWith("evening-oi-reversal-");
    node("research-watch-oi-heading").textContent=oiWatch?"Level to watch":"Futures OI / change";
    const sameDate=selected && publication?.target_session===selected.target_session;
    const status=selected && (isActive(selected)
      ? "Active evening shortlist. The live table below also includes manual stocks and checks current liquidity."
      : sameDate ? `Research preview. The active evening list still has ${publication.symbols.length} stocks. This preview does not replace it.`
      : selected.publication_state==="pending"?"Queued for the next session.":selected.publication_state==="active"?"Previously published.":"Saved research only.");
    node("research-watch-feedback").textContent=selected
      ? `${status} Closing data ${selected.signal_session} · ${board.lists.length} saved sessions. Hearts stay saved across days. ${selected.current_rules?"":"Archived scanner rules."}`
      : "No eligible real scan is saved yet. Import completed Bhavcopies and run the evening shortlist.";
    function evidenceCell(row){
      if(!oiWatch)return `${deps.integer(row.futures_oi)}<span class="symbol-sub">Δ ${deps.signed(row.oi_change)} (${deps.pct(row.oi_change_pct)})</span>`;
      const call=row.setup==="call_rejection_watch";
      return `<strong>₹${money(call?row.call_level:row.put_level)}</strong><span class="symbol-sub">${call?"Call rejection":"Put bounce"}</span>`;
    }
    node("research-watch-rows").innerHTML=sort([...(selected?.rows||[])].sort((a,b)=>(a.rank??999)-(b.rank??999))).map(row=>`<tr><td>${heart(row.symbol)}<strong>${e(row.symbol)}</strong><span class="symbol-sub">${e(row.company)}</span><span class="symbol-sub">Original rank ${e(row.rank)}</span>${journalEnabled?`<button class="text-button" data-paper-plan="${e(row.symbol)}">Plan a paper decision</button>`:""}</td><td class="numeric">${money(row.close)}<span class="symbol-sub">${deps.pct(row.day_pct)}</span></td><td>${e(row.bias)}<span class="symbol-sub">Score ${money(row.score)}</span></td><td class="numeric">${evidenceCell(row)}</td><td class="numeric" title="${e(row.pcr_scope)}">${money(row.pcr)}</td><td class="research-watch-level">Call ₹${money(row.call_level)}<br>Put ₹${money(row.put_level)}</td><td class="research-watch-evidence">${(row.reasons||[]).map(reason=>`<div>${e(reason)}</div>`).join("")}<details><summary>Scenario & conflicts</summary>${e(row.next_day)}<br>${(row.conflicts||[]).map(e).join("<br>")}</details></td></tr>`).join("");
  }
  function field(name,label,value="",type="text",required=false) {
    return `<label>${label}<input name="${name}" type="${type}" value="${e(value??"")}" ${required?"required":""} ${type==="number"?'step="any" min="0"':""} maxlength="2000"></label>`;
  }
  function area(name,label,value="",required=false) { return `<label class="paper-wide">${label}<textarea name="${name}" maxlength="2000" ${required?"required":""}>${e(value??"")}</textarea></label>`; }
  function select(name,label,options,value,required=false) { return `<label>${label}<select name="${name}" ${required?"required":""}>${options.map(([v,t])=>`<option value="${v}" ${value===v?"selected":""}>${t}</option>`).join("")}</select></label>`; }
  function contractFields(contract,required=false) {
    const parts=(contract||"").split(":");
    return `<fieldset><legend>Option contract ${required?"":"(choose before paper entry)"}</legend>${field("option_expiry","Expiry",parts[2],"date",required)}${select("option_kind","Call or put",[["PE","Put (PE)"],["CE","Call (CE)"]],parts[3]||"PE")}${field("option_strike","Strike price · ₹",parts[4],"number",required)}</fieldset>`;
  }
  function takeContract(data,symbol) {
    if(data.option_expiry||data.option_strike){
      if(!data.option_expiry||!data.option_strike)throw new Error("Choose both option expiry and strike.");
      data.contract=`NFO:${symbol}:${data.option_expiry}:${data.option_kind}:${Number(data.option_strike)}`;
    }
    for(const key of ["option_expiry","option_kind","option_strike"])delete data[key];
  }
  function fields(plan={}) {
    return field("symbol","Stock symbol",plan.symbol,"text",true)+
      select("setup","Research setup",[["call_resistance_rejection","Call OI level → rejection"],["put_support_bounce","Put OI level → bounce"],["other","Other / undecided"]],plan.setup||"other")+
      select("bias","Your underlying direction",[["","Choose your direction"],["bearish","Bearish"],["bullish","Bullish"]],plan.bias??"",true)+
      select("side","Option position",[["buy","Buy option"],["sell","Sell option"]],plan.side||"buy")+
      field("quantity","Quantity in units (not lots)",plan.quantity,"number",true)+field("level","Underlying level · ₹",plan.level,"number")+
      contractFields(plan.contract)+field("target_session","Target session",plan.target_session,"date")+
      field("planned_entry","Planned option premium · ₹ (optional)",plan.planned_entry,"number")+
      select("record_type","Record classification",[["prospective","New plan recorded now"],["retrospective","Retrospective recollection"]],plan.record_type||"prospective")+
      area("trigger","Entry condition — what must happen first?",plan.trigger,true)+area("invalidation","Invalidation / stop — when is the idea wrong?",plan.invalidation,true)+
      area("target","Exit plan — target / time limit / quick profit rule",plan.target,true)+area("gap_plan","If price opens near / below / above the level",plan.gap_plan)+area("notes","Research notes",plan.notes);
  }
  function formPlan(form) {
    const data=Object.fromEntries(new FormData(form));
    for(const key of ["quantity","level","planned_entry"]){if(data[key]==="")delete data[key];else data[key]=Number(data[key]);}
    for(const key of ["target_session","contract"])if(!data[key])delete data[key];
    data.symbol=data.symbol.trim().toUpperCase(); takeContract(data,data.symbol); return data;
  }
  function newPlan(row=null,list=null,source=null) {
    request++; current=null; deps.navigate("journal");
    const plan=source?{symbol:source.symbol}:row?{symbol:row.symbol,bias:row.bias,target_session:list.target_session,notes:`Scanner context: ${(row.reasons||[]).join("; ")}`} : {};
    const sourceId=source?.id;
    node("paper-detail").innerHTML=`<h2>Record your plan</h2><p class="paper-plan-explainer">Define the trigger, invalidation and exit before paper entry. A large OI level alone does not establish a rejection. Paper prices are entered by you; no order is sent.</p>${discovery(source)}<form id="paper-create" class="paper-form">${fields(plan)}<div class="paper-wide paper-actions"><button class="button primary">Save plan</button></div><p id="paper-feedback" class="paper-wide" role="status"></p></form>`;
    if(source){
      node("paper-create").elements.symbol.readOnly=true;
      const catalog=document.querySelector(".paper-sources"), heading=node("paper-detail").querySelector("h2");
      if(catalog)catalog.open=false;
      if(heading){heading.tabIndex=-1;heading.focus?.({preventScroll:true});}
      node("paper-detail").scrollIntoView?.({block:"start"});
    }
    node("paper-create").onsubmit=async event=>{
      event.preventDefault(); if(busy)return;
      await mutate(event.target,async()=>{const payload=formPlan(event.target); if(list)payload.source_run_id=list.run_id;if(sourceId)payload.source_event_id=sourceId; const result=await deps.api("/api/journal","POST",{plan:payload});await loadEntries();renderEntry(result);});
    };
  }
  async function mutate(form,action) {
    busy=true; const buttons=[...form.querySelectorAll("button")]; buttons.forEach(button=>button.disabled=true);
    try{await action();}catch(error){const feedback=node("paper-feedback");if(feedback)feedback.textContent=error.message;else deps.toast(error.message);}
    finally{busy=false;buttons.forEach(button=>button.disabled=false);}
  }
  async function loadEntries() {
    if(!journalEnabled)return;
    const data=await deps.api("/api/journal");entries=data.entries||[];
    node("paper-list").innerHTML=entries.length?entries.map(item=>`<button type="button" data-paper-id="${e(item.id)}"><strong>${e(item.current_plan.symbol)} · ${e(item.state)}</strong><small>${e(item.record_type)} · ${stamp(item.created_at)}</small><small>${e(item.current_plan.bias)} · ${e(item.current_plan.setup.replaceAll("_"," "))}</small></button>`).join(""):"<p>No paper plans saved yet.</p>";
  }
  function showFields(value) { return `<dl class="paper-fields">${Object.entries(value||{}).map(([key,v])=>`<dt>${e(key.replaceAll("_"," "))}</dt><dd>${e(typeof v==="object"?JSON.stringify(v):v??"—")}</dd>`).join("")}</dl>`; }
  function evidence(value) {
    if(!value)return '<p class="paper-evidence">No quote evidence was available.</p>';
    const q=value.contract?.quote;
    return `<div class="paper-evidence"><strong>Quote context captured ${stamp(value.captured_at)}</strong><p>${(value.limitations||[]).map(e).join(" ")}</p><p>${e(value.contract?.identity||"No exact contract quote")} · ${e(q?.quality||"unavailable")}<br>Bid ₹${money(q?.bid)} · Ask ₹${money(q?.ask)} · Spread ₹${money(q?.spread)}<br>Exchange ${stamp(q?.exchange_time)} · Received ${stamp(q?.received_at)}</p></div>`;
  }
  function renderEntry(item) {
    current=item; const plan=item.current_plan;
    const editable=item.state==="planned"||item.state==="open";
    const kind=item.state==="planned"?"entry":item.state==="open"?"exit":null;
    node("paper-detail").innerHTML=`<h2>${e(plan.symbol)} · ${e(item.state)}</h2><p class="paper-status">${e(item.record_type)} · saved ${stamp(item.created_at)} · revision ${item.revision}. All prices below are manual paper assumptions.</p>${item.pnl?`<div class="paper-summary"><div><span>Gross paper result</span><strong>₹${money(item.pnl.gross)}</strong></div><div><span>Entered total costs</span><strong>₹${money(item.pnl.costs)}</strong></div><div><span>After entered costs</span><strong>₹${money(item.pnl.net)}</strong></div></div>`:""}${showFields(plan)}${evidence(item.events.at(-1)?.evidence||item.evidence)}${kind?`<form id="paper-action" class="paper-form"><h3 class="paper-wide">Record paper ${kind}</h3>${field("price",`Paper ${kind} premium · ₹`,"","number",true)}${field("costs","Total costs for this action · ₹",0,"number",true)}${kind==="entry"&&!plan.contract?contractFields(null,true):""}${kind==="exit"?select("adherence","Did you follow the plan?",[["unspecified","Not assessed"],["followed","Followed"],["deviated","Deviated"]],"unspecified"):""}${area("note",kind==="exit"?"Exit reason / discipline notes":"Entry confirmation notes")}<button class="button primary">Save paper ${kind}</button></form>`:""}<div class="paper-edit-toolbar">${editable?'<button class="button secondary" id="paper-amend">Amend plan with reason</button>':""}${item.state==="planned"?'<button class="button secondary" id="paper-cancel">Cancel unentered plan</button>':""}</div><form id="paper-note" class="paper-form">${area("note","Add a review note","",true)}<button class="button secondary">Save note</button></form><p id="paper-feedback" role="status"></p><div class="paper-history"><h3>Original plan & audit history</h3><details><summary>Original plan · ${stamp(item.created_at)}</summary>${showFields(item.original_plan)}${evidence(item.evidence)}</details>${item.events.map(event=>`<details><summary>${event.revision} · ${e(event.kind)} · ${stamp(event.at)}</summary>${showFields(event.details)}${evidence(event.evidence)}</details>`).join("")}</div>`;
    if(item.evidence?.discovery){const panel=document.createElement("div");panel.innerHTML=discovery(item.evidence.discovery,plan.bias);node("paper-detail").insertBefore(panel,node("paper-detail").querySelector(".paper-fields"));}
    async function save(eventKind,details,form){await mutate(form,async()=>{const updated=await deps.api(`/api/journal/${item.id}/events`,"POST",{kind:eventKind,details,expected_revision:item.revision});await loadEntries();renderEntry(updated);});}
    if(kind)node("paper-action").onsubmit=event=>{event.preventDefault();if(busy)return;const details=Object.fromEntries(new FormData(event.target));try{if(kind==="entry"&&!plan.contract)takeContract(details,plan.symbol);}catch(error){node("paper-feedback").textContent=error.message;return;}details.price=Number(details.price);details.costs=Number(details.costs);save(kind,details,event.target);};
    node("paper-note").onsubmit=event=>{event.preventDefault();if(!busy)save("note",{note:new FormData(event.target).get("note")},event.target);};
    if(node("paper-cancel"))node("paper-cancel").onclick=()=>{const note=prompt("Why is this unentered plan being cancelled?");if(note&&!busy)save("cancel",{note},node("paper-note"));};
    if(node("paper-amend"))node("paper-amend").onclick=()=>amend(item);
  }
  function amend(item) {
    const plan=item.current_plan;
    node("paper-detail").innerHTML=`<h2>Amend ${e(plan.symbol)} plan</h2><p>The original remains in the audit history. Position identity cannot change once entered.</p><form id="paper-amend-form" class="paper-form">${fields(plan)}${area("reason","Reason for amendment","",true)}<button class="button primary">Save amendment</button><button type="button" class="button secondary" id="paper-abandon">Back</button><p class="paper-wide" id="paper-feedback" role="status"></p></form>`;
    const form=node("paper-amend-form");
    const protectedKeys=["symbol","record_type",...(item.state==="open"?["contract","side","quantity","target_session"]:[])];
    const protectedControls=protectedKeys.flatMap(key=>key==="contract"?["option_expiry","option_kind","option_strike"]:[key]);
    for(const key of protectedControls)form.elements[key].disabled=true;
    node("paper-abandon").onclick=()=>renderEntry(item);
    form.onsubmit=async event=>{event.preventDefault();if(busy)return;const reason=form.elements.reason.value;
      // Include disabled identity fields only for local comparison, never send them as changes.
      for(const key of protectedControls)form.elements[key].disabled=false;
      let next; try{next=formPlan(form);}catch(error){node("paper-feedback").textContent=error.message;return;}finally{for(const key of protectedControls)form.elements[key].disabled=true;}
      delete next.reason;const changes={};
      for(const [key,value] of Object.entries(next))if(!protectedKeys.includes(key)&&value!==plan[key])changes[key]=value;
      for(const key of ["contract","level","planned_entry","target_session"])if(!protectedKeys.includes(key)&&plan[key]!=null&&!Object.hasOwn(next,key))changes[key]=key==="target_session"?"":null;
      await mutate(form,async()=>{const updated=await deps.api(`/api/journal/${item.id}/events`,"POST",{kind:"amend",details:{changes,reason},expected_revision:item.revision});await loadEntries();renderEntry(updated);});
    };
  }
  async function init(features,dependencies) {
    deps=dependencies; enabled=!!features?.watch_research;journalEnabled=!!features?.paper_journal;linksEnabled=journalEnabled&&!!features?.paper_event_links;
    if(!enabled&&!journalEnabled)return;
    if(enabled){const panel=document.createElement("article");panel.className="panel research-watch";panel.innerHTML=`<div class="panel-head"><div><h2>Saved research watchlists</h2><p>Review closing evidence, heart your favourites, then write a plan.</p></div><div class="research-watch-controls"><label>Target trading session<select id="research-watch-date"></select></label><button id="research-watch-refresh" class="button secondary">Refresh lists</button></div></div><p id="research-watch-feedback" class="research-watch-note" role="status"></p><div class="table-scroll"><table><thead><tr><th>Favourite / stock</th><th>Closing price · ₹</th><th>Bias</th><th id="research-watch-oi-heading">Futures OI / change</th><th>PCR</th><th>OI concentrations</th><th>Why selected</th></tr></thead><tbody id="research-watch-rows"></tbody></table></div>`;node("view-overview").prepend(panel);
      node("research-watch-date").onchange=event=>{selectedList=event.target.value;renderBoard();};
      node("research-watch-refresh").onclick=()=>{if(!activeList)activeRequested=false;return refreshBoard(true);};
    }
    if(journalEnabled){const nav=document.createElement("button");nav.className="nav-item";nav.dataset.view="journal";nav.innerHTML='<span class="nav-icon">✎</span><span>Paper decisions</span>';document.querySelector('nav[aria-label="Main navigation"]').insertBefore(nav,document.querySelector(".secondary-label"));nav.onclick=()=>{deps.navigate("journal");loadEntries().catch(error=>deps.toast(error.message));};
      const section=document.createElement("section");section.id="view-journal";section.className="view hidden";section.innerHTML='<div class="notice">Manual paper decisions · prices and costs are your assumptions. Quote evidence is saved when available. No broker order is sent.</div><div class="paper-actions"><button class="button primary" id="paper-new">New plan</button><button class="button secondary" id="paper-refresh">Refresh decisions</button></div><div class="paper-layout"><article class="panel paper-list" id="paper-list"></article><article class="panel paper-content" id="paper-detail"><h2>Your decision record</h2><p>Create a plan or open a saved decision. Each entry, exit and amendment keeps its timestamp.</p></article></div>';document.querySelector("main").append(section);
      node("paper-new").onclick=()=>{if(!busy)newPlan();};node("paper-refresh").onclick=async()=>{try{await loadEntries();if(current)renderEntry(await deps.api(`/api/journal/${current.id}`));}catch(error){deps.toast(error.message);}};
    }
    if(linksEnabled){const panel=document.createElement("details");panel.className="panel paper-sources";panel.innerHTML='<summary>Saved discoveries — link an alert to your own plan</summary><p>Filter saved What changed alerts by stock and date. Loading this list does not start monitoring or change detector rules.</p><form id="paper-source-filter" class="paper-source-filters"><label>Stock (optional)<input id="paper-source-symbol" maxlength="30" placeholder="e.g. CDSL" autocomplete="off"></label><label>Session (optional)<input id="paper-source-session" type="date"></label><button class="button secondary">Load saved events</button></form><p id="paper-source-status" role="status">Load saved events when you want to review a discovery.</p><div id="paper-source-results"></div>';node("view-journal").insertBefore(panel,node("view-journal").querySelector(".paper-layout"));
      node("paper-source-filter").onsubmit=event=>{event.preventDefault();loadSources();};
      node("paper-source-symbol").oninput=clearSources;node("paper-source-session").onchange=clearSources;
    }
    document.addEventListener("click",async event=>{
      const favorite=event.target.closest("[data-favourite]"), plan=event.target.closest("[data-paper-plan]"), decision=event.target.closest("[data-paper-id]");
      const source=event.target.closest("[data-paper-source]");
      if(source&&linksEnabled){event.preventDefault();event.stopPropagation();planFromEvent(source.dataset.paperSource);return;}
      if(favorite&&enabled){event.stopPropagation();favoriteVersion++;favorite.disabled=true;try{const result=await deps.api(`/api/favourites/${encodeURIComponent(favorite.dataset.favourite)}`,"PUT",{enabled:!favorites.has(favorite.dataset.favourite)});favoriteVersion++;favorites=new Set(result.favorites);renderBoard();deps.rerender();}catch(error){deps.toast(error.message);}finally{favorite.disabled=false;}}
      if(plan&&journalEnabled&&!busy){const list=listsForDisplay().find(item=>item.id===selectedList);newPlan(list.rows.find(row=>row.symbol===plan.dataset.paperPlan),list);loadEntries().catch(error=>deps.toast(error.message));}
      if(decision&&journalEnabled&&!busy){const serial=++request;try{const item=await deps.api(`/api/journal/${decision.dataset.paperId}`);if(serial===request)renderEntry(item);}catch(error){deps.toast(error.message);}}
    });
    await refreshBoard(true);
  }
  return {init,heart,sort,refreshBoard,syncPublication,eventButton};
})();

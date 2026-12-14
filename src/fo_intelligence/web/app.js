"use strict";
const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const numeric = value => value != null && value !== "" && Number.isFinite(Number(value));
const fmt = (value, digits=2) => !numeric(value) ? "—" : Number(value).toLocaleString("en-IN", {maximumFractionDigits:digits, minimumFractionDigits:digits});
const integer = value => fmt(value, 0);
const signed = value => !numeric(value) ? "—" : `${value > 0 ? "+" : ""}${integer(value)}`;
const pct = value => !numeric(value) ? "—" : `${value > 0 ? "+" : ""}${fmt(value)}%`;
const tone = value => !numeric(value) || Number(value) === 0 ? "neutral" : value > 0 ? "positive" : "negative";
const timeLabel = stamp => stamp && Number.isFinite(new Date(stamp).getTime()) ? new Date(stamp).toLocaleTimeString("en-IN", {timeZone:"Asia/Kolkata",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false}) : "—";
const compact = value => !numeric(value) ? "—" : Math.abs(value) >= 1e7 ? `${fmt(value/1e7,1)}Cr` : Math.abs(value) >= 1e5 ? `${fmt(value/1e5,1)}L` : Math.abs(value) >= 1e3 ? `${fmt(value/1e3,1)}k` : integer(value);
const strings = value => Array.isArray(value) ? value.map(item => typeof item === "string" ? item : item?.text || item?.reason || item?.detail || "").filter(Boolean) : typeof value === "string" ? [value] : [];
let csrf="", state=null, view="overview", toastTimer, searchTimer, researchRun=null, researchStatus=null, researchRequest=0, historyRequest=0;
let savingSchedule=false;

async function api(path, method="GET", body) {
  const response = await fetch(path, {method, credentials:"same-origin", cache:"no-store", headers:method === "GET" ? {} : {"Content-Type":"application/json", "X-CSRF-Token":csrf}, body:body === undefined ? undefined : JSON.stringify(body)});
  let result;
  try { result = await response.json(); } catch { throw new Error("The local server returned an unreadable response."); }
  if(!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check the selected values and try again.");
  return result;
}
function setHTML(id, html) { const node=$(id); if(node._renderedHTML !== html) { node.innerHTML=html; node._renderedHTML=html; } }
function toast(message) { $("toast").textContent=message; $("toast").classList.remove("hidden"); clearTimeout(toastTimer); toastTimer=setTimeout(()=>$("toast").classList.add("hidden"),6500); }
function line(label,value,className="") { return `<div class="stat-line"><span>${escapeHTML(label)}</span><span class="${className}">${escapeHTML(value)}</span></div>`; }
function updateSelect(element, values, selected) {
  const signature=values.join("|");
  if(element.dataset.signature!==signature) { element.replaceChildren(...values.map(value=>new Option(value,value))); element.dataset.signature=signature; }
  element.value=values.includes(selected)?selected:(values[0]||""); element.disabled=!values.length;
}
function navigate(next) {
  const copy={overview:["Today's watchlist","Follow your candidates and understand what is changing."],research:["Evening shortlist","See why each real stock qualifies, and prepare the next trading session."],options:["Stock & OI evidence","Read price, positioning and changes with their exact comparison period."],forward:["Forward record","Review OI reactions and follow published evening selections."],health:["Data health","Inspect coverage, storage and the reason a value is unavailable."],setup:["Connection setup","Credentials stay in your local project. Login happens with Zerodha."]};
  copy.journal=["Paper decisions","Plan, record and review your manual paper decisions."];
  if(!copy[next]) return;
  view=next; document.querySelectorAll(".view").forEach(el=>el.classList.toggle("hidden",el.id!==`view-${next}`));
  document.querySelectorAll(".nav-item").forEach(el=>{el.classList.toggle("active",el.dataset.view===next);el.setAttribute("aria-current",el.dataset.view===next?"page":"false");});
  $("page-title").textContent=copy[next][0]; $("page-subtitle").textContent=copy[next][1];
  $("workspace-metrics").classList.toggle("hidden",next!=="overview"); $("mode-banner").classList.toggle("hidden",next==="research");
  if(state) renderActive(state);
  if(next==="research") {
    loadResearch().catch(error=>toast(error.message));
    loadBacktests().catch(error=>$("bt-feedback").textContent=error.message);
  }
  if(next==="forward") { loadForward(); window.EveningPairs?.load(); window.OIReview?.load(); }
  if(next==="options" && state?.selected) loadHistory();
}
function connectionChange(q) {
  if(!q) return {available:false,reason:"Waiting for observations"};
  return {available:q.quality==="fresh",price_change_pct:q.price_change_pct??q.session_price_pct,oi_change:q.oi_change??q.session_oi_change,oi_change_pct:q.oi_change_pct??q.session_oi_pct,baseline_time:q.baseline_time,baseline_type:q.baseline_type||"since connection",reason:q.baseline_reason||q.reason||""};
}
function quoteTiming(q) {
  if (!q) return "Waiting for the first quote";
  const received = numeric(q.message_age) ? `${fmt(q.message_age,1)}s ago` : "unavailable";
  let exchange = "unavailable";
  if (numeric(q.source_age)) {
    exchange = q.source_age < 0 ? `${fmt(-q.source_age,1)}s ahead` : `${fmt(q.source_age,1)}s ago`;
  }
  return `Exchange time ${exchange} · received ${received}`;
}
function pairQuality(q, f) {
  const cash = q?.quality || "waiting", future = f?.quality || "waiting";
  return cash === future ? cash : `Cash ${cash} · Futures ${future}`;
}
function comparison(row) {
  const window=$("watch-window").value;
  if(window==="connection") return connectionChange(row.future);
  return row.windows?.[window] || {available:false,reason:`${window}-minute comparison unavailable or still warming up`};
}
function comparisonReason(c) { return c.reason||c.unavailable_reason||strings(c.reasons).join("; ")||"Comparable history unavailable"; }
function activity(c) {
  if(c.available===false || !numeric(c.price_change_pct) || !numeric(c.oi_change_pct)) return "Unavailable";
  if(Math.abs(c.price_change_pct)<.15 || Math.abs(c.oi_change_pct)<.5) return "Small / mixed change";
  return c.price_change_pct>0 ? (c.oi_change_pct>0?"Price ↑ · OI ↑":"Price ↑ · OI ↓") : (c.oi_change_pct>0?"Price ↓ · OI ↑":"Price ↓ · OI ↓");
}
function render(data) {
  state=data; const h=data.health||{}, demo=data.mode==="demo";
  capturePCR(data);
  $("clock").textContent=`${timeLabel(data.now)} IST`;
  const waitingForQuotes = h.connected && h.expected > 0 && h.fresh === 0;
  const recovery = data.stream_recovery;
  const attention = recovery?.needs_attention === true;
  const quietSession = (data.session_context?.recovery_expected ?? recovery?.regular_session) === false && data.authenticated;
  const streamStatus = waitingForQuotes ? "Connected · waiting for fresh quotes" : "Stream connected";
  $("feed-status").textContent=demo?"Synthetic demo":data.connecting?"Connecting":h.connected?streamStatus:data.authenticated?"Stream waiting":"Not connected";
  $("feed-status").className=`pill ${demo||waitingForQuotes?"warn":h.connected?"good":""}`;
  if (!demo && (attention || quietSession)) {
    $("feed-status").textContent = attention ? "Feed stalled · check Data health" :
      data.session_context?.cash?.phase === "preopen_indicative" ? "Indicative pre-open" : "Outside monitored hours";
    $("feed-status").className = attention ? "pill bad" : "pill";
  }
  $("connect").textContent=demo?"Demo mode":data.authenticated?"Disconnect Kite":data.connecting?"Connecting…":"Connect Kite ↗";
  $("connect").disabled=demo||data.connecting;
  $("mode-banner").className=`notice ${demo?"demo":""} ${view==="research"?"hidden":""}`;
  $("mode-banner").textContent=demo?"SYNTHETIC DEMO · Every symbol, price and expiry in the live views is fictional. These observations test the interface only.":data.authenticated?"KITE OBSERVATIONS · Compare the same contract and time interval. OI/volume remain in source units; availability and comparison baselines are shown with each view.":"LOCAL WORKSPACE · Connect Kite for live observations. Saved evening research is available independently of the live connection.";
  $("connection-error").textContent=data.error||""; $("connection-error").classList.toggle("hidden",!data.error);
  $("metric-watch").textContent=(data.watchlist||[]).length;
  $("metric-universe").textContent=data.universe_count?integer(data.universe_count):"—";
  $("metric-contracts").textContent=data.contract_count?`${integer(data.contract_count)} ${demo?"synthetic":"matched"} contracts`:"Connect to load contracts";
  $("metric-fresh").textContent=h.expected?`${h.fresh} / ${h.expected}`:"—";
  $("metric-coverage").textContent=h.expected?`${h.observed} observed`:"Waiting for data"; $("metric-updates").textContent=integer(h.updates);
  $("credential-status").textContent=data.configured?"Key and secret configured locally":"Key or secret needs to be added";
  renderActive(data);
}
function renderActive(data) {
  if(view==="overview") { renderWatch(data); renderDetail(data); renderRadar(data); PaperWorkspace.syncPublication(data.publication); PaperWorkspace.refreshBoard(); LevelResearch.update(data); window.OIDiscovery?.update(data); }
  if(view==="options") { renderChain(data); renderPCR(data); oiReplay.sync(data); }
  if(view==="health") renderHealth(data);
  if(view==="forward" && $("forward-session").value) refreshPaths($("forward-session").value);
  if(view==="research") { renderSchedule(); renderLateActivation(); }
}
function renderWatch(data) {
  const screened=data.mode==='live'&&data.candidate_filters&&typeof data.candidate_filters==='object';
  const sourceRows=data.rows||[], rows=PaperWorkspace.sort(screened?sourceRows.filter(row=>data.candidate_filters[row.symbol]?.status==='passed'):sourceRows);
  $("watch-empty").classList.toggle("hidden",rows.length>0);
  if($("watch-filter-status"))$("watch-filter-status").textContent=screened?`${rows.length} of ${sourceRows.length} saved stocks pass the current screen: 20-session average cash turnover ≥ ₹10 crore and observed same-expiry Kite option OI > 10 lakh quantity. ${sourceRows.length-rows.length} are below the screen or awaiting fresh evidence. Saved favourites and recordings are retained. Option spread/depth is not assessed by this stock screen.`:'';
  setHTML("watch-rows",rows.map(row=>{
    const q=row.equity,f=row.future,c=comparison(row),quality=pairQuality(q,f), valid=c.available!==false;
    const timing=`Cash · ${quoteTiming(q)}\nFutures · ${quoteTiming(f)}`;
    const explanation=valid?`${c.baseline_type||$("watch-window").selectedOptions[0].textContent}${c.baseline_time?` · baseline ${timeLabel(c.baseline_time)} IST`:""}`:comparisonReason(c);
    return `<tr class="${row.symbol===data.selected?"selected":""}"><td>${PaperWorkspace.heart(row.symbol)}<button class="symbol-button" data-select="${escapeHTML(row.symbol)}">${escapeHTML(row.symbol)}</button><span class="symbol-sub">${escapeHTML(data.mode==="demo"?"Fictional test stock":row.company_name||"NSE cash / NFO future")}</span></td><td class="numeric">${fmt(q?.price)}</td><td class="numeric ${tone(q?.day_change_pct)}">${pct(q?.day_change_pct)}</td><td class="numeric ${valid?tone(c.price_change_pct):"neutral"}" title="${escapeHTML(explanation)}">${valid?pct(c.price_change_pct):"—"}</td><td class="numeric">${compact(f?.oi)}</td><td class="numeric ${valid?tone(c.oi_change):"neutral"}" title="${escapeHTML(explanation)}">${valid?signed(c.oi_change):"—"}</td><td class="numeric ${valid?tone(c.oi_change_pct):"neutral"}">${valid?pct(c.oi_change_pct):"—"}</td><td class="numeric" title="${integer(q?.volume)} cash volume · cumulative today">${compact(q?.volume)}</td><td title="${escapeHTML(explanation)}"><span class="activity ${valid?tone(c.price_change_pct):"neutral"}">${activity(c)}</span>${!valid?`<span class="symbol-sub">${escapeHTML(explanation)}</span>`:""}</td><td title="${escapeHTML(timing)}" aria-label="${escapeHTML(`${quality}. ${timing}`)}"><span class="data-dot ${quality==="fresh"?"fresh":q?.quality==="stale"||f?.quality==="stale"?"stale":""}"></span><span class="quality-text">${escapeHTML(quality)}</span></td></tr>`;
  }).join(""));
  const w=$("watch-window").value;
  $("watch-baseline").textContent=w==="connection"?"Futures price Δ and OI Δ are since the first aligned observation in this connection; they reset after reconnect. Cash day % uses the previous-session close. These are different comparisons.":`Futures price Δ and OI Δ compare the same contract over ${w} minutes. Warmup, stale gaps or missing endpoints make the comparison unavailable. Cash day % remains a daily measure.`;
  const p=data.publication;
  $("publication-status").textContent=p?`${p.target_session||"Next session"} shortlist · ${p.symbols?.length??0} algorithmic candidates · ${p.state||"saved"}${p.run_id?` · Run ${p.run_id.slice(0,8)}`:""}. Manual stocks are also monitored.`:`No evening shortlist is active for ${String(data.now).slice(0,10)}. ${data.late_monitoring?"Your late-scan selections and manual stocks are shown.":`Only the ${data.manual_watchlist?.length??0} manual stocks below are selected. A saved scan is not automatically an active watchlist.`}`;
  const late=data.late_monitoring;
  $("late-watchlist-status").hidden=!late;
  $("late-watchlist-status").textContent=late?`Late scan · ${late.symbols.length} selections · tracking from ${timeLabel(late.activated_at)} IST. Earlier price moves are excluded from this list's forward results. Stocks: ${late.symbols.join(", ")}`:"";
  const queued=data.queued_publication;
  $("queued-watchlist").hidden=!queued;
  if(queued){
    $("queued-watchlist-title").textContent=`Ready for ${queued.target_session} · ${queued.symbols?.length??0} shortlisted stocks`;
    $("queued-watchlist-detail").textContent="This list activates on its target date alongside your manual stocks. Keep the app running and connect Kite to capture that session.";
    $("queued-watchlist-symbols").textContent=(queued.symbols||[]).join(" · ");
  }
}
function renderDetail(data) {
  const row=(data.rows||[]).find(item=>item.symbol===data.selected), q=row?.equity, f=row?.future,c=row?comparison(row):{};
  $("selected-title").textContent=row?.symbol||"Select a stock"; $("selected-quality").textContent=pairQuality(q,f);
  $("selected-quality").className=`pill ${q?.quality==="fresh"&&f?.quality==="fresh"?"good":""}`;
  const chain=row?.monitoring_chain;
  setHTML("selected-detail",`<div class="detail-prices"><div><span>CASH PRICE · ₹</span><strong>${fmt(q?.price)}</strong></div><div><span>FUTURES PRICE · ₹</span><strong>${fmt(f?.price)}</strong></div></div><div class="detail-stats">${line("Company",row?.company_name||"—")}${line("Futures expiry",row?.expiry||"—")}${line("Futures OI · source units",integer(f?.oi))}${line("Comparison baseline",c.baseline_time?`${timeLabel(c.baseline_time)} IST`:(c.baseline_type||"Unavailable"))}${line("Cash volume · today",integer(q?.volume))}${line("Monitored strike PCR",fmt(chain?.pcr))}${chain?.pcr==null&&chain?line("PCR status",chain.pcr_reason||"Incomplete / non-comparable observations"):""}${line("Cash quote age",quoteTiming(q))}${line("Futures quote age",quoteTiming(f))}${line("Futures exchange time · IST",timeLabel(f?.exchange_time))}${line("Futures/cash basis",pct(row?.basis_pct),tone(row?.basis_pct))}</div>`);
  const opening = window.SessionContext?.opening(row?.opening_context,{line,fmt,pct,timeLabel});
  if(opening) $("selected-detail").insertAdjacentHTML("beforeend",`<div class="detail-stats">${opening}</div>`);
}
function renderRadar(data) {
  const source=Array.isArray(data.radar)?data.radar:data.radar?.events||[];
  const events=[...(data.option_radar || []), ...source].slice(0,20);
  if(!events.length) { setHTML("radar-events",`<div class="empty"><h3>No qualifying change event yet</h3><p>${escapeHTML(data.radar?.reason||"The detector needs comparable history and meaningful price/OI changes. No event is not a neutral or a buy/sell signal.")}</p></div>`); return; }
  setHTML("radar-events",events.map(event=>{
    const bullish=event.direction==="bullish"||event.bias==="bullish", bearish=event.direction==="bearish"||event.bias==="bearish", cls=bullish?"positive":bearish?"negative":"neutral";
    const evidence=strings(event.evidence||event.reasons);
    const planButton=window.PaperWorkspace?.eventButton(event)||"";
    return `<article class="radar-event"><div class="radar-title"><div><button class="symbol-button" data-select="${escapeHTML(event.symbol)}">${escapeHTML(event.symbol)}</button> <span class="${cls}">${escapeHTML(event.state||event.direction||"Observation")}</span></div><small>${timeLabel(event.as_of||event.time)} IST · ${escapeHTML(event.window_minutes??event.window??"—")}m</small></div><div class="radar-metrics"><span>${event.rule_version==="option-level-1"?"Cash price":"Futures price"} <b class="${tone(event.price_change_pct)}">${pct(event.price_change_pct)}</b></span><span>OI <b class="${tone(event.oi_change_pct)}">${pct(event.oi_change_pct)}</b></span><span>OI Δ ${signed(event.oi_change)}</span></div>${evidence.map(text=>`<p>${escapeHTML(text)}</p>`).join("")}${strings(event.conflicts).map(text=>`<p class="negative">Conflict: ${escapeHTML(text)}</p>`).join("")}${event.invalidation?`<p>Invalidation: ${escapeHTML(event.invalidation)}</p>`:""}${planButton}</article>`;
  }).join(""));
}
function optionChange(q,field) {
  if(!q) return null;
  if(field==="oi") return q.oi;
  if(field==="oi_change") return q.oi_change??q.session_oi_change??null;
  return q.oi_change_pct??q.session_oi_pct??null;
}
function renderChain(data) {
  const chain=data.chain||{rows:[]}, rows=chain.rows||[], stock=(data.rows||[]).find(row=>row.symbol===data.selected), spot=stock?.equity?.price;
  const valid=(data.watchlist||[]).filter(name=>!(data.unmapped_watchlist||[]).includes(name));
  updateSelect($("chain-stock"),data.universe_count?valid:[],data.selected); updateSelect($("chain-expiry"),data.expiries||[],data.expiry);
  $("recenter").disabled=!data.selected; $("history-refresh").disabled=!data.selected;
  $("chain-title").textContent=data.selected?`${data.selected}${stock?.company_name?` · ${stock.company_name}`:""}`:"Stock & option evidence";
  $("chain-context").textContent=`${data.mode==="demo"?"Fictional observations":"NSE cash / NFO options"} · Cash day ${pct(stock?.equity?.day_change_pct)} · as of ${timeLabel(stock?.equity?.exchange_time)} IST`;
  $("chain-spot").textContent=fmt(spot); $("chain-pcr").textContent=fmt(chain.pcr);
  $("chain-coverage").textContent=`${chain.fresh_oi||0} / ${chain.selected||0}`; $("chain-partial").textContent=chain.selected?`${chain.selected} / ${chain.master_count} contracts`:"—";
  const unavailable=chain.pcr_reason||strings(chain.reasons).join("; ")||(!chain.selected?"No option window subscribed":!chain.complete?"Missing or stale OI in the selected basket":chain.timestamp_skew>5?`Quote timestamps span ${fmt(chain.timestamp_skew,1)} seconds; the selected basket is not comparable`:!chain.comparable?"Selected call/put observations are not comparable":"Call OI denominator is zero or unavailable");
  $("chain-reason").textContent=`${chain.pcr==null?`PCR unavailable: ${unavailable.replace(/\.+$/, "")}.`:`PCR = selected put OI ÷ selected call OI. Call ${compact(chain.call_oi)} · Put ${compact(chain.put_oi)}.`} Scope: ${data.expiry||"expiry unavailable"}, ${rows.length} selected strikes${chain.partial?" (partial expiry)":""}.${numeric(chain.timestamp_skew)&&chain.timestamp_skew<=5?` Timestamp span ${fmt(chain.timestamp_skew,1)}s.`:""}`;
  $("chain-empty").classList.toggle("hidden",rows.length>0);
  const nearest=numeric(spot)?rows.reduce((best,row)=>!best||Math.abs(row.strike-spot)<Math.abs(best.strike-spot)?row:best,null)?.strike:null;
  const cell=(q,field,digits=2)=>{
    const val=field.startsWith("oi_change")?optionChange(q,field):q?.[field], text=field==="oi_change_pct"?pct(val):field==="oi_change"?signed(val):fmt(val,digits);
    return `<td class="numeric ${q&&q.quality!=="fresh"?"stale-cell":field.startsWith("oi_change")?tone(val):""}" title="${escapeHTML(`${q?.quality||"unavailable"} · ${quoteTiming(q)}${q?.baseline_time?` · baseline ${timeLabel(q.baseline_time)} IST`:""}${q?.baseline_reason?` · ${q.baseline_reason}`:""}`)}">${text}</td>`;
  };
  const book=q=>`<td class="numeric quote-book ${q&&q.quality!=="fresh"?"stale-cell":""}" title="${escapeHTML(quoteTiming(q))}">${fmt(q?.bid)} / ${fmt(q?.ask)}</td>`;
  setHTML("chain-rows",rows.map(row=>{const c=row.call?.quote,p=row.put?.quote;return `<tr class="${row.strike===nearest?"atm":""}">${cell(c,"oi",0)}${cell(c,"oi_change",0)}${cell(c,"oi_change_pct")}${cell(c,"volume",0)}${book(c)}${cell(c,"price")}<td class="strike">${fmt(row.strike)}${row.strike===nearest?'<span class="symbol-sub">ATM</span>':""}</td>${cell(p,"price")}${book(p)}${cell(p,"volume",0)}${cell(p,"oi_change_pct")}${cell(p,"oi_change",0)}${cell(p,"oi",0)}</tr>`;}).join(""));
  $("distribution-subtitle").textContent=`${data.selected||"No stock"} · Option expiry ${data.expiry||"—"} · ${rows.length} selected strikes`;
  $("chain-baseline").textContent="OI Δ and OI Δ % use each contract's first aligned observation in this connection. They are not previous-session changes. Hover a value for its baseline time. Volume is cumulative today.";
  renderOIChart(data,spot);
}
function renderOIChart(data,spot) {
  const metric=$("chart-metric").value;
  $("chart-baseline").textContent=(metric==="oi" ? "Selected strikes in source units. The dashed line marks the cash price." : "Compared with the first aligned observation since connection. Bars above zero show additions and bars below zero show reductions.") + " × marks an unavailable value for that strike and side.";
  const fresh=(row,side)=>row[side]?.quote?.quality==="fresh" ? row[side].quote : null;
  const describe=q=>`Source ${timeLabel(q.exchange_time)} IST${q.baseline_time ? " · Baseline "+timeLabel(q.baseline_time)+" IST" : ""}`;
  drawStrikeChart(data.chain?.rows||[],spot,metric,data.expiry,"oi-chart",fresh,describe);
}
function drawStrikeChart(rows,spot,metric,expiry,target,readQuote,describe) {
  const isDelta=metric!=="oi", percentage=metric==="oi_change_pct";
  const label=percentage?"OI change %":isDelta?"OI change · source units":"Open interest · source units";
  const values=rows.flatMap(row=>["call","put"].map(side=>optionChange(readQuote(row,side),metric))).filter(numeric);
  if(!values.length) {setHTML(target,'<p class="chart-empty">No comparable observations for this chart measure.</p>');return;}
  const width=Math.max(780,rows.length*65+90), left=67,right=22,top=35,bottom=262,plot=width-left-right,step=plot/rows.length;
  const max=Math.max(...values.map(v=>Math.abs(v)),1), extent=max*1.12, zero=isDelta?(top+bottom)/2:bottom, amplitude=isDelta?(bottom-top)/2:bottom-top;
  const y=value=>zero-Number(value)/extent*amplitude;
  let content=`<svg viewBox="0 0 ${width} 310" role="img" aria-label="${escapeHTML(label)} by strike for calls and puts"><title>${escapeHTML(label)} by strike. ${isDelta?"Positive and negative changes":"Current OI"}. Selected expiry ${escapeHTML(expiry)}.</title>`;
  const ticks=isDelta?[-max,0,max]:[0,max/2,max];
  ticks.forEach(v=>{content+=`<line x1="${left}" y1="${y(v)}" x2="${width-right}" y2="${y(v)}" class="${v===0?"chart-zero":"chart-grid"}"/><text x="${left-9}" y="${y(v)+4}" text-anchor="end" class="chart-axis">${percentage?`${fmt(v,1)}%`:compact(v)}</text>`;});
  const strikes=rows.map(row=>Number(row.strike));
  if(numeric(spot)&&spot>=strikes[0]&&spot<=strikes[strikes.length-1]) {
    let idx=0; while(idx<strikes.length-2&&spot>strikes[idx+1])idx++;
    const fraction=strikes.length>1?(Number(spot)-strikes[idx])/(strikes[idx+1]-strikes[idx]||1):0;
    const x=left+step*(idx+.5+fraction);
    content+=`<line x1="${x}" y1="27" x2="${x}" y2="${bottom}" class="chart-spot"/><text x="${Math.min(width-75,Math.max(75,x))}" y="17" text-anchor="middle" class="chart-spot-text">Cash ₹${fmt(spot)}</text>`;
  }
  rows.forEach((row,i)=>{
    const center=left+step*(i+.5),barWidth=Math.min(20,step*.28);
    ["call","put"].forEach((side,j)=>{
      const q=readQuote(row,side),val=optionChange(q,metric),x=center+(j===0?-barWidth-2:2);
      if(!numeric(val)) {content+=`<text x="${x+barWidth/2}" y="${zero-5}" text-anchor="middle" class="chart-missing"><title>${side} ${row.strike} · ${escapeHTML(q?.baseline_reason||"Unavailable")}</title>×</text>`;return;}
      const height=Math.max(Math.abs(y(val)-zero),1),barY=val>=0?zero-height:zero;
      const tip=`${side.toUpperCase()} · Strike ${fmt(row.strike)} · ${label}: ${percentage?pct(val):integer(val)} · Current OI ${integer(q.oi)} · ${describe(q)}`;
      content+=`<rect class="chart-bar chart-${side}" x="${x}" y="${barY}" width="${barWidth}" height="${height}" rx="1" tabindex="0" aria-label="${escapeHTML(tip)}"><title>${escapeHTML(tip)}</title></rect>`;
    });
    content+=`<text x="${center}" y="285" text-anchor="middle" class="chart-axis">${Number(row.strike).toLocaleString("en-IN",{maximumFractionDigits:3})}</text>`;
  });
  content+=`<text x="${width/2}" y="306" text-anchor="middle" class="chart-axis">Strike price · ₹</text></svg>`; setHTML(target,content);
}
function renderHealth(data) {
  const h=data.health||{}, storage=data.observation_storage;
  const cold = data.cold_storage;
  const coldDetails = cold ? [
    line("Recording retention", cold.status),
    line("Long-term recordings", cold.directory),
    line("Working history limit", `${integer(cold.retention_days)} days / ${integer(cold.max_rows)} samples per mode`),
    line("Last verified retention transfer", cold.last_verified_at ? `${cold.last_session} · ${integer(cold.last_rows)} samples · ${timeLabel(cold.last_verified_at)} IST` : "No retention transfer yet"),
    line("Archive recovery", "Local verified files · restore to a separate database")
  ].join("") : line("Recording retention", "Archive protection available after server restart");
  const storageText=typeof storage==="string"?storage:storage?.status||"Unavailable";
  const recorderDetails=typeof storage==="object" && storage ? [
    line("Minute archive",storage.file||storage.path||"—"),
    line("Last recorder pass · IST",timeLabel(storage.last_capture)),
    line("Fresh instruments in that pass",integer(storage.observed)),
    line("Samples saved in that pass",integer(storage.written)),
    line("Last archive write · IST",timeLabel(storage.last_write))
  ].join("") : "";
  const recovery = data.stream_recovery;
  const sleepLabels = {idle:"Idle", active:"Active · display may lock", unsupported:"Unsupported on this OS", unavailable:"Windows request failed"};
  const recoveryDetails = recovery ? [
    line("Feed monitor", recovery.needs_attention ? "Recovery exhausted · reconnect Kite" :
      recovery.armed ? recovery.state : "Standby · " + recovery.state),
    line("Last usable market tick · IST", timeLabel(recovery.last_tick_at)),
    line("Recovery attempts this outage", `${integer(recovery.attempts)} / ${integer(recovery.max_attempts)}`),
    line("SDK retry count", integer(recovery.sdk_retries)),
    line("Idle sleep protection", sleepLabels[data.sleep_guard] || "Unknown")
  ].join("") : "";
  setHTML("health-details",line("Source",data.mode==="demo"?"Synthetic fixture generator":"Kite Connect")+line("Authentication",data.mode==="demo"?"Not applicable":data.authenticated?"Verified":"Not connected")+line("Stream",h.connected?"Connected":"Disconnected / waiting")+line("Observed / subscribed",`${h.observed||0} / ${h.expected||0}`)+line("Fresh / subscribed",`${h.fresh||0} / ${h.expected||0}`)+line("Fresh quote limits","Exchange age ≤60s · receipt age ≤30s · up to 5s ahead")+line("Connections",integer(h.connections))+line("Rejected updates",integer(h.invalid))+line("Invalid exchange timestamps",integer(h.invalid_timestamps))+line("Out-of-order updates",integer(h.out_of_order))+line("Unmatched master entries",integer(data.unmatched_count))+line("Unmapped watchlist",(data.unmapped_watchlist||[]).join(", ")||"None")+line("Recorder status",storageText)+line("OI comparison recorder",data.oi_trial_storage||"Available after restart")+recorderDetails+coldDetails+recoveryDetails+line("Source units",data.units||"OI / volume in source units; reconciliation required"));
  const phaseDetails=window.SessionContext?.health(data.session_context,{line,timeLabel});
  if(phaseDetails) $("health-details").insertAdjacentHTML("beforeend",phaseDetails+
    line("Opening recorder",data.opening_context_storage||"Unavailable"));
  setHTML("events",(data.events||[]).map(event=>{
    const stamp = new Date(event.time);
    const day = Number.isFinite(stamp.getTime()) ? stamp.toLocaleDateString("en-IN", {timeZone:"Asia/Kolkata",day:"numeric",month:"short"}) : "";
    return `<div class="event"><time>${day} · ${timeLabel(event.time)} IST</time><h3>${escapeHTML(event.title)}</h3><p>${escapeHTML(event.detail)}</p></div>`;
  }).join(""));
}
async function refresh() {
  try { render(await api("/api/snapshot")); }
  catch { $("connection-error").textContent="Dashboard updates stopped. Check that the local server is running; displayed values may be old.";$("connection-error").classList.remove("hidden");$("feed-status").textContent="Server unavailable";$("feed-status").className="pill bad"; }
}
async function choose(symbol,expiry="") {
  try {await api("/api/selection","POST",{symbol,expiry});historyRequest++;setHTML("history-content",'<p>Select Load history to inspect this contract’s recorded observations.</p>');await refresh();}
  catch(error){toast(error.message);}
}
function openWatchlist() {
  $("watch-input").value=(state?.manual_watchlist??state?.watchlist??[]).join(", ");
  $("watch-feedback").textContent=state?.mode==="demo"?"Fictional demo symbols: ALPHA, BETA, GAMMA, DELTA, EPSILON":"Manual stocks stay separate from a published algorithmic shortlist.";
  $("symbol-search").value="";$("watch-dialog").showModal();
}
function renderSchedule(){
  const schedule=researchStatus?.schedule, toggle=$("schedule-enabled");
  toggle.disabled=state?.mode!=="live"||!schedule||savingSchedule;
  if(!savingSchedule)toggle.checked=schedule?.enabled===true;
  const parts=[];
  if(state?.mode==="demo")parts.push("Available in the live workspace");
  if(!schedule){
    parts.push(researchStatus?"Schedule status unavailable":"Loading schedule…");
  }else{
    parts.push(schedule.enabled?"Enabled":"Disabled");
    if(schedule.status)parts.push(String(schedule.status).replaceAll("_"," "));
    if(schedule.last_session)parts.push("Last scheduled scan "+schedule.last_session);
    if(schedule.next_retry_at){
      const retry=new Date(schedule.next_retry_at);
      if(Number.isFinite(retry.getTime()))parts.push("Next retry "+retry.toLocaleString("en-IN",{timeZone:"Asia/Kolkata",dateStyle:"medium",timeStyle:"short"})+" IST");
    }
    const published=[state?.publication,state?.queued_publication].find(p=>p && p.source_session===schedule.last_session);
    if(schedule.status==="completed" && published && published.run_id!==schedule.last_run_id){
      parts.push(`A later scan replaced this result. ${published.symbols.length} stocks ${published.state==="active"?"active":"queued"} for ${published.target_session}.`);
    }else if(schedule.detail)parts.push(schedule.detail);
  }
  $("schedule-status").textContent=parts.join(" · ");
}
async function loadResearch(selectedId) {
  const request=++researchRequest, status=await api("/api/research");if(request!==researchRequest)return;researchStatus=status;
  $("scan-strategy").options[0].disabled=!status.evening_dominance;
  $("scan-strategy").options[1].disabled=!status.evening_oi_ranking;
  if(!status.evening_dominance && $("scan-strategy").value==="oi_dominance") $("scan-strategy").value="oi_reversal";
  if(!status.evening_oi_ranking){
    $("scan-strategy").value="momentum";
    $("scan-feedback").textContent="Only momentum comparison is available on this server. Restart the updated app after recording ends to enable OI reversal watch.";
  }
  renderSchedule();
  const sessionEntries=status.eod?.sessions||[], sessions=sessionEntries.map(item=>typeof item==="string"?item:item.session||item.date).filter(Boolean).sort().reverse();
  const priorCount=status.eod?.required_prior_sessions??20;
  if(sessions.length){
    const ascending=[...sessions].reverse();
    if(!$("bt-start").value) $("bt-start").value=ascending.length>priorCount+1?ascending[priorCount]:ascending[0];
    if(!$("bt-end").value) $("bt-end").value=ascending.length>priorCount+1?ascending[ascending.length-2]:ascending[ascending.length-1];
  }
  updateSelect($("scan-session"),sessions,$("scan-session").value||sessions[0]);$("scan-real").disabled=!sessions.length;
  $("research-status").textContent=`${sessions.length} imported session${sessions.length===1?"":"s"} · ${priorCount} prior sessions required per scan.${status.eod?.calendar_error?` ${status.eod.calendar_error}`:""}`;
  const runs=(status.runs||[]).filter(run=>run.kind==="real_eod"||(run.kind==="synthetic"&&$("show-synthetic").checked));
  runs.sort((a,b)=>b.session.localeCompare(a.session)||b.created_at.localeCompare(a.created_at));
  const published = [state?.queued_publication,state?.publication].filter(p=>p?.run_id);
  const picker=$("research-runs");
  picker.replaceChildren(...runs.map(run=>{
    const p=published.find(item=>item.run_id===run.id);
    const label=p ? `${p.state==="active"?"Active":"Queued"} · ${p.symbols.length} stocks · ` : "";
    const ranking=run.strategy_version==="evening-oi-reversal-2"?"Same-strike reversal":run.strategy_version==="evening-oi-reversal-1"?"OI reversal · original":run.strategy_version||"archived";
    return new Option(`${label}${run.session} · ${run.kind==="synthetic"?"FICTIONAL TEST":ranking} · saved ${run.created_at.slice(0,10)} ${timeLabel(run.created_at)} IST`,run.id);
  }));
  picker.disabled=!runs.length;
  const preferred=published.find(item=>item.source_session===runs[0]?.session);
  const id=[selectedId,researchRun?.id,preferred?.run_id,runs[0]?.id].find(candidate=>candidate&&runs.some(run=>run.id===candidate));
  if(id){picker.value=id;const result=await api(`/api/research/runs/${encodeURIComponent(id)}`);if(request!==researchRequest)return;researchRun=result;}else researchRun=null;
  renderResearch();
}
let savingLateMonitoring = false;
$("preview-dominance").addEventListener("click",async()=>{
  const original=researchRun?.preview_of||researchRun?.id;
  if(!original)return;
  const request=++researchRequest;
  $("preview-dominance").disabled=true;
  try{
    const url="/api/research/runs/"+encodeURIComponent(original)+(researchRun.preview_of?"":"?preview=true");
    const result=await api(url);
    if(request!==researchRequest)return;
    researchRun=result;
    renderResearch();
  }catch(error){toast(error.message);}
  finally{$("preview-dominance").disabled=false;}
});
function renderLateActivation() {
  const run=researchRun, active=state?.late_monitoring;
  const sameDay=run?.next_session===String(state?.now||"").slice(0,10);
  const visible=state?.mode==="live" && run?.kind==="real_eod" && run.publication_eligible && sameDay && run.publication_state!=="active";
  $("late-activation").hidden=!visible;
  if(!visible)return;
  let reason="Adds this scan alongside existing selections and manual stocks. Records its actual start time; earlier moves do not count. One late scan can be activated per session.";
  const installed=run.late_monitoring_available===true;
  const closed=String(state.now).slice(11,16)>="15:30";
  const connected=state.authenticated && state.health?.connected;
  if(!installed)reason="Restart Start.cmd to enable late-scan monitoring.";
  else if(active)reason=active.run_id===run.id?`Already monitoring this scan from ${timeLabel(active.activated_at)} IST. Its original start is preserved.`:"Another late scan is already active today. Its selections and original start are preserved.";
  else if(closed)reason="This session has closed. Monitoring cannot start retrospectively.";
  else if(!connected)reason="Connect Kite first, then choose Monitor from now. Existing selections and manual stocks will be kept.";
  $("monitor-scan-help").textContent=reason;
  $("monitor-scan").disabled=savingLateMonitoring || !installed || !!active || closed || !connected;
}
function eveningOiCell(reversal, audit) {
  if(!reversal)return "—";
  const interval=[15,30,60].find(m=>reversal.windows?.[m]?.status==="available");
  const window=interval && reversal.windows[interval];
  const side=escapeHTML(reversal.side);
  const level=`${side} #${integer(reversal.rank)} · ${fmt(reversal.share*100)}% share`;
  const change=window ? `<strong class="${tone(window.change)}">${signed(window.change)} (${pct(window.change_pct)})</strong><span class="symbol-sub">Last ${interval}m</span>` : "No late data";
  const info=reversal.dominance || audit;
  const pair=info ? `<span class="symbol-sub">CE ${compact(info.call_oi)} · PE ${compact(info.put_oi)}</span>` : "";
  const label=reversal.dominance ? (info.supported?"Recent additions":"Level only")+" · "+escapeHTML(info.trend)
    : info && (reversal.side==="CE"?info.call_oi<info.put_oi:info.put_oi<info.call_oi) ? "Opposite side larger" : "";
  return `${change}<span class="symbol-sub">${level}</span>${pair}${label?`<span class="symbol-sub">${label}</span>`:""}`;
}
function renderResearch() {
  const oiWatch=researchRun?.strategy_version?.startsWith("evening-oi-reversal-");
  $("research-oi-heading").textContent=oiWatch?"STRIKE OI Δ / SHARE":"FUT. OI Δ %";
  renderLateActivation();
  const run=researchRun,synthetic=run?.kind==="synthetic";
  $("dominance-tools").hidden=!researchStatus?.evening_dominance || !(run?.preview_of || run?.strategy_version==="evening-oi-reversal-1");
  $("preview-dominance").textContent=run?.preview_of?"Return to saved ranking":"Preview same-strike rules";
  $("research-source").className=`notice ${synthetic?"demo":""}`;
  $("research-source").textContent=synthetic?"FICTIONAL TEST RUN · SYN symbols and their prices are invented. This run cannot become a real watchlist. Scores only test the research workflow.":"REAL EOD RESEARCH · Imported exchange observations, explicit filters and recorded evidence. A research score is not a probability or an entry instruction.";
  $("scan-evaluated").textContent=run?`${integer(run.received_count??run.evaluated_count)} / ${integer(run.universe_count)}`:"—";
  $("scan-selected").textContent=run?`${integer(run.selected_count)} / ${integer(run.config?.limit)}`:"—";$("scan-rejected").textContent=run?integer(run.rejected_count):"—";
  $("scan-next-session").textContent=synthetic?"Test only":run?.target_session||run?.next_session||"—";
  const publishInfo=$("run-publication");
  publishInfo.hidden=!run||synthetic;
  if(run&&!synthetic) {
    const coverage=run.input_dataset?.coverage||{}, note=[];
    if(run.preview_of) note.push("PREVIEW · Same-strike ranking on the saved evidence. The queued list has not changed.");
    else if(run.publication_state==="pending") note.push("Queued for the "+run.next_session+" watchlist.");
    else if(run.publication_state==="active") note.push("Activated for the "+run.next_session+" watchlist.");
    else if(run.publication_state==="superseded") note.push("A later scan replaced this queued shortlist.");
    else if(run.publication_eligible) note.push("Saved research for "+run.next_session+". This run has no queued evening watchlist." + (state?.late_monitoring?.run_id===run.id?" Separately monitored from its recorded activation time.":run.next_session<=String(state?.now||"").slice(0,10)?" Its target date has already started. Use Monitor from now during that session or add manual stocks. Late scans remain separate from prior-evening forward records.":""));
    else note.push("Diagnostic scan. Incomplete inputs prevent watchlist publication.");
    if(oiWatch){
      note.push(run.strategy_version==="evening-oi-reversal-2"
        ? "Same-strike rule · 1.5× minimum. Recent additions rank ahead of level-only watches. Bias needs a fresh price reaction."
        : "Original rule · relative ranks within each side. A larger opposite side at the same strike did not disqualify a stock.");
      const context=run.input_dataset?.evening_context, recording=context?.recording;
      if(context?.cash_unit!=="INR")note.push("Cash turnover could not be verified. Check the 20 prior official Bhavcopy downloads.");
      if(!Object.keys(recording?.contracts||{}).length)note.push(recording?.recording_source==="archive_integrity_failure"?"Archived close samples failed verification.":"No usable Kite recording near the derivatives close. A daily file alone cannot establish the 10 lakh threshold.");
      else note.push(`${integer(run.eligible_count)} stocks qualified before the list limit. Strike OI shows the shortest comparable interval. Expand a stock for all three intervals.`);
    }
    if(coverage.absent_prior_sessions?.length) note.push("Missing daily files · "+coverage.absent_prior_sessions.join(", "));
    if(run.missing_symbols?.length) note.push("Unresolved inputs · "+run.missing_symbols.join(", "));
    if(coverage.insufficient_member_history?.length) note.push("Excluded for short individual history · "+coverage.insufficient_member_history.join(", "));
    if(coverage.known_contract_exits?.length) note.push("Excluded for verified NSE contract exits · "+coverage.known_contract_exits.map(item=>item.symbol+" from "+item.effective_from+" ("+item.circular+")").join(", "));
    if(run.strategy_version==="eod-upload-research-0.1") note.push("Archived rules. Rescan for the current coverage checks.");
    publishInfo.textContent=note.join(" ");
  }
  const rows=(run?.results||run?.candidates||[]).filter(row=>$("show-rejected").checked||row.status==="selected").sort((a,b)=>(a.rank||999)-(b.rank||999)||a.symbol.localeCompare(b.symbol));
  $("research-empty").classList.toggle("hidden",rows.length>0);
  setHTML("research-rows",PaperWorkspace.sort(rows).map(row=>{
    const a=row.analysis||row,m=a.metrics||row.metrics||{},input=row.input||{}, reasons=[...strings(row.reasons),...strings(a.evidence)],conflicts=strings(a.conflicts);
    const families=a.families||a.components||{}, bias=a.bias||row.bias||"—";
    const reversal=m.oi_reversal, gate=m.oi_quantity_gate;
    const detail=Object.entries(families).map(([key,value])=>`${words(key)} score · ${fmt(value)}`);
    for(const [label,value] of [["Price support",m.support],["Price resistance",m.resistance],["Put OI concentration",m.put_oi_concentration??m.put_wall],["Call OI concentration",m.call_oi_concentration??m.call_wall],["Scenario invalidation",m.invalidation]]){
      if(numeric(value)) detail.push(`${label} · ₹${fmt(value)}`);
    }
    if(reversal){
      const audit=reversal.dominance || run.strike_audit?.[row.symbol];
      if(audit) detail.push(`Same strike ₹${fmt(reversal.strike)} · CE ${integer(audit.call_oi)} vs PE ${integer(audit.put_oi)} · final daily file`);
      detail.push(`${reversal.side} level #${reversal.rank} · ₹${fmt(reversal.strike)} · ${fmt(reversal.distance_pct)}% from close · ${fmt(reversal.share*100)}% of observed side OI`);
      detail.push(`Closing ${reversal.side} OI at the selected strike · ${integer(reversal.raw_oi)} in daily file units`);
      if(gate)detail.push(`Near-close Kite OI · calls ${integer(gate.observed_call_oi)} + puts ${integer(gate.observed_put_oi)} = ${integer(gate.observed_combined_oi)} · ${gate.observed_contracts} of ${gate.expected_file_contracts} contracts · ${timeLabel(gate.oldest_source_at)}–${timeLabel(gate.newest_source_at)} IST`);
      for(const minutes of [15,30,60]){const w=reversal.windows?.[String(minutes)];detail.push(w?.status==="available"?`${minutes}m ${reversal.side} OI · ${signed(w.change)} (${pct(w.change_pct)}) · ${timeLabel(w.start_at)}–${timeLabel(w.end_at)} IST`:`${minutes}m ${reversal.side} OI · unavailable / incomparable`);}
    }
    if(!oiWatch && m.future_expiry) detail.push("Futures expiry · "+m.future_expiry);
    if(!oiWatch && m.oi_baseline_session) detail.push("Futures OI baseline · "+m.oi_baseline_session);
    if(m.pcr_scope) detail.push("PCR scope · "+m.pcr_scope);
    const next=a.next_day||a.trigger||row.next_day;
    return `<tr><td>${row.rank||escapeHTML(row.status||"—")}</td><td>${!synthetic?PaperWorkspace.heart(row.symbol):""}<strong>${escapeHTML(row.symbol)}</strong><span class="symbol-sub">${escapeHTML(synthetic?"Fictional fixture":row.company_name||input.company_name||"Imported EOD")}</span>${!synthetic&&m.future_expiry?`<button type="button" class="text-button" data-daily-options="${escapeHTML(row.symbol)}">Closing OI chart</button>`:""}</td><td class="numeric">${fmt(m.close??input.close??row.close)}</td><td class="numeric ${tone(m.day_change_pct)}">${pct(m.day_change_pct)}</td><td class="${bias==="bullish"?"positive":bias==="bearish"?"negative":"neutral"}">${escapeHTML(reversal?(reversal.side==="CE"?"Call rejection":"Put bounce"):a.setup||row.setup||bias)}${reversal?`<span class="symbol-sub">${escapeHTML(reversal.side)} ₹${fmt(reversal.strike)} · ${fmt(reversal.distance_pct)}% away</span>`:""}${a.setup?`<span class="symbol-sub">${escapeHTML(bias)}</span>`:""}</td><td class="numeric">${numeric(m.relative_volume)?`${fmt(m.relative_volume)}×`:"—"}</td><td class="numeric ${oiWatch?"":tone(m.future_oi_change_pct)}">${oiWatch?eveningOiCell(reversal,run.strike_audit?.[row.symbol]):pct(m.future_oi_change_pct)}</td><td class="numeric">${fmt(m.pcr)}</td><td class="numeric">${fmt(a.score??row.score)}</td><td class="research-evidence">${reasons.slice(0,3).map(text=>`<div>${escapeHTML(text)}</div>`).join("")}${conflicts.length?`<div class="conflict">${escapeHTML(conflicts[0])}</div>`:""}<details><summary>Selection evidence & next session</summary>${detail.length?`<ul>${detail.map(text=>`<li>${escapeHTML(text)}</li>`).join("")}</ul>`:""}${reasons.slice(3).map(text=>`<div>${escapeHTML(text)}</div>`).join("")}${conflicts.map(text=>`<div class="conflict">Conflict: ${escapeHTML(text)}</div>`).join("")}${next?`<div><span class="evidence-label">Watch:</span> ${escapeHTML(typeof next==="string"?next:next.description||JSON.stringify(next))}</div>`:""}${a.invalidation?`<div><span class="evidence-label">Invalidation:</span> ${escapeHTML(a.invalidation)}</div>`:""}${m.expiry||input.expiry?`<div>Expiry: ${escapeHTML(m.expiry||input.expiry)}</div>`:""}</details></td></tr>`;
  }).join(""));
  $("research-audit").textContent=run?`${synthetic?"SYNTHETIC":"REAL EOD"} · Session ${run.session} · Cutoff ${timeLabel(run.cutoff)} IST · Rules ${run.strategy_version||"—"} · Input hash ${(run.input_hash||"").slice(0,16)||"—"} · ${run.notice||"Research ranking; trade execution and profitability are not validated."}`:"Import session data to begin. Synthetic tests are isolated in the developer section below.";
  if(!rows.length) setHTML("research-empty",run?`<h3>${synthetic?"No fixture selections":"No qualifying selections"}</h3><p>Include rejected and reserve names to inspect the recorded reasons.</p>`:'<h3>No saved shortlist in this view</h3><p>Choose an imported session and run the evening shortlist.</p>');
}
let dailyChain = null;
let dailyChainRequest = 0;
function renderDailyOptions() {
  if (!dailyChain) return;
  const data = dailyChain;
  const closest = [...data.rows].sort((a,b) =>
    Math.abs(a.strike-data.cash_close)-Math.abs(b.strike-data.cash_close) || a.strike-b.strike
  ).slice(0,11).sort((a,b) => a.strike-b.strike);
  const describe = q => `Prior OI ${integer(q.previous_oi)} · ${data.baseline_session} to ${data.session} · Volume ${integer(q.volume)}`;
  drawStrikeChart(closest, data.cash_close, $("daily-options-metric").value, data.expiry,
    "daily-options-chart", (row,side) => row[side], describe);
  $("daily-options-status").textContent = `Cash close ₹${fmt(data.cash_close)} · Expiry ${data.expiry} · ${data.baseline_session} close to ${data.session} close · File-expiry PCR ${fmt(data.pcr)} · Chart shows ${closest.length} of ${data.rows.length} reported strikes. OI and volume use exchange-file units. × marks an unavailable value for that strike and side.`;
  const cell = (q,field,format) => `<td class="numeric" title="${escapeHTML(q?.baseline_reason || "")}">${format(q?.[field])}</td>`;
  setHTML("daily-options-rows",data.rows.map(row => {
    const c=row.call,p=row.put;
    return `<tr>${cell(c,"oi",integer)}${cell(c,"oi_change",signed)}${cell(c,"oi_change_pct",pct)}${cell(c,"volume",integer)}<th scope="row">${fmt(row.strike)}</th>${cell(p,"volume",integer)}${cell(p,"oi_change_pct",pct)}${cell(p,"oi_change",signed)}${cell(p,"oi",integer)}</tr>`;
  }).join(""));
}

$("research-rows").addEventListener("click",async event => {
  const button=event.target.closest("[data-daily-options]");
  if (!button || !researchRun) return;
  const request=++dailyChainRequest, symbol=button.dataset.dailyOptions, run=researchRun.preview_of||researchRun.id;
  dailyChain=null;
  $("daily-options-title").textContent=symbol+" · Closing option chain";
  $("daily-options-status").textContent="Loading the two daily imports recorded with this scan…";
  $("daily-options-metric").value="oi_change";
  $("daily-options-table").open=false;
  setHTML("daily-options-rows","");
  setHTML("daily-options-chart","");
  $("daily-options-dialog").showModal();
  try {
    const result=await api(`/api/research/runs/${encodeURIComponent(run)}/options/${encodeURIComponent(symbol)}`+(researchRun.preview_of?"?preview=true":""));
    if (request !== dailyChainRequest) return;
    dailyChain=result;
    renderDailyOptions();
  } catch(error) {
    if (request === dailyChainRequest) $("daily-options-status").textContent=error.message;
  }
});
$("daily-options-close").addEventListener("click",() => $("daily-options-dialog").close());
$("daily-options-dialog").addEventListener("close",() => { dailyChainRequest++; dailyChain=null; });
$("daily-options-metric").addEventListener("change",renderDailyOptions);

function seriesSVG(rows, key, label, formatter=integer) {
  const samples=rows.map(row=>({time:Date.parse(row.exchange_time), value:row[key], row})).filter(p=>Number.isFinite(p.time)).sort((a,b)=>a.time-b.time);
  const valid=samples.filter(p=>numeric(p.value)&&p.row.quality==="fresh");
  if(!valid.length) return '<p class="empty">No comparable observations in this range.</p>';
  const start=samples[0].time, end=samples[samples.length-1].time;
  const low=Math.min(...valid.map(p=>p.value)), high=Math.max(...valid.map(p=>p.value));
  const pad=high===low?Math.max(Math.abs(high)*.001,.01):0;
  const floor=low-pad, ceiling=high+pad;
  const x=t=>65+(t-start)/Math.max(end-start,1)*463;
  const y=v=>145-(v-floor)/(ceiling-floor)*110;
  let svg='<svg viewBox="0 0 550 185" role="img" aria-label="'+escapeHTML(label)+'"><title>'+escapeHTML(label)+'</title>';
  svg+='<line x1="65" y1="145" x2="530" y2="145" class="chart-grid"/><text x="60" y="39" text-anchor="end" class="chart-axis">'+formatter(ceiling)+'</text><text x="60" y="145" text-anchor="end" class="chart-axis">'+formatter(floor)+'</text>';
  let previous=null;
  for(const point of samples){
    if(!numeric(point.value)||point.row.quality!=="fresh"){previous=null;continue;}
    const continuous=previous && !point.row.break_before && point.time-previous.time<=120000 &&
      point.row.identity===previous.row.identity && point.row.session===previous.row.session &&
      point.row.continuity_id===previous.row.continuity_id && point.row.scope_id===previous.row.scope_id &&
      point.row.lot_size===previous.row.lot_size && (key!=="volume" || point.value>=previous.value);
    if(continuous) svg+='<line x1="'+x(previous.time)+'" y1="'+y(previous.value)+'" x2="'+x(point.time)+'" y2="'+y(point.value)+'" class="series-line"/>';
    svg+='<circle cx="'+x(point.time)+'" cy="'+y(point.value)+'" r="2.5" class="series-dot"><title>'+timeLabel(point.time)+' IST · '+formatter(point.value)+'</title></circle>';
    previous=point;
  }
  return svg+'<text x="65" y="172" class="chart-axis">'+timeLabel(start)+'</text><text x="528" y="172" text-anchor="end" class="chart-axis">'+timeLabel(end)+' IST</text></svg>';
}
let pcrSamples=[], pcrScope="", pcrGap=true;
function capturePCR(data) {
  const chain=data.chain;
  const scope=chain?.scope_id && [data.mode,data.selected,data.expiry,String(data.now).slice(0,10),data.health?.connections,chain.scope_id].join("|");
  if(scope!==pcrScope){pcrScope=scope;pcrSamples=[];pcrGap=true;}
  if(!scope||!numeric(chain.pcr)||chain.comparable!==true){pcrGap=true;return;}
  const times=(chain.rows||[]).flatMap(row=>[row.call?.quote?.exchange_time,row.put?.quote?.exchange_time]).map(Date.parse).filter(Number.isFinite);
  if(!times.length){pcrGap=true;return;}
  const latest=Math.max(...times), previous=pcrSamples[pcrSamples.length-1];
  if(previous && Date.parse(previous.exchange_time)>=latest) return;
  const point={pcr:chain.pcr,exchange_time:new Date(latest).toISOString(),quality:"fresh",scope_id:scope,break_before:pcrGap};
  pcrSamples.push(point);pcrGap=false;
  if(pcrSamples.length>120) pcrSamples.shift();
}
function renderPCR(data) {
  const chain=data.chain||{};
  const message=chain.pcr_reason || "Waiting for an aligned call and put observation.";
  const chart=pcrSamples.length?seriesSVG(pcrSamples,"pcr","Selected-strike OI PCR",value=>fmt(value)):'<p class="empty">'+escapeHTML(message)+'</p>';
  const footer=pcrSamples.length+' comparable readings · '+(data.selected||'No stock selected')+' · '+(data.expiry||'Expiry unavailable')+' · '+(chain.rows?.length||0)+' strikes';
  setHTML("pcr-series",chart+'<p class="history-caption">'+escapeHTML(footer)+'</p>');
}
async function loadHistory() {
  if(!state?.selected) return;
  const symbol=state.selected, minutes=Number($("history-window").value), request=++historyRequest;
  $("history-refresh").disabled=true;
  try {
    const data=await api("/api/history?symbol="+encodeURIComponent(symbol)+"&minutes="+minutes);
    if(request!==historyRequest||state.selected!==symbol) return;
    const all=(data.rows||[]).filter(row=>Number.isFinite(Date.parse(row.exchange_time)));
    const latest=all.length?Math.max(...all.map(row=>Date.parse(row.exchange_time))):0;
    const rows=all.filter(row=>Date.parse(row.exchange_time)>=latest-minutes*60000);
    $("history-content").classList.toggle("empty",!rows.length);
    if(!rows.length){setHTML("history-content",'<h3>No recorded observations</h3><p>'+escapeHTML(data.reason||'Waiting for fresh futures quotes.')+'</p>');return;}
    const charts=[["price","Futures price · ₹",value=>fmt(value)],["oi","Futures open interest",compact],["volume","Cumulative futures volume",compact]];
    const plots=charts.map(([key,label,formatter])=>'<div><h3>'+label+'</h3>'+seriesSVG(rows,key,label,formatter)+'</div>').join("");
    const c=data.comparison||{};
    const change=c.available?'Futures price '+pct(c.price_change_pct)+' · OI Δ '+signed(c.oi_change)+' ('+pct(c.oi_change_pct)+') · Traded volume in window '+integer(c.volume_change):c.reason||'Comparison unavailable';
    setHTML("history-content",'<div class="history-grid">'+plots+'</div><p class="history-caption">'+escapeHTML(change)+'</p><p class="history-caption">'+rows.length+' samples · '+escapeHTML(data.identity||symbol)+' · '+minutes+' min ending '+timeLabel(latest)+' IST · '+escapeHTML(rows[rows.length-1].session||'')+'</p>');
  }catch(error){if(request===historyRequest)setHTML("history-content",'<p>'+escapeHTML(error.message)+'</p>');}
  finally{if(request===historyRequest)$("history-refresh").disabled=!state?.selected;}
}

document.querySelectorAll("[data-view]").forEach(el=>el.addEventListener("click",()=>navigate(el.dataset.view)));
document.querySelectorAll("[data-go]").forEach(el=>el.addEventListener("click",()=>navigate(el.dataset.go)));
document.querySelectorAll('[data-action="watchlist"]').forEach(el=>el.addEventListener("click",openWatchlist));
$("edit-watchlist").addEventListener("click",openWatchlist);$("close-dialog").addEventListener("click",()=>$("watch-dialog").close());$("cancel-watch").addEventListener("click",()=>$("watch-dialog").close());
["watch-rows","radar-events"].forEach(id=>$(id).addEventListener("click",event=>{const button=event.target.closest("[data-select]");if(button)choose(button.dataset.select);}));
$("chain-stock").addEventListener("change",event=>choose(event.target.value));$("chain-expiry").addEventListener("change",event=>choose(state.selected,event.target.value));$("recenter").addEventListener("click",()=>choose(state.selected,state.expiry));
$("watch-window").addEventListener("change",()=>{if(state){renderWatch(state);renderDetail(state);}});$("chart-metric").addEventListener("change",()=>{if(state)renderChain(state);});$("history-refresh").addEventListener("click",loadHistory);$("history-window").addEventListener("change",loadHistory);
$("watch-form").addEventListener("submit",async event=>{event.preventDefault();const symbols=$("watch-input").value.split(/[,\s]+/).map(s=>s.trim().toUpperCase()).filter(Boolean);if(symbols.length>20){$("watch-feedback").textContent="Choose at most 20 manual stocks.";return;}try{await api("/api/watchlist","PUT",{symbols});$("watch-dialog").close();await refresh();toast("Manual watchlist saved.");}catch(error){$("watch-feedback").textContent=error.message;}});
$("symbol-search").addEventListener("input",()=>{clearTimeout(searchTimer);const query=$("symbol-search").value;searchTimer=setTimeout(async()=>{try{const result=await api(`/api/instruments?q=${encodeURIComponent(query)}`);if(query!==$("symbol-search").value)return;$("instrument-list").replaceChildren(...result.symbols.map(name=>new Option(name,name)));}catch{}},200);});
$("add-symbol").addEventListener("click",()=>{const symbol=$("symbol-search").value.trim().toUpperCase();if(!symbol)return;const names=$("watch-input").value.split(/[,\s]+/).filter(Boolean);if(!names.includes(symbol))names.push(symbol);$("watch-input").value=names.join(", ");$("symbol-search").value="";});
$("connect").addEventListener("click",async()=>{$("connect").disabled=true;try{if(state?.authenticated){await api("/api/auth/disconnect","POST",{});await refresh();toast("Local Kite session disconnected.");}else{const result=await api("/api/auth/login","POST",{});window.location.assign(result.url);}}catch(error){toast(error.message);navigate("setup");$("connect").disabled=false;}});
$("copy-redirect").addEventListener("click",async()=>{try{await navigator.clipboard.writeText("http://127.0.0.1:8765/kite/callback");toast("Redirect URL copied.");}catch{toast("Copy the redirect URL shown in setup.");}});
$("show-rejected").addEventListener("change",renderResearch);$("show-synthetic").addEventListener("change",()=>loadResearch().catch(error=>toast(error.message)));$("research-runs").addEventListener("change",event=>loadResearch(event.target.value).catch(error=>toast(error.message)));
$("schedule-enabled").addEventListener("change",async event=>{
  if(savingSchedule||state?.mode!=="live"||!researchStatus?.schedule){renderSchedule();return;}
  const enabled=event.target.checked;
  savingSchedule=true;renderSchedule();$("schedule-feedback").textContent="Saving schedule…";
  try{
    await api("/api/research/schedule","PUT",{enabled});
    researchStatus.schedule={...researchStatus.schedule,enabled};
    $("schedule-feedback").textContent="";
    await loadResearch();
  }catch(error){$("schedule-feedback").textContent=error.message;}
  finally{savingSchedule=false;renderSchedule();}
});
$("research-backup").addEventListener("click",async()=>{try{const result=await api("/api/research/backup","POST",{});toast(`Research backup saved: ${result.file}`);}catch(error){toast(error.message);}});
$("scan-demo").addEventListener("click",async()=>{$("scan-demo").disabled=true;try{const result=await api("/api/research/demo","POST",{});$("show-synthetic").checked=true;await loadResearch(result.id);toast("Fictional test saved. It cannot become a real watchlist.");}catch(error){toast(error.message);}finally{$("scan-demo").disabled=false;}});
$("import-form").addEventListener("submit",async event=>{
  event.preventDefault();const cash=$("cash-file").files[0],fo=$("fo-file").files[0];if(!cash||!fo)return;
  if(cash.size>12_000_000||fo.size>24_000_000){$("import-feedback").textContent="Choose a cash CSV under 12 MB and a derivatives CSV under 24 MB.";return;}
  $("import-submit").disabled=true;$("import-feedback").className="form-feedback";$("import-feedback").textContent="Reading and validating both session files…";
  try{const [cash_csv,fo_csv]=await Promise.all([cash.text(),fo.text()]);const result=await api("/api/research/import","POST",{cash_csv,fo_csv,session:$("import-session").value});$("import-feedback").textContent=result.message||`Session ${$("import-session").value} imported. Add earlier sessions if the scanner reports insufficient history.`;$("import-feedback").className="form-feedback success";await loadResearch();}catch(error){$("import-feedback").textContent=error.message;}finally{$("import-submit").disabled=false;}
});
$("scan-strategy").addEventListener("change",()=>{
  $("scan-feedback").textContent=$("scan-strategy").value==="oi_dominance"
    ? "Require 1.5× the opposite OI at the same strike. Rank recent additions first, then other nearby levels."
    : $("scan-strategy").value==="oi_reversal"
    ? "Rank liquid stocks near top call or put strikes. Saved Kite samples near the close must show more than 10 lakh combined OI in one expiry."
    : "Compare cash and futures momentum using daily reports. A qualifying scan for a future session can replace a queued OI list.";
});
$("scan-real").addEventListener("click",async()=>{
  $("scan-real").disabled=true;$("scan-feedback").textContent="Evaluating imported observations and recording selection evidence…";
  try{const result=await api("/api/research/scan","POST",{session:$("scan-session").value,limit:Number($("scan-limit").value),strategy:$("scan-strategy").value});const run=result.run||result;await loadResearch(run.id);await PaperWorkspace.refreshBoard(true);await refresh();$("scan-feedback").textContent=result.pair_message||result.message||run.notice||"Real scan saved. Review selection, rejection and publication details below.";}catch(error){$("scan-feedback").textContent=error.message;}finally{$("scan-real").disabled=!$("scan-session").value;}
});
let forwardRequests = 0;
let forwardSessions = [];
$("monitor-scan").addEventListener("click",async()=>{
  const run=researchRun;
  if(!run || savingLateMonitoring)return;
  savingLateMonitoring=true;renderLateActivation();$("monitor-scan-feedback").textContent="Starting monitoring…";
  try{
    const cohort=await api(`/api/research/runs/${encodeURIComponent(run.id)}/monitor`,"POST",{});
    await refresh();
    $("monitor-scan-feedback").textContent=`${cohort.symbols.length} stocks added. Forward tracking starts at ${timeLabel(cohort.activated_at)} IST. See Today's watchlist and Forward record.`;
  }catch(error){$("monitor-scan-feedback").textContent=error.message;}
  finally{savingLateMonitoring=false;renderLateActivation();}
});

async function loadForward() {
  const request = ++forwardRequests;
  try {
    const data = await api("/api/forward");
    if (request !== forwardRequests) return;
    forwardSessions = data.sessions;
    const picker = $("forward-session");
    const days = [...new Set([...forwardSessions.map(item => item.target_session), ...(data.recorded_sessions || [])])].sort().reverse();
    updateSelect(picker, days, picker.value);
    renderForward();
    refreshPaths(picker.value, true);
  } catch (error) {
    if (request !== forwardRequests) return;
    forwardSessions = [];
    updateSelect($("forward-session"), [], "");
    refreshPaths("", true);
    renderForward();
    $("forward-state").textContent = error.message;
  }
}
function renderForward() {
  const session = forwardSessions.find(item => item.target_session === $("forward-session").value);
  if (!session) {
    $("forward-state").textContent = "No evening list has been published yet. Run an eligible real scan before its target session to start a forward record.";
    setHTML("forward-rows", "");
    return;
  }
  const statuses = {awaiting_final:"Waiting for the target session’s final Bhavcopy",
    observed:"Final cash outcomes recorded",partial:"Some target cash outcomes are unavailable",
    no_candidates:"No stocks qualified in this published list"};
  $("forward-state").textContent = `${statuses[session.status]} · Published ${new Date(session.published_at).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"})} IST · ${session.rows.length} selected · ${session.observed_count} observed`;
  const directional = session.rows.filter(row => row.outcome_status === "observed" &&
    Number.isFinite(row.gross_directional_pct)).map(row => row.gross_directional_pct);
  if (directional.length) {
    const favourable = directional.filter(move => move > 0).length;
    const mean = directional.reduce((sum, move) => sum + move, 0) / directional.length;
    $("forward-state").textContent += ` · ${favourable}/${directional.length} moved with the evening bias · ${pct(mean)} mean directional cash move from open to close`;
  }
  const rows = session.rows.map(row => {
    const signedExtrema = row.outcome_status === "observed" && ["bullish","bearish"].includes(row.bias)
      ? [row.next_low,row.next_high].map(price => (row.bias==="bullish"?1:-1)*(price/row.next_open-1)*100) : [];
    const extremes = signedExtrema.length ? pct(Math.max(0,...signedExtrema))+" / "+pct(Math.min(0,...signedExtrema)) : "—";
    return `<tr><td>${integer(row.rank)}</td><td>${escapeHTML(row.symbol)}</td><td>${escapeHTML(row.bias)}</td><td class="numeric">${fmt(row.signal_close)}</td><td class="numeric">${fmt(row.next_open)}</td><td class="numeric">${fmt(row.next_close)}</td><td class="numeric">${pct(row.gap_pct)}</td><td class="numeric">${pct(row.open_close_pct)}</td><td class="numeric ${tone(row.gross_directional_pct)}">${pct(row.gross_directional_pct)}</td><td>${extremes}</td><td>${escapeHTML(row.outcome_status.replaceAll("_"," "))}</td></tr>`;
  });
  setHTML("forward-rows", rows.join(""));
}
$("forward-session").addEventListener("change", () => { renderForward(); refreshPaths($("forward-session").value, true); });
$("path-basis").addEventListener("change", renderPathStudy);
$("forward-refresh").addEventListener("click", () => { loadForward(); window.EveningPairs?.load(); });

async function start(){try{const bootstrap=await api("/api/bootstrap");csrf=bootstrap.csrf;window.EveningPairs?.init(bootstrap.features,api);window.OIReview?.init(bootstrap.features,api);LevelResearch.init(bootstrap.features,{api,escape:escapeHTML,fmt,integer,signed,pct});window.OIDiscovery?.init(bootstrap.features,{api,escapeHTML,fmt,integer,pct,timeLabel});await PaperWorkspace.init(bootstrap.features,{api,escape:escapeHTML,fmt,integer,signed,pct,toast,navigate,rerender:()=>{if(state)renderActive(state);if(researchRun)renderResearch();}});await refresh();}catch{$("connection-error").textContent="Cannot reach the local application. Start the server and refresh this page.";$("connection-error").classList.remove("hidden");return;}async function poll(){await refresh();setTimeout(poll,2000);}setTimeout(poll,2000);}
let btRequest=0, btRun=null;
const btPageSize=100;
const fractionAsPercent=value=>numeric(value)?fmt(Number(value)*100,1)+"%":"—";
const words=value=>String(value??"—").replaceAll("_"," ");
function backtestMetric(label,value) {
  return '<div><span>'+escapeHTML(label)+'</span><strong>'+escapeHTML(value)+'</strong></div>';
}
function splitRow(name, stats={}) {
  return '<tr><td>'+escapeHTML(name)+'</td><td class="numeric">'+integer(stats.count)+'</td><td class="numeric">'+pct(stats.mean_gross_pct)+'</td><td class="numeric">'+pct(stats.mean_net_pct)+'</td><td class="numeric">'+pct(stats.median_net_pct)+'</td><td class="numeric">'+fractionAsPercent(stats.positive_net_fraction)+'</td><td class="numeric">'+pct(stats.mean_market_relative_pct)+'</td><td class="numeric">'+integer(stats.market_relative_count)+'</td></tr>';
}
function backtestOutcome(row) {
  const wallTests=(row.wall_tests||[]).map(pair=>{
    const through=value=>value===true?"yes":value===false?"no":"—";
    return line(pair.side+" · "+pair.expiry,"₹"+fmt(pair.wall)+" / control ₹"+fmt(pair.control)+" · closed through "+through(pair.wall_close_through)+" / "+through(pair.control_close_through));
  }).join("");
  const extra=line("Signal rank / score",integer(row.rank)+" / "+fmt(row.score))+
    line("Signal close / next open gap","₹"+fmt(row.selection_close)+" / "+pct(row.gap_pct))+
    line("Next high / low","₹"+fmt(row.next_high)+" / ₹"+fmt(row.next_low))+
    line("Favourable / adverse excursion",pct(row.mfe_pct)+" / "+pct(row.mae_pct))+
    line("Gross market-relative move",pct(row.market_relative_pct))+
    line("Price/volume control rank / net",integer(row.control_rank)+" / "+pct(row.control_proxy?.net_directional_pct))+
    strings(row.reasons).map(reason=>'<p>'+escapeHTML(reason)+'</p>').join("")+wallTests;
  const stock='<details class="outcome-detail"><summary>'+escapeHTML(row.symbol||"—")+'</summary><span>'+escapeHTML(row.name||"")+'</span>'+extra+'</details>';
  const sample=row.strategy_sample===true?"Included":row.strategy_sample===false?"Excluded":"—";
  return '<tr><td>'+stock+'</td><td>'+escapeHTML(row.signal_session||"—")+'</td><td>'+escapeHTML(row.target_session||"—")+'</td><td>'+escapeHTML(words(row.status))+' · '+escapeHTML(row.bias||"—")+'</td><td>'+sample+'</td><td class="numeric">'+fmt(row.next_open)+'</td><td class="numeric">'+fmt(row.next_close)+'</td><td class="numeric">'+pct(row.open_close_pct)+'</td><td class="numeric">'+pct(row.gross_directional_pct)+'</td><td class="numeric">'+pct(row.net_directional_pct)+'</td><td>'+escapeHTML(words(row.outcome_status))+'</td><td>'+escapeHTML(words(row.split))+'</td></tr>';
}
function renderBacktest(run) {
  btRun=run||null;
  $("bt-filter-form").classList.toggle("hidden",!run);
  const filters=run?.filters||{};
  $("bt-symbol").value=filters.symbol||"";
  $("bt-signal").value=filters.signal_session||"";
  $("bt-sample").value=filters.selected_only?"selected":"";
  if(!run){
    setHTML("bt-summary",'<p>No saved backtests. Choose a date range with imported data.</p>');
    setHTML("bt-outcomes","");$("bt-page").textContent="";$("bt-prev").disabled=true;$("bt-next").disabled=true;return;
  }
  const report=run.report||{}, selected=report.selected||{}, coverage=report.coverage||{}, market=report.market||{}, h1=report.h1||{}, splits=report.splits||{};
  const cards=backtestMetric("Selected stock outcomes",integer(selected.count))+backtestMetric("Mean gross directional move",pct(selected.mean_gross_pct))+backtestMetric("Mean after assumed cost",pct(selected.mean_net_pct))+backtestMetric("Positive after assumed cost",fractionAsPercent(selected.positive_net_fraction));
  const details=[(run.start||"—")+" to "+(run.end||"—"),words(run.status),run.version||"",numeric(run.config?.cost_bps)?run.config.cost_bps+" bps round trip":"",numeric(run.config?.limit)?"Up to "+run.config.limit+" stocks per signal session":"",run.config?.holdout_start?"Holdout from "+run.config.holdout_start:""].filter(Boolean).join(" · ");
  const coverageText="Coverage "+integer(coverage.scorable_days)+" scorable / "+integer(coverage.expected_signal_days)+" expected signal sessions · "+integer(coverage.scanned_days)+" scanned · "+integer(coverage.missing_signal_days)+" missing signals · "+integer(coverage.missing_outcome_days)+" missing outcomes · "+integer(coverage.usable_stock_days)+" / "+integer(coverage.stock_days)+" usable stock observations";
  let content='<p>'+escapeHTML(details)+'</p><div class="chain-summary">'+cards+'</div><p>'+escapeHTML(coverageText)+'</p>';
  if(numeric(selected.mean_mfe_pct)||numeric(selected.mean_mae_pct)) content+='<p>Mean favourable excursion '+pct(selected.mean_mfe_pct)+' · Mean adverse excursion '+pct(selected.mean_mae_pct)+'</p>';
  if(market.label||numeric(market.days)) content+='<p>'+escapeHTML(market.label||"Uploaded-universe benchmark")+' · Mean daily open-to-close '+pct(market.mean_daily_open_close_pct)+' across '+integer(market.days)+' sessions.</p>';
  const cohorts=[["Selected · all eligible sessions",report.selected],["Price/volume control · all eligible sessions",report.price_volume_control]];
  for(const split of ["development","boundary","holdout"]){
    cohorts.push(["Selected · "+split,splits[split]],["Price/volume control · "+split,report.control_splits?.[split]]);
  }
  if(cohorts.some(([,stats])=>stats)) content+='<details open><summary>Selection, control and holdout results</summary><div class="table-scroll"><table><thead><tr><th>SAMPLE</th><th>OUTCOMES</th><th>MEAN GROSS</th><th>MEAN NET</th><th>MEDIAN NET</th><th>POSITIVE NET</th><th>MEAN MARKET-RELATIVE</th><th>MARKET-RELATIVE COUNT</th></tr></thead><tbody>'+cohorts.filter(([,stats])=>stats).map(([name,stats])=>splitRow(name,stats)).join("")+'</tbody></table></div></details>';
  const incomplete=report.incomplete_scan_selected;
  if(incomplete?.count>0) content+='<p>Incomplete scans produced '+integer(incomplete.count)+' additional selected outcomes with mean net '+pct(incomplete.mean_net_pct)+'. These observations are excluded from the eligible shortlist results.</p>';
  if(numeric(h1.pairs)) content+='<p>OI concentration test · '+integer(h1.pairs)+' matched pairs · Closed through concentration '+fractionAsPercent(h1.wall_close_through_fraction)+' · Closed through control '+fractionAsPercent(h1.control_close_through_fraction)+'</p>';
  const methods=Object.entries(run.method||{}).filter(([,value])=>typeof value==="string");
  if(methods.length) content+='<details><summary>Method and data provenance</summary><p>Run <code>'+escapeHTML(run.id)+'</code> · Scan rules '+escapeHTML(run.strategy_version||"—")+' · '+integer(run.source_manifest?.length)+' imported session revisions.</p><dl>'+methods.map(([name,description])=>'<dt>'+escapeHTML(words(name))+'</dt><dd>'+escapeHTML(description)+'</dd>').join("")+'</dl></details>';
  if(run.days?.length){
    const days=run.days.map(day=>'<tr><td>'+escapeHTML(day.session)+'</td><td>'+escapeHTML(day.target_session||"—")+'</td><td>'+escapeHTML(words(day.status))+'</td><td>'+integer(day.universe_count)+'</td><td>'+integer(day.selected_count)+'</td><td>'+integer(day.observed_count)+'</td><td class="numeric">'+fractionAsPercent(day.market_coverage)+'</td><td class="numeric">'+pct(day.market_open_close_pct)+'</td><td class="numeric">'+[day.advances,day.declines,day.unchanged].map(integer).join(" / ")+'</td><td>'+escapeHTML(day.unscorable_symbols?.length?day.unscorable_symbols.join(", "):"—")+'</td></tr>').join("");
    content+='<details><summary>Session coverage ('+run.days.length+')</summary><div class="table-scroll"><table><thead><tr><th>SIGNAL SESSION</th><th>OUTCOME SESSION</th><th>STATUS</th><th>UNIVERSE</th><th>SELECTED</th><th>OBSERVED</th><th>COVERAGE</th><th>COVERED MARKET MOVE</th><th>UP / DOWN / FLAT</th><th>UNSCORABLE STOCKS</th></tr></thead><tbody>'+days+'</tbody></table></div></details>';
  }
  setHTML("bt-summary",content);
  const rows=run.rows||[];
  if(rows.length){
    const body=rows.map(backtestOutcome).join("");
    setHTML("bt-outcomes",'<table><thead><tr><th>STOCK DETAILS</th><th>SIGNAL</th><th>NEXT SESSION</th><th>SELECTION / BIAS</th><th>SHORTLIST SAMPLE</th><th>NEXT OPEN · ₹</th><th>NEXT CLOSE · ₹</th><th>CASH MOVE</th><th>DIRECTIONAL GROSS</th><th>DIRECTIONAL NET</th><th>OUTCOME STATUS</th><th>SPLIT</th></tr></thead><tbody>'+body+'</tbody></table>');
  }else setHTML("bt-outcomes",Object.keys(filters).length
    ?'<p class="history-caption">No stored outcomes match these filters.</p>'
    :'<p class="history-caption">No stock outcomes on this page. Check session coverage for unavailable data.</p>');
  const offset=Number(run.offset)||0,total=Number(run.total_rows)||0;
  const label=Object.keys(filters).length?" matching outcomes":" outcomes";
  $("bt-page").textContent=rows.length?(offset+1)+"–"+(offset+rows.length)+" of "+integer(total)+label:"0"+label;
  $("bt-prev").disabled=offset===0;$("bt-next").disabled=offset+rows.length>=total;
}
async function backtestPage(id,offset=0,filters=btRun?.id===id?btRun.filters||{}:{}){
  const request=++btRequest;
  $("bt-prev").disabled=true;$("bt-next").disabled=true;
  try{
    const query=new URLSearchParams({offset:Math.max(0,offset),limit:btPageSize});
    if(filters.symbol)query.set("symbol",filters.symbol);
    if(filters.signal_session)query.set("signal_session",filters.signal_session);
    if(filters.selected_only)query.set("selected_only","true");
    const run=await api("/api/backtests/"+encodeURIComponent(id)+"?"+query);
    if(request!==btRequest)return;
    renderBacktest(run);
    $("bt-feedback").textContent="";
  }catch(error){
    if(request!==btRequest)return;
    if(btRun){$("bt-runs").value=btRun.id;renderBacktest(btRun);}
    throw error;
  }
}
async function loadBacktests(preferred){
  const request=++btRequest;
  const result=await api("/api/backtests");
  if(request!==btRequest)return;
  const runs=result.runs||[], picker=$("bt-runs");
  if(preferred?.id&&!runs.some(run=>run.id===preferred.id))runs.unshift(preferred);
  picker.replaceChildren(...runs.map(run=>new Option((run.start||"—")+" to "+(run.end||"—")+" · "+words(run.status)+" · "+timeLabel(run.created_at)+" IST · "+run.id.slice(0,8),run.id)));
  picker.disabled=!runs.length;
  const id=[preferred?.id,btRun?.id,runs[0]?.id].find(value=>value&&runs.some(run=>run.id===value));
  if(id){picker.value=id;await backtestPage(id);}else renderBacktest(null);
}
$("bt-runs").addEventListener("change",event=>backtestPage(event.target.value).catch(error=>$("bt-feedback").textContent=error.message));
$("bt-filter-form").addEventListener("submit",event=>{
  event.preventDefault();
  if(!btRun)return;
  const filters={symbol:$("bt-symbol").value.trim().toUpperCase(),signal_session:$("bt-signal").value,
    selected_only:$("bt-sample").value==="selected"};
  backtestPage(btRun.id,0,filters).catch(error=>$("bt-feedback").textContent=error.message);
});
$("bt-clear").addEventListener("click",()=>{
  if(btRun)backtestPage(btRun.id,0,{}).catch(error=>$("bt-feedback").textContent=error.message);
});
$("bt-prev").addEventListener("click",()=>backtestPage(btRun.id,(btRun.offset||0)-btPageSize).catch(error=>$("bt-feedback").textContent=error.message));
$("bt-next").addEventListener("click",()=>backtestPage(btRun.id,(btRun.offset||0)+btPageSize).catch(error=>$("bt-feedback").textContent=error.message));
$("backtest-form").addEventListener("submit",async event=>{
  event.preventDefault();
  const start=$("bt-start").value,end=$("bt-end").value,holdout=$("bt-holdout").value;
  if(!start||!end||start>end){$("bt-feedback").textContent="Choose a last session on or after the first session.";return;}
  if(holdout && (holdout<start||holdout>end)){$("bt-feedback").textContent="Choose a holdout date within the selected range.";return;}
  const payload={start,end,limit:Number($("bt-limit").value),cost_bps:Number($("bt-cost").value)};
  if(holdout)payload.holdout_start=holdout;
  $("bt-submit").disabled=true;$("bt-feedback").textContent="Evaluating completed sessions and their following-session outcomes…";
  try{const run=await api("/api/backtests","POST",payload);await loadBacktests(run);$("bt-feedback").textContent="Saved backtest · "+words(run.status);}
  catch(error){$("bt-feedback").textContent=error.message;}finally{$("bt-submit").disabled=false;}
});
$("fetch-eod").addEventListener("click",async()=>{
  const session=$("import-session").value;
  if(!session){$("import-session").reportValidity();return;}
  $("fetch-eod").disabled=true;$("import-submit").disabled=true;
  $("import-feedback").className="form-feedback";$("import-feedback").textContent="Fetching NSE cash and derivatives reports for "+session+"…";
  try{const result=await api("/api/research/fetch","POST",{session});await loadResearch();$("import-feedback").className="form-feedback success";$("import-feedback").textContent=result.message||("Exchange reports for "+session+(result.already_imported?" were already imported.":" are available to scan."));}
  catch(error){$("import-feedback").textContent=error.message;}finally{$("fetch-eod").disabled=false;$("import-submit").disabled=false;}
});

start();

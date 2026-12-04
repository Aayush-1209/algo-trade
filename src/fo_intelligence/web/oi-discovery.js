/* Automatic discovery and prospective encounters. No order or paper-fill actions. */
window.OIDiscovery = (() => {
  let deps, enabled=false, sequence=0, refreshSequence=0, pending=false, refreshing=false;
  let stamp=-Infinity, snapshot={}, result=null, selectedSession='';
  const $=id=>document.getElementById(id);
  const array=value=>Array.isArray(value)?value:[];
  const e=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const numeric=value=>value!==null&&value!==undefined&&value!==''&&typeof value!=='boolean'&&Number.isFinite(Number(value));
  const n=(value,kind='fmt')=>numeric(value)?e(deps[kind]?deps[kind](Number(value)):Number(value).toLocaleString('en-IN')):'—';
  const count=value=>Array.isArray(value)?value.length:numeric(value)?Number(value):null;
  const human=value=>String(value??'').replaceAll('_',' ');
  const strings=value=>array(value).map(v=>typeof v==='string'?v:v?.reason||v?.detail||'').filter(Boolean);
  const day=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value??''))?String(value):'';
  const stateLabels={watching:'Watching',approaching:'Approaching level',touch:'Level touched',overshoot:'Moved through level',rejection:'Rejection observed',accepted_break:'Break accepted',retest:'Retest observed',continuation:'Continuation observed',oi_burst:'OI burst observed',interrupted:'Observation interrupted',session_closed:'Session ended'};
  function time(value){
    if(!value||!Number.isFinite(new Date(value).getTime()))return '—';
    return e(deps.timeLabel?deps.timeLabel(value):new Date(value).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}));
  }
  function html(id,value){
    const node=$(id);if(!node||node.innerHTML===value)return;
    const open=typeof node.querySelectorAll==='function'?[...node.querySelectorAll('details[open][data-discovery-key]')].map(d=>d.dataset.discoveryKey):[];
    node.innerHTML=value;
    if(open.length)node.querySelectorAll('details[data-discovery-key]').forEach(d=>{d.open=open.includes(d.dataset.discoveryKey);});
  }
  function badge(row){
    const label=row.status==='eligible'?'Qualified · complete':row.status==='provisional'?'Provisional · unverified':row.status==='excluded'?'Excluded':'Qualification unavailable';
    return `<span class="pill ${row.status==='eligible'?'good':row.status==='provisional'?'warn':''}">${label}</span>`;
  }
  function quoteFor(row){
    const current=array(snapshot.discovery_rows).concat(array(snapshot.rows)).find(r=>r.symbol===row.symbol);
    return (snapshot.mode!=='demo'&&(current?.equity||current?.cash))||result?.monitoring?.quotes?.[row.symbol]||row.cash||row.equity||null;
  }
  function references(row,side){
    return array(row.levels).filter(l=>l.side===side&&numeric(l.strike)&&Number(l.strike)>0&&numeric(l.raw_oi)&&Number(l.raw_oi)>0);
  }
  function levelCell(row,side){
    const levels=references(row,side);
    if(!levels.length)return '<span class="muted">No positive observed level</span>';
    const strongest=[...levels].sort((a,b)=>Number(b.raw_oi)-Number(a.raw_oi)||Number(a.strike)-Number(b.strike))[0];
    const nearby=levels.filter(l=>strings(l.reference_reasons).some(r=>r.startsWith('nearby_')))
      .sort((a,b)=>(numeric(a.distance_pct)?Math.abs(Number(a.distance_pct)):Infinity)-(numeric(b.distance_pct)?Math.abs(Number(b.distance_pct)):Infinity))[0];
    return `<strong class="${side==='CE'?'call-text':'put-text'}">₹${n(strongest.strike)}</strong><small>Largest observed ${side} · ${n(strongest.raw_oi,'integer')} source OI</small>${nearby?`<small>Nearby reference ₹${n(nearby.strike)} · ${n(nearby.distance_pct,'pct')} at prior close</small>`:'<small>Nearby qualification unavailable</small>'}`;
  }
  function evidence(row){
    const full=numeric(row.total_expiry_oi_units)?`Verified full-expiry CE + PE: ${n(row.total_expiry_oi_units,'integer')} underlying units.`:'Full-expiry CE + PE total unavailable; observed rows do not establish completeness.';
    const issues=strings(row.issues).concat(strings(row.exclusions));
    const refs=array(row.levels).filter(l=>strings(l.reference_reasons).length);
    return `<details data-discovery-key="${e(row.symbol)}"><summary>Why watch / data limits</summary><p>${full}</p><p>Observed CE ${n(row.observed_call_oi_raw,'integer')} · PE ${n(row.observed_put_oi_raw,'integer')} source OI. Units: ${e(human(row.oi_unit)||'unverified')}.</p><p>Mean cash turnover: ₹${n(row.mean_cash_turnover_inr)}${numeric(row.history_count)?` · ${n(row.history_count,'integer')} / ${n(row.expected_history,'integer')} source sessions`:''}.</p>${issues.length?`<ul>${issues.map(issue=>`<li>${e(human(issue))}</li>`).join('')}</ul>`:'<p>Recorded eligibility checks passed.</p>'}${refs.length?`<p>Frozen references, relative to prior close:</p><ul>${refs.map(l=>`<li>${e(l.side)} ₹${n(l.strike)} · ${n(l.raw_oi,'integer')} source OI · ${n(l.distance_pct,'pct')} · ${e(strings(l.reference_reasons).map(human).join(', '))}</li>`).join('')}</ul>`:''}</details>`;
  }
  function drawPool(){
    const report=result?.report;
    if(!report){html('oi-discovery-opportunities','<div class="empty"><h3>Waiting for discovery inputs</h3><p>Import the completed cash and F&amp;O sessions in Evening shortlist. Discovery prepares automatically; use Refresh after imports to recheck.</p></div>');return;}
    const rows=array(report.results), candidates=rows.filter(r=>r.status!=='excluded');
    candidates.sort((a,b)=>(a.status==='eligible'?0:1)-(b.status==='eligible'?0:1)||String(a.symbol).localeCompare(String(b.symbol)));
    const excluded=rows.filter(r=>r.status==='excluded');
    const body=candidates.length?`<div class="table-scroll"><table class="oi-discovery-table"><thead><tr><th>Stock / selected expiry</th><th>Latest cash · ₹</th><th>Call levels · CE</th><th>Put levels · PE</th><th>Qualification / evidence</th></tr></thead><tbody>${candidates.map(row=>{
      const q=quoteFor(row), company=row.company||row.company_name||array(snapshot.rows).find(r=>r.symbol===row.symbol)?.company_name;
      return `<tr><td><strong>${e(row.symbol)}</strong><small>${e(company||'Company name unavailable')}</small><small>Expiry ${e(row.expiry||'unavailable')}</small></td><td><strong>${n(q?.price)}</strong><small title="${e(q?.source_time||q?.exchange_time||q?.received_at||'Source time unavailable')}">${q?`${e(human(q.quality)||'Quality unavailable')} · ${time(q.source_time||q.exchange_time||q.received_at)} IST`:'Waiting for cash observation'}</small><small>Prior close ₹${n(row.previous_close)}</small></td><td>${levelCell(row,'CE')}</td><td>${levelCell(row,'PE')}</td><td>${badge(row)}${evidence(row)}</td></tr>`;
    }).join('')}</tbody></table></div>`:'<div class="empty"><h3>No qualified or provisional candidates</h3><p>The imported universe did not pass the recorded discovery checks. Review exclusions below when available.</p></div>';
    html('oi-discovery-opportunities',body+(excluded.length?`<details class="oi-discovery-excluded" data-discovery-key="excluded"><summary>${n(excluded.length,'integer')} excluded stocks · inspect reasons</summary><ul>${excluded.map(r=>`<li><strong>${e(r.symbol)}</strong> · ${e(strings(r.exclusions).concat(strings(r.issues)).map(human).join('; ')||'Recorded exclusion')}</li>`).join('')}</ul></details>`:''));
  }
  function outcome(event,minutes){
    const item=event.outcomes?.horizons?.[minutes]??event.outcomes?.[minutes];
    if(!item||item.status==='pending')return '<span class="muted">Awaiting</span>';
    if(item.status==='not_applicable')return '<span title="No directional outcome is defined for this event">—</span>';
    const value=item.directional_pct??item.cash_change_pct??item.move_pct;
    if(!['available','observed','partial'].includes(item.status)||!numeric(value))return `<span title="${e(item.reason||'Comparable cash path unavailable')}">Unavailable</span>`;
    return `<span title="${e(item.reason||'Recorded directional underlying-stock movement')}">${n(value,'pct')}${item.status==='partial'?' · partial':''}</span>`;
  }
  function drawEvents(){
    const history=result?.encounters, all=array(history?.events), filter=String($('oi-discovery-symbol').value||'').trim().toUpperCase();
    const events=all.filter(event=>!filter||String(event.symbol??'').toUpperCase().includes(filter)).slice(-200).reverse();
    $('oi-discovery-history-status').textContent=`${history?.session||selectedSession||'Current session'} · ${events.length} displayed of ${all.length} returned events${all.length>=200?' · latest 200; earlier events may be outside this view':''}. ${array(history?.parents).length} retained levels. ${history?.status?human(history.status)+'. ':''}`;
    if(!events.length){html('oi-discovery-events',`<div class="empty"><h3>${filter?'No events match this stock filter':'No saved encounters for this session'}</h3><p>Capture begins after activation while the app and Kite are running. Earlier opening moves and encounters are not reconstructed.</p></div>`);return;}
    html('oi-discovery-events',`<div class="table-scroll"><table class="oi-discovery-table oi-encounter-table"><thead><tr><th>Stock / frozen level</th><th>Observed event · IST</th><th>Cash · ₹</th><th>Contract OI · source units</th><th>5m stock move*</th><th>15m stock move*</th><th>30m stock move*</th><th>Evidence</th></tr></thead><tbody>${events.map(event=>`<tr><td><strong>${e(event.symbol)} · ₹${n(event.level)}</strong><small>${e(event.side||'Side unavailable')}${event.expiry?` · ${e(event.expiry)}`:''}</small><small>${event.eligibility==='eligible'?'Qualified source':event.eligibility==='provisional'?'Provisional source':'Source qualification unavailable'}</small></td><td><strong>${e(stateLabels[event.state]||human(event.state)||'Recorded observation')}</strong><small>${time(event.confirmed_at||event.source_time)} IST</small></td><td>${n(event.price)}</td><td>${n(event.oi,'integer')}<small>Δ ${n(event.oi_change,'integer')} · ${n(event.oi_change_pct,'pct')}</small><small>${numeric(event.window)?`${n(event.window,'integer')} minute comparison`:e(typeof event.window==='string'?human(event.window):'Recorded comparison window')}</small></td>${[5,15,30].map(minutes=>`<td>${outcome(event,minutes)}</td>`).join('')}<td class="oi-encounter-reason">${e(event.reason||'No additional evidence recorded')}<small>${event.direction?`Hypothesis: ${e(human(event.direction))}`:'No directional hypothesis recorded'}</small></td></tr>`).join('')}</tbody></table></div>`);
  }
  function draw(value){
    result=value&&typeof value==='object'?value:{};
    const report=result.report, counts=report?.counts||{}, monitoring=result.monitoring||{};
    const message=result.message||(!report?'No prepared report is available yet.':'Frozen prior-session levels; subsequent observations are recorded prospectively.');
    $('oi-discovery-status').textContent=`${human(result.status)||'Discovery status unavailable'} · ${message}`;
    $('oi-discovery-source').textContent=report?`Target ${report.target_session||'unavailable'} · active session ${monitoring.active_session||result.active_session||'unavailable'} · source close ${report.source_session||'unavailable'} · information cutoff ${report.as_of||'unavailable'}${result.prepared_at?` · prepared ${result.prepared_at}`:''}`:'Complete the required source imports to prepare a report.';
    html('oi-discovery-counts',`<div><span>Discovery qualification</span><strong>${n(counts.eligible,'integer')} qualified · ${n(counts.provisional,'integer')} provisional · ${n(counts.excluded,'integer')} excluded</strong></div><div><span>Monitoring coverage · separate from qualification</span><strong>${n(count(monitoring.cash_symbols),'integer')} cash stocks · ${n(count(monitoring.option_symbols),'integer')} option-covered stocks · ${n(count(monitoring.capacity_waiting),'integer')} waiting for capacity</strong><small>${n(monitoring.token_count,'integer')} / ${n(monitoring.limit,'integer')} subscription tokens</small></div>`);
    const sessions=[...new Set([selectedSession,...array(result.encounters?.sessions),result.encounters?.session].map(day).filter(Boolean))].sort().reverse();
    html('oi-discovery-session','<option value="">Current session</option>'+sessions.map(s=>`<option value="${e(s)}">${e(s)}</option>`).join(''));
    $('oi-discovery-session').value=selectedSession;
    drawPool();drawEvents();
  }
  async function load(force=false){
    if(!enabled||(!force&&(pending||refreshing||Date.now()-stamp<15000)))return;
    const ticket=++sequence, requestedSession=selectedSession;pending=true;stamp=Date.now();
    $('oi-discovery-status').textContent='Loading OI discovery and saved encounters…';
    try{
      const value=await deps.api('/api/oi-discovery'+(requestedSession?`?${new URLSearchParams({session:requestedSession})}`:''));
      if(enabled&&ticket===sequence&&requestedSession===selectedSession)draw(value);
    }catch(error){
      if(enabled&&ticket===sequence){$('oi-discovery-status').textContent=`Discovery unavailable. ${error?.message||'The local server could not return this view.'} If the running server predates this feature, restart it after updating.`;}
    }finally{if(ticket===sequence)pending=false;}
  }
  async function refresh(){
    if(!enabled||refreshing)return;
    const ticket=++refreshSequence;sequence++;pending=false;refreshing=true;$('oi-discovery-refresh').disabled=true;
    $('oi-discovery-status').textContent='Rechecking imported sessions and preparing discovery…';
    try{
      await deps.api('/api/oi-discovery/refresh','POST',{});
      if(enabled&&ticket===refreshSequence)await load(true);
    }catch(error){if(enabled&&ticket===refreshSequence)$('oi-discovery-status').textContent=`Discovery refresh unavailable. ${error?.message||'Please retry after importing the required sessions.'}`;}
    finally{if(ticket===refreshSequence){refreshing=false;$('oi-discovery-refresh').disabled=false;}}
  }
  function init(features,dependencies){
    deps=dependencies;enabled=features?.oi_discovery===true;sequence++;refreshSequence++;pending=false;refreshing=false;stamp=-Infinity;result=null;snapshot={};selectedSession='';
    const panel=$('oi-discovery-panel');if(!panel){enabled=false;return;}panel.hidden=!enabled;if(!enabled)return;
    panel.innerHTML=`<div class="panel-head"><div><h2>OI opportunities</h2><p>Liquid-stock discovery from frozen prior-close option levels.</p></div><button id="oi-discovery-refresh" type="button" class="button secondary">Refresh after imports</button></div><p class="oi-discovery-rule">Qualification requires CE + PE OI strictly above 10 lakh underlying units in one expiry, verified complete coverage, and the recorded cash-liquidity checks. Provisional rows have unresolved evidence; observed partial sums are not full-expiry totals.</p><p id="oi-discovery-status" class="oi-discovery-status" role="status" aria-live="polite">Waiting for the first dashboard update…</p><div id="oi-discovery-counts" class="oi-discovery-counts"></div><p id="oi-discovery-source" class="oi-discovery-source"></p><div id="oi-discovery-opportunities"></div><div class="oi-discovery-history-head"><div><h3>Recorded encounters</h3><p>Crosses retain their original level so later retests remain visible.</p></div><div class="oi-discovery-filters"><label>Session<select id="oi-discovery-session"><option value="">Current session</option></select></label><label>Filter stock<input id="oi-discovery-symbol" type="search" placeholder="Symbol" autocomplete="off" maxlength="40"></label><button id="oi-discovery-reload" type="button" class="button secondary">Reload observations</button></div></div><p id="oi-discovery-history-status" class="oi-discovery-source"></p><div id="oi-discovery-events"></div><p class="panel-foot">*5/15/30-minute outcomes are sampled underlying-stock movement in the recorded hypothesis direction, before costs; they are not option P&amp;L or trade wins. Capture starts after activation and does not reconstruct earlier opening moves. Repeated encounters are not independent trades.</p>`;
    $('oi-discovery-refresh').onclick=refresh;
    $('oi-discovery-reload').onclick=()=>load(true);
    $('oi-discovery-session').onchange=()=>{selectedSession=day($('oi-discovery-session').value);result=null;html('oi-discovery-events','');html('oi-discovery-opportunities','');html('oi-discovery-counts','');$('oi-discovery-source').textContent='';$('oi-discovery-history-status').textContent='Loading selected session…';load(true);};
    $('oi-discovery-symbol').oninput=drawEvents;
  }
  return {init,update(data){if(!enabled)return;snapshot=data||{};if(result)drawPool();load();}};
})();

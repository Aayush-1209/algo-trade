/* Automatic discovery and prospective encounters. No order or paper-fill actions. */
window.OIDiscovery = (() => {
  let deps, enabled=false, sequence=0, refreshSequence=0, pending=false, refreshing=false;
  let stamp=-Infinity, snapshot={}, result=null, selectedSession='', poolPage=0, eventPage=0, eventOffset=0;
  const poolSize=20, eventSize=10;
  const $=id=>document.getElementById(id);
  const array=value=>Array.isArray(value)?value:[];
  const e=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const numeric=value=>(typeof value==='number'||typeof value==='string'&&value.trim()!=='')&&Number.isFinite(Number(value));
  const n=(value,kind='fmt')=>numeric(value)?e(deps[kind]?deps[kind](Number(value)):Number(value).toLocaleString('en-IN')):'—';
  const count=value=>Array.isArray(value)?value.length:numeric(value)?Number(value):null;
  const human=value=>String(value??'').replaceAll('_',' ');
  const strings=value=>array(value).map(v=>typeof v==='string'?v:v?.reason||v?.detail||'').filter(Boolean);
  const day=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value??''))?String(value):'';
  const stateLabels={waiting:'Waiting',near_level:'Near top OI · unconfirmed',watching:'Watching',opening_zone:'Opened near level',opening_reaction:'Opening reaction observed',approaching:'Approaching level',touch:'Level touched',overshoot:'Moved through level',rejection:'Rejection observed',accepted_break:'Break accepted',retest:'Retest observed',continuation:'Continuation observed',oi_burst:'OI burst observed',interrupted:'Observation interrupted',session_closed:'Session ended'};
  const istDay=value=>value&&Number.isFinite(new Date(value).getTime())?new Date(new Date(value).getTime()+19800000).toISOString().slice(0,10):'';
  const stampOf=quote=>quote?.source_time||quote?.exchange_time;
  const symbolFilter=()=>String($('oi-discovery-symbol')?.value||'').trim().toUpperCase();
  const matchesSymbol=row=>!symbolFilter()||String(row.symbol??'').toUpperCase().includes(symbolFilter());
  const patternOnly=()=>$('oi-discovery-pattern').checked;
  function matchesEvent(event){
    const state=$('oi-discovery-event-state').value||'all';
    return matchesSymbol(event)&&(state==='all'||event.state===state)
      &&(!patternOnly()||event.strategy_match?.status==='observed_match');
  }
  function strategyEvidence(event){
    const match=event.strategy_match;
    if(!match)return ['rejection','opening_reaction'].includes(event.state)?'<small>Pattern assessment unavailable for this saved event.</small>':'';
    if(match.status==='not_applicable')return '';
    const label=match.label||human(match.status)||'Pattern assessment unavailable';
    return `<span class="pill ${match.status==='observed_match'?'oi-pattern-match':''}">${e(label)}</span>${match.reason?`<small>${e(match.reason)}</small>`:''}${match.status==='observed_match'?'<small>Observed research pattern · not a trade recommendation. Source qualification remains separate.</small>':''}`;
  }
  function currentReport(){
    const target=day(result?.report?.target_session), active=day(result?.monitoring?.active_session||result?.active_session);
    return !!target&&target===active&&!result?.stale&&result?.mode!=='demo'&&snapshot.mode!=='demo'
      &&(!selectedSession||target===selectedSession)
      &&(!result?.current_session||target===day(result.current_session))&&(!snapshot.now||target===istDay(snapshot.now));
  }
  function reportScope(){
    const target=day(result?.report?.target_session);
    if(!target)return 'unavailable';
    if(result?.mode==='demo'||snapshot.mode==='demo')return 'demo';
    const today=istDay(snapshot.now)||day(result?.current_session)||day(result?.monitoring?.active_session||result?.active_session);
    if(selectedSession&&selectedSession!==target)return 'historical';
    if(today&&target<today)return 'historical';
    if(today&&target>today)return 'upcoming';
    if(result?.stale)return 'stale';
    return currentReport()?'current':target===today?'inactive':'unavailable';
  }
  function activationForReport(){
    const activation=result?.monitoring?.activation;
    return activation&&(activation.target_session===result?.report?.target_session
      ||!activation.target_session&&reportScope()==='inactive')?activation:null;
  }
  function drawMonitoring(){
    const scope=reportScope(), monitoring=result?.monitoring||{}, activation=activationForReport();
    let title='Monitoring status unavailable', detail='A prepared report and live activation status are needed before this view can show prospective encounters.';
    if(scope==='current'){
      title=activation?.state==='session_closed'?'Session closed · saved observations':'References active for this session';
      detail=activation?.state==='session_closed'?'The cash session has ended. Saved observations remain available; a retained reference does not imply current market capture.':'Subscriptions and source qualification are separate. Active references still need comparable recorded cash and option observations.';
    }else if(scope==='inactive'){
      title=activation?.state==='failed'?'Monitoring activation failed':activation?.state==='session_closed'?'Session closed · monitoring was not activated':'Monitoring is not active for this session';
      detail='The report is prepared, but this cohort is not recording encounters. An empty history does not mean that no stock reached an OI level.';
    }else if(scope==='historical'){
      title='Historical session · saved evidence';detail='Current quotes and current activation diagnostics are hidden for this report.';
    }else if(scope==='upcoming'){
      title='Prepared for an upcoming session';detail='References activate on their target trading date while the app is running. Connect Kite before the open to capture the opening minute.';
    }else if(scope==='stale'){
      title='Report marked stale';detail='Live cash is hidden until a comparable current-session report is available.';
    }else if(scope==='demo'){
      title='Demo mode';detail='Live discovery monitoring is unavailable in this mode.';
    }
    const showDiagnostics=scope==='current'||scope==='inactive';
    const diagnostics=showDiagnostics?[
      activation?.state?`Activation: ${human(activation.state)}${activation.reason?` · ${activation.reason}`:''}`:'',
      monitoring.observer_status?`Observer: ${monitoring.observer_status}`:'',
      result?.preparation_error?`Preparation: ${result.preparation_error}`:''
    ].filter(Boolean):[];
    html('oi-discovery-monitoring',`<strong>${e(title)}</strong><p>${e(detail)}</p>${diagnostics.map(text=>`<p>${e(text)}</p>`).join('')}${showDiagnostics&&activation?.checked_at?`<small>Activation checked ${e(istDay(activation.checked_at))} ${time(activation.checked_at)} IST</small>`:''}`);
  }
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
    if(!currentReport())return null;
    const current=array(snapshot.discovery_rows).concat(array(snapshot.rows)).find(r=>r.symbol===row.symbol);
    return [current?.equity||current?.cash,result?.monitoring?.quotes?.[row.symbol]]
      .filter(q=>q&&istDay(stampOf(q))===result.report.target_session)
      .sort((a,b)=>new Date(stampOf(b))-new Date(stampOf(a)))[0]||null;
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
    return `<details data-discovery-key="${e(row.symbol)}"><summary>Why watch / data limits</summary><p>${full}</p><p>Observed CE ${n(row.observed_call_oi_raw,'integer')} · PE ${n(row.observed_put_oi_raw,'integer')} source OI. Units: ${e(human(row.oi_unit)||'unverified')}.</p><p>Mean cash turnover: ₹${n(row.mean_cash_turnover_inr)}${numeric(row.history_count)?` · ${n(row.history_count,'integer')} / ${n(row.expected_history,'integer')} source sessions`:''}.</p>${issues.length?`<ul>${issues.map(issue=>`<li>${e(human(issue))}</li>`).join('')}</ul>`:row.status==='eligible'?'<p>Recorded eligibility checks passed.</p>':'<p>Qualification evidence is unavailable.</p>'}<p>Option tradability has not been assessed from these closing OI levels.</p>${refs.length?`<p>Frozen references, relative to prior close:</p><ul>${refs.map(l=>`<li>${e(l.side)} ₹${n(l.strike)} · ${n(l.raw_oi,'integer')} source OI · ${n(l.distance_pct,'pct')} · ${e(strings(l.reference_reasons).map(human).join(', '))}</li>`).join('')}</ul>`:''}</details>`;
  }
  function pages(id,page,total,size){
    const start=total?page*size+1:0, end=Math.min((page+1)*size,total);
    $(id+'-range').textContent=`${start}–${end} of ${total} matching ${id.endsWith('pool')?'stocks':'events'}`;
    $(id+'-previous').disabled=page===0;$(id+'-next').disabled=end>=total;
  }
  function pagination(id,label){
    return `<nav class="oi-discovery-pagination" aria-label="${label}"><button id="${id}-previous" type="button" class="button secondary" disabled>Previous</button><span id="${id}-range" aria-live="polite">0–0</span><button id="${id}-next" type="button" class="button secondary" disabled>Next</button></nav>`;
  }
  function drawPool(){
    const report=result?.report;
    if(!report){pages('oi-discovery-pool',0,0,poolSize);html('oi-discovery-opportunities','<div class="empty"><h3>Waiting for discovery inputs</h3><p>Import the completed cash and F&amp;O sessions in Evening shortlist. Discovery prepares automatically; use Refresh after imports to recheck.</p></div>');return;}
    const rows=array(report.results), qualification=$('oi-discovery-qualification').value||'all';
    const gates=currentReport()?result?.monitoring?.candidate_filters:null;
    const candidates=rows.filter(r=>r.status!=='excluded'&&matchesSymbol(r)&&(qualification==='all'||r.status===qualification)&&(!gates||gates[r.symbol]?.status==='passed'));
    candidates.sort((a,b)=>(a.status==='eligible'?0:1)-(b.status==='eligible'?0:1)||String(a.symbol).localeCompare(String(b.symbol)));
    const excluded=rows.filter(r=>r.status==='excluded'&&matchesSymbol(r));
    poolPage=Math.min(poolPage,Math.max(0,Math.ceil(candidates.length/poolSize)-1));pages('oi-discovery-pool',poolPage,candidates.length,poolSize);
    const scope=reportScope(), cashHeading={current:'Latest cash',inactive:'Current session · monitoring inactive',upcoming:'Upcoming session',historical:'Historical report',stale:'Stale report',demo:'Demo report',unavailable:'Report cash'}[scope];
    const missingQuote=scope==='inactive'?'Waiting for monitoring activation':scope==='upcoming'?'Live cash begins on the target session':currentReport()?'Waiting for same-session cash observation':'Live cash hidden for this report';
    const body=candidates.length?`<div class="table-scroll"><table class="oi-discovery-table"><thead><tr><th>Stock / selected expiry</th><th>${cashHeading} · ₹</th><th>Call levels · CE</th><th>Put levels · PE</th><th>Qualification / evidence</th></tr></thead><tbody>${candidates.slice(poolPage*poolSize,(poolPage+1)*poolSize).map(row=>{
      const q=quoteFor(row), company=row.company||row.company_name||array(snapshot.rows).find(r=>r.symbol===row.symbol)?.company_name;
      return `<tr><td><strong>${e(row.symbol)}</strong><small>${e(company||'Company name unavailable')}</small><small>Expiry ${e(row.expiry||'unavailable')}</small></td><td><strong>${n(q?.price)}</strong><small title="${e(stampOf(q)||'Source time unavailable')}">${q?`${e(human(q.quality)||'Quality unavailable')} · ${e(istDay(stampOf(q)))} ${time(stampOf(q))} IST`:missingQuote}</small><small>Prior close ₹${n(row.previous_close)}</small></td><td>${levelCell(row,'CE')}</td><td>${levelCell(row,'PE')}</td><td>${badge(row)}${evidence(row)}</td></tr>`;
    }).join('')}</tbody></table></div>`:'<div class="empty"><h3>No candidates match these filters</h3><p>Adjust the qualification or stock filter. Excluded stocks remain available below.</p></div>';
    html('oi-discovery-opportunities',body+(excluded.length?`<details class="oi-discovery-excluded" data-discovery-key="excluded"><summary>${n(excluded.length,'integer')} excluded stocks · inspect reasons</summary><ul>${excluded.map(r=>`<li><strong>${e(r.symbol)}</strong> · ${e(strings(r.exclusions).concat(strings(r.issues)).map(human).join('; ')||'Recorded exclusion')}</li>`).join('')}</ul></details>`:''));
  }
  function drawNearLevels(){
    const gates=result?.monitoring?.candidate_filters;
    if(!currentReport()||!gates){
      html('oi-discovery-near','<p class="oi-discovery-source">Near-level watch needs a current active session and the updated liquid/OI screen. Saved history remains below.</p>');return;
    }
    const items=[];
    for(const row of array(result?.report?.results)){
      if(gates[row.symbol]?.status!=='passed'||!matchesSymbol(row))continue;
      const q=quoteFor(row);if(q?.quality!=='fresh'||!numeric(q.price)||Number(q.price)<=0)continue;
      for(const side of ['CE','PE'])for(const level of references(row,side)){
        if(!numeric(level.rank)||Number(level.rank)>3)continue;
        const distance=100*(Number(q.price)/Number(level.strike)-1);
        if(Math.abs(distance)<=1)items.push({row,q,level,side,distance});
      }
    }
    items.sort((a,b)=>Math.abs(a.distance)-Math.abs(b.distance)||a.row.symbol.localeCompare(b.row.symbol)||a.level.rank-b.level.rank);
    html('oi-discovery-near',['CE','PE'].map(side=>{
      const rows=items.filter(r=>r.side===side);
      return `<section><h3>Near top ${side==='CE'?'call':'put'} OI · ${rows.length}</h3><p class="oi-discovery-source">${side==='CE'?'Watch for downward rejection':'Watch for upward bounce'} · within 1% of a prior-close top-three ${side} level. Proximity is not confirmation.</p><div class="oi-discovery-state-grid">${rows.slice(0,8).map(({row,q,level,distance})=>`<article><strong>${e(row.symbol)} · ${side} ₹${n(level.strike)}</strong><span class="pill">${Math.abs(distance).toFixed(2)}% ${distance<0?'below':'above'} level</span><p>Cash ₹${n(q.price)} · ${time(stampOf(q))} IST</p><small>${side==='CE'&&distance>0?'Above call level: watch breakout/retest; rejection is not confirmed.':side==='PE'&&distance<0?'Below put level: wait for reclaim; support is not confirmed.':'Wait for observed contact and a confirmed reaction.'}</small><small>Prior-close ${side} OI rank ${n(level.rank,'integer')} · ${n(level.raw_oi,'integer')} source OI</small><small>Cash-liquidity / observed OI floor passed. Option execution liquidity unassessed.</small></article>`).join('')||'<p>No fresh screened stock is within this distance.</p>'}</div>${rows.length>8?`<small>Showing the nearest 8 of ${rows.length}; filter a stock to inspect it.</small>`:''}</section>`;
    }).join(''));
  }
  function outcome(event,minutes){
    const item=event.outcomes?.horizons?.[minutes]??event.outcomes?.[minutes];
    if(!item)return '<span class="muted">Unavailable</span>';
    if(item.status==='pending')return '<span class="muted">Awaiting</span>';
    if(item.status==='not_applicable')return '<span title="No directional outcome is defined for this event">—</span>';
    const directional=numeric(item.directional_pct), value=directional?item.directional_pct:item.cash_change_pct;
    if(!['available','observed','partial'].includes(item.status)||!numeric(value))return `<span title="${e(item.reason||'Comparable cash path unavailable')}">Unavailable</span>`;
    return `<span title="${e(item.reason||(directional?'Recorded movement in the hypothesis direction':'Recorded raw underlying-stock change'))}">${n(value,'pct')}${directional?'':' · raw'}${item.status==='partial'?' · partial':''}</span>`;
  }
  function drawStates(){
    const history=result?.encounters, parents=array(history?.parents), retained=count(history?.counts?.parents)??count(history?.parent_count)??parents.length;
    const states=parents.filter(p=>matchesSymbol(p)&&p.latest&&!p.closed&&!['waiting','watching','session_closed'].includes(p.state))
      .sort((a,b)=>(new Date(b.latest.confirmed_at).getTime()||0)-(new Date(a.latest.confirmed_at).getTime()||0));
    $('oi-discovery-state-status').textContent=`${history?.session||selectedSession||'Selected session'} · latest saved states among ${parents.length} returned / ${retained} retained levels${retained>parents.length?'; additional levels are outside this response':''}. Showing ${Math.min(states.length,8)} of ${states.length} matching active or interrupted states.`;
    html('oi-discovery-states',states.length?`<div class="oi-discovery-state-grid">${states.slice(0,8).map(p=>`<article><span class="pill ${p.state==='interrupted'?'warn':''}">${e(stateLabels[p.state]||human(p.state))}</span><strong>${e(p.symbol)} · ${e(p.side)} ₹${n(p.level)}</strong><small>Expiry ${e(p.expiry||'unavailable')} · ${p.eligibility==='eligible'?'Qualified':p.eligibility==='provisional'?'Provisional':'Qualification unavailable'}</small><p>Recorded cash ₹${n(p.latest.price)} · ${n(p.latest.distance_pct,'pct')} from level</p><small>${e(istDay(p.latest.source_time||p.latest.confirmed_at))} ${time(p.latest.source_time||p.latest.confirmed_at)} IST</small>${p.latest.reason?`<small>${e(p.latest.reason)}</small>`:''}</article>`).join('')}</div>`:'<p class="oi-discovery-source">No matching approaches or reactions are present in the returned latest states. The full returned event history remains below.</p>');
  }
  function drawEvents(){
    const history=result?.encounters, all=array(history?.events), state=$('oi-discovery-event-state').value||'all';
    const events=all.filter(matchesEvent).slice().reverse();
    const retained=count(history?.counts?.events)??count(history?.event_count)??all.length;
    eventPage=Math.min(eventPage,Math.max(0,Math.ceil(events.length/eventSize)-1));pages('oi-discovery-event',eventPage,events.length,eventSize);
    $('oi-discovery-event-previous').disabled=pending||refreshing||eventPage===0&&eventOffset===0;
    $('oi-discovery-event-next').disabled=pending||refreshing||(eventPage+1)*eventSize>=events.length&&!history?.has_more;
    const fullPattern=patternOnly()&&history?.pattern_only===true;
    const scope=fullPattern?`${retained} pattern matches across ${count(history.total_event_count)??retained} retained session events`:`${retained} retained events`;
    const batch=retained>all.length?` · batch ${eventOffset+1}–${eventOffset+all.length} newest-first; stock/state filters apply to this batch. Next/Previous reaches other batches`:'';
    const compatibility=patternOnly()&&!fullPattern?' Full-session pattern search activates after the next normal app restart; this running server filters only the returned batch.':'';
    $('oi-discovery-history-status').textContent=`${history?.session||selectedSession||'Current session'} · ${events.length} matching of ${all.length} returned / ${scope}${batch}. ${history?.status?human(history.status)+'. ':''}${fullPattern?'Pattern search covers the whole saved session. Other event states remain in the unfiltered history.':'All event states include interruptions and session endings.'}${compatibility}`;
    if(!events.length){
      const filtered=symbolFilter()||state!=='all'||patternOnly(), inactive=reportScope()==='inactive';
      const title=filtered?'No events match these filters':inactive?'No encounters · monitoring is inactive':'No saved encounters for this session';
      const explanation=inactive?'Check the monitoring status above. This is not evidence that no stock met the price-pattern conditions. ':currentReport()?'References are active; no encounters are saved in this returned history yet. ':'';
      html('oi-discovery-events',`<div class="empty"><h3>${title}</h3><p>${explanation}Capture begins after activation while the app and Kite are running. Earlier opening moves and encounters are not reconstructed.</p>${patternOnly()?`<p>This filter requires a saved OI-rejection pattern match. Older events without that assessment are not treated as matches. ${fullPattern?'The pattern search includes the whole saved session.':'This running server searches only the returned batch; restart the app normally to enable full-session search.'}</p>`:''}</div>`);return;
    }
    html('oi-discovery-events',`<div class="table-scroll"><table class="oi-discovery-table oi-encounter-table"><thead><tr><th>Stock / frozen level</th><th>Observed event · IST</th><th>Cash · ₹</th><th>Contract OI · source units</th><th>5m stock move*</th><th>15m stock move*</th><th>30m stock move*</th><th>Evidence</th></tr></thead><tbody>${events.slice(eventPage*eventSize,(eventPage+1)*eventSize).map(event=>{
      const parent=array(history?.parents).find(p=>p.id&&p.id===event.parent_id), expiry=event.expiry||event.option?.expiry||parent?.expiry;
      return `<tr><td><strong>${e(event.symbol)} · ₹${n(event.level)}</strong><small>${e(event.side||'Side unavailable')} · expiry ${e(expiry||'unavailable')}</small><small>${event.eligibility==='eligible'?'Qualified source':event.eligibility==='provisional'?'Provisional source':'Source qualification unavailable'}</small></td><td><strong>${e(stateLabels[event.state]||human(event.state)||'Recorded observation')}</strong><small>${e(istDay(event.confirmed_at||event.source_time))} ${time(event.confirmed_at||event.source_time)} IST</small></td><td>${n(event.price)}</td><td>${n(event.oi,'integer')}<small>Δ ${n(event.oi_change,'integer')} · ${n(event.oi_change_pct,'pct')}</small><small>${numeric(event.window)?`${n(event.window,'integer')} minute comparison`:e(typeof event.window==='string'?human(event.window):'Recorded comparison window')}</small></td>${[5,15,30].map(minutes=>`<td>${outcome(event,minutes)}</td>`).join('')}<td class="oi-encounter-reason">${strategyEvidence(event)}${e(event.reason||'No additional evidence recorded')}<small>${event.direction?`Hypothesis: ${e(human(event.direction))}`:'No directional hypothesis recorded'}</small></td></tr>`;
    }).join('')}</tbody></table></div>`);
  }
  function draw(value){
    result=value&&typeof value==='object'?value:{};
    const report=result.report, counts=report?.counts||{}, monitoring=result.monitoring||{};
    const liveGates=monitoring.candidate_filters, gateRows=Object.values(liveGates||{}), passed=gateRows.filter(g=>g.status==='passed').length;
    const message=result.message||(!report?'No prepared report is available yet.':'Frozen prior-session levels; subsequent observations are recorded prospectively.');
    $('oi-discovery-status').textContent=`${human(result.status)||'Discovery status unavailable'} · ${message}`;
    $('oi-discovery-source').textContent=report?`Target ${report.target_session||'unavailable'} · active session ${monitoring.active_session||result.active_session||'unavailable'} · source close ${report.source_session||'unavailable'} · information cutoff ${report.as_of||'unavailable'}${result.prepared_at?` · prepared ${result.prepared_at}`:''}`:'Complete the required source imports to prepare a report.';
    html('oi-discovery-counts',`${liveGates?`<div><span>Current liquid-stock / OI screen</span><strong>${passed} pass · ${gateRows.length-passed} awaiting or not passed</strong><small>Cash turnover ≥ ₹10 crore / 20 sessions · observed one-expiry OI > 10 lakh. Passing rows are shown below; source certification is separate.</small></div>`:''}<div><span>Prior-close source certification · ${n(array(report?.results).length,'integer')} source-universe stocks</span><strong>${n(counts.eligible,'integer')} qualified · ${n(counts.provisional,'integer')} provisional · ${n(counts.excluded,'integer')} excluded</strong><small>Provisional monitoring is research capture; it is not a certified filtered pool.</small></div><div><span>Monitoring coverage · session ${e(monitoring.active_session||'unavailable')}</span><strong>${n(count(monitoring.cash_symbols),'integer')} cash stocks · ${n(count(monitoring.option_symbols),'integer')} stocks with option-reference subscriptions · ${n(count(monitoring.capacity_waiting),'integer')} waiting for capacity</strong><small>${n(monitoring.token_count,'integer')} / ${n(monitoring.limit,'integer')} subscription tokens · coverage is separate from qualification</small></div>`);
    const sessions=[...new Set([selectedSession,...array(result.saved_sessions).map(s=>s.target_session),...array(result.encounters?.sessions),result.encounters?.session].map(day).filter(Boolean))].sort().reverse();
    html('oi-discovery-session','<option value="">Current session</option>'+sessions.map(s=>`<option value="${e(s)}">${e(s)}</option>`).join(''));
    $('oi-discovery-session').value=selectedSession;
    drawMonitoring();drawPool();drawNearLevels();drawStates();drawEvents();
  }
  async function load(force=false,offset=eventOffset,page=eventPage){
    if(!enabled||(!force&&(pending||refreshing||Date.now()-stamp<15000)))return;
    const ticket=++sequence, requestedSession=selectedSession, requestedOffset=offset, requestedPattern=patternOnly();pending=true;stamp=Date.now();
    $('oi-discovery-event-previous').disabled=true;$('oi-discovery-event-next').disabled=true;
    if(!result)$('oi-discovery-status').textContent='Loading OI discovery and saved encounters…';
    $('oi-discovery-refresh-status').textContent=result?'Checking for updated observations…':'';
    try{
      const query=new URLSearchParams();if(requestedSession)query.set('session',requestedSession);if(requestedOffset)query.set('offset',requestedOffset);if(requestedPattern)query.set('pattern_only','true');
      const value=await deps.api('/api/oi-discovery'+(query.toString()?`?${query}`:''));
      if(enabled&&ticket===sequence&&requestedSession===selectedSession&&requestedPattern===patternOnly()){
        eventOffset=numeric(value?.encounters?.offset)?Math.max(0,Number(value.encounters.offset)):requestedOffset;
        eventPage=page;draw(value);
      }
    }catch(error){
      if(enabled&&ticket===sequence){$('oi-discovery-status').textContent=`Discovery unavailable. ${error?.message||'The local server could not return this view.'} If the running server predates this feature, restart it after updating.`;}
    }finally{if(ticket===sequence){pending=false;$('oi-discovery-refresh-status').textContent='';if(enabled&&result)drawEvents();}}
  }
  function moveEvents(direction){
    if(pending||refreshing||!result)return;
    const history=result.encounters||{};
    const total=array(history.events).filter(matchesEvent).length;
    if(direction>0&&(eventPage+1)*eventSize<total){eventPage++;drawEvents();}
    else if(direction<0&&eventPage>0){eventPage--;drawEvents();}
    else if(direction>0&&history.has_more){load(true,eventOffset+(array(history.events).length||Number(history.limit)||200),0);}
    else if(direction<0&&eventOffset>0){load(true,Math.max(0,eventOffset-(Number(history.limit)||200)),Number.MAX_SAFE_INTEGER);}
  }
  async function refresh(){
    if(!enabled||refreshing)return;
    const ticket=++refreshSequence;sequence++;pending=false;refreshing=true;$('oi-discovery-refresh').disabled=true;
    $('oi-discovery-event-previous').disabled=true;$('oi-discovery-event-next').disabled=true;
    $('oi-discovery-status').textContent='Rechecking imported sessions and preparing discovery…';
    try{
      await deps.api('/api/oi-discovery/refresh','POST',{});
      if(enabled&&ticket===refreshSequence)await load(true,0,0);
    }catch(error){if(enabled&&ticket===refreshSequence)$('oi-discovery-status').textContent=`Discovery refresh unavailable. ${error?.message||'Please retry after importing the required sessions.'}`;}
    finally{if(ticket===refreshSequence){refreshing=false;$('oi-discovery-refresh').disabled=false;if(enabled&&result)drawEvents();}}
  }
  function init(features,dependencies){
    deps=dependencies;enabled=features?.oi_discovery===true;sequence++;refreshSequence++;pending=false;refreshing=false;stamp=-Infinity;result=null;snapshot={};selectedSession='';poolPage=0;eventPage=0;eventOffset=0;
    const panel=$('oi-discovery-panel');if(!panel){enabled=false;return;}panel.hidden=!enabled;if(!enabled)return;
    panel.innerHTML=`<div class="panel-head"><div><h2>OI opportunities</h2><p>Liquid-stock discovery from frozen prior-close option levels.</p></div><button id="oi-discovery-refresh" type="button" class="button secondary">Refresh after imports</button></div><p class="oi-discovery-rule">Qualification requires CE + PE OI strictly above 10 lakh underlying units in one expiry, verified complete coverage, and the recorded cash-liquidity checks. Provisional rows have unresolved evidence; observed partial sums are not full-expiry totals.</p><p id="oi-discovery-status" class="oi-discovery-status" role="status" aria-live="polite">Waiting for the first dashboard update…</p><p id="oi-discovery-refresh-status" class="oi-discovery-source" role="status"></p><div id="oi-discovery-monitoring" class="oi-discovery-monitoring" role="status"></div><div id="oi-discovery-counts" class="oi-discovery-counts"></div><p id="oi-discovery-source" class="oi-discovery-source"></p><div class="oi-discovery-toolbar oi-discovery-filters"><label>Session<select id="oi-discovery-session"><option value="">Current session</option></select></label><label>Filter stock<input id="oi-discovery-symbol" type="search" placeholder="Symbol" autocomplete="off" maxlength="40"></label><label>Source certification<select id="oi-discovery-qualification"><option value="all">Qualified and provisional</option><option value="eligible">Qualified only</option><option value="provisional">Provisional only</option></select></label><button id="oi-discovery-reload" type="button" class="button secondary">Reload observations</button></div><div id="oi-discovery-near" class="oi-discovery-near"></div>${pagination('oi-discovery-pool','Discovery stock pages')}<div id="oi-discovery-opportunities"></div><div class="oi-discovery-history-head"><div><h3>Latest recorded states</h3><p>Saved approaches, reactions and interruptions for the selected session.</p></div></div><p id="oi-discovery-state-status" class="oi-discovery-source"></p><div id="oi-discovery-states"></div><div class="oi-discovery-history-head"><div><h3>Recorded encounters</h3><p>Crosses retain their original level so later retests remain visible.</p></div><div class="oi-discovery-filters"><label class="oi-pattern-toggle"><input id="oi-discovery-pattern" type="checkbox">My OI-rejection pattern</label><label>Event state<select id="oi-discovery-event-state"><option value="all">All recorded states</option>${Object.entries(stateLabels).map(([value,label])=>`<option value="${value}">${label}</option>`).join('')}</select></label></div></div><p id="oi-discovery-history-status" class="oi-discovery-source"></p>${pagination('oi-discovery-event','Recorded event pages')}<div id="oi-discovery-events"></div><p class="panel-foot">*5/15/30-minute outcomes are sampled underlying-stock movement in the recorded hypothesis direction, before costs; they are not option P&amp;L or trade wins. Capture starts after activation and does not reconstruct earlier opening moves. Repeated encounters are not independent trades.</p>`;
    $('oi-discovery-pattern').checked=features?.oi_discovery_pattern_filter===true;
    $('oi-discovery-refresh').onclick=refresh;
    $('oi-discovery-reload').onclick=()=>load(true);
    $('oi-discovery-session').onchange=()=>{selectedSession=day($('oi-discovery-session').value);result=null;poolPage=0;eventPage=0;eventOffset=0;html('oi-discovery-events','');html('oi-discovery-states','');html('oi-discovery-opportunities','');html('oi-discovery-counts','');html('oi-discovery-monitoring','');$('oi-discovery-source').textContent='';$('oi-discovery-state-status').textContent='';$('oi-discovery-history-status').textContent='Loading selected session…';pages('oi-discovery-pool',0,0,poolSize);pages('oi-discovery-event',0,0,eventSize);load(true);};
    $('oi-discovery-symbol').oninput=()=>{poolPage=0;eventPage=0;drawPool();drawNearLevels();drawStates();drawEvents();};
    $('oi-discovery-qualification').onchange=()=>{poolPage=0;drawPool();};
    $('oi-discovery-event-state').onchange=()=>{eventPage=0;drawEvents();};
    $('oi-discovery-pattern').onchange=()=>{eventPage=0;eventOffset=0;html('oi-discovery-events','');$('oi-discovery-history-status').textContent='Loading the selected history filter…';load(true,0,0);};
    $('oi-discovery-pool-previous').onclick=()=>{poolPage=Math.max(0,poolPage-1);drawPool();};
    $('oi-discovery-pool-next').onclick=()=>{poolPage++;drawPool();};
    $('oi-discovery-event-previous').onclick=()=>moveEvents(-1);
    $('oi-discovery-event-next').onclick=()=>moveEvents(1);
  }
  return {init,update(data){if(!enabled)return;snapshot=data||{};if(result){drawMonitoring();drawPool();drawNearLevels();}load();}};
})();

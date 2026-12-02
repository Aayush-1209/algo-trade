/* Durable research views. No order or paper-fill actions. */
window.LevelResearch = (() => {
  let deps, enabled=false, stamp=0, sequence=0, detailSequence=0, pending=false, dirty=false;
  const $=id=>document.getElementById(id);
  const labels={watching:'Level frozen',approaching:'Approach observed',in_zone:'Zone reached',reaction:'Reaction observed',crossed:'Moved through level',expired:'Time window ended',interrupted:'Observation interrupted'};
  const clock=value=>value?new Date(value).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—';
  const e=value=>deps.escape(value??'');
  function query(){
    const q=new URLSearchParams({session:$('level-session').value,family:$('level-family').value});
    const symbol=$('level-symbol').value.trim().toUpperCase();if(symbol)q.set('symbol',symbol);
    return q;
  }
  function oi(value){
    if(!value?.available)return `<span title="${e(value?.reason||'No comparable OI window')}">—</span>`;
    return `<span title="${e(`${clock(value.start_time)} → ${clock(value.end_time)} IST · ${deps.signed(value.change)} OI · ${value.elapsed_seconds}s`)}">${deps.pct(value.change_pct)}</span>`;
  }
  function stage(row){
    const label=row.latest.stage==='reaction'?(row.side==='CE'?'Downward reaction observed':'Upward reaction observed'):(labels[row.latest.stage]||'Recorded observation');
    return `${e(label)}<small>${row.live?'Tracking now':row.previous_capture?'Recorded · earlier capture':'Recorded'} · ${e(clock(row.latest.recorded_at))} IST</small>`;
  }
  function outcome(row,minutes){
    if(row.latest.stage!=='reaction')return '—';
    const h=row.forward?.horizons?.[minutes];
    if(!h||!['observed','partial'].includes(h.status))return `<span title="${e(h?.status||row.forward?.path?.status||'Cash path unavailable')}">Awaiting / unavailable</span>`;
    return `${deps.pct(h.directional_pct)}${h.status==='partial'?' · partial':''}`;
  }
  function draw(result){
    const rows=(result.rows||[]).filter(r=>r.family===$('level-family').value);
    $('level-status').textContent=`${result.status} · ${rows.length} displayed ${$('level-family').value==='price_only'?'price-only':'OI'} sequences · ${result.count} saved in this session/filter${result.count>result.limit?` · latest ${result.limit} loaded; filter by stock for older sequences`:''}. Repeated sequences are not independent trades.`;
    $('level-sessions').innerHTML=(result.sessions||[]).map(day=>`<option value="${e(day)}"></option>`).join('');
    if(!rows.length){$('level-rows').innerHTML='<div class="empty"><h3>No saved sequences in this view yet</h3><p>Keep the app and Kite connected during regular market hours. OI observations need a nearby concentration; price-only comparisons need ten minutes of continuous cash history. Earlier recordings are not retroactively turned into new signals.</p></div>';return;}
    $('level-rows').innerHTML=`<table class="level-table"><thead><tr><th>Stock / frozen level</th><th>Stage</th><th>Cash · ₹</th><th>Distance to level</th><th>OI Δ 5m</th><th>OI Δ 10m</th><th>OI Δ 15m</th><th>15m cash move*</th><th>Evidence</th></tr></thead><tbody>${rows.map(r=>`<tr><td><strong>${e(r.symbol)} · ₹${deps.fmt(r.level)}</strong><small>${r.family==='price_only'?(r.side==='CE'?'Prior sampled cash high':'Prior sampled cash low'):`${e(r.side)} · ${e(r.expiry)}`}</small></td><td>${stage(r)}</td><td>${deps.fmt(r.latest.cash?.price)}</td><td title="Positive = original side of the level; negative = beyond it. Relative to the frozen level.">${deps.pct(r.latest.distance_pct)}</td>${[5,10,15].map(n=>`<td>${r.family==='price_only'?'Not used':oi(r.latest.oi_windows?.[n])}</td>`).join('')}<td>${outcome(r,15)}</td><td><button class="text-button" type="button" data-level-evidence="${e(r.id)}">Inspect sequence</button></td></tr>`).join('')}</tbody></table><p class="panel-foot">*Directional stock movement after the first recorded cash price following the reaction. Positive means movement in the hypothesis direction. This is before costs and is not option P&amp;L.</p>`;
  }
  async function load(force=false){
    if(!enabled||!$('level-session').value||(!force&&(dirty||pending||Date.now()-stamp<30000)))return;
    if(force)dirty=false;
    const ticket=++sequence;pending=true;stamp=Date.now();
    if(force){detailSequence++;$('level-detail').hidden=true;$('level-rows').innerHTML='';$('level-status').textContent='Loading saved observations…';}
    try{const result=await deps.api(`/api/level-research?${query()}`);if(ticket===sequence)draw(result);}
    catch(error){if(ticket===sequence){$('level-status').textContent=error.message;$('level-rows').innerHTML='';}}
    finally{if(ticket===sequence)pending=false;}
  }
  async function detail(id){
    if(!/^[a-f0-9]{64}$/.test(id))return;
    const ticket=++detailSequence, scope=`${$('level-session').value}:${$('level-symbol').value}:${$('level-family').value}`;
    const q=query();q.set('episode',id);$('level-detail').hidden=false;$('level-detail').textContent='Loading sequence evidence…';
    try{
      const result=await deps.api(`/api/level-research?${q}`);
      if(ticket!==detailSequence||scope!==`${$('level-session').value}:${$('level-symbol').value}:${$('level-family').value}`)return;
      const r=result.rows?.[0];if(!r){$('level-detail').textContent='This saved sequence is unavailable.';return;}
      const d=r.definition,c=d.config;
      const context=r.family==='oi_concentration'?`Expiry ${e(r.expiry)} · frozen share ${deps.fmt(r.frozen_oi_share*100)}% of the usable same-side basket · ${e(r.paired_strikes)}/${e(r.expected_strikes)} paired strikes. This is not full-expiry coverage.`:'The level comes from eleven completed cash observations spanning ten minutes. OI was not used to choose or advance this comparison.';
      const follow=r.latest.stage==='reaction'?`<p><strong>After the reaction · cash proxy:</strong> 5m ${outcome(r,5)} · 15m ${outcome(r,15)} · 30m ${outcome(r,30)}. Baseline ₹${deps.fmt(r.forward?.path?.baseline_price)} at ${e(clock(r.forward?.path?.baseline_time))} IST. ${r.forward?.path?`Recorded favourable excursion ${deps.pct(r.forward.path.mfe_pct)}, adverse excursion ${deps.pct(r.forward.path.mae_pct)}; ${e(r.forward.path.missing_minutes)} missing minutes and ${e(r.forward.path.continuity_breaks)} continuity changes.`:''} Sampled movements, not fills or achievable maximum profits.</p>`:'';
      $('level-detail').innerHTML=`<h3>${e(r.symbol)} · frozen ₹${deps.fmt(r.level)}</h3><p>Frozen ${e(clock(r.created_at))} IST, with cash ₹${deps.fmt(d.baseline_cash.price)}. ${context}</p><p>${e(r.latest.reason||'Waiting for the next observed stage.')} An OI increase does not identify buyers versus sellers.</p><p>Version ${e(d.version)} · zone ±${e(c.zone_pct)}% · approach ${e(c.approach_pct)}% · reaction ${e(c.reaction_pct)}% and ${e(c.confirm_minutes)} moves away · expiry ${e(c.lifetime_minutes)} minutes. ${r.previous_capture?'An earlier capture created this sequence; it is not resumed after restart.':''}</p>${follow}<div class="table-scroll"><table class="level-table"><thead><tr><th>Recorded · IST</th><th>Cash · ₹</th><th>Selected OI</th><th>OI Δ 5m</th><th>OI Δ 10m</th><th>OI Δ 15m</th><th>Observed stage</th></tr></thead><tbody>${r.history.map(s=>`<tr><td>${e(clock(s.recorded_at))}</td><td>${deps.fmt(s.cash?.price)}</td><td>${deps.integer(s.option?.oi)}</td>${[5,10,15].map(n=>`<td>${r.family==='price_only'?'Not used':oi(s.oi_windows?.[n])}</td>`).join('')}<td>${e(labels[s.stage]||s.stage)}</td></tr>`).join('')}</tbody></table></div>`;
    }catch(error){if(ticket===detailSequence)$('level-detail').textContent=error.message;}
  }
  function init(features, dependencies){
    deps=dependencies;enabled=features?.level_research===true;$('level-research-panel').hidden=!enabled;
    if(!enabled)return;
    $('level-filters').onsubmit=event=>{event.preventDefault();load(true);};
    for(const id of ['level-session','level-family'])$(id).onchange=()=>load(true);
    $('level-symbol').oninput=()=>{sequence++;detailSequence++;pending=false;dirty=true;$('level-rows').innerHTML='';$('level-detail').hidden=true;$('level-status').textContent='Press Refresh observations to apply the stock filter.';};
    $('level-rows').onclick=event=>{const button=event.target.closest('[data-level-evidence]');if(button)detail(button.dataset.levelEvidence);};
  }
  return {init,update(data){if(!enabled)return;if(!$('level-session').value)$('level-session').value=String(data.now).slice(0,10);load();}};
})();

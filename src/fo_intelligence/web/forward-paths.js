"use strict";

let displayedPaths = null;
let pathRequest = 0;
let pathDay = "";
let pathCheck = 0;

function cashCell(price, time) {
  return '<td class="numeric">' + fmt(price) + (time ? '<small>' + timeLabel(time) + '</small>' : '') + '</td>';
}

function moveCell(value, time, price) {
  const detail = time ? '<small>' + timeLabel(time) + (numeric(price) ? ' · ₹' + fmt(price) : '') + '</small>' : '';
  return '<td class="numeric ' + tone(value) + '">' + pct(value) + detail + '</td>';
}

function coverageCell(path) {
  const timing = path.first_time ? timeLabel(path.first_time) + '–' + timeLabel(path.latest_time) : '';
  const notes = [];
  if (path.missing_before) notes.push(integer(path.missing_before) + ' before first');
  if (path.missing_minutes) notes.push(integer(path.missing_minutes) + ' between samples');
  if (path.missing_after) notes.push(integer(path.missing_after) + ' after last');
  if (path.continuity_breaks) notes.push(integer(path.continuity_breaks) + ' reconnect(s)');
  if (path.status && path.status !== 'observed') notes.push(path.status.replaceAll('_', ' '));
  const count = integer(path.sample_count) + (numeric(path.expected_minutes) ? ' / ' + integer(path.expected_minutes) : '');
  return '<td>' + count + ' min<small>' + timing + '</small><small>' + escapeHTML(notes.join(' · ')) + '</small></td>';
}

function renderFlagScorecard(flags) {
  const familyLabels = {futures_price_oi: 'Futures price + OI', option_oi: 'Strike OI + cash'};
  const families = new Map();
  for (const flag of flags) {
    const family = flag.rule_family || 'Unspecified';
    if (!families.has(family)) families.set(family, []);
    families.get(family).push(flag);
  }
  if (!families.size) return '<tr><td colspan="5">No flags recorded for this session.</td></tr>';
  return Array.from(families, ([family, group]) => {
    const cells = [5, 15, 30].map(minutes => {
      const moves = group.filter(flag => flag.confirmation_basis === 'recorded')
        .map(flag => flag.horizons[String(minutes)])
        .filter(h => h?.status === 'observed' && Number.isFinite(h.directional_pct))
        .map(h => h.directional_pct);
      if (!moves.length) return '<td class="numeric">—<small>0 measured</small></td>';
      const favourable = moves.filter(move => move > 0).length;
      const average = moves.reduce((sum, move) => sum + move, 0) / moves.length;
      return '<td class="numeric">' + favourable + ' / ' + moves.length +
        '<small class="' + tone(average) + '">' + pct(average) + ' mean</small></td>';
    });
    return '<tr><td>' + escapeHTML(familyLabels[family] || family) + '</td><td class="numeric">' +
      integer(group.length) + '</td>' + cells.join('') + '</tr>';
  }).join('');
}

function renderOIComparison(data) {
  const comparison = data?.oi_comparison;
  setHTML('oi-comparison-groups', '');
  setHTML('oi-comparison-recent', '');
  const status = $('oi-comparison-status');
  if (!data) { status.textContent = 'Select a recorded session.'; return; }
  if (!comparison) { status.textContent = 'Restart Start.cmd to load the comparison recorder. Existing recordings remain saved.'; return; }
  if (comparison.status === 'unavailable') { status.textContent = 'Comparison records could not be read. Other forward records remain available.'; return; }
  if (!comparison.count) {
    status.textContent = 'No comparison candidates recorded for ' + comparison.session + '. Collection begins when this update runs in a connected market session and the level rules qualify.';
    return;
  }
  status.textContent = integer(comparison.count) + ' candidates across ' + integer(comparison.symbols) + ' stocks · cash moves before costs. Repeated candidates are not independent trades.';
  setHTML('oi-comparison-groups', comparison.groups.map(group => {
    const cells = [5, 15, 30].map(minutes => {
      const h = group.horizons[String(minutes)];
      return '<td class="numeric">' + (h.measured ? integer(h.favourable) + ' / ' + integer(h.measured) +
        '<small class="' + tone(h.mean_pct) + '">' + pct(h.mean_pct) + ' mean</small>' : '—<small>0 measured</small>') +
        '<small>' + integer(h.unmeasured) + ' pending / unavailable</small></td>';
    }).join('');
    return '<tr><td>' + (group.passes_oi_gate ? 'At least +2%' : 'Below +2% (including decreases)') + '</td><td class="numeric">' +
      integer(group.count) + ' / ' + integer(group.symbols) + '</td>' + cells + '</tr>';
  }).join(''));
  setHTML('oi-comparison-recent', comparison.recent.map(row => {
    const horizons = [5, 15, 30].map(minutes => {
      const h = row.horizons[String(minutes)];
      return minutes + 'm ' + (h?.status === 'observed' ? pct(h.directional_pct) : escapeHTML(h?.status?.replaceAll('_', ' ') || 'unavailable'));
    }).join('<br>');
    return '<tr><td>' + escapeHTML(row.symbol) + '<small>' + escapeHTML(row.direction) + '</small></td><td>' + timeLabel(row.confirmed_at) +
      '</td><td>' + fmt(row.strike) + ' ' + escapeHTML(row.side) + '<small>' + escapeHTML(row.expiry) + '</small></td><td class="numeric">' +
      pct(row.oi_change_pct) + '<small>' + signed(row.oi_change) + '</small></td><td>' + horizons + '</td></tr>';
  }).join(''));
}

function renderPathStudy() {
  const data = displayedPaths;
  renderOIComparison(data);
  const late=data?.late_monitoring;
  $('late-path-panel').hidden=!late;
  setHTML('late-path-rows','');
  if(late){
    $('late-path-status').textContent=late.target_session+' · activated '+timeLabel(late.activated_at)+' IST · outcomes measured from '+timeLabel(late.monitoring_from)+' IST or the first timely sample after it.';
    setHTML('late-path-rows',late.rows.map(row=>{
      const path=row.path;
      const horizons=[5,15,30].map(minutes=>{
        const h=row.horizons[String(minutes)];
        return minutes+'m '+(h?.status==='observed'?pct(h.directional_pct):escapeHTML(h?.status?.replaceAll('_',' ')||path.status.replaceAll('_',' ')));
      }).join('<br>');
      return '<tr><td>'+escapeHTML(row.symbol)+'<small>'+escapeHTML(row.bias)+'</small></td>'+cashCell(path.baseline_price,path.baseline_time)+
        cashCell(path.latest_price,path.latest_time)+moveCell(path.directional_pct)+moveCell(path.mfe_pct,path.mfe_at,path.mfe_price)+
        moveCell(path.mae_pct,path.mae_at,path.mae_price)+'<td>'+horizons+'</td>'+coverageCell(path)+'</tr>';
    }).join(''));
  }
  if (!data) {
    setHTML('path-picks', '');
    setHTML('path-flags', '');
    setHTML('flag-scorecard', '');
    $('cash-gap-details').hidden = true;
    $('flag-status').textContent = '';
    return;
  }
  const basis = $('path-basis').value;
  const picks = data.shortlist;
  const capture = data.cash_coverage;
  $('cash-gap-details').hidden = !capture?.expected_minutes;
  if (capture?.expected_minutes) {
    $('cash-gap-summary').textContent = 'Watched cash coverage · ' + integer(capture.observed_minutes) + ' / ' +
      integer(capture.expected_minutes) + ' min · ' + integer(capture.missing_minutes) + ' missing';
    $('cash-gap-times').textContent = capture.gaps.length ? capture.gaps.map(gap =>
      (gap.first === gap.last ? gap.first : gap.first + '–' + gap.last) + ' (' + integer(gap.minutes) + ' min)'
    ).join(' · ') + ' IST · No watched cash prices captured in these intervals.' : 'No gaps in the elapsed session minutes.';
  }
  const withPrices = picks.filter(pick => pick.path.sample_count > 0).length;
  const recorded = picks.reduce((sum, pick) => sum + pick.path.sample_count, 0);
  const expected = picks.reduce((sum, pick) => sum + (pick.path.expected_minutes || 0), 0);
  const coverage = expected ? ' · ' + fmt(100 * recorded / expected, 1) + '% of expected stock-minutes recorded' : '';
  $('path-status').textContent = picks.length
    ? withPrices + ' / ' + picks.length + ' picks with recorded prices' + coverage + ' · checked ' + timeLabel(data.as_of) + ' IST'
    : 'This session has no published evening list.';
  setHTML('path-picks', picks.map(pick => {
    const path = pick[basis];
    const basisNote = pick.basis_status === 'previous_close_unverified' ? 'Prior close unverified' :
      pick.basis_status.startsWith('previous_close_mismatch') ? 'Prior close mismatch' : '';
    return '<tr><td><strong>' + escapeHTML(pick.symbol) + '</strong><small>' + escapeHTML(pick.bias) + '</small></td>' +
      '<td class="numeric">' + pct(pick.opening_gap_pct) + '<small>' +
      escapeHTML(pick.open_source || 'Opening price pending') + '</small></td>' +
      '<td class="numeric">' + fmt(path.baseline_price) + '<small>' + escapeHTML(basis === 'path' ? basisNote : '') + '</small></td>' +
      cashCell(path.latest_price, path.latest_time) + moveCell(path.directional_pct) +
      moveCell(path.mfe_pct, path.mfe_at, path.mfe_price) + moveCell(path.mae_pct, path.mae_at, path.mae_price) +
      coverageCell(path) + '</tr>';
  }).join(''));
  const expanded = new Set(Array.from($('path-flags').querySelectorAll('details[open]'), el => el.dataset.flag));
  setHTML('flag-scorecard', renderFlagScorecard(data.flags));
  const flags = [...data.flags].reverse();
  setHTML('path-flags', flags.map(flag => {
    const path = flag.path;
    const key = escapeHTML([flag.symbol,flag.confirmed_at,flag.window_minutes].join('|'));
    const family = flag.rule_family === 'option_oi' ? 'Strike OI + cash' : 'Futures price + OI';
    const evidence = strings(flag.evidence).map(item => '<p>' + escapeHTML(item) + '</p>').join('');
    const outcomes = [5,15,30].map(minutes => {
      const h = flag.horizons[String(minutes)];
      if (!h) return minutes + 'm —';
      const status = h.status === 'observed' ? '' : ' (' + h.status.replaceAll('_',' ') + ')';
      return minutes + 'm ' + pct(h.directional_pct) + escapeHTML(status);
    }).join('<br>');
    return '<tr><td><details data-flag="' + key + '"><summary>' + escapeHTML(flag.symbol) + ' · ' +
      escapeHTML(flag.direction) + '</summary><small>' + family + ' · ' + integer(flag.window_minutes) +
      'm · ' + escapeHTML(flag.rule_version) + '</small>' + evidence + '</details></td><td>' +
      timeLabel(flag.confirmed_at) + '<small>' + (flag.confirmation_basis === 'recorded' ? family : 'Legacy quote time') +
      '</small></td>' + cashCell(path.baseline_price, path.baseline_time) +
      moveCell(path.directional_pct, path.latest_time, path.latest_price) + moveCell(path.mfe_pct,path.mfe_at,path.mfe_price) +
      moveCell(path.mae_pct,path.mae_at,path.mae_price) + '<td>' + outcomes + '</td>' + coverageCell(path) + '</tr>';
  }).join(''));
  for (const detail of $('path-flags').querySelectorAll('details')) {
    if (expanded.has(detail.dataset.flag)) detail.open = true;
  }
  $('flag-status').textContent = flags.length
    ? flags.length + ' confirmed flags. Timed moves start at each flag’s recorded cash reference.'
    : 'No confirmed flag recorded for this session.';
}

async function refreshPaths(day, force = false) {
  const changed = day !== pathDay;
  if (!changed && !force && Date.now() - pathCheck < 15000) return;
  const request = ++pathRequest;
  pathDay = day;
  pathCheck = Date.now();
  if (changed || !day) {
    displayedPaths = null;
    renderPathStudy();
    $('path-status').textContent = day ? 'Loading recorded minutes…' : 'No recorded session selected.';
  }
  if (!day) return;
  try {
    const data = await api('/api/forward/paths?session=' + encodeURIComponent(day));
    if (request !== pathRequest) return;
    displayedPaths = data;
    renderPathStudy();
  } catch (error) {
    if (request !== pathRequest) return;
    $('path-status').textContent = 'Could not load minute outcomes. ' + error.message;
  }
}

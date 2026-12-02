"use strict";

const oiReplay = (function buildOIReplay() {
  const get = key => document.getElementById("oi-replay-" + key);
  const minuteLabel = minute => Number.isInteger(minute)
    ? new Date(minute * 60000).toLocaleTimeString("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit"})
    : "—";
  const isNumber = value => typeof value === "number" && Number.isFinite(value);
  const sides = ["put", "call"];
  const colours = {put: "#76d9b2", call: "#ff968d"};
  let latestSnapshot, catalog = {symbols: [], expiries: {}}, catalogTime = 0, catalogBusy = false;
  let request = 0, requestTime = 0, busyRequest, loadFailed = false, activeKey = "", archive;
  let requestedSession = "", selectedExpiry = "", preset = 5;
  let startMinute = null, endMinute = null, followsLatest = true, dragging = false, debounce;
  let selectedStrike = null, focusPoint = null;
  let source = "working", archiveSession = "", inventory = [], archiveReady = false;
  let catalogRequest = 0, inventoryRequest = 0;

  function choices(node, entries, selected) {
    const signature = JSON.stringify(entries);
    if (node.dataset.entries !== signature) {
      node.replaceChildren(...entries.map(([value, label]) => new Option(label, value)));
      node.dataset.entries = signature;
    }
    node.value = entries.some(entry => entry[0] === selected) ? selected : entries[0]?.[0] ?? "";
  }

  function readScope() {
    if (source === "archive") {
      const symbols = archiveReady ? catalog.symbols : [];
      choices(get("stock"), symbols.length ? symbols.map(s => [s, s]) : [["", archiveReady ? "No option recordings" : "Choose a saved session"]], get("stock").value);
      const symbol = get("stock").value;
      const expiries = catalog.expiries[symbol] || [];
      choices(get("expiry"), expiries.length ? expiries.map(s => [s, s]) : [["", "No recorded expiry"]], selectedExpiry);
      get("stock").disabled = !symbols.length;
      get("expiry").disabled = !expiries.length;
      return {symbol, expiry: get("expiry").value};
    }
    get("stock").disabled = get("expiry").disabled = false;
    const liveStock = latestSnapshot?.selected || "";
    const symbols = [...new Set([...catalog.symbols, liveStock].filter(Boolean))].sort();
    const defaultStock = liveStock || symbols[0] || "";
    choices(get("stock"), [["", defaultStock ? `${defaultStock} · ${liveStock ? "selected" : "recorded"}` : "No recordings"], ...symbols.map(s => [s, s])], get("stock").value);
    const symbol = get("stock").value || defaultStock;
    const liveExpiry = symbol === liveStock ? latestSnapshot?.expiry || "" : "";
    const expiries = [...new Set([...(catalog.expiries[symbol] || []), liveExpiry].filter(Boolean))].sort();
    const defaultExpiry = liveExpiry || expiries[0] || "";
    choices(get("expiry"), [["", defaultExpiry ? `${defaultExpiry} · selected` : "No expiry"], ...expiries.map(s => [s,s])], selectedExpiry);
    return {symbol, expiry: get("expiry").value || defaultExpiry};
  }

  async function getCatalog() {
    if (source !== "working" || catalogBusy || Date.now() - catalogTime < 60000) return;
    const seq = ++catalogRequest;
    catalogTime = Date.now();
    catalogBusy = true;
    try {
      const result = await api("/api/oi-range/catalog");
      if (seq !== catalogRequest || source !== "working") return;
      catalog = {symbols: result.symbols || [], expiries: result.expiries || {}};
      if (view === "options") sync(latestSnapshot);
    } catch {
      if (seq !== catalogRequest || source !== "working") return;
      // An existing live selection can still load even if the catalog request fails.
      catalogTime = Date.now() - 45000;
    } finally {
      if (seq === catalogRequest) catalogBusy = false;
    }
  }

  function resetSelection(message) {
    request++;
    busyRequest = null;
    clearTimeout(debounce);
    archive = null;
    activeKey = "";
    startMinute = endMinute = null;
    followsLatest = true;
    dragging = loadFailed = false;
    preset = 5;
    hideTooltip();
    get("panel").removeAttribute("aria-busy");
    get("overlay").disabled = false;
    empty(message);
  }

  function describeArchive(meta, verified = false) {
    const state = meta?.completeness;
    const labels = {
      expected_files_present: "All files listed in the saved manifests are present.",
      inventory_only: "Legacy archive: no manifest establishes which files should be present.",
      mixed: "Some files have no manifest; completeness of that history is unknown.",
      incomplete: "Archive files are missing or invalid. Replay is unavailable."
    };
    const files = Number.isInteger(meta?.files) ? `${meta.files} saved files. ` : "";
    const checked = verified ? "The selected archive files passed verification. " : "File contents are verified when you select a session. ";
    get("provenance").dataset.state = state === "incomplete" ? "error" : "ready";
    get("provenance").textContent = `${files}${labels[state] || "Saved archive inventory."} ${state === "incomplete" ? "" : checked}File integrity does not imply a full market session: capture gaps and missing strike minutes remain visible.`;
  }

  async function loadArchiveCatalog() {
    const day = archiveSession, seq = ++catalogRequest;
    archiveReady = false;
    catalog = {symbols: [], expiries: {}};
    selectedExpiry = "";
    choices(get("stock"), [["", "Loading saved session…"]], "");
    resetSelection(day ? "Verifying saved session and loading recorded stocks…" : "Choose a saved session to inspect its recorded minutes.");
    readScope();
    if (!day || source !== "archive") return;
    const entry = inventory.find(item => item.session === day);
    describeArchive(entry);
    if (entry?.completeness === "incomplete") {
      empty("This session has missing or invalid archive files. Restore the files, then refresh the archive.");
      return;
    }
    get("panel").setAttribute("aria-busy", "true");
    try {
      const query = new URLSearchParams({source: "archive", session: day});
      const result = await api(`/api/oi-range/catalog?${query}`);
      if (seq !== catalogRequest || source !== "archive" || day !== archiveSession) return;
      catalog = {symbols: result.symbols || [], expiries: result.expiries || {}};
      archiveReady = true;
      describeArchive(result.archive || entry, true);
      sync(latestSnapshot);
    } catch (error) {
      if (seq !== catalogRequest || source !== "archive" || day !== archiveSession) return;
      get("provenance").dataset.state = "error";
      get("provenance").textContent = `Saved session unavailable. ${error.message} No working recordings were substituted.`;
      resetSelection("Restore or repair this session's archive files, then choose Refresh archive.");
    } finally {
      if (seq === catalogRequest && !busyRequest) get("panel").removeAttribute("aria-busy");
    }
  }

  async function refreshArchive() {
    const seq = ++inventoryRequest;
    catalogRequest++;
    archiveReady = false;
    catalog = {symbols: [], expiries: {}};
    resetSelection("Reading saved archive inventory…");
    readScope();
    get("refresh-archive").disabled = true;
    get("archive-session").disabled = true;
    get("provenance").dataset.state = "loading";
    get("provenance").textContent = "Reading saved sessions. This does not change the working recordings.";
    try {
      const result = await api("/api/recording-archive/catalog");
      if (seq !== inventoryRequest || source !== "archive") return;
      inventory = result.sessions || [];
      archiveSession = inventory.some(item => item.session === archiveSession) ? archiveSession : "";
      choices(get("archive-session"), [["", inventory.length ? "Choose a saved session" : "No saved sessions"],
        ...inventory.map(item => [item.session, `${item.session}${item.completeness === "incomplete" ? " · needs repair" : ""}`])], archiveSession);
      get("provenance").textContent = inventory.length
        ? `${inventory.length} saved sessions found. Choose a session to verify its files and replay the recorded minutes. Nothing is merged into working recordings.`
        : "No saved sessions found. Use Archive-recordings.cmd to preserve currently retained recordings.";
      if (archiveSession) await loadArchiveCatalog();
      else empty("Choose a saved session to inspect its recorded minutes.");
    } catch (error) {
      if (seq !== inventoryRequest || source !== "archive") return;
      inventory = [];
      archiveSession = "";
      choices(get("archive-session"), [["", "Archive unavailable"]], "");
      get("provenance").dataset.state = "error";
      get("provenance").textContent = `Archive inventory unavailable. ${error.message}`;
      empty("Refresh the archive after checking its files. No working recordings were substituted.");
    } finally {
      if (seq === inventoryRequest) {
        get("refresh-archive").disabled = false;
        get("archive-session").disabled = !inventory.length;
      }
    }
  }

  function changeSource(value) {
    source = value;
    catalogRequest++;
    inventoryRequest++;
    catalogBusy = false;
    catalogTime = 0;
    archiveReady = false;
    catalog = {symbols: [], expiries: {}};
    requestedSession = selectedExpiry = "";
    choices(get("stock"), [["", "Loading…"]], "");
    get("date-label").hidden = source === "archive";
    get("archive-session-label").hidden = source !== "archive";
    get("refresh-archive").hidden = source !== "archive";
    get("provenance").hidden = source !== "archive";
    get("follow").textContent = source === "archive" ? "Use recording end" : "Follow latest";
    resetSelection("Loading selected recording source…");
    if (source === "archive") refreshArchive();
    else sync(latestSnapshot);
  }

  function sync(snapshot) {
    latestSnapshot = snapshot;
    document.getElementById("view-options").classList.toggle("replay-offline", !snapshot?.selected || (!snapshot.authenticated && snapshot.mode !== "demo"));
    if (source === "working") getCatalog();
    if (source === "archive" && !archiveReady) return;
    const {symbol, expiry} = readScope();
    const key = JSON.stringify([latestSnapshot?.mode, source, symbol, expiry, source === "archive" ? archiveSession : requestedSession]);
    if (key !== activeKey) {
      activeKey = key;
      request++;
      clearTimeout(debounce);
      archive = null;
      startMinute = endMinute = null;
      followsLatest = true;
      dragging = false;
      preset = 5;
      hideTooltip();
      empty("Loading recorded strike observations…");
      loadRange();
    } else if (source === "working" && !dragging && !busyRequest && (followsLatest || loadFailed) && Date.now() - requestTime > (requestedSession && !loadFailed ? 60000 : 12000)) {
      loadRange();
    }
  }

  function empty(message) {
    drawPlot([]);
    drawTotals(null);
    updateControls();
    get("context").textContent = "OI in the selected recorded expiry and strike basket.";
    get("note").textContent = message;
  }

  async function loadRange() {
    const scope = readScope(), seq = ++request;
    requestTime = Date.now();
    if (!scope.symbol || !scope.expiry || (source === "archive" && (!archiveReady || !archiveSession))) {
      empty("Choose a stock and expiry once option minutes have been recorded.");
      return;
    }
    busyRequest = seq;
    get("panel").setAttribute("aria-busy", "true");
    get("overlay").disabled = true;
    drawPlot([]);
    drawTotals(null);
    get("note").textContent = "Loading selected minutes…";
    const query = new URLSearchParams(scope);
    if (source === "archive") {
      query.set("source", "archive");
      query.set("session", archiveSession);
    } else if (requestedSession) query.set("session", requestedSession);
    if (!followsLatest && Number.isInteger(endMinute)) query.set("end_minute", endMinute);
    if (!followsLatest && Number.isInteger(startMinute)) query.set("start_minute", startMinute);
    // A following preset is resolved by the server against its newest saved minute.
    if (followsLatest) query.set("window", preset === "all" ? "all" : String(preset));
    try {
      let result = await api(`/api/oi-range?${query}`);
      if (seq !== request) return;
      if (followsLatest && Number.isInteger(result.first_minute) && Number.isInteger(result.last_minute)) {
        const desiredStart = preset === "all" ? result.first_minute : Math.max(result.first_minute, result.last_minute - preset);
        if (result.start_minute !== desiredStart || result.end_minute !== result.last_minute) {
          // Older running servers understand explicit endpoints only.
          query.delete("window");
          query.set("session", result.session);
          query.set("start_minute", desiredStart);
          query.set("end_minute", result.last_minute);
          result = await api(`/api/oi-range?${query}`);
        }
      }
      if (seq !== request) return;
      archive = result;
      loadFailed = false;
      if (source === "working") {
        choices(get("date"), [["", result.sessions?.[0] ? "Latest recorded" : "No recorded dates"],
          ...(result.sessions || []).map(s => [s, s])], requestedSession);
      } else describeArchive(result.archive || inventory.find(item => item.session === archiveSession), true);
      startMinute = result.start_minute;
      endMinute = result.end_minute;
      const strikes = (result.rows || []).map(row => row.strike).filter(isNumber);
      const basket = strikes.length ? ` · ${strikes.length} strikes · ₹${integer(Math.min(...strikes))}–₹${integer(Math.max(...strikes))}` : "";
      get("context").textContent = `${source === "archive" ? "Saved archive · " : ""}${scope.symbol} · Expiry ${scope.expiry} · ${result.session || "No recorded session"}${basket} · Source OI units`;
      updateControls();
      drawPlot(result.rows || []);
      drawTotals(result);
      const coverage = result.totals?.pcr_reason ? `Full-basket PCR unavailable. ${result.totals.pcr_reason}` : "";
      const interrupted = sides.some(side => result.totals?.[`${side}_range`]?.interrupted_strikes > 0);
      const interruption = interrupted ? "Some recordings were interrupted between the two readings. The change measures the net difference at the endpoints." : "";
      get("note").textContent = [result.reason, interruption, coverage, "Each endpoint uses the last eligible tick within its labelled minute. Hover a strike for exact tick times. Totals cover the displayed strikes. Each side’s change uses the same contracts at both endpoints. PCR uses strikes with both sides at the end minute."].filter(Boolean).join(" ");
    } catch (error) {
      if (seq !== request) return;
      loadFailed = true;
      archive = null;
      startMinute = endMinute = null;
      empty(`Strike recording unavailable. ${error.message}`);
      if (source === "archive") {
        get("provenance").dataset.state = "error";
        get("provenance").textContent = "Saved archive replay failed. No working recordings were substituted. Check the archive files and choose Refresh archive.";
      }
    } finally {
      if (busyRequest === seq) {
        busyRequest = null;
        get("panel").removeAttribute("aria-busy");
        get("overlay").disabled = false;
      }
    }
  }

  function updateControls() {
    const lo = archive?.first_minute, hi = archive?.last_minute;
    const hasData = Number.isInteger(lo) && Number.isInteger(hi);
    const start = Number.isInteger(startMinute) ? startMinute : lo;
    const end = Number.isInteger(endMinute) ? endMinute : hi;
    for (const [key, value] of [["start", start], ["end", end]]) {
      const node = get(key);
      node.disabled = !hasData || hi <= lo;
      node.min = hasData ? lo : 0;
      node.max = hasData ? hi : 1;
      node.value = hasData ? value : key === "end" ? 1 : 0;
      node.setAttribute("aria-valuetext", hasData ? `${minuteLabel(value)} IST` : "Unavailable");
    }
    get("first").textContent = hasData ? `${minuteLabel(lo)} · first recorded` : "—";
    get("last").textContent = hasData ? `${minuteLabel(hi)} · latest recorded` : "—";
    const truncated = hasData && Number.isInteger(preset) && end-start < preset;
    const forming = hasData && end === Math.floor(Date.now() / 60000);
    get("window").textContent = hasData ? `${minuteLabel(start)} – ${minuteLabel(end)} IST${forming ? " · end minute in progress" : ""}${truncated ? ` · ${end-start} of ${preset} min available` : ""}` : "No recorded range";
    const length = Math.max(1, hi - lo);
    get("track-selection").style.left = hasData ? `${100 * (start - lo) / length}%` : "0";
    get("track-selection").style.right = hasData ? `${100 * (hi - end) / length}%` : "100%";
    get("follow").disabled = !hasData;
    get("follow").setAttribute("aria-pressed", String(followsLatest));
    for (const button of get("presets").querySelectorAll("button")) {
      button.disabled = !hasData || hi <= lo;
      button.setAttribute("aria-pressed", String(String(preset) === button.dataset.minutes));
    }
  }

  function pickEndpoint(kind, value) {
    const lo = archive?.first_minute, hi = archive?.last_minute;
    if (!Number.isInteger(lo) || hi <= lo) return;
    request++;
    followsLatest = false;
    preset = null;
    if (kind === "start") startMinute = Math.max(lo, Math.min(endMinute - 1, value));
    else endMinute = Math.min(hi, Math.max(startMinute + 1, value));
    updateControls();
    // The labels change immediately; the old values must not remain visible
    // during the debounce period under those new comparison endpoints.
    drawPlot([]);
    drawTotals(null);
    get("overlay").disabled = true;
    get("panel").setAttribute("aria-busy", "true");
    get("note").textContent = "Loading selected minutes…";
    clearTimeout(debounce);
    debounce = setTimeout(loadRange, 140);
  }

  function pickPreset(value) {
    if (!archive || !Number.isInteger(archive.last_minute)) return;
    clearTimeout(debounce);
    preset = value;
    endMinute = followsLatest || value === "all" ? archive.last_minute : endMinute;
    startMinute = value === "all" ? archive.first_minute : Math.max(archive.first_minute, endMinute - value);
    updateControls();
    loadRange();
  }

  function drawTotals(result) {
    const totals = result?.totals;
    for (const side of sides) {
      const value = totals?.[`reported_${side}_oi`], count = totals?.[`covered_${side}s`] || 0;
      const range = totals?.[`${side}_range`];
      const hasMinutes = Number.isInteger(result?.end_minute);
      get(side).textContent = integer(value);
      get(`${side}-end`).textContent = hasMinutes
        ? `${minuteLabel(result.end_minute)} IST · ${count}/${totals.strikes} strikes${count < totals.strikes ? " · partial" : ""}` : "";
      get(`${side}-delta`).textContent = signed(range?.change);
      let detail = "";
      if (hasMinutes && isNumber(range?.change)) {
        const percent = isNumber(range.change_pct) ? pct(range.change_pct) : "Starting OI was zero";
        detail = `${percent} · ${range.strikes}/${totals.strikes} strikes`;
      } else if (hasMinutes) {
        detail = range?.reason || "Restart the local app to load the updated range calculation.";
      }
      get(`${side}-range`).textContent = detail;
      get(`${side}-delta`).title = isNumber(range?.change)
        ? `${minuteLabel(result.start_minute)}: ${integer(range.start_oi)} → ${minuteLabel(result.end_minute)}: ${integer(range.end_oi)}` : detail;
    }
    const matched = !isNumber(totals?.pcr) && isNumber(totals?.paired_pcr);
    get("pcr").previousElementSibling.textContent = matched ? `Matched-strike PCR (${totals.paired_strikes}/${totals.strikes})` : "Recorded-minute PCR";
    get("pcr").textContent = fmt(matched ? totals.paired_pcr : totals?.pcr);
    get("pcr").title = matched ? `Matched puts ${integer(totals.paired_put_oi)} ÷ matched calls ${integer(totals.paired_call_oi)}` : "Total put OI divided by total call OI";
    get("coverage").textContent = totals ? `${totals.covered_calls} calls · ${totals.covered_puts} puts · ${totals.strikes} strikes` : "";
    get("spot").textContent = `${fmt(result?.spot_start)} → ${fmt(result?.spot_end)}`;
  }

  function drawPlot(rows) {
    const node = get("chart"), overlay = get("overlay").checked;
    if (!rows.length) {
      node.innerHTML = '<p class="replay-empty">No strike observations in this range.</p>';
      hideTooltip();
      return;
    }
    const width = Math.max(710, rows.length * 54 + 86);
    const left = 66, right = 18, top = 38, bottom = 259;
    const step = (width - left - right) / rows.length;
    const yMax = Math.max(1, ...rows.flatMap(row => sides.flatMap(side => {
      const item = row[side] || {};
      return [item.end_oi, overlay && isNumber(item.endpoint_change) ? item.start_oi : null].filter(isNumber);
    })));
    const y = v => bottom - v / yMax * (bottom - top);
    const content = [];
    const hatch = sides.map(side => `<pattern id="oi-added-${side}" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(38)"><rect width="7" height="7" fill="${colours[side]}"/><path d="M0 0 V7" stroke="#213542" stroke-width="3"/></pattern>`).join("");
    content.push(`<svg viewBox="0 0 ${width} 300" role="group" aria-label="Recorded total call and put open interest by strike with range change"><defs>${hatch}</defs>`);
    for (let index = 0; index <= 4; index++) {
      const oi = index * yMax / 4, height = y(oi);
      content.push(`<line x1="${left}" y1="${height}" x2="${width-right}" y2="${height}" class="${index ? "chart-grid" : "chart-zero"}"/><text x="${left-9}" y="${height+4}" text-anchor="end" class="chart-axis">${compact(oi)}</text>`);
    }
    const strikes = rows.map(row => row.strike);
    const spot = archive?.spot_end;
    if (isNumber(spot) && spot >= strikes[0] && spot <= strikes.at(-1)) {
      let i = 0;
      while (i + 1 < strikes.length && strikes[i+1] < spot) i++;
      const fraction = strikes[i+1] ? (spot-strikes[i])/(strikes[i+1]-strikes[i]) : 0;
      const x = left + step * (i+.5+fraction);
      content.push(`<line x1="${x}" x2="${x}" y1="25" y2="${bottom}" class="chart-spot"/><text x="${Math.max(90,Math.min(width-65,x))}" y="17" text-anchor="middle" class="chart-spot-text">Cash ₹${fmt(spot)}</text>`);
    }
    const barWidth = Math.min(23, step*.32);
    rows.forEach((row, index) => {
      const center = left + (index + .5)*step;
      const label = `Strike ${fmt(row.strike)}. ${sides.map(side => `${side} OI ${integer(row[side]?.end_oi)}, change ${signed(row[side]?.endpoint_change)}`).join(". ")}`;
      content.push(`<g class="replay-strike" data-index="${index}" role="button" tabindex="0" aria-label="${escapeHTML(label)}"><rect x="${center-step*.48}" y="${top-6}" width="${step*.96}" height="${bottom-top+33}" rx="3"/>`);
      sides.forEach((side, sideIndex) => {
        const item = row[side] || {}, end = item.end_oi;
        const x = center + (sideIndex ? 1 : -barWidth-1);
        if (!isNumber(end)) {
          content.push(`<text x="${x+barWidth/2}" y="${bottom-4}" text-anchor="middle" class="chart-missing">×</text>`);
          return;
        }
        content.push(`<rect x="${x}" y="${y(end)-Number(end===0)}" width="${barWidth}" height="${Math.max(1,bottom-y(end))}" fill="${colours[side]}" />`);
        if (!overlay || !isNumber(item.endpoint_change) || !isNumber(item.start_oi) || item.endpoint_change === 0) return;
        const added = item.endpoint_change > 0, cap = Math.max(item.start_oi,end);
        content.push(`<rect x="${x}" y="${y(cap)}" width="${barWidth}" height="${Math.max(.8,Math.abs(y(item.start_oi)-y(end)))}" fill="${added ? `url(#oi-added-${side})` : "none"}" stroke="${colours[side]}" stroke-width="${added ? .4 : 1.3}" ${added ? "" : 'stroke-dasharray="3 2"'} />`);
      });
      content.push(`<text x="${center}" y="${bottom+22}" text-anchor="middle" class="chart-axis">${Number(row.strike).toLocaleString("en-IN",{maximumFractionDigits:3})}</text></g>`);
    });
    content.push(`<text x="${width/2}" y="298" text-anchor="middle" class="chart-axis">Strike price · ₹</text></svg>`);
    const focused = node.contains(document.activeElement) && selectedStrike != null;
    const html = content.join("");
    if (node._plot !== html || !node.querySelector("svg")) {
      node._plot = html;
      node.innerHTML = html;
      if (focused) node.querySelector(`[data-index="${rows.findIndex(r=>r.strike===selectedStrike)}"]`)?.focus({preventScroll:true});
    }
    if (selectedStrike != null && focusPoint) showTooltip(selectedStrike,focusPoint);
  }

  function showTooltip(strike, point) {
    const idx = archive?.rows?.findIndex(row => row.strike === strike) ?? -1;
    if (idx < 0) { hideTooltip(); return; }
    selectedStrike = strike;
    focusPoint = point;
    const row = archive.rows[idx];
    const box = get("tooltip");
    const metrics = [
      ["Starting OI","start_oi",integer], ["Ending OI","end_oi",integer],
      ["OI change","endpoint_change",signed], ["OI change %","endpoint_change_pct",pct],
      ["Start tick · IST","start_time",timeLabel], ["End tick · IST","end_time",timeLabel]
    ];
    const values = metrics.map(([name, field, format]) =>
      `<tr><td>${name}</td>${sides.map(side=>`<td>${escapeHTML(format(row[side]?.[field]))}</td>`).join("")}</tr>`).join("");
    const notes = sides.map(side => {
      const quote = row[side];
      if (!quote?.reason) return "";
      const reason = isNumber(quote.endpoint_change) && !isNumber(quote.change)
        ? "Endpoint change available across a break in the recording." : quote.reason;
      return `${side === "put" ? "Put" : "Call"} · ${reason}`;
    }).filter(Boolean);
    box.innerHTML = `<header>Strike ₹${fmt(strike)}</header><table><thead><tr><th>${minuteLabel(archive.start_minute)} – ${minuteLabel(archive.end_minute)}</th><th>Put</th><th>Call</th></tr></thead><tbody>${values}</tbody></table>${notes.length ? `<p>${escapeHTML(notes.join(" · "))}</p>` : ""}`;
    box.hidden = false;
    const rect = box.getBoundingClientRect();
    const x = point.x + 14 + rect.width > window.innerWidth ? point.x - rect.width - 14 : point.x + 14;
    const y = point.y + 12 + rect.height > window.innerHeight ? point.y - rect.height - 12 : point.y + 12;
    box.style.left = `${Math.max(6, Math.min(x,window.innerWidth-rect.width-6))}px`;
    box.style.top = `${Math.max(6, Math.min(y,window.innerHeight-rect.height-6))}px`;
    const node = get("chart");
    for (const previous of node.querySelectorAll(".active")) {
      previous.classList.remove("active");
      previous.removeAttribute("aria-describedby");
    }
    const bar = node.querySelector(`[data-index="${idx}"]`);
    bar?.classList.add("active");
    bar?.setAttribute("aria-describedby", box.id);
  }

  function hideTooltip() {
    selectedStrike = null;
    focusPoint = null;
    get("tooltip").hidden = true;
    const bar = get("chart").querySelector(".active");
    bar?.classList.remove("active");
    bar?.removeAttribute("aria-describedby");
  }

  const chart = get("chart");
  function inspect(event) {
    const bar = event.target.closest(".replay-strike");
    if (!bar) return;
    const row = archive?.rows?.[Number(bar.dataset.index)];
    if (!row) return;
    const rect = bar.getBoundingClientRect();
    const point = typeof event.clientX === "number" ? {x:event.clientX,y:event.clientY} : {x:rect.left+rect.width/2,y:rect.top+rect.height/2};
    showTooltip(row.strike, point);
  }
  chart.addEventListener("pointermove", inspect);
  chart.addEventListener("pointerdown", inspect);
  chart.addEventListener("focusin", inspect);
  chart.addEventListener("pointerleave", event => { if (event.pointerType !== "touch") hideTooltip(); });
  chart.addEventListener("focusout", hideTooltip);
  chart.addEventListener("keydown", event => {
    if (event.key === "Escape") { hideTooltip(); return; }
    const bar = event.target.closest(".replay-strike");
    if (!bar) return;
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (step) {
      event.preventDefault();
      chart.querySelector(`[data-index="${Number(bar.dataset.index)+step}"]`)?.focus();
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      inspect(event);
    }
  });
  document.addEventListener("pointerdown", event => { if (!chart.contains(event.target)) hideTooltip(); });
  window.addEventListener("scroll", hideTooltip, {capture:true, passive:true});
  window.addEventListener("resize", hideTooltip);
  get("source").addEventListener("change", event => changeSource(event.target.value));
  get("archive-session").addEventListener("change", event => { archiveSession = event.target.value; loadArchiveCatalog(); });
  get("refresh-archive").addEventListener("click", refreshArchive);
  get("stock").addEventListener("change", () => { requestedSession = selectedExpiry = ""; sync(latestSnapshot); });
  get("expiry").addEventListener("change", event => { requestedSession = ""; selectedExpiry = event.target.value; sync(latestSnapshot); });
  get("date").addEventListener("change", event => { requestedSession = event.target.value; sync(latestSnapshot); });
  get("overlay").addEventListener("change", () => drawPlot(busyRequest ? [] : archive?.rows || []));
  get("presets").addEventListener("click", event => {
    const val = event.target.closest("button")?.dataset.minutes;
    if (val) pickPreset(val === "all" ? val : Number(val));
  });
  get("follow").addEventListener("click", () => {
    if (!archive) return;
    followsLatest = !followsLatest;
    if (preset == null) preset = Math.max(1, endMinute - startMinute);
    pickPreset(preset);
  });
  for (const key of ["start","end"]) {
    const node = get(key);
    node.addEventListener("pointerdown", () => { dragging = true; });
    node.addEventListener("input", () => pickEndpoint(key,Number(node.value)));
  }
  window.addEventListener("pointerup", () => { dragging=false; });
  window.addEventListener("pointercancel", () => { dragging=false; });
  get("range").addEventListener("pointerdown", event => {
    if (event.target.tagName === "INPUT" || !archive || archive.first_minute === archive.last_minute) return;
    const rect = get("range").getBoundingClientRect();
    const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left - 9)/Math.max(1,rect.width-18)));
    const value = Math.round(archive.first_minute + fraction * (archive.last_minute - archive.first_minute));
    pickEndpoint(Math.abs(value-startMinute) <= Math.abs(value-endMinute) ? "start" : "end", value);
  });
  return {sync};
})();

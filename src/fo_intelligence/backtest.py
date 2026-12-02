"""Daily Bhavcopy selection and level studies over immutable imported revisions."""

import hashlib
import json
import math
import re
import tempfile
from dataclasses import asdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from statistics import fmean, median

from .eod import EodConfig, VERSION as SCAN_VERSION, scan_imports
from .feed import IST
from .screening import canonical
from .sessions import calendar_info, is_session, next_session, previous_sessions


VERSION = "bhavcopy-behavior-1.1"
MARKET_LABEL = "Equal-weight cash open-to-close return of the scanner's signal-date stock F&O universe"
METHOD = {
    "data_vintage": "First locally imported CM/FO pair per session. Historical reconstruction assumes the source day's final data was available before the following open. Original historic publication times are unverified.",
    "entry_exit": "One hypothetical unit of the equity underlying from the next session open to its official close, signed by the evening bias. No intraday trigger or option fill is modelled.",
    "cost": "User-defined round-trip cost in basis points of entry notional. Net percent equals signed open-to-close percent minus cost_bps / 100. Zero models no costs.",
    "sample": "One observation per stock per signal day. Averages are arithmetic, unweighted observations, without compounding, portfolio sizing or a statistical independence assumption.",
    "excursions": "Favourable excursion is positive or zero. Adverse excursion is negative or zero. Both use the next session high/low relative to the next open.",
    "market": "The benchmark averages cash open-to-close returns in the scanner's signal-date stock universe, including prior members retained by its coverage checks. Each market-relative observation requires complete valid cash outcomes for that universe.",
    "control": "Within the same signal-date universe, rank by absolute cash daily return times cash relative volume, with the scanner's cash turnover and relative-volume gates. Direction follows cash return. Apply the same cost and holdout split.",
    "wall_test": "Within the nearest non-expired futures expiry, take the largest positive OI call strike strictly above spot and put strike below spot. Match a lower positive OI strike on the same side, expiry and lot size within 0.25 prior ATR of the wall's spot distance. Ties prefer nearest then lower strike. Observe next-day touch and close-through for both levels. Daily bars cannot establish the order of intraday events.",
    "holdout": "Holdout is assigned by signal date. Development signals whose target date enters the holdout are isolated in the boundary cohort. A split date alone does not certify an untouched holdout.",
    "eligibility": "The selected and cash-control samples require the scanner's whole-universe publication gate. On incomplete scans, ranked stocks with usable outcomes are shown separately as a research diagnostic.",
}


def _date(value, label):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError(f"{label} must be an ISO date (YYYY-MM-DD).") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{label} must use YYYY-MM-DD.")
    return parsed


def _tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS behavior_runs (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, start_day TEXT NOT NULL, end_day TEXT NOT NULL,
        status TEXT NOT NULL, payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS behavior_outcomes (
        run_id TEXT NOT NULL, signal_session TEXT NOT NULL, symbol TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(run_id,signal_session,symbol), FOREIGN KEY(run_id) REFERENCES behavior_runs(id))""")


def recent_backtests(store, limit=20):
    with store.connection() as db:
        _tables(db)
        rows = db.execute("SELECT id,created_at,start_day,end_day,status FROM behavior_runs "
                          "ORDER BY created_at DESC,id LIMIT ?", (max(1, min(100, int(limit))),)).fetchall()
    return [dict(zip(("id", "created_at", "start", "end", "status"), row)) for row in rows]


def get_backtest(store, identity, *, offset=0, limit=100, symbol=None, signal_session=None, selected_only=False):
    offset = max(0, int(offset))
    limit = max(1, min(500, int(limit)))
    clauses = ["run_id=?"]
    parameters = [identity]
    filters = {}
    if symbol:
        symbol = symbol.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]{0,29}", symbol):
            raise ValueError("Use an exact exchange stock symbol.")
        clauses.append("symbol=?")
        parameters.append(symbol)
        filters["symbol"] = symbol
    if signal_session:
        _date(signal_session, "Signal session")
        clauses.append("signal_session=?")
        parameters.append(signal_session)
        filters["signal_session"] = signal_session
    if selected_only:
        clauses.append("json_extract(payload, '$.strategy_sample') = 1")
        filters["selected_only"] = True
    where = " AND ".join(clauses)
    with store.connection() as db:
        _tables(db)
        found = db.execute("SELECT payload FROM behavior_runs WHERE id=?", (identity,)).fetchone()
        if not found:
            return None
        rows = db.execute(f"SELECT payload FROM behavior_outcomes WHERE {where} "
                          "ORDER BY signal_session,symbol LIMIT ? OFFSET ?", [*parameters, limit, offset]).fetchall()
        size = db.execute(f"SELECT COUNT(*) FROM behavior_outcomes WHERE {where}", parameters).fetchone()[0]
    return dict(json.loads(found[0]), rows=[json.loads(row[0]) for row in rows],
                total_rows=size, offset=offset, limit=limit, filters=filters)


def _freeze_manifest(store, dates):
    # Immutable first-ingested revision. Concurrent uploads can't change these IDs.
    with store.connection() as db:
        _tables(db)
        rows = db.execute("SELECT id,session,content_hash,imported_at FROM eod_imports "
                          "WHERE id IN (SELECT MIN(id) FROM eod_imports WHERE session BETWEEN ? AND ? GROUP BY session) "
                          "ORDER BY session", (min(dates), max(dates))).fetchall()
    return {day: {"import_id": key, "session": day, "content_hash": digest, "imported_at": received}
            for key, day, digest, received in rows if day in dates}


def _percent(a, b):
    return 100 * (a / b - 1)


def _mean(values):
    values = [v for v in values if v is not None]
    return fmean(values) if values else None


def _outcome(signal, following):
    result = {key: None for key in ("next_open", "next_high", "next_low", "next_close", "gap_pct", "open_close_pct")}
    if not following:
        return dict(result, outcome_status="missing_target_stock")
    result.update({f"next_{k}": following.get(k) for k in ("open", "high", "low", "close")})
    if not signal or not signal.get("close"):
        return dict(result, outcome_status="missing_signal_close")
    op, hi, lo, close = (following.get(k) for k in ("open", "high", "low", "close"))
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in (op, hi, lo, close)):
        return dict(result, outcome_status="missing_target_ohlc")
    if not lo <= min(op, close) <= max(op, close) <= hi or not following.get("volume", 0) > 0:
        return dict(result, outcome_status="inconsistent_or_untraded_target_bar")
    previous_close = following.get("previous_close")
    if not previous_close or not math.isclose(signal["close"], previous_close, rel_tol=1e-4, abs_tol=.01):
        return dict(result, outcome_status="previous_close_mismatch_or_missing")
    return dict(result, outcome_status="observed", gap_pct=_percent(op, signal["close"]), open_close_pct=_percent(close, op))


def _proxy(row, bias, cost_bps):
    fields = {k: None for k in ("gross_directional_pct", "net_directional_pct", "mfe_pct", "mae_pct", "market_relative_pct")}
    if row["outcome_status"] != "observed" or bias not in {"bullish", "bearish"}:
        return fields
    sign = 1 if bias == "bullish" else -1
    op, hi, lo = (row[k] for k in ("next_open", "next_high", "next_low"))
    edges = [sign * _percent(hi, op), sign * _percent(lo, op)]
    gross = sign * row["open_close_pct"]
    market = row["market_open_close_pct"] if row["market_coverage"] == 1 else None
    return {"gross_directional_pct": gross, "net_directional_pct": gross - cost_bps / 100,
            "mfe_pct": max(0, *edges), "mae_pct": min(0, *edges),
            "market_relative_pct": gross - sign * market if market is not None else None}


def _history_inputs(cash, history):
    if not cash or not cash.get("close") or len(history) != 20 or any(not r for r in history):
        return None, None
    if any(any(r.get(k) is None for k in ("close", "high", "low", "volume", "turnover", "previous_close")) for r in history):
        return None, None
    if any(not following.get("previous_close") or not math.isclose(prior["close"], following["previous_close"], rel_tol=1e-4, abs_tol=.01)
           for prior, following in zip(history, history[1:] + [cash])):
        return None, None
    atr = fmean(max(r["high"] - r["low"], abs(r["high"] - r["previous_close"]), abs(r["low"] - r["previous_close"])) for r in history[-14:])
    volume_base = fmean(r["volume"] for r in history)
    if volume_base <= 0:
        return atr, None
    return atr, {"relative_volume": cash["volume"] / volume_base, "mean_turnover": fmean(r["turnover"] for r in history),
                 "price_pct": _percent(cash["close"], cash["previous_close"])}


def _wall_tests(contracts, cash, atr, row):
    if not cash or not cash.get("close") or not atr or atr <= 0:
        return []
    expiries = [r["expiry"] for r in contracts if r["kind"] == "FUT" and r["expiry"] >= row["target_session"]]
    if not expiries:
        return []
    expiry, spot = min(expiries), cash["close"]
    tests = []
    for side in ("CE", "PE"):
        direction = 1 if side == "CE" else -1
        side_rows = [r for r in contracts if r["kind"] == side and r["expiry"] == expiry
                     and direction * (float(r["strike"]) - spot) > 0]
        if any(r.get("oi") is None for r in side_rows) or len({r["lot_size"] for r in side_rows}) > 1:
            continue
        strikes = [(float(r["strike"]), r["oi"], r["lot_size"]) for r in side_rows if r["oi"] > 0]
        if not strikes:
            continue
        wall, oi, lot = min(strikes, key=lambda v: (-v[1], abs(v[0]-spot), v[0]))
        controls = [k for k, other_oi, size in strikes if other_oi < oi and size == lot and abs(k-wall) <= .25 * atr]
        if not controls:
            continue
        control = min(controls, key=lambda k: (abs(k-wall), k))
        item = {"side": side, "expiry": expiry, "wall": wall, "control": control,
                "wall_distance_atr": abs(wall-spot)/atr, "control_distance_atr": abs(control-spot)/atr,
                "days_to_expiry": (date.fromisoformat(expiry)-date.fromisoformat(row["signal_session"])).days,
                "observed": row["outcome_status"] == "observed"}
        for tag, level in (("wall", wall), ("control", control)):
            touched = through = gap = None
            if item["observed"]:
                touched = row["next_high"] >= level if side == "CE" else row["next_low"] <= level
                through = direction * (row["next_close"] - level) > 0
                gap = direction * (row["next_open"] - level) > 0
            item.update({f"{tag}_reached_or_exceeded": touched, f"{tag}_close_through": through,
                         f"{tag}_opened_beyond": gap})
        tests.append(item)
    return tests


def _summarize(samples):
    nets = [v["net_directional_pct"] for v in samples]
    return {"count": len(samples), "mean_gross_pct": _mean(v["gross_directional_pct"] for v in samples),
            "mean_net_pct": _mean(nets), "median_net_pct": median(nets) if nets else None,
            "mean_market_relative_pct": _mean(v["market_relative_pct"] for v in samples),
            "market_relative_count": sum(v["market_relative_pct"] is not None for v in samples),
            "positive_net_fraction": _mean(n > 0 for n in nets), "mean_mfe_pct": _mean(v["mfe_pct"] for v in samples),
            "mean_mae_pct": _mean(v["mae_pct"] for v in samples)}


def _evaluate_day(scan, current, target, prior_maps, split, config, cost_bps):
    day, following = scan["session"], scan["next_session"]
    current_cash = {r["symbol"]: r for r in current["cash"]}
    next_cash = {r["symbol"]: r for r in target["cash"]} if target else {}
    contracts = {}
    for contract in current["derivatives"]:
        contracts.setdefault(contract["symbol"], []).append(contract)
    rows, control_ranking = [], []
    for candidate in scan["results"]:
        symbol = candidate["symbol"]
        cash = current_cash.get(symbol)
        analysis = candidate.get("analysis") or {}
        outcome = _outcome(cash, next_cash.get(symbol))
        if target is None:
            outcome["outcome_status"] = "missing_target_session"
        row = {"signal_session": day, "target_session": following, "symbol": symbol,
               "name": candidate.get("company_name"), "status": candidate["status"], "rank": candidate["rank"],
               "bias": analysis.get("bias"), "score": analysis.get("score"), "setup": analysis.get("setup"),
               "selection_close": (cash or {}).get("close"), "reasons": candidate["reasons"],
               "metrics": analysis.get("metrics", {}), "stage": candidate["stage"], "split": split,
               "scan_ready": scan["publication_eligible"], "control_rank": None, "control_bias": None, **outcome}
        atr, inputs = _history_inputs(cash, [m.get(symbol) for m in prior_maps])
        row["wall_tests"] = _wall_tests(contracts.get(symbol, []), cash, atr, row)
        if inputs and inputs["mean_turnover"] >= config.min_turnover and inputs["relative_volume"] >= config.min_relative_volume and inputs["price_pct"]:
            score = abs(inputs["price_pct"]) * inputs["relative_volume"]
            control_ranking.append((score, symbol, "bullish" if inputs["price_pct"] > 0 else "bearish"))
        rows.append(row)
    market = _mean(r["open_close_pct"] for r in rows)
    observed = sum(r["outcome_status"] == "observed" for r in rows)
    coverage = observed / len(rows) if rows else 0
    controls = {s: (i, b) for i, (_, s, b) in enumerate(sorted(control_ranking, key=lambda x: (-x[0], x[1]))[:config.limit], 1)}
    for row in rows:
        row.update(market_open_close_pct=market, market_coverage=coverage)
        row.update(_proxy(row, row["bias"], cost_bps))
        control = controls.get(row["symbol"])
        if control:
            row["control_rank"], row["control_bias"] = control
        row["control_proxy"] = _proxy(row, row["control_bias"], cost_bps) if control else None
        row["strategy_sample"] = row["scan_ready"] and row["status"] == "selected" and row["outcome_status"] == "observed"
    status = "observed" if scan["publication_eligible"] else "incomplete_scan_inputs"
    if not target:
        status = "missing_target_session"
    elif coverage != 1 and status == "observed":
        status = "partial_outcome_coverage"
    day_result = {"session": day, "target_session": following, "split": split, "status": status,
                  "scan_ready": scan["publication_eligible"], "universe_count": len(rows), "selected_count": scan["selected_count"],
                  "observed_count": observed, "market_open_close_pct": market, "market_coverage": coverage,
                  "advances": sum(r["open_close_pct"] is not None and r["open_close_pct"] > 0 for r in rows),
                  "declines": sum(r["open_close_pct"] is not None and r["open_close_pct"] < 0 for r in rows),
                  "unchanged": sum(r["open_close_pct"] == 0 for r in rows),
                  "missing_outcomes": len(rows) - observed,
                  "unscorable_symbols": scan["missing_symbols"],
                  "scan_coverage": scan["input_dataset"].get("coverage", {}),
                  "scan_input_hash": scan["input_hash"], "signal_import_id": current["import_id"],
                  "scan_import_ids": [i["import_id"] for i in scan["input_dataset"]["imports"]],
                  "target_import_id": target["import_id"] if target else None}
    return rows, day_result


def run_backtest(store, start, end, limit=15, cost_bps=0.0, holdout_start=None):
    first, last = _date(start, "Start"), _date(end, "End")
    if first > last or last > datetime.now(IST).date():
        raise ValueError("Choose a historical date range with start on or before end.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("Choose a shortlist limit between 1 and 20.")
    if isinstance(cost_bps, bool) or not isinstance(cost_bps, (int, float)) or not math.isfinite(cost_bps) or not 0 <= cost_bps <= 10000:
        raise ValueError("Round-trip cost must be a finite value from 0 to 10,000 basis points.")
    if holdout_start is not None and not first <= _date(holdout_start, "Holdout start") <= last:
        raise ValueError("Holdout start must fall inside the selected date range.")
    config = EodConfig(limit=limit)
    days_to_inputs = {}
    dates = set()
    for index in range((last-first).days+1):
        value = first + timedelta(days=index)
        if is_session(value):
            day = value.isoformat()
            prior, following = previous_sessions(day, config.prior_sessions), next_session(day)
            days_to_inputs[day] = (prior, following)
            dates.update([*prior, day, following])
    if not dates:
        raise ValueError("The selected range contains no scheduled exchange sessions.")
    manifest = _freeze_manifest(store, dates)
    if not set(days_to_inputs).intersection(manifest):
        raise ValueError("Import at least one signal session's cash and FO Bhavcopy pair within the requested range.")
    params = {"limit": limit, "cost_bps": float(cost_bps), "holdout_start": holdout_start}
    material = {"start": start, "end": end, "config": params, "scanner_config": asdict(config), "version": VERSION, "strategy_version": SCAN_VERSION,
                "method": METHOD, "imports": manifest, "calendar": calendar_info(), "schedule": days_to_inputs}
    identity = hashlib.sha256(canonical(material).encode()).hexdigest()
    with store.connection() as db:
        old = db.execute("SELECT payload FROM behavior_runs WHERE id=?", (identity,)).fetchone()
    if old:
        return json.loads(old[0])

    @lru_cache(maxsize=23)
    def cash_day(day):
        reference = manifest.get(day)
        return store.import_for(day, reference["import_id"]) if reference else None

    @lru_cache(maxsize=1)
    def full_day(day):
        reference = manifest.get(day)
        return store.import_for(day, reference["import_id"], include_derivatives=True) if reference else None

    @lru_cache(maxsize=2)
    def previous_futures(day):
        return [r for r in full_day(day)["derivatives"] if r["kind"] == "FUT"]

    split_samples = {key: [] for key in ("development", "holdout", "boundary")}
    split_controls = {key: [] for key in split_samples}
    incomplete_samples = {key: [] for key in split_samples}
    day_results = []
    pairs = {k: 0 for k in ("pairs", "wall_close_through", "control_close_through", "wall_only_through", "control_only_through")}
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as spool:
        for day, (prior, following) in days_to_inputs.items():
            split = "development"
            if holdout_start:
                split = "holdout" if day >= holdout_start else ("boundary" if following >= holdout_start else "development")
            if day not in manifest:
                day_results.append({"session": day, "target_session": following, "status": "missing_signal_session", "split": split,
                                    "scan_ready": False, "universe_count": 0, "selected_count": 0, "observed_count": 0,
                                    "market_open_close_pct": None, "market_coverage": None, "advances": None,
                                    "declines": None, "unchanged": None, "missing_outcomes": None,
                                    "unscorable_symbols": [], "scan_coverage": {}, "signal_import_id": None, "scan_import_ids": [],
                                    "scan_input_hash": None, "target_import_id": manifest.get(following, {}).get("import_id")})
                continue
            inputs, cash_maps = [], []
            for p in prior:
                history = cash_day(p)
                cash_maps.append({r["symbol"]: r for r in history["cash"]} if history else {})
                if history:
                    if p == prior[-1]:
                        history = dict(history, derivatives=previous_futures(p))
                    inputs.append(history)
            current = full_day(day)
            scan = scan_imports([*inputs, current], day, config=config)
            rows, day_info = _evaluate_day(scan, current, cash_day(following), cash_maps, split, config, cost_bps)
            day_results.append(day_info)
            for row in rows:
                spool.write(canonical(row) + "\n")
                if row["status"] == "selected" and row["net_directional_pct"] is not None:
                    cohort = split_samples if row["strategy_sample"] else incomplete_samples
                    cohort[split].append({k: row[k] for k in ("net_directional_pct", "gross_directional_pct", "mae_pct", "mfe_pct", "market_relative_pct")})
                if row["scan_ready"] and row["control_proxy"] and row["control_proxy"]["net_directional_pct"] is not None:
                    split_controls[split].append(row["control_proxy"])
                for pair in row["wall_tests"]:
                    if pair["observed"]:
                        w, c = pair["wall_close_through"], pair["control_close_through"]
                        pairs["pairs"] += 1
                        pairs["wall_close_through"] += int(w)
                        pairs["control_close_through"] += int(c)
                        pairs["wall_only_through"] += int(w and not c)
                        pairs["control_only_through"] += int(c and not w)
        totals = {"expected_signal_days": len(day_results), "scanned_days": sum(d["status"] != "missing_signal_session" for d in day_results),
                  "scorable_days": sum(d["scan_ready"] and d["observed_count"] > 0 for d in day_results),
                  "publication_eligible_days": sum(d["scan_ready"] for d in day_results),
                  "missing_signal_days": sum(d["status"] == "missing_signal_session" for d in day_results),
                  "missing_outcome_days": sum(d["target_session"] not in manifest for d in day_results),
                  "stock_days": sum(d["universe_count"] for d in day_results), "usable_stock_days": sum(d["observed_count"] for d in day_results)}
        market_days = [d["market_open_close_pct"] for d in day_results if d["market_coverage"] == 1]
        status = "complete" if all(d["status"] == "observed" for d in day_results) else "partial"
        pairs["wall_close_through_fraction"] = pairs["wall_close_through"] / pairs["pairs"] if pairs["pairs"] else None
        pairs["control_close_through_fraction"] = pairs["control_close_through"] / pairs["pairs"] if pairs["pairs"] else None
        report = {"coverage": totals, "selected": _summarize([s for cohort in split_samples.values() for s in cohort]),
                  "price_volume_control": _summarize([s for cohort in split_controls.values() for s in cohort]),
                  "control_splits": {k: _summarize(v) for k, v in split_controls.items()},
                  "incomplete_scan_selected": _summarize([s for cohort in incomplete_samples.values() for s in cohort]),
                  "incomplete_scan_splits": {k: _summarize(v) for k, v in incomplete_samples.items()},
                  "splits": {k: _summarize(v) for k,v in split_samples.items()},
                  "h1": pairs, "market": {"label": MARKET_LABEL, "mean_daily_open_close_pct": _mean(market_days), "days": len(market_days)}}
        saved = {"id": identity, "version": VERSION, "strategy_version": SCAN_VERSION, "status": status,
                 "start": start, "end": end, "config": params, "scanner_config": asdict(config), "report": report, "days": day_results,
                 "created_at": datetime.now(IST).isoformat(), "source_manifest": list(manifest.values()),
                 "method": METHOD, "calendar": calendar_info()}
        spool.seek(0)
        def persisted_rows():
            for line in spool:
                row = json.loads(line)
                yield identity, row["signal_session"], row["symbol"], line.rstrip("\n")
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT payload FROM behavior_runs WHERE id=?", (identity,)).fetchone()
            if found:
                return json.loads(found[0])
            db.execute("INSERT INTO behavior_runs VALUES(?,?,?,?,?,?)", (identity, saved["created_at"], start, end, status, canonical(saved)))
            db.executemany("INSERT INTO behavior_outcomes VALUES(?,?,?,?)", persisted_rows())
    return saved

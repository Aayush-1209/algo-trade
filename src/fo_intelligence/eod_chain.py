"""Strike-by-strike observations pinned to the exact inputs of an evening scan."""
from .research_store import ResearchStore


def _option(row, previous):
    prior = previous.get(row["identity"])
    now = row["oi"]
    old = prior["oi"] if prior else None
    change = percentage = None
    reason = None
    if old is None or now is None:
        reason = "Missing same-contract OI observation"
    elif row["lot_size"] != prior["lot_size"]:
        reason = "Lot size changed"
    else:
        change = now - old
        reported = row.get("reported_oi_change")
        if reported is not None and abs(change - reported) > max(1, abs(change) * 1e-8):
            change = None
            reason = "Daily file change disagrees with retained baseline"
        elif old == 0:
            reason = "Prior OI was zero. Percentage unavailable"
        else:
            percentage = 100 * change / old
    return {"oi": now, "oi_change": change, "oi_change_pct": percentage, "previous_oi": old,
            "reported_oi_change": row.get("reported_oi_change"), "volume": row["volume"],
            "close": row["close"], "baseline_reason": reason, "lot_size": row["lot_size"]}


def saved_chain(store: ResearchStore, run_id, symbol, *, preview=None):
    run = preview or store.get(run_id)
    if not run or run["kind"] != "real_eod":
        raise ValueError("Choose a saved real evening scan.")
    member = next((item for item in run["results"] if item["symbol"] == symbol), None)
    metrics = ((member or {}).get("analysis") or {}).get("metrics", {})
    expiry = metrics.get("future_expiry")
    if not expiry:
        raise ValueError("This stock has no scored expiry in the saved scan.")
    session = run["session"]
    baseline = metrics["oi_baseline_session"]
    references = {item["session"]: item["import_id"] for item in run["input_dataset"]["imports"]}
    if session not in references or baseline not in references:
        raise ValueError("The saved scan lacks a referenced daily input.")
    current = store.import_for(session, references[session], include_derivatives=True)
    previous = store.import_for(baseline, references[baseline], include_derivatives=True)
    if current is None or previous is None:
        raise ValueError("A referenced daily import is unavailable.")
    def contracts(dataset):
        return (row for row in dataset["derivatives"] if row["symbol"] == symbol
                and row["expiry"] == expiry and row["kind"] in {"CE", "PE"})
    prior_rows = {row["identity"]: row for row in contracts(previous)}
    strikes = {}
    for row in contracts(current):
        strike = float(row["strike"])
        entry = strikes.setdefault(strike, {"strike": strike, "call": None, "put": None})
        entry["call" if row["kind"] == "CE" else "put"] = _option(row, prior_rows)
    return {"symbol": symbol, "company_name": member["company_name"], "session": session,
            "baseline_session": baseline, "expiry": expiry, "cash_close": metrics["close"],
            "call_oi": metrics["call_oi"], "put_oi": metrics["put_oi"], "pcr": metrics["pcr"],
            "current_import_id": references[session], "baseline_import_id": references[baseline],
            "rows": [strikes[k] for k in sorted(strikes)]}

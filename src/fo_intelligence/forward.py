"""Follow evening lists actually published before the target trading date."""
import json
from datetime import datetime
from .backtest import _outcome
from .feed import IST
from .screening import canonical


def _eligible_publication(publication):
    stamp = datetime.fromisoformat(publication["published_at"])
    return stamp.tzinfo is not None and stamp.astimezone(IST).date().isoformat() < publication["target_session"]


def _evaluate(publication, run, cash_rows=None, import_id=None):
    target = {row["symbol"]: row for row in (cash_rows or [])}
    selected = {row["symbol"]: row for row in run["results"] if row["status"] == "selected"}
    rows = []
    for symbol in publication["symbols"]:
        candidate = selected[symbol]
        bias = candidate["analysis"]["bias"]
        signal = candidate["input"]
        outcome = _outcome(signal, target.get(symbol))
        if import_id is None:
            outcome["outcome_status"] = "awaiting_final"
        move = outcome["open_close_pct"]
        signed = None
        if move is not None and bias in {"bullish", "bearish"}:
            signed = move if bias == "bullish" else -move
        rows.append(dict(outcome, symbol=symbol, rank=candidate["rank"], bias=bias,
                         signal_close=signal.get("close"), gross_directional_pct=signed))
    observed = sum(row["outcome_status"] == "observed" for row in rows)
    status = "awaiting_final"
    if import_id is not None:
        if not rows:
            status = "no_candidates"
        else:
            status = "observed" if observed == len(rows) else "partial"
    return {"version": "published-cash-1", "run_id": run["id"], "signal_session": run["session"],
            "target_session": publication["target_session"], "published_at": publication["published_at"],
            "target_import_id": import_id, "observed_count": observed, "status": status, "rows": rows}


def settle_import(db, session, import_id, cash_rows):
    """Called in the same transaction that accepts the target session's first revision."""
    for publication_json, run_json in db.execute("""
        SELECT p.payload,r.payload FROM eod_publications p JOIN eod_runs r ON r.id=p.run_id
        WHERE p.target_session=? AND p.state IN ('active','pending')
        AND NOT EXISTS(SELECT 1 FROM forward_results f WHERE f.run_id=p.run_id)""", (session,)):
        publication = json.loads(publication_json)
        if _eligible_publication(publication):
            result = _evaluate(publication, json.loads(run_json), cash_rows, import_id)
            db.execute("INSERT OR IGNORE INTO forward_results VALUES(?,?,?)",
                       (result["run_id"], import_id, canonical(result)))


def study(store, session=None):
    """Read the most recent 50 publications and reconcile any that predate this release."""
    with store.connection() as db:
        records = db.execute("""
            SELECT p.payload,p.state,f.payload FROM eod_publications p
            LEFT JOIN forward_results f ON f.run_id=p.run_id
            WHERE p.state IN ('active','pending') AND (? IS NULL OR p.target_session=?)
            ORDER BY p.target_session DESC LIMIT 50""", (session, session)).fetchall()
    sessions = []
    for publication_json, state, saved in records:
        publication = json.loads(publication_json)
        if not _eligible_publication(publication):
            continue
        if saved:
            result = json.loads(saved)
        else:
            day = publication["target_session"]
            with store.connection() as db:
                import_id = db.execute("SELECT MIN(id) FROM eod_imports WHERE session=?", (day,)).fetchone()[0]
            dataset = store.import_for(day, import_id) if import_id is not None else None
            run = store.get(publication["run_id"])
            result = _evaluate(publication, run, dataset["cash"] if dataset else None, import_id)
            if dataset:
                with store.connection() as db:
                    db.execute("INSERT OR IGNORE INTO forward_results VALUES(?,?,?)",
                               (run["id"], import_id, canonical(result)))
        sessions.append(dict(result, publication_state=state))
    return {"sessions": sessions}

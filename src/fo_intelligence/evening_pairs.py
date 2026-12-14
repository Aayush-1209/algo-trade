"""Two independent evening portfolios. Only the user's primary scan can publish."""
import json
import math
import sqlite3
import zlib
from datetime import datetime, time
from statistics import fmean, median

from .backtest import _outcome
from .eod import VERSION as MOMENTUM
from .evening_oi import VERSION as REVERSAL, DOMINANT_VERSION
from .feed import IST
from .screening import canonical
from .sessions import next_session, previous_sessions

VERSION = f"paired-open-close-1/{MOMENTUM}/{REVERSAL}"
DOMINANT_PAIR = f"paired-open-close-1/{MOMENTUM}/{DOMINANT_VERSION}"
SIDES = ("momentum", "oi_reversal")


def create_tables(db):
    # Separate storage keeps companions and retrospective scans out of the watchlist board.
    db.execute("""CREATE TABLE IF NOT EXISTS evening_pairs(
        id INTEGER PRIMARY KEY, version TEXT NOT NULL, study TEXT NOT NULL,
        signal TEXT NOT NULL, target TEXT NOT NULL, cap INTEGER NOT NULL, saved_at TEXT NOT NULL,
        ready INTEGER NOT NULL, snapshot TEXT NOT NULL, evidence BLOB NOT NULL,
        target_import_id INTEGER REFERENCES eod_imports(id), outcomes TEXT)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS evening_first_ready
        ON evening_pairs(version,study,signal,cap) WHERE ready=1""")
    db.execute("CREATE INDEX IF NOT EXISTS evening_targets ON evening_pairs(target,target_import_id)")


def _shortlist(run):
    picks = []
    for item in run["results"]:
        if item["status"] != "selected":
            continue
        a = item["analysis"]
        level = a.get("metrics", {}).get("oi_reversal") or {}
        picks.append(dict(symbol=item["symbol"], rank=item["rank"], bias=a["bias"],
                          close=item["input"]["close"], score=a["score"], setup=a["setup"],
                          side=level.get("side"), strike=level.get("strike"), dominance=level.get("dominance")))
    if len(picks) != run["selected_count"] or len({p["symbol"] for p in picks}) != len(picks):
        raise ValueError("Invalid evening selection count.")
    return dict(version=run["strategy_version"], input_hash=run["input_hash"], config=run["config"],
                ready=run["publication_eligible"], status=run["data_status"],
                picks=sorted(picks, key=lambda p: p["rank"]))


def settle_pairs(db, session, import_id, cash_rows):
    """Freeze both lists against the same first target import, including invalid bars."""
    pending = db.execute("""SELECT id,snapshot FROM evening_pairs WHERE version IN (?,?) AND target=?
        AND target_import_id IS NULL""", (VERSION, DOMINANT_PAIR, session)).fetchall()
    if not pending:
        return
    cash = {r["symbol"]: r for r in cash_rows}
    for key, snapshot in pending:
        pair = json.loads(snapshot)
        outcomes = {side: [_outcome(pick, cash.get(pick["symbol"])) for pick in pair[side]["picks"]]
                    for side in SIDES}
        db.execute("UPDATE evening_pairs SET target_import_id=?,outcomes=? WHERE id=? AND target_import_id IS NULL",
                   (import_id, canonical(outcomes), key))


def _existing(db, study, session, cap, version=VERSION):
    row = db.execute("""SELECT snapshot FROM evening_pairs
        WHERE version=? AND study=? AND signal=? AND cap=? AND ready=1""",
        (version, study, session, cap)).fetchone()
    return json.loads(row[0]) if row else None


def _save_pair(store, study, momentum, reversal):
    signal, target = momentum["session"], momentum["next_session"]
    cap = momentum["config"]["limit"]
    version = DOMINANT_PAIR if reversal["strategy_version"] == DOMINANT_VERSION else VERSION
    if (momentum["strategy_version"] != MOMENTUM or reversal["strategy_version"] not in (REVERSAL,DOMINANT_VERSION)
            or reversal["session"] != signal or reversal["next_session"] != target
            or next_session(signal) != target or reversal["config"]["limit"] != cap
            or any(momentum["input_dataset"][key] != reversal["input_dataset"][key]
                   for key in ("imports", "calendar", "universe"))):
        raise ValueError("Evening strategies require identical dates, imports, universe and limit.")
    pair = dict(study=study, signal_session=signal, target_session=target, limit=cap,
                momentum=_shortlist(momentum), oi_reversal=_shortlist(reversal))
    ready = all(pair[side]["ready"] for side in SIDES)
    context = reversal["input_dataset"]["evening_context"]
    if not ready:
        if not pair["momentum"]["ready"]:
            pair["reason"] = "Incomplete daily history or F&O coverage"
        elif context.get("cash_unit") != "INR":
            pair["reason"] = "Unverified cash turnover units"
        elif context["recording"].get("recording_source") == "archive_integrity_failure":
            pair["reason"] = "Recording archive failed verification"
        else:
            pair["reason"] = "No usable near-close Kite OI"
    evidence = zlib.compress(canonical({s: run["input_dataset"] for s, run in
                                       zip(SIDES, (momentum, reversal))}).encode(), 3)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = _existing(db, study, signal, cap, version)
        if existing:
            return existing
        target_row = db.execute("SELECT id,cash_json FROM eod_imports WHERE session=? ORDER BY id LIMIT 1",
                                (target,)).fetchone()
        now = datetime.now(IST)
        if study == "forward" and (now.date().isoformat() >= target or target_row):
            raise ValueError("The forward cutoff has passed. Use historical replay.")
        # A failed attempt may be retried when coverage is repaired. Never replace a ready pair.
        previous = db.execute("""SELECT snapshot FROM evening_pairs WHERE version=? AND study=?
            AND signal=? AND cap=? ORDER BY id DESC LIMIT 1""", (version, study, signal, cap)).fetchone()
        if previous and not ready and json.loads(previous[0]).get("reason") == pair.get("reason"):
            return json.loads(previous[0])
        pair["saved_at"] = now.isoformat()
        db.execute("""INSERT INTO evening_pairs(version,study,signal,target,cap,saved_at,ready,snapshot,evidence)
            VALUES(?,?,?,?,?,?,?,?,?)""", (version, study, signal, target, cap, pair["saved_at"],
                                          int(ready), canonical(pair), evidence))
        if target_row:
            from .research_store import _unpack
            settle_pairs(db, target, target_row[0], json.loads(_unpack(target_row[1])))
    return pair


def record_scan(store, primary):
    """Run the companion from the primary's immutable daily revisions, without publishing it."""
    signal, target = primary["session"], primary["next_session"]
    cap = primary["config"]["limit"]
    dominant = primary["strategy_version"] == DOMINANT_VERSION
    if target <= datetime.now(IST).date().isoformat():
        return replay(store, signal, cap, dominant=dominant)
    with store.connection() as db:
        saved = _existing(db, "forward", signal, cap)
        updated = _existing(db, "forward", signal, cap, DOMINANT_PAIR)
    if saved and updated:
        return updated if dominant else saved
    inputs = store._inputs(signal, import_refs=primary["input_dataset"]["imports"])
    if primary["strategy_version"] in (REVERSAL, DOMINANT_VERSION):
        momentum = store.rank_eod(inputs, signal, cap, "momentum")
        reversal = primary
    elif primary["strategy_version"] == MOMENTUM:
        momentum = primary
        reversal = store.rank_eod(inputs, signal, cap, "oi_reversal")
    else:
        raise ValueError("Unsupported ranking for paired research.")
    result = _save_pair(store, "forward", momentum, reversal)
    # Preserve the original reversal as a control on the exact same observations.
    if not (saved if dominant else updated):
        variant = store.rank_eod(inputs, signal, cap, "oi_reversal" if dominant else "oi_dominance",
                                 evening_context=reversal["input_dataset"]["evening_context"])
        _save_pair(store, "forward", momentum, variant)
    return result


def replay(store, signal, cap, *, dominant=False):
    """First-ingested daily revisions and only OI received before the target date."""
    target = next_session(signal)
    if target > datetime.now(IST).date().isoformat():
        raise ValueError("Use a completed historical signal for replay.")
    days = previous_sessions(signal, 20) + [signal]
    with store.connection() as db:
        saved = _existing(db, "replay", signal, cap, DOMINANT_PAIR if dominant else VERSION)
        if saved:
            return saved
        marks = ",".join("?" for _ in days)
        refs = [{"import_id": row[0]} for row in db.execute(
            f"SELECT MIN(id) FROM eod_imports WHERE session IN ({marks}) GROUP BY session ORDER BY session", days)]
        # Reuse frozen evidence across limits when the exact daily revisions agree.
        frozen = db.execute("""SELECT evidence FROM evening_pairs WHERE version IN (?,?) AND study='replay'
            AND signal=? AND ready=1 ORDER BY id LIMIT 1""", (VERSION, DOMINANT_PAIR, signal)).fetchone()
    inputs = store._inputs(signal, import_refs=refs)
    momentum = store.rank_eod(inputs, signal, cap, "momentum")
    context = None
    if frozen:
        dataset = json.loads(zlib.decompress(frozen[0]))["oi_reversal"]
        if dataset["imports"] == momentum["input_dataset"]["imports"]:
            context = dataset["evening_context"]
    cutoff = datetime.combine(datetime.fromisoformat(signal).date(), time.max, IST)
    if not momentum["publication_eligible"]:
        context = dict(session=signal, cash_unit="unknown", recording={"contracts":{}, "expiries":{}})
    reversal = store.rank_eod(inputs, signal, cap, "oi_dominance" if dominant else "oi_reversal",
                              evening_context=context, recording_cutoff=cutoff)
    return _save_pair(store, "replay", momentum, reversal)


def _measure(pair, outcomes, cost_bps):
    for side in SIDES:
        basket = pair[side]
        returns = []
        for i, pick in enumerate(basket["picks"]):
            result = outcomes[side][i] if outcomes else {"outcome_status": "awaiting_final"}
            pick.update(result)
            value = result.get("open_close_pct")
            if value is not None and pick["bias"] in ("bullish", "bearish"):
                gross = value if pick["bias"] == "bullish" else -value
                pick.update(gross_pct=gross, net_pct=gross-cost_bps/100)
                returns.append(gross)
        basket["observed"] = len(returns)
        if basket["ready"] and returns and len(returns) == len(basket["picks"]):
            basket.update(gross_pct=fmean(returns), net_pct=fmean(returns)-cost_bps/100)
    if pair.get("reason"):
        return
    if not all(pair[s]["picks"] for s in SIDES):
        pair["reason"] = "Empty shortlist"
    elif outcomes is None:
        pair["reason"] = "Awaiting target Bhavcopy"
    elif any("net_pct" not in pair[s] for s in SIDES):
        pair["reason"] = "Incomplete stock outcomes"
    else:
        pair["difference_pp"] = pair["oi_reversal"]["net_pct"] - pair["momentum"]["net_pct"]


def _summary(days, side):
    if not days:
        return None
    values = [p[side]["net_pct"] for p in days]
    wealth = peak = 1.0
    drawdown = 0.0
    # Daily rebalancing. Do not compound through a loss of the entire model capital.
    for value in values:
        if value <= -100:
            wealth = None
            break
        wealth *= 1 + value / 100
        peak = max(peak, wealth)
        drawdown = min(drawdown, 100*(wealth/peak-1))
    return dict(days=len(days), positive_days=sum(v > 0 for v in values), median_net_pct=median(values),
                mean_net_pct=fmean(values), mean_gross_pct=fmean(p[side]["gross_pct"] for p in days),
                compounded_pct=100*(wealth-1) if wealth is not None else None,
                drawdown_pct=drawdown if wealth is not None else None)


def report(store, study, cap, cost_bps=0, start=None, end=None, *, dominant=False):
    version = DOMINANT_PAIR if dominant else VERSION
    if (study not in ("forward", "replay") or not 1 <= cap <= 20 or not math.isfinite(cost_bps)
            or not 0 <= cost_bps <= 1000 or (start and end and end < start)):
        raise ValueError("Check the comparison dates, stock limit and round-trip cost.")
    with store.connection() as db:
        rows = db.execute("""SELECT snapshot,outcomes,target_import_id FROM evening_pairs
            WHERE id IN (SELECT MAX(id) FROM evening_pairs WHERE version=? AND study=? AND cap=?
            AND signal BETWEEN ? AND ? GROUP BY signal) ORDER BY signal""",
            (version, study, cap, start or "", end or "9999")).fetchall()
        latest = db.execute("""SELECT cap FROM evening_pairs WHERE version=? AND study='forward'
            ORDER BY signal DESC,id DESC LIMIT 1""", (version,)).fetchone()
    pairs = []
    for payload, outcome_json, import_id in rows:
        pair = json.loads(payload)
        pair["target_import_id"] = import_id
        _measure(pair, json.loads(outcome_json) if outcome_json else None, cost_bps)
        pairs.append(pair)
    complete = [p for p in pairs if not p.get("reason")]
    results = {side: _summary(complete, side) for side in SIDES}
    return dict(version=version, study=study, limit=cap, cost_bps=cost_bps, days=pairs[::-1],
                matched=len(complete), latest_limit=latest[0] if latest else 15, summary=results)


def replay_dates(store):
    """Only offer imported signals with a target file and some live recording evidence."""
    with store.connection() as db:
        imported = {r[0] for r in db.execute("SELECT DISTINCT session FROM eod_imports")}
        saved = {r[0] for r in db.execute("SELECT DISTINCT signal FROM evening_pairs WHERE study='replay'")}
    data = store.path.parent
    archive = data / "recording_archive" / "live"
    recorded = {d.name for d in archive.glob("*") if d.is_dir()} | saved
    path = data / "observations.sqlite3"
    if path.is_file():
        from contextlib import closing
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            recorded.update(row[0] for row in db.execute("SELECT DISTINCT session FROM observations WHERE mode='live'"))
    sessions = []
    for day in sorted(imported):
        try:
            if next_session(day) in imported:
                sessions.append(day)
        except ValueError:
            continue
    return dict(dates=[d for d in sessions if d in recorded], missing_recordings=len(set(sessions)-recorded))

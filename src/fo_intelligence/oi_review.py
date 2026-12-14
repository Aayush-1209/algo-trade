"""Versioned OI contact review. No orders, broker access or rewritten events."""
from datetime import datetime, timedelta
import json
import math
from pathlib import Path

from .cold_archive import ArchiveError, ColdArchive
from .feed import IST
from .forward_paths import _read
from .observation_store import _time
from .session_phases import session_policy


VERSION = "oi-contact-review-1"
MINUTE_VERSION = "oi-cash-minute-review-1"
HORIZONS = (5, 15, 30)
# The same predicate is used for the partial index and historical query.
REVIEW_EVENTS = """json_extract(payload,'$.state') IN
    ('near_level','opening_zone','touch','overshoot','retest','opening_reaction',
     'rejection','accepted_break','continuation')"""
CONTACTS = {"touch", "opening_zone", "retest"}
REACTIONS = {"rejection", "opening_reaction"}


def _expected(event):
    return "bearish" if event["side"] == "CE" else "bullish"


def _aligned(event):
    return (event["state"] in REACTIONS and event.get("observed_contact")
            and event["direction"] == _expected(event))


def _opposite(event):
    fields = event["identity"].split(":")
    fields[3] = "PE" if event["side"] == "CE" else "CE"
    return ":".join(fields)


def _keys(event, result):
    return tuple((_opposite(event), int(_time(result[t]).timestamp() // 60))
                 for t in ("anchor_time", "endpoint_time"))


def _connection(value):
    # Subscription suffixes are contract specific.
    return (value or "").split(":")[:3]


def _paper(event, result, quotes):
    """Match bid/ask to the two recorded cash minutes. Never use the best price."""
    start, end = _keys(event, result)
    buy, sell = quotes.get(start), quotes.get(end)
    if not buy or not sell:
        return {"status": "missing_quote"}
    if any(buy.get(k) != sell.get(k) for k in ("continuity_id", "scope_id", "lot_size")):
        return {"status": "option_interrupted"}
    cash = event["cash"]
    lot = buy.get("lot_size")
    if (type(lot) is not int or lot <= 0 or not buy.get("continuity_id")
            or _connection(buy["continuity_id"]) != _connection(cash["continuity_id"])
            or (event.get("option") or {}).get("lot_size", lot) != lot):
        return {"status": "unmatched_contract"}
    confirmed = _time(event["confirmed_at"])
    for quote, leg in ((buy, "anchor"), (sell, "endpoint")):
        source, receipt = _time(quote["exchange_time"]), _time(quote["received_at"])
        bid, ask = quote.get("bid"), quote.get("ask")
        if (quote.get("identity") != start[0] or quote.get("session") != event["session"]
                or quote.get("mode") != cash["mode"] or quote.get("quality") != "fresh"
                or quote.get("kind") != start[0].split(":")[3]
                or quote.get("expiry") != start[0].split(":")[2] or quote.get("strike") != event["level"]):
            return {"status": "unmatched_contract"}
        if (not all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in (bid, ask))
                or bid > ask):
            return {"status": "invalid_book"}
        cash_source = _time(result[leg+"_time"])
        cash_received = _time(result[leg+"_received_at"])
        if (not -5 <= (receipt-source).total_seconds() <= 60 or min(source, receipt) <= confirmed
                or int(source.timestamp()//60) != int(cash_source.timestamp()//60)
                or abs((source-cash_source).total_seconds()) > 30
                or abs((receipt-cash_received).total_seconds()) > 30
                or receipt > _time(result["completed_at"])
                or (leg == "anchor" and receipt > confirmed+timedelta(seconds=60))
                or (leg == "endpoint" and min(source, receipt) < _time(result["target_time"]))):
            return {"status": "quote_time_mismatch"}
    gross = round((sell["bid"] - buy["ask"]) * lot, 2)
    return dict(status="priced", identity=start[0], lot=lot, ask=buy["ask"], bid=sell["bid"],
                entry=buy["exchange_time"], exit=sell["exchange_time"],
                entry_received=buy["received_at"], exit_received=sell["received_at"],
                seconds=(_time(sell["received_at"])-_time(buy["received_at"])).total_seconds(),
                gross_inr=gross, premium_pct=100*gross/(lot*buy["ask"]))


def _extremes(rows):
    return {key: dict(price=sample["price"], time=sample["exchange_time"])
            for key, sample in (("high", max(rows, key=lambda r: r["price"])),
                                ("low", min(rows, key=lambda r: r["price"])))}


def capture_review(event, result, rows, observations):
    """Additional immutable evidence for new outcomes, before hot data rotates."""
    if result["status"] != "available" or event["state"] not in (
            CONTACTS | REACTIONS | {"near_level", "accepted_break", "overshoot", "continuation"}):
        return
    facts = dict(version=VERSION, **_extremes(rows))
    result["review"] = facts
    if not _aligned(event):
        return
    keys = _keys(event, result)
    with observations.connection() as db:
        quotes = _hot_quotes(db, event["cash"]["mode"], event["session"], keys)
    facts["paper"] = _paper(event, result, quotes)


def _hot_quotes(db, mode, session, keys):
    quotes = {}
    for key in keys:
        row = db.execute("""SELECT payload FROM observations
            WHERE mode=? AND identity=? AND session=? AND bucket=?""",
                         (mode, key[0], session, key[1])).fetchone()
        if row:
            quotes[key] = json.loads(row[0])
    return quotes


def _historical_quotes(directory, mode, session, keys):
    """Old outcomes only. Read both tiers so hot-store pruning cannot truncate a day."""
    if not keys:
        return {}, "not_needed"
    with _read(directory / "observations.sqlite3") as db:
        db.execute("BEGIN")
        quotes = _hot_quotes(db, mode, session, keys)
        receipts = db.execute("""SELECT path FROM observation_archive_receipts
                                 WHERE mode=? AND session=?""", (mode, session)).fetchall()
    if not receipts:
        return quotes, "working_recording"
    archive = ColdArchive(directory / "recording_archive")
    try:
        for path, in receipts:
            for row in archive.iter_rows(path):
                key = (row[1], row[3])
                if key not in keys or row[0] != mode or row[2] != session:
                    continue
                candidate = json.loads(row[6])
                old = quotes.get(key)
                if old:
                    delta = _time(candidate["exchange_time"]) - _time(old["exchange_time"])
                    if not delta and old != candidate:
                        raise ArchiveError("Conflicting quote")
                    if delta.total_seconds() <= 0:
                        continue
                quotes[key] = candidate
    except (ArchiveError, OSError):
        return {}, "archive_unverified"
    return quotes, "verified_chunks_and_working_recording"


def _historical_extremes(db, mode, event, result):
    """Only recover timing if the cash path reproduces both frozen excursions."""
    first, last = [int(_time(result[k]).timestamp() // 60) for k in ("anchor_time", "endpoint_time")]
    rows = [dict(price=result["anchor_price"], exchange_time=result["anchor_time"])]
    for source, price, continuity, received in db.execute("""SELECT source,price,continuity,received
            FROM cash_minutes WHERE mode=? AND session=? AND symbol=? AND minute>? AND minute<=?
            ORDER BY minute""", (mode, event["session"], event["symbol"], first, last)):
        if continuity != event["cash"]["continuity_id"] or received > _time(result["completed_at"]).timestamp():
            return {}
        rows.append(dict(price=price, exchange_time=datetime.fromtimestamp(source, IST).isoformat()))
    if (len(rows) != result["expected_samples"] or _time(rows[-1]["exchange_time"]) != _time(result["endpoint_time"])
            or not math.isclose(100*(rows[-1]["price"]/result["anchor_price"]-1), result["cash_change_pct"], abs_tol=1e-8)):
        return {}
    extremes = _extremes(rows)
    for key, metric in (("high", "upward_excursion_pct"), ("low", "downward_excursion_pct")):
        if not math.isclose(100*(extremes[key]["price"]/result["anchor_price"]-1), result[metric], abs_tol=1e-8):
            return {}
    return extremes


def _half(time, midpoint):
    return "first" if _time(time) < midpoint else "second"


def _move(event, result, facts, midpoint):
    if result["status"] != "available":
        return {"status": result["status"], "samples": result.get("sample_count"),
                "expected": result.get("expected_samples")}
    anchor = result["anchor_price"]
    sign = -1 if event["side"] == "CE" else 1
    move = dict(status="available", start=anchor, start_time=result["anchor_time"],
                end=round(anchor*(1 + result["cash_change_pct"]/100), 6), end_time=result["endpoint_time"],
                seconds=result["actual_elapsed_seconds"], directional_pct=sign*result["cash_change_pct"],
                end_half=_half(result["endpoint_time"], midpoint))
    for key, name, metric in (("high", "best" if sign > 0 else "worst", "upward_excursion_pct"),
                              ("low", "worst" if sign > 0 else "best", "downward_excursion_pct")):
        sample = facts.get(key)
        value = result[metric]
        point = dict(pct=sign*value, price=round(anchor*(1+value/100), 6))
        if sample:
            point.update(time=sample["time"], half=_half(sample["time"], midpoint),
                         seconds=(_time(sample["time"])-_time(result["anchor_time"])).total_seconds())
        move[name] = point
    if _aligned(event):
        move["paper"] = facts.get("paper") or {"status": "unavailable"}
    return move


def _brief(row):
    return {key: row[key] for key in ("time", "price", "state", "confirmed")}


def _timeline(events, levels, midpoint):
    """Link only within the recorded run of one reference. Never infer a touch from a gap."""
    pending_near, pending_touch = {}, {}
    rows = []
    for event in events:
        state = event["state"]
        key = (event["parent_id"], event["encounter"])
        level = levels.get((event["report_id"], event["identity"])) or {}
        gate = event.get("candidate_filter") or {}
        match = (event.get("strategy_match") or {}).get("status") == "observed_match"
        aligned = bool(_aligned(event))
        if state == "near_level":
            pending_touch.pop(key, None)
        row = dict(time=event["source_time"], price=event["price"], state=state, confirmed=event["confirmed_at"],
                   id=event["id"], session=event["session"], symbol=event["symbol"],
                   side=event["side"], level=event["level"], expiry=event["identity"].split(":")[2],
                   rank=level.get("rank"), prior_oi=level.get("raw_oi"),
                   half=_half(event["confirmed_at"], midpoint), observed=event["observed_contact"],
                   direction=event["direction"], aligned=aligned, pattern=aligned and match,
                   gate=gate.get("status", "unknown"), combined_oi=gate.get("observed_combined_oi"),
                   oi=event["oi"], oi_change=event["oi_change"], oi_change_pct=event["oi_change_pct"],
                   outcomes={})
        if state == "near_level":
            pending_near[key] = row
        elif state in CONTACTS:
            pending_touch[key] = row
            if key in pending_near:
                pending_near[key]["contact"] = _brief(row)
        elif state in REACTIONS or state in ("accepted_break", "continuation"):
            contact = pending_touch.pop(key, None)
            near = pending_near.pop(key, None)
            for earlier in (near, contact):
                if earlier:
                    earlier["resolution"] = dict(**_brief(row), aligned=aligned, direction=event["direction"])
            if contact and event["observed_contact"]:
                row["contact"] = _brief(contact)
                row["contact_seconds"] = (_time(row["confirmed"])-_time(contact["time"])).total_seconds()
            if near:
                row["near"] = _brief(near)
        rows.append(row)
    return rows


def _read_events(db, mode, day):
    # Release the read transaction before doing any expensive path or archive replay.
    levels = {}
    for report_id, payload in db.execute("SELECT id,payload FROM oi_encounter_reports WHERE mode=? AND session=?",
                                         (mode, day)):
        for candidate in json.loads(payload)["results"]:
            for level in candidate.get("levels", []):
                if level.get("reference_reasons"):
                    levels[report_id, level["identity"]] = level
    payloads = db.execute(f"""SELECT payload FROM oi_encounter_events
        WHERE mode=? AND session=? AND {REVIEW_EVENTS} ORDER BY confirmed_at,rowid""", (mode, day)).fetchall()
    events = []
    for data, in payloads:
        event = json.loads(data)
        if not event.get("cash"):
            continue
        for horizon, payload in db.execute(
                "SELECT horizon,payload FROM oi_encounter_outcomes WHERE mode=? AND event_id=?", (mode, event["id"])):
            event["outcomes"][str(horizon)] = json.loads(payload)
        events.append(event)
    return events, levels


def _minute_moves(db, mode, event, start, end, midpoint):
    """Independent source-minute comparison, never a substitute for a strict option fill."""
    saved = event["outcomes"]
    moves = {h: dict(status=r["status"], strict_status=r["status"]) for h, r in saved.items()}
    candidates = [(int(h), r) for h, r in saved.items() if r["status"] in ("available", "unavailable")]
    if not candidates:
        return moves
    for h, _ in candidates:
        moves[str(h)]["status"] = "anchor_unavailable"
    reference = candidates[0][1]
    cash = event["cash"]
    confirmed = _time(event["confirmed_at"])
    if (not reference.get("anchor_time") or not reference.get("anchor_received_at")
            or not reference.get("anchor_price") or not cash.get("continuity_id")
            or cash.get("identity") != f"NSE:{event['symbol']}:EQ" or cash.get("mode") != mode):
        return moves
    source, receipt = (_time(reference[k]) for k in ("anchor_time","anchor_received_at"))
    base = reference["anchor_price"]
    if (not start <= confirmed < min(source, receipt) or max(source, receipt) >= end
            or not 0 < (receipt-confirmed).total_seconds() <= 60 or base <= 0 or not math.isfinite(base)):
        return moves
    first = int(source.timestamp()//60)
    samples = db.execute("""SELECT minute,source,received,price,continuity FROM cash_minutes
        WHERE mode=? AND session=? AND symbol=? AND minute BETWEEN ? AND ? ORDER BY minute""",
        (mode, event["session"], event["symbol"], first+1, first+max(h for h,_ in candidates))).fetchall()
    rows = [dict(price=base, exchange_time=source.isoformat())]
    latest_receipt = receipt.timestamp()
    failed = None
    for h, result in sorted(candidates):
        key = str(h)
        if any(result.get(k) != reference.get(k) for k in ("anchor_time","anchor_received_at","anchor_price")):
            continue
        completed = _time(result["completed_at"]).timestamp()
        if (first+h+1)*60 > min(end.timestamp(), completed):
            moves[key]["status"] = "incomplete_minute"
            continue
        while len(rows) <= h and not failed:
            idx = len(rows)-1
            if idx >= len(samples) or samples[idx][0] != first + idx + 1:
                failed = "recording_gap"
                break
            minute, stamp, received, price, continuity = samples[idx]
            if continuity != cash["continuity_id"]:
                failed = "interrupted"
                break
            if (int(stamp//60) != minute or not -5 <= received-stamp <= 60
                    or not receipt.timestamp() < received < end.timestamp()
                    or price <= 0 or not math.isfinite(price)):
                failed = "invalid_sample"
                break
            latest_receipt = max(latest_receipt, received)
            rows.append(dict(price=price, exchange_time=datetime.fromtimestamp(stamp, IST).isoformat()))
        if failed or latest_receipt > completed:
            moves[key]["status"] = failed or "late_replacement"
            continue
        facts = _extremes(rows)
        def change(point):
            return 100*(point["price"]/base-1)
        comparison = dict(status="available", anchor_time=source.isoformat(), anchor_price=base,
                          endpoint_time=rows[-1]["exchange_time"], cash_change_pct=change(rows[-1]),
                          upward_excursion_pct=change(facts["high"]), downward_excursion_pct=change(facts["low"]),
                          actual_elapsed_seconds=(_time(rows[-1]["exchange_time"])-source).total_seconds())
        move = _move(event, comparison, facts, midpoint)
        move.pop("paper", None)
        move["strict_status"] = result["status"]
        moves[key] = move
    return moves


def _review_day(directory, mode, day, timing):
    policy = session_policy(day, "cash", cas_eligible=True)
    if policy["status"] != "verified_regular":
        return dict(session=day, status=policy["status"], rows=[])
    start, end = (_time(policy[k]) for k in ("continuous_start", "continuous_end"))
    midpoint = start + (end-start)/2
    with _read(directory / "oi_encounters.sqlite3") as db:
        events, levels = _read_events(db, mode, day)
    rows = _timeline(events, levels, midpoint)
    if timing == "minute":
        with _read(directory / "forward_paths.sqlite3") as db:
            db.execute("BEGIN")
            for event, row in zip(events, rows):
                row["outcomes"] = _minute_moves(db, mode, event, start, end, midpoint)
        return dict(session=day, midpoint=midpoint.isoformat(), status="recorded", quote_replay="cash_only",
                    rows=rows[::-1])
    keys = {key for event in events if _aligned(event)
            for result in event["outcomes"].values()
            if result["status"] == "available" and "review" not in result
            for key in _keys(event, result)}
    quotes, source = _historical_quotes(directory, mode, day, keys)
    with _read(directory / "forward_paths.sqlite3") as db:
        for event, row in zip(events, rows):
            for horizon in HORIZONS:
                result = event["outcomes"][str(horizon)]
                facts = result.get("review", {})
                if result["status"] == "available" and "review" not in result:
                    facts = _historical_extremes(db, mode, event, result)
                    if _aligned(event):
                        facts["paper"] = (_paper(event, result, quotes) if source != "archive_unverified"
                                          else {"status": source})
                row["outcomes"][str(horizon)] = _move(event, result, facts, midpoint)
    return dict(session=day, midpoint=midpoint.isoformat(), status="recorded", quote_replay=source,
                rows=rows[::-1])


def review_report(directory, mode, session=None, count=1, *, timing="strict"):
    directory = Path(directory)
    if mode not in ("live", "demo") or count not in (1, 5, 20) or timing not in ("strict", "minute"):
        raise ValueError("Choose a supported OI review period.")
    with _read(directory / "oi_encounters.sqlite3") as db:
        sessions = [row[0] for row in db.execute("""SELECT DISTINCT session FROM oi_encounter_reports
            WHERE mode=? ORDER BY session DESC""", (mode,))]
    # The selected date is the last included session. Do not silently substitute a later one.
    days = [day for day in sessions if not session or day <= session][:count]
    if session and session not in sessions:
        days = []
    return dict(version=MINUTE_VERSION if timing == "minute" else VERSION, timing=timing,
                mode=mode, sessions=sessions, days=[_review_day(directory, mode, day, timing) for day in days])


def event_trail(directory, mode, event_id, now=None):
    """Follow the permanent sampled cash record, stopping at the first gap."""
    directory = Path(directory)
    now = _time(now) if now is not None else datetime.now(IST)
    with _read(directory / "oi_encounters.sqlite3") as db:
        saved = db.execute("""SELECT e.payload, a.payload FROM oi_encounter_events e
            LEFT JOIN oi_encounter_anchors a ON a.mode=e.mode AND a.event_id=e.id
            WHERE e.mode=? AND e.id=?""", (mode, event_id)).fetchone()
    if not saved:
        return dict(status="unknown_event")
    event = json.loads(saved[0])
    policy = session_policy(event["session"], "cash", cas_eligible=True)
    if policy["status"] != "verified_regular":
        return dict(status=policy["status"])
    if not saved[1]:
        return dict(status="no_post_alert_anchor")
    anchor = json.loads(saved[1])
    source = _time(anchor["exchange_time"])
    start, close = (_time(policy[k]) for k in ("continuous_start", "continuous_end"))
    midpoint = start+(close-start)/2
    stop = min(now, close).replace(second=0, microsecond=0)
    if (not start <= source < stop or source <= _time(event["confirmed_at"])
            or _time(anchor["received_at"]) > now or anchor["identity"] != f"NSE:{event['symbol']}:EQ"
            or not anchor.get("continuity_id") or anchor["continuity_id"] != event["cash"]["continuity_id"]):
        return dict(status="anchor_unavailable")
    sign = -1 if event["side"] == "CE" else 1
    def point(stamp, price):
        return dict(time=stamp.isoformat(), price=price, pct=sign*100*(price/anchor["price"]-1),
                    seconds=(stamp-source).total_seconds())
    samples = [point(source, anchor["price"])]
    next_minute = int(source.timestamp()//60)+1
    last = int(stop.timestamp()//60)-1
    status = "through_close" if now >= close else "in_progress"
    with _read(directory / "forward_paths.sqlite3") as db:
        for minute, epoch, received, price, continuity in db.execute("""SELECT minute,source,received,price,continuity
            FROM cash_minutes WHERE mode=? AND session=? AND symbol=? AND minute BETWEEN ? AND ?
            ORDER BY minute""", (mode, event["session"], event["symbol"], next_minute, last)):
            if minute != next_minute or received > now.timestamp():
                status = "recording_gap"
                break
            if continuity != anchor["continuity_id"]:
                status = "continuity_changed"
                break
            samples.append(point(datetime.fromtimestamp(epoch, IST), price))
            next_minute += 1
    if next_minute <= last and status in ("in_progress", "through_close"):
        status = "recording_gap"
    halves = []
    for name, group in (("first", [p for p in samples if _time(p["time"]) < midpoint]),
                        ("second", [p for p in samples if _time(p["time"]) >= midpoint])):
        if group:
            halves.append(dict(half=name, first=group[0], last=group[-1], count=len(group),
                               best=max(group,key=lambda p:p["pct"]), worst=min(group,key=lambda p:p["pct"])))
    return dict(status=status, start=samples[0], end=samples[-1], halves=halves, samples=len(samples),
                midpoint=midpoint.isoformat())

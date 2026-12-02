"""Minute-aligned replay of captured stock option OI and cash prices."""

import re
from collections import defaultdict
from datetime import date, datetime

from .feed import IST
from .market import percent


def recorded_catalog(store):
    """Return the stock and expiry choices available in this mode's archive."""
    with store.connection() as db:
        rows = db.execute("""SELECT DISTINCT identity FROM observations
            WHERE mode=? AND identity>='NFO:' AND identity<'NFO;'""", (store.mode,))
        choices = defaultdict(set)
        for identity, in rows:
            _, symbol, expiry, kind, _ = identity.split(":")
            if kind in {"CE", "PE"}:
                choices[symbol].add(expiry)
    return {"mode": store.mode, "symbols": sorted(choices),
            "expiries": {symbol: sorted(values) for symbol, values in choices.items()}}


def _side(samples, start, end, max_gap):
    result = {"start_oi": None, "end_oi": None, "start_time": None, "end_time": None,
              "change": None, "change_pct": None, "reason": None, "missing_minutes": 0,
              "end_lot": None, "endpoint_change": None, "endpoint_change_pct": None}
    # A 30-second store can supply two readings for a minute. Keep the latest
    # source reading actually received by that minute's end for each endpoint.
    by_minute = {}
    for sample in samples:
        minute = int(sample[0] // 60)
        if minute in (start, end) and sample[1] >= (minute + 1) * 60:
            continue
        by_minute[minute] = sample
    result["missing_minutes"] = end - start + 1 - len(by_minute)
    first, last = by_minute.get(start), by_minute.get(end)
    for label, value in (("start", first), ("end", last)):
        if value:
            result[label + "_oi"] = value[2]
            result[label + "_time"] = datetime.fromtimestamp(value[0], IST).isoformat()
    if last:
        result["end_lot"] = last[3]
    if first is None or last is None:
        result["reason"] = "Missing a selected-minute observation."
        return result
    points = list(by_minute.values())
    # An endpoint net can survive a feed interruption for the same contract.
    # A change in contract units, even within one minute, invalidates it.
    lot = first[3]
    same_units = (type(lot) is int and lot > 0 and last[3] == lot and
                  all(sample[3] == lot for sample in samples if first[0] <= sample[0] <= last[0]))
    if first[2] is not None and last[2] is not None and same_units:
        result["endpoint_change"] = last[2] - first[2]
        result["endpoint_change_pct"] = percent(last[2], first[2])
    if any(point[2] is None for point in points):
        result["reason"] = "OI is unavailable within this interval."
    elif any(b[0] - a[0] > max_gap for a, b in zip(points, points[1:])):
        result["reason"] = "The recording contains a source-time gap."
    elif not same_units or len({(point[4], point[5]) for point in points}) != 1:
        result["reason"] = "The connection, strike scope or contract units changed."
    else:
        result["change"] = last[2] - first[2]
        result["change_pct"] = percent(last[2], first[2])
        if first[2] == 0:
            result["reason"] = "Starting OI is zero. Percentage change is undefined."
    return result


def _range_total(quotes):
    matched = [quote for quote in quotes if quote["endpoint_change"] is not None]
    result = {"start_oi": None, "end_oi": None, "change": None, "change_pct": None,
              "strikes": 0, "interrupted_strikes": 0, "reason": None}
    if not matched:
        if not any(quote["start_oi"] is not None for quote in quotes):
            result["reason"] = "No OI recorded on this side at the start minute."
        elif not any(quote["end_oi"] is not None for quote in quotes):
            result["reason"] = "No OI recorded on this side at the end minute."
        else:
            result["reason"] = "No strike has comparable OI and contract units at both endpoints."
    elif len({quote["end_lot"] for quote in matched}) != 1:
        result["reason"] = "Lot sizes differ across the strikes with both endpoints."
    else:
        start = sum(quote["start_oi"] for quote in matched)
        end = sum(quote["end_oi"] for quote in matched)
        result.update(start_oi=start, end_oi=end, change=end - start, change_pct=percent(end, start),
                      strikes=len(matched), interrupted_strikes=sum(q["change"] is None for q in matched))
    return result


def _totals(rows):
    result = {"strikes": len(rows), "pcr": None, "pcr_reason": None}
    lots = set()
    for side, plural in (("call", "calls"), ("put", "puts")):
        quotes = [row[side] for row in rows]
        result[side + "_range"] = _range_total(quotes)
        covered = [q for q in quotes if q["end_oi"] is not None]
        side_lots = {q["end_lot"] for q in covered}
        lots.update(side_lots)
        complete = bool(quotes) and len(quotes) == len(covered) and len(side_lots) == 1
        result["covered_" + plural] = len(covered)
        known_units = len(side_lots) == 1 and all(type(lot) is int and lot > 0 for lot in side_lots)
        observed_total = sum(q["end_oi"] for q in covered) if known_units else None
        result["reported_" + side + "_oi"] = observed_total
        result[side + "_oi"] = observed_total if complete else None
        result[side + "_change"] = (sum(q["change"] for q in quotes)
                                    if complete and known_units and all(q["change"] is not None for q in quotes)
                                    else None)
    if not rows or result["call_oi"] is None or result["put_oi"] is None:
        result["pcr_reason"] = "The ending minute lacks comparable OI for every displayed strike and side."
    elif len(lots) != 1:
        result["pcr_reason"] = "The recorded lot sizes differ across the basket."
    elif result["call_oi"] == 0:
        result["pcr_reason"] = "Total call OI is zero."
    else:
        result["pcr"] = result["put_oi"] / result["call_oi"]
    paired = [row for row in rows if row["call"]["end_oi"] is not None
              and row["put"]["end_oi"] is not None and type(row["call"]["end_lot"]) is int
              and row["call"]["end_lot"] > 0 and row["call"]["end_lot"] == row["put"]["end_lot"]]
    result["paired_strikes"] = len(paired)
    comparable_units = len({row["call"]["end_lot"] for row in paired}) == 1
    for side in ("call", "put"):
        result["paired_" + side + "_oi"] = sum(row[side]["end_oi"] for row in paired) if comparable_units else None
    result["paired_pcr"] = (result["paired_put_oi"] / result["paired_call_oi"]
                            if result["paired_call_oi"] else None)
    return result


def strike_range(store, symbol, expiry, session=None, start_minute=None, end_minute=None, *, contracts=None, window=None):
    """Compare source-minute endpoints for a single underlying, expiry and trading date.

    Minutes are Unix minute numbers. Raw OI is returned even if continuity rules
    prevent a change. A basket PCR uses one minute of quotes (possibly 59s apart).
    """
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9&_.-]{1,40}", symbol):
        raise ValueError("Invalid stock symbol.")
    expiry = date.fromisoformat(expiry).isoformat()
    if session:
        session = date.fromisoformat(session).isoformat()
    for minute in (start_minute, end_minute):
        if minute is not None and (type(minute) is not int or not 0 <= minute < 2**32):
            raise ValueError("Range endpoints must be Unix minute numbers.")
    if start_minute is not None and end_minute is not None and start_minute > end_minute:
        raise ValueError("The start minute must precede or equal the end minute.")
    if window is not None and start_minute is not None:
        raise ValueError("Choose either a time window or an explicit start minute.")
    if window not in (None, "all"):
        if not re.fullmatch(r"[1-9][0-9]{0,3}", str(window)) or int(window) >= 1440:
            raise ValueError("Choose a time window in minutes or all recorded minutes.")
        window = int(window)

    prefix = f"NFO:{symbol}:{expiry}:"
    bounds = (prefix + "CE:", prefix + "PE;", len(prefix) + 1)
    scope_sql = "identity>=? AND identity<? AND substr(identity,?,2) IN ('CE','PE')"
    result = {"symbol": symbol, "expiry": expiry, "mode": store.mode,
              "session": session, "sessions": [], "first_minute": None, "last_minute": None,
              "start_minute": None, "end_minute": None, "rows": [], "totals": _totals([]),
              "spot_start": None, "spot_end": None, "spot_start_time": None, "spot_end_time": None,
              "scope": "Selected recorded strikes", "reason": None}
    with store.connection() as db:
        # Keep bounds, quotes and cash coherent while the recorder updates the current minute.
        db.execute("BEGIN")
        sessions = [r[0] for r in db.execute(f"""SELECT DISTINCT session FROM observations
            WHERE mode=? AND {scope_sql} ORDER BY session DESC""", (store.mode, *bounds))]
        result["sessions"] = sessions
        session = session or (sessions[0] if sessions else None)
        result["session"] = session
        if session not in sessions:
            result["reason"] = "No recorded option minutes for this stock, expiry and session."
            return result
        periods = db.execute(f"""WITH scoped AS (
            SELECT identity, source_epoch, received_epoch,
                CASE WHEN received_epoch < (CAST(source_epoch/60 AS INTEGER) + 1) * 60
                     AND json_extract(payload,'$.oi') IS NOT NULL THEN source_epoch END AS usable
            FROM observations WHERE mode=? AND {scope_sql} AND session=?)
            SELECT identity, MIN(MAX(source_epoch, received_epoch)), MAX(source_epoch), MIN(usable), MAX(usable)
            FROM scoped GROUP BY identity""", (store.mode, *bounds, session)).fetchall()
        usable = [p for p in periods if p[3] is not None]
        if not usable:
            result["reason"] = "No option OI was received in time for a recorded minute in this session."
            return result
        first = int(min(p[3] for p in usable) // 60)
        last = int(max(p[4] for p in usable) // 60)
        end = last if end_minute is None else end_minute
        start = start_minute
        if start is None:
            start = first if window == "all" else max(first, end - (window or 5))
        if not first <= start <= end <= last:
            raise ValueError("Select minutes between the first and last recorded minute.")
        result.update(first_minute=first, last_minute=last, start_minute=start, end_minute=end)
        if contracts is None:
            # Never introduce strikes known only from later minutes to a replay.
            strikes = {float(identity.split(":")[-1]) for identity, seen, *_ in periods if seen < (end + 1) * 60}
            result["scope"] = "Strikes recorded through the selected end minute"
        else:
            strikes = {float(c.strike) for c in contracts if c.underlying == symbol and
                       c.expiry.isoformat() == expiry and c.kind in {"CE", "PE"}}
        samples = defaultdict(list)
        ids = [identity for identity, seen, latest, *_ in periods
               if seen < (end + 1) * 60 and latest >= start * 60 and float(identity.split(":")[-1]) in strikes]
        placeholders = ",".join("?" for _ in ids) or "NULL"
        for identity, *values in db.execute(f"""SELECT identity, source_epoch, received_epoch,
                json_extract(payload,'$.oi'), json_extract(payload,'$.lot_size'),
                json_extract(payload,'$.continuity_id'), json_extract(payload,'$.scope_id')
            FROM observations WHERE mode=? AND identity IN ({placeholders}) AND session=?
            AND source_epoch>=? AND source_epoch<? AND received_epoch<?
            ORDER BY identity, source_epoch""",
            (store.mode, *ids, session, start * 60, (end + 1) * 60, (end + 1) * 60)):
            _, _, _, kind, strike = identity.split(":")
            samples[float(strike), kind].append(values)
        for label, minute in (("start", start), ("end", end)):
            spot = db.execute("""SELECT json_extract(payload,'$.price'),source_epoch FROM observations
                WHERE mode=? AND identity=? AND session=? AND source_epoch>=? AND source_epoch<?
                AND received_epoch<? ORDER BY source_epoch DESC LIMIT 1""",
                (store.mode, f"NSE:{symbol}:EQ", session, minute * 60, (minute + 1) * 60,
                 (minute + 1) * 60)).fetchone()
            if spot:
                result["spot_" + label] = spot[0]
                result["spot_" + label + "_time"] = datetime.fromtimestamp(spot[1], IST).isoformat()
    rows = [{"strike": strike,
             "call": _side(samples[strike, "CE"], start, end, store.max_gap_seconds),
             "put": _side(samples[strike, "PE"], start, end, store.max_gap_seconds)}
            for strike in sorted(strikes)]
    result.update(rows=rows, totals=_totals(rows))
    return result

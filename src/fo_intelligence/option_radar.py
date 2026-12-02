"""Prospective near-strike OI observations on two completed exchange minutes."""
import json
from collections import defaultdict
from datetime import datetime

from .feed import IST
from .forward_paths import in_continuous_session
from .market import percent
from .oi_trials import OITrials


def _continuous(pair):
    before, after = pair
    return (before and after and before.get("continuity_id")
            and before["continuity_id"] == after.get("continuity_id")
            and before.get("scope_id") == after.get("scope_id")
            and before["lot_size"] == after["lot_size"])


def level_candidate(cash, strikes, session, now):
    """Freeze the level and cash response before applying the OI-change gate."""
    if not _continuous(cash):
        return None
    before, after = cash
    spot, price = before["price"], after["price"]
    move = percent(price, spot)
    if abs(move) < 0.15:
        return None
    bullish = move > 0
    side = "PE" if bullish else "CE"
    usable = {}
    for strike, sides in strikes.items():
        if all(_continuous(sides.get(kind, (None, None))) and
               all(q.get("oi") is not None for q in sides[kind]) for kind in ("CE", "PE")):
            usable[strike] = sides
    if len(usable) < 2 or len(usable) < 0.6 * len(strikes):
        return None
    # Use baseline OI to pick the nearby level before looking at its change.
    near = [k for k in usable if abs(k / spot - 1) <= .0075 and
            ((bullish and k <= spot) or (not bullish and k >= spot))]
    if not near:
        return None
    strike = max(near, key=lambda k: (usable[k][side][0]["oi"], -abs(k - spot)))
    start, end = usable[strike][side]
    total = sum(sides[side][0]["oi"] for sides in usable.values())
    delta = end["oi"] - start["oi"]
    change = percent(end["oi"], start["oi"])
    if change is None or start["oi"] < total * .10:
        return None
    opposite = "CE" if bullish else "PE"
    other_before, other_after = usable[strike][opposite]
    level = "put support" if bullish else "call resistance"
    evidence = [
        f"Cash moved from ₹{spot:,.2f} to ₹{price:,.2f} ({move:+.2f}%) away from the ₹{strike:g} {level} candidate.",
        f"{side} OI {start['oi']:,.0f} → {end['oi']:,.0f} ({delta:+,.0f}, {change:+.2f}%) across consecutive recorded minutes.",
        f"{len(usable)} of {len(strikes)} monitored strikes had both sides at both endpoints.",
    ]
    return dict(symbol=end["symbol"], direction="bullish" if bullish else "bearish",
                state="Put OI increase near support" if bullish else "Call OI increase near resistance",
                window_minutes=1, rule_version="option-level-1", session=session,
                as_of=after["exchange_time"], confirmed_at=now.isoformat(),
                baseline_time=before["exchange_time"], price_change_pct=move,
                oi_change_pct=change, oi_change=delta, strike=strike, side=side, expiry=end["expiry"],
                baseline_oi=start["oi"], end_oi=end["oi"], baseline_spot=spot, end_spot=price,
                option_start_time=start["exchange_time"], option_end_time=end["exchange_time"],
                opposite_oi_change=other_after["oi"]-other_before["oi"],
                compared_strikes=len(usable), expected_strikes=len(strikes), evidence=evidence,
                input_snapshot={"cash": cash, "selected_option": [start, end],
                    "opposite_option": [other_before, other_after],
                    "baseline_side_oi_total": total, "baseline_share": start["oi"] / total,
                    "baseline_levels": [{"strike": k, "call_oi": values["CE"][0]["oi"],
                                         "put_oi": values["PE"][0]["oi"]}
                                        for k, values in sorted(usable.items())]})


def _qualified_event(candidate):
    if candidate is None or candidate["oi_change_pct"] < 2:
        return None
    return {key: value for key, value in candidate.items() if key != "input_snapshot"}


def level_event(cash, strikes, session, now):
    """Retain the original option-level-1 alert and its exact evidence fields."""
    return _qualified_event(level_candidate(cash, strikes, session, now))


class OptionRadar:
    def __init__(self, store, event_store):
        self.store, self.event_store = store, event_store
        self.trials = OITrials(event_store.path, store.mode)
        self.last_minute = None
        self.current = []

    def evaluate(self, baskets, cash_continuity, now=None):
        now = (now or datetime.now(IST)).astimezone(IST)
        minute = int(now.timestamp() // 60)
        # Two complete minutes inside the regular continuous equity session.
        clock_minute = now.hour * 60 + now.minute
        if not in_continuous_session(now) or clock_minute < 9 * 60 + 17:
            return []
        if self.last_minute == minute:
            return self.current
        if not baskets or now.second < 3:
            return []
        session = now.date().isoformat()
        with self.store.connection() as db:
            rows = db.execute("""SELECT identity, source_epoch, payload FROM observations
                WHERE mode=? AND session=? AND source_epoch>=? AND source_epoch<?
                AND received_epoch<=? ORDER BY source_epoch""",
                (self.store.mode, session, (minute-2)*60, minute*60, now.timestamp())).fetchall()
        pairs = defaultdict(lambda: [None, None])
        for identity, stamp, payload in rows:
            pairs[identity][int(stamp // 60) - (minute - 2)] = json.loads(payload)
        current = []
        for symbol, contracts in baskets.items():
            cash = pairs[f"NSE:{symbol}:EQ"]
            if not cash[1] or cash[1]["continuity_id"] != cash_continuity.get(symbol):
                continue
            strikes = defaultdict(dict)
            for contract in contracts:
                strikes[float(contract.strike)][contract.kind] = pairs[contract.identity]
            candidate = level_candidate(cash, strikes, session, now)
            if candidate:
                try:
                    self.trials.record(candidate)
                except Exception:
                    # Research storage cannot prevent the existing alert from being recorded.
                    self.trials.status = "unavailable"
            event = _qualified_event(candidate)
            if event and self.event_store.save_confirmed(event):
                current.append(event)
        self.current = sorted(current, key=lambda event: -abs(event["price_change_pct"]))
        self.last_minute = minute
        return self.current

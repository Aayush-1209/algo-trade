"""Versioned EOD research prototype, independent of broker calls and AI.

Inputs are daily, same-contract observations, not current-connection deltas.
The supplied fixture is synthetic; no live provider adapter is enabled yet.
"""

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

from .feed import IST

VERSION = "eod-research-0.1"


@dataclass(frozen=True)
class ScreenConfig:
    limit: int = 15
    min_history: int = 20
    min_turnover: float = 100_000_000
    min_relative_volume: float = 1.2
    max_option_spread_pct: float = 1.0
    min_score: float = 55.0


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _numeric(row, name, *, positive=False):
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Missing or invalid {name}")
    if positive and value <= 0:
        raise ValueError(f"Non-positive {name}")
    return value


def _time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("Timezone required")
    return stamp.astimezone(IST)


def _evaluate(row, session, cutoff, config):
    reasons = []
    if row.get("session") != session:
        reasons.append("Session mismatch")
    try:
        known = _time(row["known_at"])
        if known > cutoff or known.date().isoformat() != session:
            reasons.append("Input was not available for this session and cutoff")
    except (KeyError, ValueError, TypeError):
        reasons.append("Missing or invalid known-at timestamp")
    if row.get("eligible") is not True:
        reasons.append("F&O eligibility not confirmed")
    if row.get("units_verified") is not True:
        reasons.append("OI/volume units not verified")
    if row.get("chain_complete") is not True:
        reasons.append("Required expiry-chain coverage incomplete")
    identity = row.get("future_id")
    if not isinstance(identity, str) or not identity or identity != row.get("previous_future_id"):
        reasons.append("Futures baseline is missing or belongs to a different contract")
    try:
        expiry = date.fromisoformat(row["expiry"])
        if expiry <= date.fromisoformat(session):
            reasons.append("Expiry is not beyond the scan session")
    except (KeyError, TypeError, ValueError):
        reasons.append("Invalid expiry")
    fields = ("close", "previous_close", "future_close", "previous_future_close", "future_oi",
              "previous_future_oi", "volume", "mean_volume_20", "mean_turnover_20",
              "call_oi", "put_oi", "support", "resistance")
    try:
        numbers = {name: _numeric(row, name, positive=True) for name in fields}
        benchmark = _numeric(row, "benchmark_return_pct")
        sector = _numeric(row, "sector_return_pct")
        spread = _numeric(row, "option_spread_pct")
        history = _numeric(row, "prior_sessions")
        if spread < 0 or history < 0 or history != int(history):
            raise ValueError("Invalid spread or prior-session count")
    except ValueError as exc:
        reasons.append(str(exc))
        return None, reasons
    if history < config.min_history:
        reasons.append("Insufficient prior-session history")
    if numbers["mean_turnover_20"] < config.min_turnover:
        reasons.append("Turnover below configured minimum")
    if spread > config.max_option_spread_pct:
        reasons.append("Option spread above configured maximum")
    if not numbers["support"] < numbers["resistance"]:
        reasons.append("Invalid support/resistance ordering")
    rv = numbers["volume"] / numbers["mean_volume_20"]
    if rv < config.min_relative_volume:
        reasons.append("Relative volume below configured minimum")
    if reasons:
        return None, reasons
    change = (numbers["close"] / numbers["previous_close"] - 1) * 100
    relative = change - (benchmark + sector) / 2
    future_change = (numbers["future_close"] / numbers["previous_future_close"] - 1) * 100
    oi_change = (numbers["future_oi"] / numbers["previous_future_oi"] - 1) * 100
    bias = "bullish" if change > 0 and relative > 0 else "bearish" if change < 0 and relative < 0 else "neutral"
    if bias == "neutral":
        return None, ["Price and relative strength do not establish a directional candidate"]
    direction = 1 if bias == "bullish" else -1
    if future_change * direction <= 0:
        return None, ["Cash and same-contract futures price direction conflict"]
    # Scores are transparent research hypotheses, never probability estimates.
    scores = {
        "price": min(25, abs(relative) / 2 * 25),
        "volume": min(25, max(0, rv - 1) * 25),
        "futures": min(25, max(0, oi_change) / 5 * 25),
    }
    level = numbers["support"] if bias == "bullish" else numbers["resistance"]
    distance = abs(numbers["close"] / level - 1) * 100
    scores["location"] = max(0, 25 * (1 - distance / 3))
    score = round(sum(scores.values()), 2)
    metrics = {"day_change_pct": change, "relative_strength_pct": relative, "relative_volume": rv,
               "future_price_change_pct": future_change, "future_oi_change_pct": oi_change,
               "pcr": numbers["put_oi"] / numbers["call_oi"], "option_spread_pct": spread,
               "support": numbers["support"], "resistance": numbers["resistance"], "close": numbers["close"]}
    evidence = [f"Price {change:+.2f}%; relative strength {relative:+.2f}%",
                f"Volume {rv:.2f}x the mean of 20 PRIOR sessions",
                f"Same-contract futures OI {oi_change:+.2f}% versus prior session",
                f"{distance:.2f}% from the supplied {'support' if bias == 'bullish' else 'resistance'} zone"]
    conflicts = []
    if oi_change <= 0:
        conflicts.append("OI is flat or falling; no positive OI-addition confirmation")
    if not numbers["support"] <= numbers["close"] <= numbers["resistance"]:
        conflicts.append("Close is outside supplied levels; the level map needs review")
    if score < config.min_score:
        reasons.append("Score below configured research threshold")
    return {"bias": bias, "score": score, "families": {k: round(v, 2) for k, v in scores.items()},
            "metrics": {k: round(v, 4) for k, v in metrics.items()}, "evidence": evidence,
            "conflicts": conflicts, "next_day": "Observe price response at the supplied levels; an entry/exit trigger is not implemented."}, reasons


def screen(dataset, config=None):
    config = config or ScreenConfig()
    if not 1 <= config.limit <= 15 or config.min_history < 20:
        raise ValueError("Invalid scan limit or history requirement")
    for name in ("min_turnover", "min_relative_volume", "max_option_spread_pct", "min_score"):
        value = getattr(config, name)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid screening configuration")
    if dataset.get("kind") != "synthetic":
        raise ValueError("Only synthetic research inputs are enabled until a real-data adapter is verified")
    session = date.fromisoformat(dataset["session"]).isoformat()
    cutoff = _time(dataset["cutoff"])
    if cutoff.date().isoformat() != session:
        raise ValueError("Cutoff must belong to the scan session")
    rows, universe = dataset["rows"], dataset["universe"]
    if not isinstance(rows, list) or not isinstance(universe, list) or not 1 <= len(universe) <= 2000:
        raise ValueError("A bounded universe manifest is required")
    if any(not isinstance(s, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]{0,29}", s) for s in universe) or len(set(universe)) != len(universe):
        raise ValueError("Invalid or duplicate universe symbols")
    by_symbol = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("symbol") not in universe or row["symbol"] in by_symbol:
            raise ValueError("Duplicate or out-of-universe input")
        by_symbol[row["symbol"]] = row
    results, accepted = [], []
    for symbol in sorted(universe):
        row = by_symbol.get(symbol)
        item, reasons = _evaluate(row, session, cutoff, config) if row else (None, ["Missing input for universe member"])
        result = {"symbol": symbol, "status": "rejected" if reasons else "eligible", "rank": None,
                  "reasons": reasons, "analysis": item, "input": row}
        results.append(result)
        if not reasons:
            accepted.append(result)
    accepted.sort(key=lambda r: (-r["analysis"]["score"], r["symbol"]))
    for i, result in enumerate(accepted):
        result["status"] = "selected" if i < config.limit else "reserve"
        if i < config.limit:
            result["rank"] = i + 1
    return {"strategy_version": VERSION, "kind": "synthetic", "source": dataset["source"],
            "session": session, "cutoff": cutoff.isoformat(), "config": asdict(config),
            "input_hash": hashlib.sha256(canonical(dataset).encode()).hexdigest(),
            "input_dataset": dataset, "universe_count": len(universe), "received_count": len(rows),
            "eligible_count": len(accepted), "selected_count": min(config.limit, len(accepted)),
            "rejected_count": len(universe) - len(accepted), "results": results,
            "notice": "Synthetic research prototype. Scores are uncalibrated and are not probabilities or trading signals."}


def sample_dataset(session=None):
    session = session or (datetime.now(IST).date() - timedelta(days=1))
    rows = []
    for i in range(36):
        symbol = f"SYN{i + 1:02d}"
        previous = 500 + i * 40
        direction = 1 if i % 2 == 0 else -1
        close = previous * (1 + direction * (1 + i % 5) / 100)
        expiry = session + timedelta(days=25)
        identity = f"NFO:{symbol}:{expiry}:FUT:0"
        rows.append({"symbol": symbol, "session": session.isoformat(),
                     "known_at": datetime.combine(session, datetime.min.time(), IST).replace(hour=16).isoformat(),
                     "eligible": True, "units_verified": True, "chain_complete": i % 13 != 0,
                     "future_id": identity, "previous_future_id": identity, "expiry": expiry.isoformat(),
                     "close": close, "previous_close": previous, "future_close": close * 1.002,
                     "previous_future_close": previous * 1.002, "future_oi": 100000 * (1.02 + (i % 6) / 100),
                     "previous_future_oi": 100000, "volume": 1000000 * (1.4 + i % 4 * 0.3),
                     "mean_volume_20": 1000000, "mean_turnover_20": 200_000_000 + i * 1_000_000,
                     "benchmark_return_pct": .2, "sector_return_pct": direction * .3,
                     "prior_sessions": 8 if i % 11 == 0 else 20, "option_spread_pct": 1.8 if i % 9 == 0 else .4,
                     "call_oi": 500000, "put_oi": 550000 + i * 1000,
                     "support": close * .99, "resistance": close * 1.01})
    return {"kind": "synthetic", "source": "fictional-eod-fixtures-v1", "session": session.isoformat(),
            "cutoff": datetime.combine(session, datetime.min.time(), IST).replace(hour=16, minute=30).isoformat(),
            "universe": [r["symbol"] for r in rows], "rows": rows}

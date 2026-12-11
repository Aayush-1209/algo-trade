"""Current stock-liquidity/OI screen; independent of a price reaction signal.

Kite reports OI as underlying quantity, not lots. A partial basket already
above the floor proves the observed threshold without inventing a full total.
Daily-file certification remains a separate, immutable assessment.
"""
from datetime import datetime
from math import isfinite

from .feed import IST

VERSION = "liquid-oi-screen-1"
OI_FLOOR = 1_000_000
CASH_FLOOR = 100_000_000  # INR 10 crore average over 20 completed sessions.
SOURCE = "https://kite.trade/forum/discussion/16346/wrong-volume-and-oi-showing-for-options"


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0


def screen_candidates(report, universe, quotes, now):
    if not report or not universe or report.get("target_session") != now.astimezone(IST).date().isoformat():
        return {}
    grouped = {}
    for contract in universe.contracts:
        if contract.kind in {"CE", "PE"}:
            grouped.setdefault((contract.underlying, contract.expiry.isoformat()), []).append(contract)
    result = {}
    for row in report.get("results", []):
        contracts = grouped.get((row["symbol"], row.get("expiry")), [])
        values = []
        for contract in contracts:
            quote = quotes.get(contract.token) or {}
            if quote.get("quality") != "fresh" or not number(quote.get("oi")):
                continue
            try:
                stamp = datetime.fromisoformat(quote["exchange_time"])
                if stamp.utcoffset() is None or not 0 <= (now-stamp).total_seconds() <= 60:
                    continue
                if stamp.astimezone(IST).date() != now.astimezone(IST).date():
                    continue
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            values.append((contract, quote, stamp))
        sums = {side: sum(q["oi"] for c, q, _ in values if c.kind == side) for side in ("CE", "PE")}
        total = sums["CE"] + sums["PE"]
        turnover = row.get("mean_cash_turnover_inr")
        liquid = (row.get("cash_turnover_unit") == "INR" and number(turnover)
                  and turnover >= CASH_FLOOR and row.get("history_count", 0) >= 20)
        complete = bool(contracts) and len(values) == len(contracts)
        passed = liquid and total > OI_FLOOR and row.get("status") != "excluded"
        reason = ("Cash liquidity and observed one-expiry OI floor passed" if passed else
                  "20-session INR cash-liquidity requirement not established" if not liquid else
                  "Observed complete expiry OI is not above 10 lakh" if complete else
                  "Waiting for enough fresh option OI; incomplete coverage is not zero")
        result[row["symbol"]] = dict(version=VERSION, status="passed" if passed else "not_passed",
            reason=reason, checked_at=now.isoformat(), expiry=row.get("expiry"),
            mean_cash_turnover_inr=turnover, min_cash_turnover_inr=CASH_FLOOR,
            min_combined_oi=OI_FLOOR, observed_call_oi=sums["CE"] if values else None,
            observed_put_oi=sums["PE"] if values else None,
            observed_combined_oi=total if values else None,
            total_expiry_oi=total if complete else None, observed_contracts=len(values),
            expected_contracts=len(contracts), coverage="complete_broker_inventory" if complete else "partial_lower_bound",
            oi_unit="underlying_quantity", source="Kite", source_reference=SOURCE,
            oldest_source_at=min((s for _, _, s in values), default=now).isoformat() if values else None,
            option_execution_liquidity="not_assessed")
    return result

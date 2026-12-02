"""Small, server-owned quote context for manual paper decisions; never a fill."""

import math
from datetime import datetime

from .feed import IST
from .forward_paths import in_continuous_session


QUOTE_FIELDS = (
    "price", "bid", "ask", "spread", "spread_pct", "book_valid", "quality",
    "exchange_time", "received_at", "source_age", "message_age", "oi", "volume",
    "session_open", "previous_close", "day_change_pct",
)


def _quote(value):
    if not value:
        return None
    return {key: (None if isinstance(value.get(key), float) and not math.isfinite(value[key])
                  else value.get(key)) for key in QUOTE_FIELDS}


def capture_paper_evidence(runtime, plan, now=None):
    """Read current exact identities without subscriptions, API calls or history substitution."""
    now = now or datetime.now(IST)
    if now.utcoffset() is None:
        raise ValueError("An aware capture timestamp is required.")
    now = now.astimezone(IST)
    with runtime.lock:
        book = runtime.book.snapshot(wall=now)
        universe = runtime.universe
        symbol = plan.get("symbol")
        identity = plan.get("contract")
        cash = _quote(book["quotes"].get(universe.equities.get(symbol))) if universe else None
        contract = next((c for c in universe.contracts
                         if c.identity == identity and c.underlying == symbol), None) if universe else None
        option = _quote(book["quotes"].get(contract.token)) if contract else None
        limitations = ["User-entered paper prices; quotes are context, not fill proof."]
        if not book["connected"]:
            limitations.append("Live stream is disconnected.")
        if not in_continuous_session(now):
            limitations.append("Outside verified continuous-session hours.")
        if cash is None:
            limitations.append("No observed underlying quote is available.")
        if not identity:
            limitations.append("No exact option contract has been chosen.")
        elif contract is None:
            limitations.append("Exact contract is absent from the loaded instrument master.")
        elif option is None:
            limitations.append("No observed quote exists for the exact contract.")
        elif option["quality"] != "fresh":
            limitations.append("The exact-contract quote is not fresh.")
        elif not option["book_valid"]:
            limitations.append("A valid two-sided option quote is unavailable.")
        return {
            "schema_version": "paper-evidence-1", "captured_at": now.isoformat(),
            "mode": runtime.mode, "authenticated": bool(runtime.authenticated),
            "connected": bool(book["connected"]), "market_open": in_continuous_session(now),
            "symbol": symbol, "underlying": cash,
            "contract": ({"identity": contract.identity, "kind": contract.kind,
                          "expiry": contract.expiry.isoformat(), "strike": float(contract.strike),
                          "lot_size": contract.lot_size, "quote": option} if contract else None),
            "limitations": limitations,
        }

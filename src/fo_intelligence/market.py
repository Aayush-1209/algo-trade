"""Deterministic, in-memory quote state. No inference of participant identity."""

import hashlib
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime

from .feed import IST, exchange_time


def number(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        return None
    return float(value)


def percent(current, baseline):
    return (current / baseline - 1) * 100 if current is not None and baseline is not None and baseline > 0 else None


def quadrant(price_change, oi_change):
    if price_change is None or oi_change is None:
        return "Unavailable"
    if abs(price_change) < 0.15 or abs(oi_change) < 0.5:
        return "Neutral"
    if price_change > 0:
        return "Long buildup" if oi_change > 0 else "Short covering"
    return "Short buildup" if oi_change > 0 else "Long unwinding"


@dataclass(frozen=True)
class Quote:
    token: int
    price: float
    close: float | None
    oi: float | None
    volume: float | None
    bid: float | None
    ask: float | None
    exchange_time: datetime | None
    received: float
    received_at: datetime
    session_open: float | None = None


class QuoteBook:
    def __init__(self):
        self.lock = threading.RLock()
        self.expected: set[int] = set()
        self.subscription_ids = {}
        self.subscription_sequence = 0
        self.latest: dict[int, Quote] = {}
        self.baselines: dict[int, tuple[float, float | None]] = {}
        self.baseline_times = {}
        self.baseline_reasons = {}
        self.connected = False
        self.connections = 0
        self.received = 0
        self.invalid = 0
        self.invalid_timestamps = 0
        self.out_of_order = 0

    def subscriptions(self, tokens):
        with self.lock:
            expected = set(tokens)
            if expected == self.expected:
                return
            self.subscription_sequence += 1
            self.subscription_ids = {
                token: self.subscription_ids.get(token, self.subscription_sequence)
                for token in expected
            }
            self.expected = expected
            self.latest = {k: v for k, v in self.latest.items() if k in self.expected}
            self.baselines = {k: v for k, v in self.baselines.items() if k in self.expected}
            self.baseline_times = {k: v for k, v in self.baseline_times.items() if k in self.expected}
            self.baseline_reasons = {k: v for k, v in self.baseline_reasons.items() if k in self.expected}

    def connection(self, connected):
        with self.lock:
            self.connected = connected
            self.latest.clear()
            self.baselines.clear()
            self.baseline_times.clear()
            self.baseline_reasons.clear()
            if connected:
                self.connections += 1

    def update(self, ticks, now=None, wall=None):
        """Apply the batch and report whether it contained a usable source timestamp."""
        now = time.monotonic() if now is None else now
        wall = wall or datetime.now(IST)
        fresh = False
        with self.lock:
            for tick in ticks:
                if not isinstance(tick, dict):
                    self.invalid += 1
                    continue
                token = tick.get("instrument_token")
                price = number(tick.get("last_price"), positive=True)
                if not isinstance(token, int) or isinstance(token, bool) or token not in self.expected or price is None:
                    self.invalid += 1
                    continue
                raw_stamp = tick.get("exchange_timestamp")
                stamp = exchange_time(raw_stamp)
                prior = self.latest.get(token)
                if stamp is None and (raw_stamp is not None or (prior and prior.exchange_time is not None)):
                    self.invalid += 1
                    self.invalid_timestamps += 1
                    continue
                if prior and prior.exchange_time and stamp and stamp < prior.exchange_time:
                    self.out_of_order += 1
                    continue
                oi = number(tick.get("oi"))
                depth = tick.get("depth") or {}
                depth = depth if isinstance(depth, dict) else {}
                buy, sell = depth.get("buy") or [], depth.get("sell") or []
                bid = number(buy[0].get("price"), positive=True) if isinstance(buy, list) and buy and isinstance(buy[0], dict) else None
                ask = number(sell[0].get("price"), positive=True) if isinstance(sell, list) and sell and isinstance(sell[0], dict) else None
                ohlc = tick.get("ohlc") if isinstance(tick.get("ohlc"), dict) else {}
                quote = Quote(token, price, number(ohlc.get("close"), positive=True),
                              oi, number(tick.get("volume_traded")), bid, ask, stamp, now, wall,
                              number(ohlc.get("open"), positive=True))
                self.latest[token] = quote
                # Wait for aligned price + OI before establishing an OI baseline.
                reset = "first_observation" if token not in self.baselines else None
                if prior and prior.exchange_time and stamp:
                    if prior.exchange_time.date() != stamp.date():
                        reset = "new_session"
                    elif (stamp - prior.exchange_time).total_seconds() > 120:
                        reset = "source_gap"
                if token in self.baselines and self.baselines[token][1] is None and oi is not None:
                    reset = reset or "first_aligned_oi"
                if token in self.baselines and self.baseline_times.get(token) is None and stamp is not None:
                    reset = reset or "source_timestamp_available"
                if reset:
                    self.baselines[token] = (price, oi)
                    self.baseline_times[token] = stamp
                    self.baseline_reasons[token] = reset
                self.received += 1
                if not fresh and stamp is not None:
                    fresh = -5 <= (wall - stamp).total_seconds() <= 60
        return fresh

    def snapshot(self, now=None, wall=None):
        now = time.monotonic() if now is None else now
        wall = wall or datetime.now(IST)
        with self.lock:
            result = {}
            for token, quote in self.latest.items():
                age = max(0, now - quote.received)
                source_age = (wall - quote.exchange_time).total_seconds() if quote.exchange_time else None
                quality = "fresh"
                if not self.connected:
                    quality = "disconnected"
                elif source_age is None:
                    quality = "timestamp unavailable"
                elif source_age < -5:
                    quality = "clock mismatch"
                elif age > 30 or source_age > 60:
                    quality = "stale"
                baseline = self.baselines[token]
                spread = quote.ask - quote.bid if quote.ask is not None and quote.bid is not None else None
                book_valid = spread is not None and spread >= 0
                result[token] = {
                    "price": quote.price, "day_change_pct": percent(quote.price, quote.close),
                    "session_open": quote.session_open, "previous_close": quote.close,
                    "oi": quote.oi, "volume": quote.volume, "bid": quote.bid, "ask": quote.ask,
                    "spread": spread if book_valid else None,
                    "spread_pct": 100 * spread / ((quote.ask + quote.bid) / 2) if book_valid else None,
                    "book_valid": book_valid, "message_age": round(age, 1), "quality": quality,
                    "received_at": quote.received_at.isoformat(), "subscription_id": self.subscription_ids[token],
                    "exchange_time": quote.exchange_time.isoformat() if quote.exchange_time else None,
                    "source_age": round(source_age, 1) if source_age is not None else None,
                    "session_price_pct": percent(quote.price, baseline[0]),
                    "session_oi_pct": percent(quote.oi, baseline[1]),
                    "price_change_pct": percent(quote.price, baseline[0]),
                    "oi_change_pct": percent(quote.oi, baseline[1]),
                    "oi_change": quote.oi - baseline[1] if quote.oi is not None and baseline[1] is not None else None,
                    "session_price_change": quote.price - baseline[0],
                    "session_oi_change": quote.oi - baseline[1] if quote.oi is not None and baseline[1] is not None else None,
                    "baseline_type": "connection",
                    "baseline_time": self.baseline_times[token].isoformat() if self.baseline_times.get(token) else None,
                    "baseline_price": baseline[0], "baseline_oi": baseline[1],
                    "baseline_reset_reason": self.baseline_reasons.get(token),
                    "connection_id": self.connections,
                }
            return {"quotes": result, "connected": self.connected, "connections": self.connections,
                    "expected": len(self.expected), "observed": len(result), "updates": self.received,
                    "invalid": self.invalid, "invalid_timestamps": self.invalid_timestamps,
                    "out_of_order": self.out_of_order,
                    "fresh": sum(q["quality"] == "fresh" for q in result.values())}


def summarize_chain(contracts, quotes, full_count):
    rows = {}
    valid = 0
    call_oi = put_oi = 0.0
    stamps = []
    reasons = []
    identities = sorted(c.identity for c in contracts)
    scopes = {(c.underlying, c.expiry) for c in contracts}
    if not contracts:
        reasons.append("no_selected_contracts")
    if len(scopes) > 1:
        reasons.append("mixed_underlying_or_expiry")
    if len(set(identities)) != len(identities):
        reasons.append("duplicate_contracts")
    if len({c.lot_size for c in contracts}) > 1:
        reasons.append("inconsistent_lot_sizes")
    for contract in contracts:
        row = rows.setdefault(float(contract.strike), {"strike": float(contract.strike), "call": None, "put": None})
        quote = quotes.get(contract.token)
        side = "call" if contract.kind == "CE" else "put"
        row[side] = {"symbol": contract.symbol, "identity": contract.identity,
                     "expiry": contract.expiry.isoformat(), "lot_size": contract.lot_size, "quote": quote}
        if not quote:
            reasons.append("missing_quotes")
        elif quote.get("quality") != "fresh":
            reasons.append("stale_quotes")
        elif number(quote.get("oi")) is None:
            reasons.append("missing_oi")
        if quote and quote.get("quality") == "fresh" and number(quote.get("oi")) is not None:
            valid += 1
            try:
                stamp = datetime.fromisoformat(quote["exchange_time"])
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    raise ValueError("Timezone required")
                stamps.append(stamp)
            except (KeyError, TypeError, ValueError):
                reasons.append("missing_source_timestamp")
            if side == "call":
                call_oi += quote["oi"]
            else:
                put_oi += quote["oi"]
    complete = bool(contracts) and valid == len(contracts)
    paired = bool(rows) and all(row["call"] and row["put"] for row in rows.values())
    if contracts and not paired:
        reasons.append("unpaired_strikes")
    skew = (max(stamps) - min(stamps)).total_seconds() if stamps else None
    if skew is not None and skew > 5:
        reasons.append("source_timestamp_skew")
    comparable = complete and paired and len(stamps) == len(contracts) and not reasons
    if comparable and call_oi <= 0:
        reasons.append("zero_call_oi")
    reasons = list(dict.fromkeys(reasons))
    descriptions = {"no_selected_contracts": "No option contracts selected.",
                    "mixed_underlying_or_expiry": "Contracts span different underlyings or expiries.",
                    "duplicate_contracts": "The selected scope contains duplicate contracts.",
                    "inconsistent_lot_sizes": "Contract lot sizes differ; units need reconciliation.",
                    "missing_quotes": "Some selected contracts have no observation.",
                    "stale_quotes": "Some selected observations are not fresh.",
                    "missing_oi": "OI is unavailable for some selected contracts.",
                    "missing_source_timestamp": "Some source timestamps are unavailable or invalid.",
                    "unpaired_strikes": "Some strikes do not have both a call and a put contract.",
                    "source_timestamp_skew": f"Source timestamps span {skew:.1f}s; maximum permitted is 5s." if skew is not None else "Source timestamps unavailable.",
                    "zero_call_oi": "Total call OI is zero; PCR has no valid denominator."}
    return {"rows": [rows[k] for k in sorted(rows)], "selected": len(contracts), "master_count": full_count,
            "fresh_oi": valid, "partial": len(contracts) < full_count,
            "pcr": put_oi / call_oi if comparable and call_oi > 0 else None,
            "call_oi": call_oi if comparable else None, "put_oi": put_oi if comparable else None,
            "timestamp_skew": skew, "complete": complete, "comparable": comparable,
            "scope_id": hashlib.sha256("\n".join(identities).encode()).hexdigest()[:20] if identities else None,
            "scope_type": "selected_strikes_one_expiry", "contract_identities": identities,
            "pcr_available": comparable and call_oi > 0,
            "pcr_reason_code": reasons[0] if reasons else None, "pcr_reason_codes": reasons,
            "pcr_reason": " ".join(descriptions[reason] for reason in reasons) if reasons else None,
            "definition": "OI PCR for selected strikes and one expiry; not a full-market PCR."}

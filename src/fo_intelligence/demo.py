"""Synthetic fixtures only. Prices, symbols and expiries are not market observations."""

import math
from datetime import datetime, timedelta

from .feed import IST
from .universe import build_universe

DEMO_STOCKS = {"ALPHA": 1450.0, "BETA": 820.0, "GAMMA": 2750.0, "DELTA": 410.0, "EPSILON": 1960.0}


def demo_universe(today):
    equities, derivatives = [], []
    token = 100
    for name, spot in DEMO_STOCKS.items():
        equities.append({"exchange": "NSE", "instrument_type": "EQ", "tradingsymbol": name, "instrument_token": token})
        token += 1
        for days in (20, 50):
            expiry = today + timedelta(days=days)
            base = {"exchange": "NFO", "name": name, "expiry": expiry, "lot_size": 100, "tick_size": 0.05}
            derivatives.append(dict(base, instrument_type="FUT", instrument_token=token,
                                    tradingsymbol=f"{name}{expiry:%y%m%d}FUT", strike=0))
            token += 1
            center = round(spot / 25) * 25
            for offset in range(-8, 9):
                strike = center + offset * 25
                for kind in ("CE", "PE"):
                    derivatives.append(dict(base, instrument_type=kind, instrument_token=token,
                                            tradingsymbol=f"{name}{expiry:%y%m%d}{strike}{kind}", strike=strike))
                    token += 1
    return build_universe(equities, derivatives, today)


def demo_ticks(universe, tokens, elapsed):
    equities = {v: k for k, v in universe.equities.items()}
    contracts = {c.token: c for c in universe.contracts}
    now = datetime.now(IST)
    result = []
    for token in tokens:
        contract = contracts.get(token)
        name = contract.underlying if contract else equities[token]
        base = DEMO_STOCKS[name]
        direction = 1 if list(DEMO_STOCKS).index(name) % 2 == 0 else -1
        spot = base * (1 + direction * 0.001 * math.sin(elapsed / 25) + direction * min(elapsed, 300) / 100000)
        if not contract:
            price, oi = spot, None
        elif contract.kind == "FUT":
            price, oi = spot * 1.002, 450000 + token * 100 + round(3000 * math.sin(elapsed / 18))
        else:
            intrinsic = max(0, spot - float(contract.strike)) if contract.kind == "CE" else max(0, float(contract.strike) - spot)
            price = intrinsic + max(3, base * 0.014 - abs(spot - float(contract.strike)) * 0.03)
            oi = round(150000 * math.exp(-abs(spot - float(contract.strike)) / 130) + (token % 11) * 7000)
        spread = max(0.1, price * (0.003 if contract and contract.kind != "FUT" else 0.0003))
        result.append({"instrument_token": token, "last_price": round(price, 2), "oi": oi,
                       "volume_traded": 20000 + token * 50 + round(elapsed * 10),
                       "ohlc": {"close": round(price / (1 + direction * 0.012), 2)},
                       "exchange_timestamp": now,
                       "depth": {"buy": [{"price": round(price - spread / 2, 2)}],
                                 "sell": [{"price": round(price + spread / 2, 2)}]}})
    return result

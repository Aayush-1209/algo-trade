"""In-memory feed diagnostics; no market-data archive or trading signals."""

import math
import threading
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def exchange_time(value):
    """Read the SDK's host-local naive datetime or an aware exchange timestamp."""
    if not isinstance(value, datetime):
        return None
    try:
        stamp = value.astimezone(IST)
        # The SDK may decode an empty exchange field as the Unix epoch.
        return stamp if stamp > _UNIX_EPOCH else None
    except (OSError, OverflowError, TypeError, ValueError):
        # Windows local-time conversion can reject a naive epoch before it
        # can be compared. The remaining instruments in this packet still count.
        return None


class FeedHealth:
    def __init__(self, tokens: list[int]):
        self._tokens = set(tokens)
        self._lock = threading.Lock()
        self._latest: dict[int, dict] = {}
        self.connected = False
        self.connections = 0
        self.invalid = 0
        self.invalid_timestamps = 0
        self.out_of_order = 0

    def connection(self, connected: bool):
        with self._lock:
            self.connected = connected
            self._latest.clear()  # A reconnect must not reuse pre-disconnect freshness.
            if connected:
                self.connections += 1

    def receive(self, ticks: list[dict], now: float | None = None):
        now = time.monotonic() if now is None else now
        with self._lock:
            for tick in ticks:
                token = tick.get("instrument_token")
                price = tick.get("last_price")
                if (token not in self._tokens or isinstance(price, bool)
                        or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0):
                    self.invalid += 1
                    continue
                raw_stamp = tick.get("exchange_timestamp")
                stamp = exchange_time(raw_stamp)
                previous = self._latest.get(token, {})
                if stamp is None and (raw_stamp is not None or previous.get("exchange_time") is not None):
                    self.invalid += 1
                    self.invalid_timestamps += 1
                    continue
                if stamp and previous.get("exchange_time") and stamp < previous["exchange_time"]:
                    self.out_of_order += 1
                    continue
                oi = tick.get("oi")
                if (isinstance(oi, bool) or not isinstance(oi, (int, float))
                        or not math.isfinite(oi) or oi < 0):
                    oi = None
                self._latest[token] = {"token": token, "ltp": price, "oi": oi,
                                       "received": now, "exchange_time": stamp}

    def snapshot(self, now: float | None = None) -> dict:
        now = time.monotonic() if now is None else now
        with self._lock:
            rows = [{"token": token, **{k: v for k, v in row.items() if k != "received"},
                     "seconds_since_message": round(max(0, now - row["received"]), 1)}
                    for token, row in sorted(self._latest.items())]
            return {"connected": self.connected, "connections": self.connections,
                    "expected": len(self._tokens), "observed": len(rows),
                    "invalid": self.invalid, "invalid_timestamps": self.invalid_timestamps,
                    "out_of_order": self.out_of_order, "rows": rows}


def monitor(ticker, tokens: list[int], labels: dict[int, str], seconds: int) -> dict:
    health = FeedHealth(tokens)

    def connected(ws, response):
        health.connection(True)
        ws.subscribe(tokens)
        ws.set_mode(ws.MODE_FULL, tokens)

    ticker.on_connect = connected
    ticker.on_ticks = lambda ws, ticks: health.receive(ticks)
    ticker.on_close = lambda ws, code, reason: health.connection(False)
    ticker.on_error = lambda ws, code, reason: health.connection(False)
    ticker.on_reconnect = lambda ws, attempts: health.connection(False)
    print("Live diagnostics only. Message age is not exchange latency or proof of a stale trade.")
    try:
        ticker.connect(threaded=True)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            snapshot = health.snapshot()
            print(f"Connected={snapshot['connected']} received={snapshot['observed']}/{snapshot['expected']} "
                  f"rejected_timestamps={snapshot['invalid_timestamps']}")
            for row in snapshot["rows"]:
                stamp = row["exchange_time"].isoformat() if row["exchange_time"] else "unavailable"
                print(f"  {labels.get(row['token'], str(row['token']))}: LTP={row['ltp']} "
                      f"OI={row['oi'] if row['oi'] is not None else 'unavailable'} "
                      f"last_message={row['seconds_since_message']}s exchange_time={stamp}")
        return health.snapshot()
    finally:
        ticker.close()

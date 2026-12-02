"""Observed price/OI transitions. Research thresholds, never order instructions."""

import json
import math
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from .feed import IST


class Radar:
    VERSION = "observed-change-0.1"

    def __init__(self, path: Path, mode="live", price_threshold=.15, oi_threshold=.5,
                 persistence_seconds=20, cooldown_seconds=600):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.mode = mode
        self.price_threshold, self.oi_threshold = price_threshold, oi_threshold
        self.persistence_seconds, self.cooldown_seconds = persistence_seconds, cooldown_seconds
        self.states = {}
        self.lock = threading.RLock()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS events (mode TEXT, symbol TEXT, window INTEGER, stamp TEXT, payload TEXT, PRIMARY KEY(mode,symbol,window,stamp))")

    def evaluate(self, windows):
        """Return current qualifying observations; persist only confirmed transitions."""
        result = []
        with self.lock:
            active_keys = set()
            for symbol, choices in sorted(windows.items()):
                for window, comparison in choices.items():
                    key = (symbol, str(window))
                    active_keys.add(key)
                    prior = self.states.get(key, {})
                    price, oi = comparison.get("price_change_pct"), comparison.get("oi_change_pct")
                    if (not comparison.get("available") or not isinstance(price, (int, float))
                            or not isinstance(oi, (int, float)) or not math.isfinite(price) or not math.isfinite(oi)
                            or abs(price) < self.price_threshold or abs(oi) < self.oi_threshold):
                        self.states.pop(key, None)
                        continue
                    stamp = comparison.get("current_time")
                    try:
                        when = datetime.fromisoformat(stamp)
                        if when.utcoffset() is None:
                            continue
                        seconds = when.timestamp()
                    except (TypeError, ValueError):
                        continue
                    direction = "bullish" if price > 0 else "bearish"
                    positioning = "OI addition" if oi > 0 else "OI reduction"
                    signature = (direction, positioning, comparison.get("identity"), comparison.get("session"))
                    if prior.get("signature") != signature:
                        prior = {"signature": signature, "since": seconds, "emitted": False}
                        self.states[key] = prior
                    confirmed = seconds - prior["since"] >= self.persistence_seconds
                    evidence = [f"Same-contract futures price {price:+.2f}% over {window} minutes.",
                                f"Futures OI {oi:+.2f}% over the same interval ({positioning})."]
                    volume = comparison.get("volume_change")
                    if volume is not None:
                        evidence.append(f"Recorded interval volume: {volume:,.0f} provider units; not relative volume.")
                    item = {"symbol": symbol, "direction": direction, "window_minutes": int(window),
                            "price_change_pct": price, "oi_change_pct": oi,
                            "oi_change": comparison.get("oi_change"), "as_of": stamp,
                            "state": "Observed change" if confirmed else "Confirming persistence",
                            "evidence": evidence, "baseline_time": comparison.get("baseline_time"),
                            "comparison": comparison, "rule_version": self.VERSION,
                            "limitations": "Uncalibrated price/OI observation. Does not identify writers or establish a trade setup."}
                    result.append(item)
                    if confirmed and not prior["emitted"]:
                        self.save_confirmed(item)
                        prior["emitted"] = True
            self.states = {key: value for key, value in self.states.items() if key in active_keys}
        return sorted(result, key=lambda row: (-abs(row["price_change_pct"]), row["symbol"], row["window_minutes"]))

    def save_confirmed(self, item):
        seconds = datetime.fromisoformat(item["as_of"]).timestamp()
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT stamp,payload FROM events WHERE mode=? AND symbol=? AND window=? ORDER BY stamp DESC LIMIT 1",
                              (self.mode, item["symbol"], item["window_minutes"])).fetchone()
            if last and seconds - datetime.fromisoformat(last[0]).timestamp() < self.cooldown_seconds:
                reversed_option_flag = (item["window_minutes"] == 1 and item["as_of"] > last[0]
                                        and item["direction"] != json.loads(last[1])["direction"])
                if not reversed_option_flag:
                    return False
            confirmed = dict(item, confirmed_at=item.get("confirmed_at") or datetime.now(IST).isoformat())
            saved = db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)", (self.mode, item["symbol"],
                               item["window_minutes"], item["as_of"], json.dumps(confirmed, allow_nan=False)))
            return saved.rowcount == 1

    def recent(self, limit=100):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            rows = db.execute("SELECT payload FROM events WHERE mode=? ORDER BY stamp DESC LIMIT ?",
                              (self.mode, max(1, min(int(limit), 500)))).fetchall()
        return [json.loads(row[0]) for row in rows]

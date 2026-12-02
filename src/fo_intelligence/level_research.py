"""Prospective frozen-level sequences. Research observations, never orders.

OI levels and independent cash-range controls share a predeclared price protocol.
Only completed, actually received minute observations may advance a sequence.
"""
import copy
import hashlib
import json
import math
import secrets
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from .feed import IST
from .forward_paths import in_continuous_session
from .observation_store import _time, _valid_identity


VERSION = "level-sequence-1"
CONFIG = {"near_pct": .75, "zone_pct": .15, "approach_pct": .05,
          "reaction_pct": .15, "confirm_minutes": 2, "lifetime_minutes": 30,
          "cooldown_minutes": 15, "control_lookback_minutes": 10,
          "min_oi_share": .10, "min_paired_coverage": .60}
TERMINAL = {"reaction", "crossed", "expired", "interrupted"}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _finite(value, positive=False):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _quote(raw, mode, now):
    """Whitelist comparable records and reject malformed/future/stale inputs."""
    try:
        source, received = _time(raw["exchange_time"]), _time(raw["received_at"])
        identity = raw["identity"]
        if (not _valid_identity(identity) or raw.get("mode") != mode or raw.get("quality") != "fresh"
                or not raw.get("continuity_id") or not _finite(raw.get("price"), True)
                or source.date() != now.date() or received > now or source > now
                or not -5 <= (received-source).total_seconds() <= 60
                or not in_continuous_session(source) or not _finite(raw.get("lot_size"), True)):
            return None
        kind = raw["kind"]
        if kind == "EQ":
            if identity != f"NSE:{raw['symbol']}:EQ":
                return None
        elif kind in {"CE", "PE"}:
            parts = identity.split(":")
            if (parts[1] != raw["symbol"] or parts[2] != raw.get("expiry") or parts[3] != kind
                    or float(parts[4]) != raw.get("strike") or not _finite(raw.get("oi"))
                    or date.fromisoformat(parts[2]) < now.date()):
                return None
        else:
            return None
        result = {k: raw.get(k) for k in ("identity", "symbol", "kind", "expiry", "strike", "lot_size",
                  "price", "oi", "scope_id", "continuity_id", "volume")}
        result.update(exchange_time=source.isoformat(), received_at=received.isoformat(),
                      minute=int(source.timestamp()//60))
        return result
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _same(a, b):
    return all(a.get(k) == b.get(k) for k in ("identity", "continuity_id", "scope_id", "lot_size"))


def _window(history, identity, end, length, field):
    rows = [history.get(identity, {}).get(m) for m in range(end-length, end+1)]
    if not all(rows) or not all(_same(rows[0], r) for r in rows):
        return {"available": False, "reason": "Missing minutes or changed continuity/scope"}
    before, after = rows[0], rows[-1]
    a, b = before.get(field), after.get(field)
    if not _finite(a) or not _finite(b):
        return {"available": False, "reason": "Value unavailable"}
    return dict(available=True, start=a, end=b, change=b-a, change_pct=100*(b/a-1) if a else None,
                start_time=before["exchange_time"], end_time=after["exchange_time"],
                elapsed_seconds=(_time(after["exchange_time"])-_time(before["exchange_time"])).total_seconds())


def _distance(level, price, side):
    return (1 if side == "CE" else -1) * (level-price)/level*100


class LevelResearch:
    def __init__(self, observations, path, mode="live", run_id=None):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown mode")
        self.observations, self.path, self.mode = observations, Path(path), mode
        self.run_id = run_id or secrets.token_hex(12)
        self.active, self.cooldowns = {}, {}
        self.last_minute = None
        self.status = "Waiting for completed minutes"

    def _history(self, now, minute):
        with self.observations.connection() as db:
            rows = db.execute("""SELECT payload FROM observations WHERE mode=? AND session=?
                AND source_epoch>=? AND source_epoch<? AND received_epoch<=? ORDER BY source_epoch,received_epoch""",
                (self.mode, now.date().isoformat(), (minute-15)*60, (minute+1)*60, now.timestamp())).fetchall()
        history = defaultdict(dict)
        for raw, in rows:
            try:
                quote = _quote(json.loads(raw), self.mode, now)
            except (ValueError, TypeError):
                quote = None
            if quote:
                history[quote["identity"]][quote["minute"]] = quote
        return history

    def _freeze(self, symbol, side, family, cash, contracts, history, minute, now):
        level, selected, share, basket_evidence, paired = None, None, None, [], 0
        basket = sorted(c.identity for c in contracts)
        if family == "price_only":
            window = _window(history, cash["identity"], minute, CONFIG["control_lookback_minutes"], "price")
            if not window["available"]:
                return None
            samples = [history[cash["identity"]][m] for m in range(minute-10, minute+1)]
            prices = [q["price"] for q in samples]
            if max(prices) == min(prices):
                return None
            level = max(prices) if side == "CE" else min(prices)
            basket_evidence = samples
        else:
            strikes = defaultdict(dict)
            for c in contracts:
                quote = history.get(c.identity, {}).get(minute)
                if quote:
                    strikes[quote["strike"]][quote["kind"]] = quote
            # Keep the contract basket fixed; missing quotes cannot shrink the denominator.
            expected = len({float(c.strike) for c in contracts})
            usable = {k:v for k,v in strikes.items() if set(v) == {"CE", "PE"}}
            if (len(usable) < 2 or len(usable) < CONFIG["min_paired_coverage"]*expected
                    or len({q['expiry'] for v in usable.values() for q in v.values()}) != 1
                    or len({q['lot_size'] for v in usable.values() for q in v.values()}) != 1):
                return None
            total = sum(v[side]["oi"] for v in usable.values())
            nearby = [k for k in usable if 0 <= _distance(k, cash["price"], side) <= CONFIG["near_pct"]]
            if total <= 0 or not nearby:
                return None
            level = max(nearby, key=lambda k:(usable[k][side]["oi"], -abs(k-cash["price"]), -k))
            selected = usable[level][side]
            share = selected["oi"] / total
            if share < CONFIG["min_oi_share"]:
                return None
            paired = len(usable)
            basket_evidence = [q for k in sorted(usable) for q in usable[k].values()]
        distance = _distance(level, cash["price"], side)
        if not 0 <= distance <= CONFIG["near_pct"]:
            return None
        identity = hashlib.sha256(_json([self.mode, VERSION, self.run_id, symbol, family, side, minute]).encode()).hexdigest()
        return dict(id=identity, mode=self.mode, version=VERSION, run_id=self.run_id, symbol=symbol,
            session=now.date().isoformat(), family=family, side=side,
            direction="bearish" if side == "CE" else "bullish", level=level,
            created_at=now.isoformat(), frozen_minute=minute, expiry=selected["expiry"] if selected else None,
            config=dict(CONFIG), basket=basket if selected else [], baseline_cash=cash, baseline_option=selected,
            frozen_oi_share=share, paired_strikes=paired, expected_strikes=len(basket)//2 if selected else None,
            input_evidence=basket_evidence, stage="watching", last_minute=minute, last_cash=cash,
            min_distance=distance, max_distance=distance, approach_seen=False, zone_seen=False,
            away_count=0, cross_count=0)

    def _advance(self, episode, cash, option, minute, contracts):
        reason = None
        if minute != episode["last_minute"]+1:
            reason = "A recorder minute was skipped"
        elif not cash or not _same(cash, episode["baseline_cash"]):
            reason = "Cash unavailable or continuity changed"
        elif episode["family"] == "oi_concentration":
            if sorted(c.identity for c in contracts) != episode["basket"]:
                reason = "Monitored contract basket changed"
            elif not option or not _same(option, episode["baseline_option"]):
                reason = "Selected option unavailable or continuity/scope changed"
        if reason:
            episode.update(stage="interrupted", reason=reason)
            return
        distance = _distance(episode["level"], cash["price"], episode["side"])
        prior = _distance(episode["level"], episode["last_cash"]["price"], episode["side"])
        episode["approach_seen"] |= episode["max_distance"]-distance + 1e-9 >= CONFIG["approach_pct"]
        episode["zone_seen"] |= episode["approach_seen"] and abs(distance) <= CONFIG["zone_pct"] + 1e-9
        episode["away_count"] = episode["away_count"]+1 if episode["zone_seen"] and distance > prior else 0
        episode["cross_count"] = episode["cross_count"]+1 if distance < -CONFIG["zone_pct"] else 0
        episode["min_distance"] = min(episode["min_distance"], distance)
        episode["max_distance"] = max(episode["max_distance"], distance)
        if episode["cross_count"] >= CONFIG["confirm_minutes"]:
            episode.update(stage="crossed", reason="Two completed observations beyond the frozen zone")
        elif (episode["zone_seen"] and episode["away_count"] >= CONFIG["confirm_minutes"]
              and distance + 1e-9 >= CONFIG["zone_pct"] and distance-episode["min_distance"] + 1e-9 >= CONFIG["reaction_pct"]):
            episode.update(stage="reaction", reason="Observed approach into the zone, then two moves away")
        elif minute-episode["frozen_minute"] >= CONFIG["lifetime_minutes"]:
            episode.update(stage="expired", reason="Thirty observed minutes without a completed reaction or break")
        else:
            episode["stage"] = "in_zone" if episode["zone_seen"] else "approaching" if episode["approach_seen"] else "watching"
        episode.update(last_minute=minute, last_cash=cash)

    def _sample(self, episode, history, minute, now):
        option = episode["baseline_option"]
        current = history.get(option["identity"], {}).get(minute) if option else None
        cash = history.get(episode["baseline_cash"]["identity"], {}).get(minute)
        if episode["stage"] == "interrupted":
            cash, current = None, None
        windows = {str(n): (_window(history, option["identity"], minute, n, "oi")
                   if current and _same(option, current) else {"available": False, "reason": "Selected option interrupted"})
                   for n in (5,10,15)} if option else {}
        return dict(stage=episode["stage"], reason=episode.get("reason"), recorded_at=now.isoformat(), minute=minute,
            cash=cash, option=current, distance_pct=_distance(episode["level"], cash["price"], episode["side"]) if cash else None,
            oi_windows=windows, approach_seen=episode["approach_seen"], zone_seen=episode["zone_seen"],
            away_count=episode["away_count"], cross_count=episode["cross_count"])

    def evaluate(self, baskets, cash_continuity, now=None):
        now = _time(now or datetime.now(IST))
        minute = int(now.timestamp()//60)-1
        if now.second < 3 or minute == self.last_minute:
            return
        open_now = in_continuous_session(now)
        closing_minute = (not open_now and in_continuous_session(datetime.fromtimestamp(minute*60, IST)))
        if not open_now and not closing_minute:
            # A later restart never replays a closed session as prospective evidence.
            self.status = "Outside regular session; saved observations remain available"
            return
        try:
            history = self._history(now, minute)
            active, cooldowns = copy.deepcopy(self.active), dict(self.cooldowns)
            writes = []
            keys = {(symbol, family, side) for symbol in cash_continuity
                    for family in ("oi_concentration", "price_only") for side in ("CE", "PE")} | set(active)
            for key in sorted(keys):
                symbol, family, side = key
                cash = history.get(f"NSE:{symbol}:EQ", {}).get(minute)
                if not cash or cash["continuity_id"] != cash_continuity.get(symbol):
                    cash = None
                episode = active.get(key)
                if episode:
                    option = episode["baseline_option"]
                    current = history.get(option["identity"], {}).get(minute) if option else None
                    self._advance(episode, cash, current, minute, baskets.get(symbol, []))
                elif cash and open_now and minute >= cooldowns.get(key, 0):
                    episode = self._freeze(symbol, side, family, cash, baskets.get(symbol, []), history, minute, now)
                    if episode:
                        active[key] = episode
                if episode:
                    if closing_minute and episode['stage'] not in TERMINAL:
                        episode.update(stage="expired", reason="Regular session ended; no further reaction inferred")
                    sample = self._sample(episode, history, minute, now)
                    writes.append((episode, sample))
                    if episode["stage"] in TERMINAL:
                        active.pop(key, None)
                        cooldowns[key] = minute + (1 if episode["stage"] == "interrupted" else CONFIG["cooldown_minutes"])
            self._save(writes)
            self.active, self.cooldowns, self.last_minute = active, cooldowns, minute
            self.status = "Recording completed-minute sequences"
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError):
            self.status = "Research storage or observations unavailable"

    def _save(self, writes):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS level_episodes(
                id TEXT PRIMARY KEY, mode TEXT NOT NULL, version TEXT NOT NULL, run_id TEXT NOT NULL,
                session TEXT NOT NULL,symbol TEXT NOT NULL,family TEXT NOT NULL,side TEXT NOT NULL,
                created_at TEXT NOT NULL,payload TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS level_session ON level_episodes(mode,version,session,created_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS level_samples(
                episode_id TEXT NOT NULL,minute INTEGER NOT NULL,recorded_at TEXT NOT NULL,stage TEXT NOT NULL,
                payload TEXT NOT NULL,PRIMARY KEY(episode_id,minute))""")
            for episode, sample in writes:
                db.execute("INSERT OR IGNORE INTO level_episodes VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (episode['id'],self.mode,VERSION,self.run_id,episode['session'],episode['symbol'],
                     episode['family'],episode['side'],episode['created_at'],_json(episode)))
                db.execute("INSERT OR IGNORE INTO level_samples VALUES(?,?,?,?,?)",
                    (episode['id'], sample['minute'], sample['recorded_at'], sample['stage'], _json(sample)))

    def report(self, session=None, symbol=None, now=None, connected=False, episode_id=None, family=None):
        now = _time(now or datetime.now(IST))
        session = date.fromisoformat(session or now.date().isoformat()).isoformat()
        result = dict(version=VERSION, session=session, mode=self.mode, status=self.status, rows=[], sessions=[],
                      config=dict(CONFIG), count=0, limit=200)
        if not self.path.exists():
            return result
        try:
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='level_episodes'").fetchone():
                    return result
                result['sessions'] = [r[0] for r in db.execute("SELECT DISTINCT session FROM level_episodes WHERE mode=? AND version=? ORDER BY session DESC LIMIT 60", (self.mode,VERSION))]
                where = "mode=? AND version=? AND session=? AND created_at<=?"
                params = [self.mode,VERSION,session,now.isoformat()]
                if symbol:
                    where += " AND symbol=?"; params.append(symbol)
                if episode_id:
                    where += " AND id=?"; params.append(episode_id)
                if family:
                    where += " AND family=?"; params.append(family)
                result['count'] = db.execute(f"SELECT COUNT(*) FROM level_episodes WHERE {where}",params).fetchone()[0]
                for raw, in db.execute(f"SELECT payload FROM level_episodes WHERE {where} ORDER BY created_at DESC,id LIMIT 200",params).fetchall():
                    episode = json.loads(raw)
                    samples = [json.loads(r[0]) for r in db.execute("SELECT payload FROM level_samples WHERE episode_id=? AND recorded_at<=? ORDER BY minute",(episode['id'],now.isoformat()))]
                    if not samples:
                        continue
                    latest = samples[-1]
                    live = bool(connected and in_continuous_session(now) and episode['run_id']==self.run_id
                        and latest['stage'] not in TERMINAL and 0 <= now.timestamp()-latest['minute']*60 < 125)
                    row = {k:episode[k] for k in ('id','symbol','family','side','direction','level','expiry','created_at','frozen_oi_share','paired_strikes','expected_strikes')}
                    row.update(latest=latest, live=live, samples=len(samples), previous_capture=episode['run_id'] != self.run_id)
                    if episode_id:
                        row.update(definition=episode, history=samples)
                    result['rows'].append(row)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            result.update(status="Saved level research unavailable", rows=[])
        self._outcomes(result['rows'], session, now)
        return result

    def _outcomes(self, rows, session, now):
        """Cash proxies after recorded reactions; no entry or fill is invented."""
        from .forward_paths import _flag_path, _session_hours
        reactions = [r for r in rows if r['latest']['stage'] == 'reaction']
        path = self.path.parent / 'forward_paths.sqlite3'
        if not reactions or not path.exists():
            return
        try:
            hours, scope = _session_hours(session)
            cash = defaultdict(list)
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)) as db:
                db.row_factory = sqlite3.Row
                for r in db.execute('''SELECT * FROM cash_minutes WHERE mode=? AND session=?
                    AND source<=? AND received<=? ORDER BY symbol,minute''',
                    (self.mode, session, now.timestamp(), now.timestamp())):
                    if hours and hours[0] <= r['source'] < hours[1] and r['minute'] < int(now.timestamp()//60):
                        cash[r['symbol']].append(r)
            for row in reactions:
                sample = row['latest']
                flag = dict(symbol=row['symbol'],direction=row['direction'],as_of=sample['cash']['exchange_time'],
                            confirmed_at=sample['recorded_at'],rule_version=VERSION,rule_family=row['family'])
                row['forward'] = _flag_path(flag, _time(sample['recorded_at']), cash[row['symbol']], now, hours, scope)
        except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
            for row in reactions:
                row.pop('forward', None)

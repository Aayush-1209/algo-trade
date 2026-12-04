"""Prospective, persistent OI reference encounters; research, never orders.

Parents are immutable discovery references. Encounters may reset, cross and
retest without deleting their parent. Only the current completed source minute
can advance a detector. Recorded cash follow-through is not option P&L.
"""
import copy
import json
import math
import secrets
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from functools import wraps
from threading import RLock

from .feed import IST
from .observation_store import _time, _valid_identity
from .oi_discovery import VERSION as DISCOVERY_VERSION, digest
from .session_phases import phase_at, session_policy
from .discovery_monitor import selected_levels


VERSION = "oi-encounters-1"
CONFIG = dict(zone_pct=.15, approach_pct=.05, reaction_pct=.15,
              confirm_closes=2, cross_closes=2, burst_window_minutes=5,
              burst_min_pct=5, burst_min_lots=50, max_skew_seconds=30,
              max_levels_per_stock=6, oi_unit="underlying_units",
              validation="research_defaults_not_validated")
NOTICE = ("Prospective sampled research; thresholds are unvalidated. Rising OI does not "
          "identify writers. Cash directional outcomes are not option profits or simulated fills.")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(value, positive=False):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _minute(stamp):
    return int(stamp.timestamp() // 60)


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


def _quote(raw, mode, now):
    """Admit source-dated regular-session observations with bounded latency."""
    try:
        source, receipt = _time(raw["exchange_time"]), _time(raw["received_at"])
        identity, kind = raw["identity"], raw["kind"]
        if (raw.get("mode") != mode or raw.get("quality") != "fresh"
                or not _valid_identity(identity) or not raw.get("continuity_id")
                or not _number(raw.get("price"), True) or not _number(raw.get("lot_size"), True)
                or source.date() > now.date() or source > now or receipt > now
                or not -5 <= (receipt-source).total_seconds() <= 60):
            return None
        if kind == "EQ":
            valid = identity == f"NSE:{raw['symbol']}:EQ"
            phase = phase_at(source, "cash", cas_eligible=True)
        elif kind in {"CE", "PE"}:
            parts = identity.split(":")
            valid = (parts[1] == raw["symbol"] and parts[2] == raw.get("expiry")
                     and parts[3] == kind and float(parts[4]) == raw.get("strike")
                     and date.fromisoformat(parts[2]) >= source.date()
                     and (raw.get("oi") is None or _number(raw["oi"])))
            phase = phase_at(source, "stock_options")
        else:
            return None
        if not valid or phase["phase"] != "continuous":
            return None
        return dict(raw, exchange_time=source.isoformat(), received_at=receipt.isoformat(),
                    minute=_minute(source))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _same(before, after):
    return all(before.get(k) == after.get(k)
               for k in ("identity", "continuity_id", "scope_id", "lot_size"))


def _paired(cash, option, lot, skew):
    if not cash or not option or option["lot_size"] != lot or cash["minute"] != option["minute"]:
        return False
    # Runtime subscription suffixes are instrument-specific; only the capture,
    # reconnect generation and connection prefix must match across instruments.
    a, b = cash["continuity_id"].split(":"), option["continuity_id"].split(":")
    if len(a) == len(b) == 4 and a[:3] != b[:3]:
        return False
    return all(abs((_time(cash[key])-_time(option[key])).total_seconds()) <= skew
               for key in ("exchange_time", "received_at"))


def _windows(history, identity, minute, lot):
    result = {}
    for window in (5, 10, 15):
        rows = [history.get(identity, {}).get(m) for m in range(minute-window, minute+1)]
        item = dict(available=False, window_minutes=window, change=None, change_pct=None,
                    change_lots=None, reason="Missing minutes or changed contract continuity/scope/lots")
        if (all(rows) and all(_same(rows[0], row) for row in rows)
                and rows[-1]["lot_size"] == lot and all(_number(row.get("oi")) for row in rows)):
            start, end = rows[0], rows[-1]
            change = end["oi"] - start["oi"]
            item.update(available=True, baseline_oi=start["oi"], current_oi=end["oi"],
                        change=change, change_pct=100*change/start["oi"] if start["oi"] else None,
                        change_lots=change/lot, baseline_time=start["exchange_time"],
                        current_time=end["exchange_time"],
                        elapsed_seconds=(_time(end["exchange_time"])-_time(start["exchange_time"])).total_seconds(),
                        reason=None if start["oi"] else "Zero baseline; percentage unavailable")
        result[str(window)] = item
    return result


class OIEncounters:
    def __init__(self, observations, path, mode="live", run_id=None):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown observation mode")
        self.observations, self.path, self.mode = observations, Path(path), mode
        self._lock = RLock()
        self.run_id = run_id or secrets.token_hex(12)
        self._evaluated_minute = None
        self.status = "Waiting for a discovery report and completed cash minutes"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_reports(mode TEXT, id TEXT, session TEXT, known_at TEXT, payload TEXT, PRIMARY KEY(mode,id))")
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_parents(mode TEXT, id TEXT, session TEXT, symbol TEXT, payload TEXT, PRIMARY KEY(mode,id))")
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_events(mode TEXT, id TEXT, parent_id TEXT, session TEXT, symbol TEXT, confirmed_at TEXT, payload TEXT, PRIMARY KEY(mode,id))")
            db.execute("CREATE INDEX IF NOT EXISTS oi_encounter_event_time ON oi_encounter_events(mode,session,confirmed_at)")
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_outcomes(mode TEXT, event_id TEXT, horizon INTEGER, payload TEXT, PRIMARY KEY(mode,event_id,horizon))")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    @_serialized
    def install(self, report, known_at):
        """Freeze same-day references at the actual installation time, idempotently."""
        known = _time(known_at)
        if (report.get("version") != DISCOVERY_VERSION
                or report.get("id") != digest({k: v for k, v in report.items() if k != "id"})):
            raise ValueError("An immutable v2 discovery report is required")
        session = report["target_session"]
        if session != known.date().isoformat() or _time(report["as_of"]) > known:
            raise ValueError("Discovery must target the installation date and be known by installation")
        policy = session_policy(session, "cash", cas_eligible=True)
        if policy["status"] != "verified_regular" or known >= _time(policy["continuous_end"]):
            raise ValueError("References require a verified session before the cash close")
        with self.connection() as db:
            existing = db.execute("SELECT known_at FROM oi_encounter_reports WHERE mode=? AND id=?",
                                  (self.mode, report["id"])).fetchone()
            if existing:
                return dict(version=VERSION, report_id=report["id"], session=session,
                            known_at=existing[0], parents_installed=0, existing=True)
            parents = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM oi_encounter_parents WHERE mode=? AND session=?", (self.mode, session))]
            identities = {p["identity"] for p in parents}
            counts = defaultdict(int)
            for parent in parents:
                counts[parent["symbol"]] += 1
            added = 0
            for result in report["results"]:
                if result.get("status") not in {"eligible", "provisional"}:
                    continue
                candidates = selected_levels(result)
                # Global and nearby references retain their discovery ordering;
                # bound each stock for the complete session, including cohorts.
                for level in candidates:
                    symbol, identity = result["symbol"], level["identity"]
                    if identity in identities or counts[symbol] >= CONFIG["max_levels_per_stock"]:
                        continue
                    side, strike, lot = level["side"], level["strike"], level["lot_size"]
                    if (not _valid_identity(identity) or side not in {"CE", "PE"}
                            or not _number(strike, True) or not _number(lot, True)
                            or not _number(level.get("raw_oi"), True)
                            or identity.split(":")[1:4] != [symbol, result["expiry"], side]
                            or float(identity.split(":")[4]) != strike):
                        raise ValueError("Invalid frozen discovery reference")
                    parent_id = digest([VERSION, self.mode, session, identity])
                    parent = dict(id=parent_id, parent_id=parent_id, report_id=report["id"],
                                  version=VERSION, mode=self.mode, session=session, symbol=symbol,
                                  identity=identity, side=side, level=strike, expiry=result["expiry"],
                                  frozen_oi=level["raw_oi"], frozen_oi_unit=result.get("oi_unit", "unknown"),
                                  lot_size=lot, eligibility=result["status"], issues=result.get("issues", []),
                                  reference_reasons=level["reference_reasons"], installed_at=known.isoformat(),
                                  discovery_as_of=report["as_of"], config=copy.deepcopy(CONFIG),
                                  opening_relation="unavailable", opening_reason="Opening minute not yet observed",
                                  state="waiting", latest=None, last_minute=None, run_id=self.run_id,
                                  encounter=0, origin=0, break_direction=0, touched=False,
                                  away_count=0, cross_count=0, burst_active=False, closed=False)
                    self._save_parent(db, parent)
                    identities.add(identity)
                    counts[symbol] += 1
                    added += 1
            db.execute("INSERT INTO oi_encounter_reports VALUES(?,?,?,?,?)",
                       (self.mode, report["id"], session, known.isoformat(), _json(report)))
        self.status = "Discovery references frozen; awaiting prospective completed minutes"
        self._evaluated_minute = None
        return dict(version=VERSION, report_id=report["id"], session=session,
                    known_at=known.isoformat(), parents_installed=added, existing=False)

    def _save_parent(self, db, parent):
        db.execute("INSERT INTO oi_encounter_parents VALUES(?,?,?,?,?) ON CONFLICT(mode,id) DO UPDATE SET payload=excluded.payload",
                   (self.mode, parent["id"], parent["session"], parent["symbol"], _json(parent)))

    def _history(self, now, start, end, session, identities):
        identities = sorted(set(identities))
        rows = []
        with self.observations.connection() as db:
            for offset in range(0, len(identities), 800):
                batch = identities[offset:offset+800]
                placeholders = ",".join("?" for _ in batch)
                rows.extend(db.execute(f"""SELECT payload FROM observations WHERE mode=? AND session=?
                    AND source_epoch>=? AND source_epoch<? AND received_epoch<=?
                    AND identity IN ({placeholders}) ORDER BY source_epoch,received_epoch""",
                    [self.mode, session, start*60, (end+1)*60, now.timestamp(), *batch]).fetchall())
        history = defaultdict(dict)
        for payload, in rows:
            try:
                quote = _quote(json.loads(payload), self.mode, now)
            except (ValueError, TypeError):
                quote = None
            if quote:
                history[quote["identity"]][quote["minute"]] = quote
        return history

    def _pending_start(self, db, session, default):
        row = db.execute("""SELECT MIN(CAST(json_extract(e.payload,'$.confirmed_minute') AS INTEGER))
            FROM oi_encounter_events e WHERE e.mode=? AND e.session=?
            AND json_extract(e.payload,'$.direction') IS NOT NULL
            AND (SELECT COUNT(*) FROM oi_encounter_outcomes o WHERE o.mode=e.mode AND o.event_id=e.id)<3""",
                         (self.mode, session)).fetchone()
        return min(default, row[0]) if row[0] is not None else default

    def _event(self, db, parent, state, now, cash=None, option=None, windows=None, reason="", direction=0):
        identity = digest([parent["id"], parent["encounter"], state, now.isoformat()])
        window = (windows or {}).get("5", {})
        event = dict(id=identity, version=VERSION, parent_id=parent["id"], report_id=parent["report_id"],
                     identity=parent["identity"], session=parent["session"], symbol=parent["symbol"],
                     side=parent["side"], level=parent["level"], state=state, confirmed_at=now.isoformat(),
                     source_time=cash["exchange_time"] if cash else None, price=cash["price"] if cash else None,
                     oi=option.get("oi") if option else None, oi_change=window.get("change"),
                     oi_change_pct=window.get("change_pct"), window=5, oi_windows=windows or {},
                     reason=reason, eligibility=parent["eligibility"], encounter=parent["encounter"],
                     direction="bullish" if direction > 0 else "bearish" if direction < 0 else None,
                     cash=cash, option=option, confirmed_minute=_minute(now), config=parent["config"],
                     outcomes={str(n): dict(status="pending" if cash and direction else "not_applicable",
                         directional_pct=None, mfe_pct=None, mae_pct=None,
                         sample_count=0, expected_samples=n+1, reason=None) for n in (5, 15, 30)})
        db.execute("INSERT OR IGNORE INTO oi_encounter_events VALUES(?,?,?,?,?,?,?)",
                   (self.mode, identity, parent["id"], parent["session"], parent["symbol"], now.isoformat(), _json(event)))
        return event

    def _reset(self, parent):
        parent.update(origin=0, break_direction=0, touched=False, away_count=0,
                      cross_count=0, burst_active=False, last_cash=None, last_option=None,
                      encounter=parent["encounter"]+1)

    def _interrupt(self, db, parent, now, reason):
        if parent["state"] not in {"waiting", "interrupted", "session_closed"}:
            self._event(db, parent, "interrupted", now, reason=reason)
            self._reset(parent)
            parent["state"] = "interrupted"
            parent["latest"] = dict(state="interrupted", confirmed_at=now.isoformat(), reason=reason)

    def _advance(self, db, parent, cash, option, minute, now, history):
        config = parent["config"]
        distance = 100*(cash["price"]-parent["level"])/parent["level"]
        region = 1 if distance > config["zone_pct"] else -1 if distance < -config["zone_pct"] else 0
        relation = "above" if region == 1 else "below" if region == -1 else "near"
        windows = _windows(history, parent["identity"], minute, parent["lot_size"])
        previous = parent.get("last_cash")
        state, direction, reason = None, 0, ""
        if previous is None:
            parent["origin"] = region
            state, reason = "watching", "First prospective matched minute; prior price path is unknown"
            opened = session_policy(parent["session"], "cash", cas_eligible=True)["continuous_start"]
            if parent["last_minute"] is None:
                opening_seen = minute == _minute(_time(opened)) and _time(parent["installed_at"]) <= _time(opened)
                parent["opening_relation"] = relation if opening_seen else "unavailable"
                parent["opening_reason"] = ("First regular cash-minute sample; not an auction open" if opening_seen
                                            else "Late start or missing opening minute; morning path unavailable")
        else:
            old_distance = 100*(previous["price"]-parent["level"])/parent["level"]
            origin = parent["origin"]
            if origin == 0 and region:
                # Starting in-zone cannot establish an unobserved approach.
                parent["origin"] = region
                origin = region
            break_direction = parent["break_direction"]
            if break_direction:
                if region == 0 and parent["state"] != "retest":
                    state, direction, reason = "retest", break_direction, "Price returned to the frozen zone after an accepted break"
                    parent["away_count"] = parent["cross_count"] = 0
                elif parent["state"] == "retest":
                    parent["away_count"] = parent["away_count"]+1 if distance*break_direction >= config["zone_pct"]+config["reaction_pct"] else 0
                    parent["cross_count"] = parent["cross_count"]+1 if region == -break_direction else 0
                    if parent["away_count"] >= config["confirm_closes"]:
                        state, direction, reason = "continuation", break_direction, "Two closes continued away from the retested zone"
                        parent["away_count"] = parent["cross_count"] = 0
                    elif parent["cross_count"] >= config["cross_closes"]:
                        state, direction, reason = "rejection", -break_direction, "Retest failed with two closes back across the level"
                        parent["break_direction"] = 0
                        parent["origin"] = region
                        parent["touched"] = False
                        parent["cross_count"] = 0
                elif region == -break_direction:
                    parent["cross_count"] += 1
                    if parent["cross_count"] >= config["cross_closes"]:
                        state, direction, reason = "accepted_break", -break_direction, "Two closes reversed through the frozen level without an observed retest"
                        parent["break_direction"] = -break_direction
                        parent["cross_count"] = 0
                else:
                    parent["cross_count"] = 0
            else:
                crossing = bool(origin and region == -origin)
                parent["cross_count"] = parent["cross_count"]+1 if crossing else 0
                if parent["cross_count"] >= config["cross_closes"]:
                    state, direction, reason = "accepted_break", -origin, "Two consecutive closes accepted beyond the frozen zone"
                    parent["break_direction"] = -origin
                    parent["cross_count"] = parent["away_count"] = 0
                elif crossing and parent["cross_count"] == 1:
                    state, direction, reason = "overshoot", -origin, "One sampled close crossed the zone; acceptance unconfirmed"
                    parent["touched"] = True
                    parent["away_count"] = 0
                elif region == 0 and origin and (parent["state"] == "approaching"
                        or abs(old_distance)-abs(distance) >= config["approach_pct"]-1e-10):
                    state, direction, reason = "touch", -origin, "Observed approach entered the frozen zone"
                    parent["touched"] = True
                    parent["away_count"] = 0
                elif parent["touched"]:
                    parent["away_count"] = parent["away_count"]+1 if origin*distance >= config["zone_pct"]+config["reaction_pct"]-1e-10 else 0
                    if parent["away_count"] >= config["confirm_closes"]:
                        state, direction, reason = "rejection", origin, "Two consecutive closes rejected away from the touched or overshot zone"
                        parent["touched"] = False
                        parent["away_count"] = 0
                elif origin and region == origin and abs(old_distance)-abs(distance) >= config["approach_pct"]-1e-10:
                    state, direction, reason = "approaching", -origin, "Cash moved at least 0.05 percentage points toward the frozen level"
        if state and state != parent["state"]:
            self._event(db, parent, state, now, cash, option, windows, reason, direction)
            parent["state"] = state
        burst = windows["5"]
        active = bool(burst["available"] and burst["change_pct"] is not None
                      and burst["change_pct"] >= config["burst_min_pct"]
                      and burst["change_lots"] >= config["burst_min_lots"])
        if active and not parent["burst_active"]:
            self._event(db, parent, "oi_burst", now, cash, option, windows,
                        "Cumulative five-minute OI rose at least 5% and 50 lots; participant intent is unknown")
        parent.update(burst_active=active, last_cash=cash, last_option=option, last_minute=minute,
                      run_id=self.run_id, latest=dict(state=parent["state"], confirmed_at=now.isoformat(),
                      source_time=cash["exchange_time"], price=cash["price"], oi=option.get("oi"),
                      relation=relation, distance_pct=distance, oi_windows=windows,
                      oi_quality="available" if option.get("oi") is not None else "unavailable"))

    def _outcomes(self, db, now, minute, history, session):
        events = db.execute("SELECT id,payload FROM oi_encounter_events WHERE mode=? AND session=?",
                            (self.mode, session)).fetchall()
        for event_id, payload in events:
            event = json.loads(payload)
            if not event["direction"] or not event["cash"]:
                continue
            sign = 1 if event["direction"] == "bullish" else -1
            confirmed = _time(event["confirmed_at"])
            anchor = event["confirmed_minute"]
            cash_history = history.get(event["cash"]["identity"], {})
            policy = session_policy(session, "cash", cas_eligible=True)
            close_minute = _minute(_time(policy["continuous_end"]))
            for horizon in (5, 15, 30):
                if db.execute("SELECT 1 FROM oi_encounter_outcomes WHERE mode=? AND event_id=? AND horizon=?",
                              (self.mode, event_id, horizon)).fetchone():
                    continue
                target = anchor+horizon
                if minute < target and _minute(now) < close_minute:
                    continue
                rows = [cash_history.get(m) for m in range(anchor, target+1)]
                valid = [row for row in rows if row and _time(row["exchange_time"]) > confirmed
                         and _same(event["cash"], row)]
                endpoint = cash_history.get(target)
                endpoint_valid = bool(endpoint and endpoint in valid)
                values = [sign*100*(row["price"]/event["price"]-1) for row in valid]
                complete = len(valid) == horizon+1
                result = dict(status="available" if complete and endpoint_valid else "partial" if endpoint_valid else "unavailable",
                              directional_pct=sign*100*(endpoint["price"]/event["price"]-1) if endpoint_valid else None,
                              mfe_pct=max([0]+values) if values else None,
                              mae_pct=min([0]+values) if values else None,
                              sample_count=len(valid), expected_samples=horizon+1,
                              endpoint_time=endpoint["exchange_time"] if endpoint_valid else None,
                              completed_at=now.isoformat(),
                              reason=None if complete and endpoint_valid else "Exact future minute missing, interrupted, or outside regular cash session")
                db.execute("INSERT INTO oi_encounter_outcomes VALUES(?,?,?,?)", (self.mode, event_id, horizon, _json(result)))

    @_serialized
    def evaluate(self, now=None):
        now = _time(now) if now is not None else datetime.now(IST)
        session, minute = now.date().isoformat(), _minute(now)-1
        if self._evaluated_minute == minute:
            return self.report(session)
        try:
            with self.connection() as db:
                parents = [json.loads(row[0]) for row in db.execute(
                    "SELECT payload FROM oi_encounter_parents WHERE mode=? AND session<=? ORDER BY session,id", (self.mode, session))]
                current = [p for p in parents if p["session"] == session]
                cash_start = self._pending_start(db, session, minute-15)
                history = self._history(now, cash_start, minute, session,
                                        [f"NSE:{p['symbol']}:EQ" for p in current])
                history.update(self._history(now, minute-15, minute, session,
                                             [p["identity"] for p in current]))
                for parent in parents:
                    if parent["closed"]:
                        continue
                    policy = session_policy(parent["session"], "cash", cas_eligible=True)
                    if now >= _time(policy["continuous_end"]):
                        self._event(db, parent, "session_closed", now, reason="Regular cash session ended; parent and all encounters retained")
                        parent.update(closed=True, state="session_closed")
                        self._save_parent(db, parent)
                        continue
                    if parent["last_minute"] is not None and minute <= parent["last_minute"]:
                        continue
                    if minute*60 < _time(parent["installed_at"]).timestamp()-60:
                        continue
                    cash = history.get(f"NSE:{parent['symbol']}:EQ", {}).get(minute)
                    option = history.get(parent["identity"], {}).get(minute)
                    if not cash or _time(cash["exchange_time"]) < _time(parent["installed_at"]):
                        self._interrupt(db, parent, now, "Current completed cash minute unavailable; no backfill")
                    elif not _paired(cash, option, parent["lot_size"], parent["config"]["max_skew_seconds"]):
                        self._interrupt(db, parent, now, "Current matched option minute, lot continuity, connection or bounded skew unavailable")
                    else:
                        previous = parent.get("last_cash")
                        if previous and (parent["run_id"] != self.run_id or minute != parent["last_minute"]+1
                                         or not _same(previous, cash) or not _same(parent["last_option"], option)):
                            self._interrupt(db, parent, now, "Capture restarted, missing minute, or changed continuity/scope/lots")
                        self._advance(db, parent, cash, option, minute, now, history)
                    self._save_parent(db, parent)
                self._outcomes(db, now, minute, history, session)
                for old_session in {p["session"] for p in parents if p["session"] < session}:
                    old_start = self._pending_start(db, old_session, minute)
                    if old_start == minute:
                        continue
                    old_close = _time(session_policy(old_session, "cash", cas_eligible=True)["continuous_end"])
                    old_history = self._history(now, old_start, _minute(old_close)-1, old_session,
                        [f"NSE:{p['symbol']}:EQ" for p in parents if p["session"] == old_session])
                    self._outcomes(db, now, minute, old_history, old_session)
            self.status = "Prospective research · waiting for each current completed cash minute"
            self._evaluated_minute = minute
        except (sqlite3.Error, OSError):
            # Optional research must never stop the primary live recorder. The
            # transaction rolls back all state and evidence together.
            self.status = "Encounter storage unavailable; primary capture continues"
        return self.report(session)

    @_serialized
    def report(self, session=None, symbol=None):
        try:
            with self.connection() as db:
                sessions = [row[0] for row in db.execute("SELECT DISTINCT session FROM oi_encounter_reports WHERE mode=? ORDER BY session DESC", (self.mode,))]
                session = date.fromisoformat(session).isoformat() if session else (sessions[0] if sessions else None)
                condition, args = "mode=? AND session=?", [self.mode, session]
                if symbol is not None:
                    condition += " AND symbol=?"
                    args.append(symbol)
                parents = [json.loads(row[0]) for row in db.execute(
                    f"SELECT payload FROM oi_encounter_parents WHERE {condition} ORDER BY symbol,id LIMIT 100", args)]
                events = [json.loads(row[0]) for row in db.execute(
                    f"SELECT payload FROM oi_encounter_events WHERE {condition} ORDER BY confirmed_at DESC,rowid DESC LIMIT 200", args)]
                for event in events:
                    for horizon, payload in db.execute("SELECT horizon,payload FROM oi_encounter_outcomes WHERE mode=? AND event_id=?", (self.mode, event["id"])):
                        event["outcomes"][str(horizon)] = json.loads(payload)
                counts = {"parents": db.execute(f"SELECT COUNT(*) FROM oi_encounter_parents WHERE {condition}", args).fetchone()[0],
                          "events": db.execute(f"SELECT COUNT(*) FROM oi_encounter_events WHERE {condition}", args).fetchone()[0]}
            return dict(version=VERSION, session=session, sessions=sessions, parents=parents,
                        events=list(reversed(events)), status=self.status, notice=NOTICE, counts=counts,
                        display_limits=dict(parents=100, events=200))
        except (sqlite3.Error, OSError):
            return dict(version=VERSION, session=session, sessions=[], parents=[], events=[], counts={},
                        status="Encounter storage unavailable; primary capture continues", notice=NOTICE)

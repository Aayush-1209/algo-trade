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
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from functools import wraps
from threading import RLock

from .feed import IST
from .observation_store import _time, _valid_identity
from .oi_discovery import VERSION as DISCOVERY_VERSION, digest
from .session_phases import phase_at, session_policy
from .discovery_monitor import selected_levels
from .oi_strategy_context import classify_reaction
from .oi_review import REVIEW_EVENTS, capture_review


VERSION = "oi-encounters-1"
CONFIG = dict(zone_pct=.15, approach_pct=.05, reaction_pct=.15,
              confirm_closes=2, cross_closes=2, burst_window_minutes=5,
              burst_min_pct=5, burst_min_lots=50, max_skew_seconds=30,
              outcome_tolerance_seconds=60, outcome_horizons=[5, 15, 30],
              max_levels_per_stock=6, oi_unit="underlying_units",
              validation="research_defaults_not_validated")
NOTICE = ("Prospective sampled research; thresholds are unvalidated. Rising OI does not "
          "identify writers. Cash directional outcomes are not option profits or simulated fills.")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _number(value, positive=False):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _reference_strike(value, identity):
    """Read a canonical discovery strike without changing its saved report.

    Bhavcopy/discovery retains decimal strings for stable contract identities;
    the live price state machine needs a finite numeric level. Numeric strikes
    from older synthetic inputs remain supported, but must match the identity.
    """
    if not _valid_identity(identity) or not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError("Invalid frozen discovery reference")
    encoded = identity.rsplit(":", 1)[-1]
    if isinstance(value, str) and value != encoded:
        raise ValueError("Invalid frozen discovery reference")
    try:
        decimal = Decimal(str(value))
        strike = float(decimal)
        if not _number(strike, True) or decimal != Decimal(encoded):
            raise ValueError("Invalid frozen discovery reference")
    except (InvalidOperation, OverflowError):
        raise ValueError("Invalid frozen discovery reference") from None
    return strike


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
                or not _valid_identity(identity) or not isinstance(raw.get("continuity_id"), str)
                or not raw["continuity_id"]
                or not _number(raw.get("price"), True) or not _number(raw.get("lot_size"), True)
                or source.date() > now.date() or source > now or receipt > now
                or not -5 <= (receipt-source).total_seconds() <= 60):
            return None
        if kind == "EQ":
            valid = identity == f"NSE:{raw['symbol']}:EQ"
            phase = phase_at(source, "cash", cas_eligible=True)
        elif kind in {"CE", "PE"}:
            parts = identity.split(":")
            valid = (len(parts) == 5 and parts[1] == raw["symbol"] and parts[2] == raw.get("expiry")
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
    if (a[:3] != b[:3] if len(a) >= 4 and len(b) >= 4 else a != b):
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
            elapsed = (_time(end["exchange_time"])-_time(start["exchange_time"])).total_seconds()
            if abs(elapsed-window*60) > 30:
                item["reason"] = "Source observations do not span the requested window within 30 seconds"
                result[str(window)] = item
                continue
            change = end["oi"] - start["oi"]
            item.update(available=True, baseline_oi=start["oi"], current_oi=end["oi"],
                        change=change, change_pct=100*change/start["oi"] if start["oi"] else None,
                        change_lots=change/lot, baseline_time=start["exchange_time"],
                        current_time=end["exchange_time"],
                        elapsed_seconds=elapsed,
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
            db.execute(f"""CREATE INDEX IF NOT EXISTS oi_contact_review_time
                ON oi_encounter_events(mode,session,confirmed_at) WHERE {REVIEW_EVENTS}""")
            db.execute("""CREATE INDEX IF NOT EXISTS oi_encounter_pattern_time
                ON oi_encounter_events(mode,session,confirmed_at)
                WHERE json_extract(payload,'$.strategy_match.status')='observed_match'""")
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_outcomes(mode TEXT, event_id TEXT, horizon INTEGER, payload TEXT, PRIMARY KEY(mode,event_id,horizon))")
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_anchors(mode TEXT, event_id TEXT, payload TEXT, PRIMARY KEY(mode,event_id))")
            db.execute("CREATE INDEX IF NOT EXISTS oi_encounter_parent_session ON oi_encounter_parents(mode,session)")
            db.execute("CREATE INDEX IF NOT EXISTS oi_encounter_parent_open ON oi_encounter_parents(mode,json_extract(payload,'$.closed'),session)")
            queue_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='oi_encounter_pending'").fetchone()
            db.execute("CREATE TABLE IF NOT EXISTS oi_encounter_pending(mode TEXT, event_id TEXT, session TEXT, confirmed_minute INTEGER, symbol TEXT, next_check_minute INTEGER DEFAULT 0, PRIMARY KEY(mode,event_id))")
            if "next_check_minute" not in {row[1] for row in db.execute("PRAGMA table_info(oi_encounter_pending)")}:
                db.execute("ALTER TABLE oi_encounter_pending ADD COLUMN next_check_minute INTEGER DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS oi_encounter_pending_session ON oi_encounter_pending(mode,session,confirmed_minute)")
            db.execute("CREATE INDEX IF NOT EXISTS oi_encounter_pending_due ON oi_encounter_pending(mode,session,next_check_minute,confirmed_minute)")
            if not queue_exists:
                # One-time migration of unfinished work; completed evidence stays
                # in the archive and is never scanned by the minute evaluator.
                db.execute("""INSERT INTO oi_encounter_pending(mode,event_id,session,confirmed_minute,symbol)
                    SELECT e.mode,e.id,e.session,json_extract(e.payload,'$.confirmed_minute'),e.symbol
                    FROM oi_encounter_events e WHERE json_extract(e.payload,'$.cash') IS NOT NULL
                    AND (SELECT COUNT(*) FROM oi_encounter_outcomes o WHERE o.mode=e.mode AND o.event_id=e.id)<3""")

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
                counts[parent["symbol"], parent["side"]] += 1
            added = 0
            for result in report["results"]:
                if result.get("status") not in {"eligible", "provisional"}:
                    continue
                candidates = selected_levels(result)
                # Global and nearby references retain their discovery ordering;
                # bound each stock for the complete session, including cohorts.
                for level in candidates:
                    symbol, identity = result["symbol"], level["identity"]
                    if (identity in identities or counts[symbol] >= CONFIG["max_levels_per_stock"]
                            or counts[symbol, level["side"]] >= CONFIG["max_levels_per_stock"]//2):
                        continue
                    side, lot = level["side"], level["lot_size"]
                    strike = _reference_strike(level["strike"], identity)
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
                                  side_rank=level.get("rank"),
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
                    counts[symbol, side] += 1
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
        row = db.execute("""SELECT MIN(confirmed_minute)
            FROM oi_encounter_pending WHERE mode=? AND session=?""",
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
                     oi_quality="available" if option and option.get("oi") is not None else "unavailable",
                     oi_quality_reason=None if option and option.get("oi") is not None else "Current comparable option OI unavailable; cash price evidence only",
                     observed_contact=bool(parent.get("contact_observed")),
                     confirmation_observations=copy.deepcopy(parent.get("confirmation_observations", [])),
                     cash=cash, option=option, confirmed_minute=_minute(now), config=parent["config"],
                     outcomes={str(n): dict(status="pending" if cash else "not_applicable",
                         cash_change_pct=None, directional_pct=None, mfe_pct=None, mae_pct=None,
                         sample_count=0, expected_samples=n+1, reason=None) for n in (5, 15, 30)})
        event["strategy_match"] = classify_reaction(event, parent)
        event["candidate_filter"] = copy.deepcopy(parent.get("candidate_filter"))
        db.execute("INSERT OR IGNORE INTO oi_encounter_events VALUES(?,?,?,?,?,?,?)",
                   (self.mode, identity, parent["id"], parent["session"], parent["symbol"], now.isoformat(), _json(event)))
        if cash:
            db.execute("INSERT OR IGNORE INTO oi_encounter_pending VALUES(?,?,?,?,?,?)",
                       (self.mode, identity, parent["session"], _minute(now), parent["symbol"], _minute(now)))
        return event

    def _reset(self, parent):
        parent.update(origin=0, break_direction=0, touched=False, contact_observed=False, away_count=0, near_active=False,
                      cross_count=0, burst_active=False, last_cash=None, last_option=None,
                      leg_high=None, leg_low=None, reaction_direction=0, confirmation_observations=[], cross_observations=[],
                      encounter=parent["encounter"]+1)

    @staticmethod
    def _contact(parent, cash, observed=True):
        parent.update(touched=True, contact_observed=observed, leg_high=cash["price"],
                      leg_low=cash["price"], away_count=0, reaction_direction=0,
                      confirmation_observations=[])

    @staticmethod
    def _reaction(parent, cash, previous, region, direction):
        """Two strictly moving-away outside-zone closes, from this contact leg."""
        parent["leg_high"] = max(parent.get("leg_high") or cash["price"], cash["price"])
        parent["leg_low"] = min(parent.get("leg_low") or cash["price"], cash["price"])
        if (region != direction or direction*(cash["price"]-previous["price"]) <= 1e-10):
            parent.update(away_count=0, reaction_direction=0, confirmation_observations=[])
            return False
        observations = parent.get("confirmation_observations", []) if parent.get("reaction_direction") == direction else []
        observations = (observations+[cash])[-parent["config"]["confirm_closes"]:]
        parent.update(away_count=len(observations), reaction_direction=direction,
                      confirmation_observations=observations)
        extreme = parent["leg_low"] if direction > 0 else parent["leg_high"]
        excursion = direction*100*(cash["price"]-extreme)/parent["level"]
        return len(observations) >= parent["config"]["confirm_closes"] and excursion >= parent["config"]["reaction_pct"]-1e-10

    def _interrupt(self, db, parent, now, reason):
        if parent["state"] not in {"waiting", "interrupted", "session_closed"}:
            self._event(db, parent, "interrupted", now, reason=reason)
            self._reset(parent)
            parent["state"] = "interrupted"
            parent["latest"] = dict(state="interrupted", confirmed_at=now.isoformat(), reason=reason)

    def _advance(self, db, parent, cash, option, minute, now, history):
        config = parent["config"]
        distance = 100*(cash["price"]-parent["level"])/parent["level"]
        region = 1 if distance > config["zone_pct"]+1e-10 else -1 if distance < -config["zone_pct"]-1e-10 else 0
        relation = "above" if region == 1 else "below" if region == -1 else "near"
        windows = _windows(history, parent["identity"], minute, parent["lot_size"])
        if option is None:
            windows = {key: dict(value, available=False, change=None, change_pct=None, change_lots=None,
                                reason="Current comparable option observation unavailable") for key, value in windows.items()}
        previous = parent.get("last_cash")
        # Separate evidence from the state machine. Do not turn proximity into a
        # contact, a confirmed reaction, or a second alert every minute.
        if abs(distance) > 1 + 1e-10:
            parent["near_active"] = False
        elif (not parent.get("near_active") and (parent.get("candidate_filter") or {}).get("status") == "passed"
              and (parent.get("side_rank") or 999) <= 3):
            self._event(db, parent, "near_level", now, cash, option, windows,
                        "First screened minute within 1% of this top-three OI level. Reaction unconfirmed.",
                        -1 if parent["side"] == "CE" else 1)
            parent["near_active"] = True
        state, direction, reason = None, 0, ""
        if previous is None:
            parent["origin"] = region
            state, reason = "watching", "First prospective cash minute; prior price path is unknown"
            opened = session_policy(parent["session"], "cash", cas_eligible=True)["continuous_start"]
            if parent["last_minute"] is None:
                opening_seen = minute == _minute(_time(opened)) and _time(parent["installed_at"]) <= _time(opened)
                parent["opening_relation"] = relation if opening_seen else "unavailable"
                parent["opening_reason"] = ("First regular cash-minute sample; not an auction open" if opening_seen
                                            else "Late start or missing opening minute; morning path unavailable")
                if opening_seen and region == 0:
                    self._contact(parent, cash)
                    state, reason = "opening_zone", "Observed first regular cash minute inside the frozen zone; prior approach unknown"
        else:
            old_distance = 100*(previous["price"]-parent["level"])/parent["level"]
            origin = parent["origin"]
            opening_contact = origin == 0 and parent.get("touched")
            if origin == 0 and region and not opening_contact:
                # Starting in-zone cannot establish an unobserved approach.
                parent["origin"] = region
                origin = region
            break_direction = parent["break_direction"]
            if break_direction:
                if region == 0 and parent["state"] != "retest":
                    state, direction, reason = "retest", break_direction, "Price returned to the frozen zone after an accepted break"
                    self._contact(parent, cash)
                    parent["away_count"] = parent["cross_count"] = 0
                elif parent["state"] == "retest":
                    if self._reaction(parent, cash, previous, region, region or break_direction):
                        direction = region
                        if region == break_direction:
                            state, reason = "continuation", "Two consecutive closes moved away from this retest in the accepted direction"
                        else:
                            state, reason = "rejection", "Two consecutive closes moved back through the level after this retest"
                            parent["break_direction"] = 0
                            parent["origin"] = region
                        parent["touched"] = False
                elif region == -break_direction:
                    parent["cross_count"] += 1
                    parent["cross_observations"] = (parent.get("cross_observations", [])+[cash])[-config["cross_closes"]:]
                    if parent["cross_count"] >= config["cross_closes"]:
                        state, direction, reason = "accepted_break", -break_direction, "Two closes reversed through the frozen level without an observed retest"
                        parent["confirmation_observations"] = parent["cross_observations"]
                        parent["break_direction"] = -break_direction
                        parent["cross_count"] = 0
                else:
                    parent["cross_count"] = 0
                    parent["cross_observations"] = []
            elif opening_contact:
                if self._reaction(parent, cash, previous, region, region or 1):
                    state, direction, reason = "opening_reaction", region, "Two closes moved away from an observed opening-zone contact"
                    parent["origin"] = region
                    parent["touched"] = False
            else:
                crossing = bool(origin and region == -origin)
                parent["cross_count"] = parent["cross_count"]+1 if crossing else 0
                parent["cross_observations"] = (parent.get("cross_observations", [])+[cash])[-config["cross_closes"]:] if crossing else []
                if parent["cross_count"] >= config["cross_closes"]:
                    state, direction, reason = "accepted_break", -origin, "Two consecutive closes accepted beyond the frozen zone"
                    parent["confirmation_observations"] = parent["cross_observations"]
                    parent["break_direction"] = -origin
                    parent["cross_count"] = parent["away_count"] = 0
                elif crossing and parent["cross_count"] == 1:
                    if not parent["touched"]:
                        self._contact(parent, cash, observed=False)
                    state, direction, reason = "overshoot", -origin, ("One sampled close crossed the zone; acceptance unconfirmed" if parent.get("contact_observed")
                        else "Sampled crossing without observed zone contact; acceptance unconfirmed")
                    parent["leg_high"] = max(parent.get("leg_high") or cash["price"], cash["price"])
                    parent["leg_low"] = min(parent.get("leg_low") or cash["price"], cash["price"])
                    parent["away_count"] = 0
                elif region == 0 and origin and not parent["touched"] and (parent["state"] == "approaching"
                        or abs(old_distance)-abs(distance) >= config["approach_pct"]-1e-10):
                    state, direction, reason = "touch", -origin, "Observed approach entered the frozen zone"
                    self._contact(parent, cash)
                elif parent["touched"]:
                    if region == 0:
                        parent["contact_observed"] = True
                    if self._reaction(parent, cash, previous, region, origin):
                        state, direction, reason = "rejection", origin, "Two consecutive closes moved away from the current contact leg"
                        parent["touched"] = False
                        parent["away_count"] = 0
                elif origin and region == origin and abs(old_distance)-abs(distance) >= config["approach_pct"]-1e-10:
                    state, direction, reason = "approaching", -origin, "Cash moved at least 0.05 percentage points toward the frozen level"
        if state and (state != parent["state"] or state == "accepted_break"):
            self._event(db, parent, state, now, cash, option, windows, reason, direction)
            parent["state"] = state
        burst = windows["5"]
        active = bool(burst["available"] and burst["change_pct"] is not None
                      and burst["change_pct"] >= config["burst_min_pct"]
                      and burst["change_lots"] >= config["burst_min_lots"])
        if active and not parent["burst_active"]:
            self._event(db, parent, "oi_burst", now, cash, option, windows,
                        "Cumulative five-minute OI rose at least 5% and 50 lots; participant intent is unknown")
        parent.update(burst_active=active, last_cash=cash, last_option=option or parent.get("last_option"), last_minute=minute,
                      run_id=self.run_id, latest=dict(state=parent["state"], confirmed_at=now.isoformat(),
                      source_time=cash["exchange_time"], price=cash["price"], oi=option.get("oi") if option else None,
                      relation=relation, distance_pct=distance, oi_windows=windows,
                      oi_quality="available" if option and option.get("oi") is not None else "unavailable"))

    def _outcomes(self, db, now, minute, history, session):
        if not db.execute("SELECT 1 FROM oi_encounter_pending WHERE mode=? AND session=? LIMIT 1", (self.mode, session)).fetchone():
            return
        policy = session_policy(session, "cash", cas_eligible=True)
        close = _time(policy["continuous_end"])
        # Session closure finalizes even horizons scheduled beyond the close.
        due_minute = max(minute, _minute(close)+max(CONFIG["outcome_horizons"])+2) if now >= close else minute
        events = db.execute("""SELECT e.id,e.payload FROM oi_encounter_pending p
            JOIN oi_encounter_events e ON e.mode=p.mode AND e.id=p.event_id
            WHERE p.mode=? AND p.session=? AND p.next_check_minute<=?
            ORDER BY p.next_check_minute,p.confirmed_minute,e.rowid LIMIT 500""",
                            (self.mode, session, due_minute)).fetchall()
        for event_id, payload in events:
            event = json.loads(payload)
            if not event["cash"]:
                continue
            sign = 1 if event["direction"] == "bullish" else -1 if event["direction"] == "bearish" else None
            confirmed = _time(event["confirmed_at"])
            cash_history = history.get(event["cash"]["identity"], {})
            tolerance = timedelta(seconds=event["config"].get("outcome_tolerance_seconds", 60))
            saved_anchor = db.execute("SELECT payload FROM oi_encounter_anchors WHERE mode=? AND event_id=?",
                                      (self.mode, event_id)).fetchone()
            anchor = json.loads(saved_anchor[0]) if saved_anchor else None
            if not saved_anchor:
                candidates = [row for _, row in sorted(cash_history.items())
                    if _time(row["exchange_time"]) > confirmed and confirmed < _time(row["received_at"]) <= confirmed+tolerance
                    and _same(event["cash"], row)]
                if candidates:
                    anchor = candidates[0]
                    db.execute("INSERT INTO oi_encounter_anchors VALUES(?,?,?)", (self.mode, event_id, _json(anchor)))
                elif _minute(now) <= _minute(confirmed+tolerance) and now < close:
                    db.execute("UPDATE oi_encounter_pending SET next_check_minute=? WHERE mode=? AND event_id=?",
                               (minute+1, self.mode, event_id))
                    continue
            finished = {row[0] for row in db.execute("SELECT horizon FROM oi_encounter_outcomes WHERE mode=? AND event_id=?", (self.mode, event_id))}
            for horizon in (5, 15, 30):
                if horizon in finished:
                    continue
                result = dict(status="missing_anchor", cash_change_pct=None, directional_pct=None,
                              mfe_pct=None, mae_pct=None, upward_excursion_pct=None, downward_excursion_pct=None,
                              sample_count=0, expected_samples=None, anchor_time=None, anchor_received_at=None,
                              anchor_price=None, endpoint_time=None, endpoint_received_at=None,
                              target_time=None, actual_elapsed_seconds=None, endpoint_delay_seconds=None,
                              completed_at=now.isoformat(), reason="No comparable post-alert cash sample received within 60 seconds")
                if anchor:
                    available = _time(anchor["received_at"])
                    target = available+timedelta(minutes=horizon)
                    # Evaluate only after the endpoint's complete source minute,
                    # or after the entire tolerance minute has been observed.
                    endpoints = [row for _, row in sorted(cash_history.items())
                        if _time(row["exchange_time"]) >= target and target <= _time(row["received_at"]) <= target+tolerance]
                    endpoint = endpoints[0] if endpoints else None
                    if endpoint is None and _minute(now) <= _minute(target+tolerance) and now < close:
                        continue
                    end_minute = endpoint["minute"] if endpoint else min(_minute(target+tolerance), _minute(close)-1)
                    rows = [cash_history.get(m) for m in range(anchor["minute"], end_minute+1)]
                    # The persisted anchor is immutable even if its source-minute
                    # archive row was later replaced by a newer observation.
                    if rows:
                        rows[0] = anchor
                    valid = [row for row in rows if row and _same(anchor, row)
                             and _time(row["exchange_time"]) >= _time(anchor["exchange_time"])]
                    interrupted = any(row and not _same(anchor, row) for row in rows)
                    endpoint_valid = bool(endpoint and _same(anchor, endpoint) and not interrupted)
                    raw = [100*(row["price"]/anchor["price"]-1) for row in valid]
                    signed = [sign*value for value in raw] if sign is not None else []
                    complete = bool(rows) and len(valid) == len(rows)
                    status = ("phase_boundary" if target >= close else "interrupted" if interrupted
                              else "available" if endpoint_valid and complete else "partial" if endpoint_valid else "unavailable")
                    cash_change = 100*(endpoint["price"]/anchor["price"]-1) if endpoint_valid else None
                    result.update(status=status, cash_change_pct=cash_change,
                                  directional_pct=sign*cash_change if sign is not None and cash_change is not None else None,
                                  mfe_pct=max([0]+signed) if signed else None, mae_pct=min([0]+signed) if signed else None,
                                  upward_excursion_pct=max([0]+raw) if raw else None,
                                  downward_excursion_pct=min([0]+raw) if raw else None,
                                  sample_count=len(valid), expected_samples=len(rows),
                                  anchor_time=anchor["exchange_time"], anchor_received_at=anchor["received_at"], anchor_price=anchor["price"],
                                  anchor_delay_seconds=(available-confirmed).total_seconds(),
                                  endpoint_time=endpoint["exchange_time"] if endpoint_valid else None,
                                  endpoint_received_at=endpoint["received_at"] if endpoint_valid else None,
                                  target_time=target.isoformat(),
                                  actual_elapsed_seconds=(_time(endpoint["received_at"])-available).total_seconds() if endpoint_valid else None,
                                  endpoint_delay_seconds=(_time(endpoint["received_at"])-target).total_seconds() if endpoint_valid else None,
                                  reason=None if status == "available" else "Missing endpoint/minutes, changed cash continuity, or regular cash phase boundary")
                if result["status"] == "available":
                    try:
                        capture_review(event, result, valid, self.observations)
                    except (sqlite3.Error, KeyError, ValueError, TypeError, OverflowError):
                        # An optional quote lookup must never roll back the cash outcome.
                        result.setdefault("review", {})["paper"] = {"status": "quote_lookup_failed"}
                db.execute("INSERT INTO oi_encounter_outcomes VALUES(?,?,?,?)", (self.mode, event_id, horizon, _json(result)))
                finished.add(horizon)
            if len(finished) == 3:
                db.execute("DELETE FROM oi_encounter_pending WHERE mode=? AND event_id=?", (self.mode, event_id))
            elif anchor:
                next_check = min(_minute(_time(anchor["received_at"])+timedelta(minutes=n)) for n in (5, 15, 30) if n not in finished)
                db.execute("UPDATE oi_encounter_pending SET next_check_minute=? WHERE mode=? AND event_id=?",
                           (max(minute+1, next_check), self.mode, event_id))

    @_serialized
    def evaluate(self, now=None, *, candidate_filters=None):
        now = _time(now) if now is not None else datetime.now(IST)
        session, minute = now.date().isoformat(), _minute(now)-1
        if self._evaluated_minute == minute:
            return self.report(session)
        try:
            with self.connection() as db:
                current = [json.loads(row[0]) for row in db.execute(
                    "SELECT payload FROM oi_encounter_parents WHERE mode=? AND session=? ORDER BY id", (self.mode, session))]
                overdue = [json.loads(row[0]) for row in db.execute(
                    """SELECT payload FROM oi_encounter_parents WHERE mode=?
                    AND json_extract(payload,'$.closed')=0 AND session<? ORDER BY session,id LIMIT 200""", (self.mode, session))]
                parents = current + overdue
                for parent in current:
                    if candidate_filters is not None:
                        parent["candidate_filter"] = copy.deepcopy(candidate_filters.get(parent["symbol"]))
                # A same-day restart can resume parents installed before rank
                # capture was introduced. Resolve them from the original report only.
                if any("side_rank" not in p for p in current):
                    ranks = {(rid, level["identity"]): level.get("rank")
                             for rid, payload in db.execute(
                                 "SELECT id,payload FROM oi_encounter_reports WHERE mode=? AND session=?",
                                 (self.mode, session))
                             for candidate in json.loads(payload)["results"]
                             for level in candidate.get("levels", [])}
                    for parent in current:
                        parent.setdefault("side_rank", ranks.get((parent["report_id"], parent["identity"])))
                cash_start = self._pending_start(db, session, minute-15)
                history = self._history(now, cash_start, minute, session,
                                        [f"NSE:{p['symbol']}:EQ" for p in current])
                history.update(self._history(now, minute-15, minute, session,
                                             [p["identity"] for p in current]))
                for parent in parents:
                    if parent["closed"]:
                        continue
                    policy = session_policy(parent["session"], "cash", cas_eligible=True)
                    close = _time(policy["continuous_end"])
                    if now >= close and (minute >= _minute(close) or parent["last_minute"] == minute):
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
                    elif option is not None and not _paired(cash, option, parent["lot_size"], parent["config"]["max_skew_seconds"]):
                        self._interrupt(db, parent, now, "Current matched option minute, lot continuity, connection or bounded skew unavailable")
                    else:
                        previous = parent.get("last_cash")
                        if previous and (parent["run_id"] != self.run_id or minute != parent["last_minute"]+1
                                         or not _same(previous, cash)
                                         or (parent.get("last_option") is not None and option is not None
                                             and not _same(parent["last_option"], option))):
                            self._interrupt(db, parent, now, "Capture restarted, missing minute, or changed continuity/scope/lots")
                        self._advance(db, parent, cash, option, minute, now, history)
                    if now >= close:
                        self._event(db, parent, "session_closed", now, reason="Regular cash session ended; parent and all encounters retained")
                        parent.update(closed=True, state="session_closed")
                    self._save_parent(db, parent)
                self._outcomes(db, now, minute, history, session)
                old_sessions = [row[0] for row in db.execute("""SELECT DISTINCT session FROM oi_encounter_pending
                    WHERE mode=? AND session<? ORDER BY session LIMIT 1""", (self.mode, session))]
                for old_session in old_sessions:
                    old_start = self._pending_start(db, old_session, minute)
                    if old_start == minute:
                        continue
                    old_close = _time(session_policy(old_session, "cash", cas_eligible=True)["continuous_end"])
                    old_symbols = [row[0] for row in db.execute("SELECT DISTINCT symbol FROM oi_encounter_pending WHERE mode=? AND session=?", (self.mode, old_session))]
                    old_history = self._history(now, old_start, _minute(old_close)-1, old_session,
                        [f"NSE:{symbol}:EQ" for symbol in old_symbols])
                    self._outcomes(db, now, minute, old_history, old_session)
            self.status = "Prospective research · waiting for each current completed cash minute"
            self._evaluated_minute = minute
        except (sqlite3.Error, OSError):
            # Optional research must never stop the primary live recorder. The
            # transaction rolls back all state and evidence together.
            self.status = "Encounter storage unavailable; primary capture continues"
        return self.report(session)

    @_serialized
    def report(self, session=None, symbol=None, *, offset=0, limit=200, pattern_only=False):
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 100000:
            raise ValueError("Event offset must be an integer between zero and 100000")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Event limit must be an integer between one and 200")
        if not isinstance(pattern_only, bool):
            raise ValueError("Pattern filter must be a boolean")
        try:
            with self.connection() as db:
                sessions = [row[0] for row in db.execute("SELECT DISTINCT session FROM oi_encounter_reports WHERE mode=? ORDER BY session DESC", (self.mode,))]
                session = date.fromisoformat(session).isoformat() if session else (sessions[0] if sessions else None)
                condition, args = "mode=? AND session=?", [self.mode, session]
                if symbol is not None:
                    condition += " AND symbol=?"
                    args.append(symbol)
                parents = [json.loads(row[0]) for row in db.execute(
                    f"SELECT payload FROM oi_encounter_parents WHERE {condition} ORDER BY symbol,id", args)]
                event_condition = condition
                if pattern_only:
                    event_condition += " AND json_extract(payload,'$.strategy_match.status')='observed_match'"
                events = [json.loads(row[0]) for row in db.execute(
                    f"SELECT payload FROM oi_encounter_events WHERE {event_condition} ORDER BY confirmed_at DESC,rowid DESC LIMIT ? OFFSET ?", [*args, limit, offset])]
                for event in events:
                    for horizon, payload in db.execute("SELECT horizon,payload FROM oi_encounter_outcomes WHERE mode=? AND event_id=?", (self.mode, event["id"])):
                        event["outcomes"][str(horizon)] = json.loads(payload)
                counts = {"parents": db.execute(f"SELECT COUNT(*) FROM oi_encounter_parents WHERE {condition}", args).fetchone()[0],
                          "events": db.execute(f"SELECT COUNT(*) FROM oi_encounter_events WHERE {event_condition}", args).fetchone()[0]}
                total_event_count = (db.execute(f"SELECT COUNT(*) FROM oi_encounter_events WHERE {condition}", args).fetchone()[0]
                                     if pattern_only else counts["events"])
            return dict(version=VERSION, session=session, sessions=sessions, parents=parents,
                        events=list(reversed(events)), status=self.status, notice=NOTICE, counts=counts,
                        display_limits=dict(parents=None, events=limit), offset=offset, limit=limit,
                        event_count=counts["events"], total_event_count=total_event_count,
                        pattern_only=pattern_only, parent_count=counts["parents"],
                        has_more=offset+len(events)<counts["events"], total_pages=(counts["events"]+limit-1)//limit)
        except (sqlite3.Error, OSError):
            return dict(version=VERSION, session=session, sessions=[], parents=[], events=[], counts={},
                        status="Encounter storage unavailable; primary capture continues", notice=NOTICE)

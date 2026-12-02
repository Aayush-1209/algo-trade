"""Append-only, mode-isolated manual paper decisions. This module never sends orders."""

import json
import math
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .feed import IST


class JournalConflict(ValueError):
    pass


class JournalNotFound(LookupError):
    pass


def _text(value, field, required=False, limit=2000):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Check {field}.")
    return value.strip()


def _number(value, field, zero=False, integer=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or value < 0 or (not zero and value == 0) or (integer and int(value) != value)):
        raise ValueError(f"Check {field}.")
    if value > 1e9:
        raise ValueError(f"{field} is too large.")
    return int(value) if integer else float(value)


def _contract(value, symbol):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 100:
        raise ValueError("Check the exact option contract.")
    parts = value.split(":")
    if len(parts) != 5 or parts[0] != "NFO" or parts[1] != symbol or parts[3] not in {"CE", "PE"}:
        raise ValueError("Use NFO:STOCK:YYYY-MM-DD:CE or PE:STRIKE for the same stock.")
    expiry = date.fromisoformat(parts[2]).isoformat()
    try:
        strike = Decimal(parts[4])
    except InvalidOperation:
        raise ValueError("Check the option strike.") from None
    if not strike.is_finite() or strike <= 0 or strike > Decimal("1000000000"):
        raise ValueError("Check the option strike.")
    return f"NFO:{symbol}:{expiry}:{parts[3]}:{strike.normalize():f}"


def validate_plan(value):
    required = {"symbol", "setup", "bias", "quantity", "trigger", "invalidation", "target"}
    optional = {"side", "record_type", "contract", "level", "planned_entry", "target_session", "gap_plan", "notes", "source_run_id", "source_event_id"}
    if not isinstance(value, dict) or required - value.keys() or value.keys() - required - optional:
        raise ValueError("Supply stock, setup, bias, quantity, trigger, invalidation and exit plan.")
    plan = dict(value)
    symbol = plan["symbol"]
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", symbol):
        raise ValueError("Use an exchange stock symbol.")
    if not isinstance(plan["setup"], str) or plan["setup"] not in {"call_resistance_rejection", "put_support_bounce", "other"}:
        raise ValueError("Choose a supported research setup.")
    if not isinstance(plan["bias"], str) or plan["bias"] not in {"bullish", "bearish"}:
        raise ValueError("Choose bullish or bearish.")
    plan.setdefault("side", "buy")
    plan.setdefault("record_type", "prospective")
    if (not isinstance(plan["side"], str) or not isinstance(plan["record_type"], str)
            or plan["side"] not in {"buy", "sell"} or plan["record_type"] not in {"prospective", "retrospective"}):
        raise ValueError("Check side and record type.")
    plan["quantity"] = _number(plan["quantity"], "quantity in units", integer=True)
    for field in ("trigger", "invalidation", "target"):
        plan[field] = _text(plan[field], field, required=True)
    for field in ("gap_plan", "notes"):
        if field in plan:
            plan[field] = _text(plan[field], field)
    for field in ("level", "planned_entry"):
        if field in plan and plan[field] is not None:
            plan[field] = _number(plan[field], field)
    plan["contract"] = _contract(plan.get("contract"), symbol)
    if plan.get("target_session"):
        if not isinstance(plan["target_session"], str):
            raise ValueError("Check the target session date.")
        date.fromisoformat(plan["target_session"])
    if plan.get("source_run_id") and not re.fullmatch(r"[a-f0-9]{64}", str(plan["source_run_id"])):
        raise ValueError("Check the saved scan identity.")
    if "source_event_id" in plan:
        if not isinstance(plan["source_event_id"], str) or not re.fullmatch(r"[a-f0-9]{64}", plan["source_event_id"]):
            raise ValueError("Choose a saved discovery event.")
    return plan


def _json(value):
    try:
        result = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError):
        raise ValueError("Evidence must contain valid finite JSON values.") from None
    if len(result.encode()) > 16384:
        raise ValueError("Decision evidence is too large.")
    return result


def _now(now):
    now = now or datetime.now(IST)
    if now.utcoffset() is None:
        raise ValueError("An aware timestamp is required.")
    return now.astimezone(IST).isoformat()


class JournalStore:
    def __init__(self, path, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown workspace mode.")
        self.path, self.mode = Path(path), mode
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS paper_decisions (
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL, created_at TEXT NOT NULL,
                    original_plan TEXT NOT NULL, evidence TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS paper_decision_events (
                    decision_id TEXT NOT NULL, revision INTEGER NOT NULL, at TEXT NOT NULL,
                    kind TEXT NOT NULL, details TEXT NOT NULL, evidence TEXT NOT NULL,
                    PRIMARY KEY(decision_id, revision));
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def create(self, plan, evidence=None, now=None):
        plan, at = validate_plan(plan), _now(now)
        if plan.get("source_event_id"):
            if not isinstance(evidence, dict):
                raise ValueError("A linked plan requires verified discovery evidence.")
            discovery = (evidence or {}).get("discovery")
            if (not isinstance(discovery, dict) or discovery.get("id") != plan["source_event_id"]
                    or discovery.get("symbol") != plan["symbol"] or discovery.get("mode") != self.mode):
                raise ValueError("A linked plan requires verified discovery evidence for the same stock and workspace.")
            for key in ("as_of", "confirmed_at"):
                try:
                    stamp = datetime.fromisoformat(discovery[key])
                    if stamp.utcoffset() is None or stamp > datetime.fromisoformat(at):
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise ValueError("Discovery evidence must have been available before this plan was saved.") from None
        identity = uuid.uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO paper_decisions VALUES(?,?,?,?,?)",
                       (identity, self.mode, at, _json(plan), _json(evidence)))
            return self._get(db, identity)

    def _get(self, db, identity):
        record = db.execute("SELECT * FROM paper_decisions WHERE id=? AND mode=?", (identity, self.mode)).fetchone()
        if record is None:
            raise JournalNotFound("Paper decision not found.")
        original = json.loads(record["original_plan"])
        plan = dict(original)
        result = dict(id=identity, mode=self.mode, created_at=record["created_at"], revision=0,
                      original_plan=original, current_plan=plan, record_type=plan["record_type"],
                      evidence=json.loads(record["evidence"]), state="planned", events=[],
                      entry=None, exit=None, plan_at_entry=None, pnl=None)
        for row in db.execute("SELECT * FROM paper_decision_events WHERE decision_id=? ORDER BY revision", (identity,)):
            event = {key: row[key] for key in ("revision", "at", "kind")}
            event.update(details=json.loads(row["details"]), evidence=json.loads(row["evidence"]))
            result["events"].append(event)
            result["revision"] = row["revision"]
            details = event["details"]
            if event["kind"] == "amend":
                plan.update(details["changes"])
            elif event["kind"] == "entry":
                if details.get("contract"):
                    plan["contract"] = details["contract"]
                result.update(entry=event, state="open", plan_at_entry=dict(plan))
            elif event["kind"] == "exit":
                result.update(exit=event, state="closed")
                entry = result["entry"]["details"]
                frozen = result["plan_at_entry"]
                gross = (details["price"] - entry["price"]) * frozen["quantity"] * (1 if frozen["side"] == "buy" else -1)
                costs = entry["costs"] + details["costs"]
                result["pnl"] = {"gross": round(gross, 8), "costs": costs, "net": round(gross-costs, 8)}
            elif event["kind"] == "cancel":
                result["state"] = "cancelled"
        return result

    def get(self, identity):
        with self.connection() as db:
            return self._get(db, identity)

    def list(self, limit=50):
        with self.connection() as db:
            ids = db.execute("SELECT id FROM paper_decisions WHERE mode=? ORDER BY created_at DESC,id DESC LIMIT ?",
                             (self.mode, max(1, min(int(limit), 500)))).fetchall()
            return [self._get(db, row["id"]) for row in ids]

    def append(self, identity, kind, details, expected_revision, evidence=None, now=None):
        if not isinstance(details, dict) or kind not in {"amend", "entry", "exit", "cancel", "note"}:
            raise ValueError("Check the decision event.")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("Check the decision revision.")
        at = _now(now)
        details = dict(details)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._get(db, identity)
            if current["revision"] != expected_revision:
                raise JournalConflict("This decision changed. Refresh it before saving again.")
            if current["original_plan"].get("source_event_id"):
                if evidence is not None and not isinstance(evidence, dict):
                    raise ValueError("Decision evidence must be an object.")
                evidence = dict(evidence or {}, discovery=current["evidence"]["discovery"])
            latest_at = current["events"][-1]["at"] if current["events"] else current["created_at"]
            if at < latest_at:
                raise JournalConflict("The clock precedes the last saved event. Check the system time.")
            state, plan = current["state"], current["current_plan"]
            if kind == "amend":
                if state not in {"planned", "open"}:
                    raise JournalConflict("A completed decision cannot be amended; add a note.")
                if set(details) != {"changes", "reason"} or not isinstance(details["changes"], dict):
                    raise ValueError("Supply changes and a reason.")
                changes = details["changes"]
                protected = {"record_type", "source_run_id", "source_event_id", "symbol"}
                if state == "open":
                    protected |= {"contract", "side", "quantity", "target_session"}
                if changes.keys() & protected:
                    raise ValueError("The original identity, classification or open position cannot change.")
                revised = validate_plan(dict(plan, **changes))
                details = {"changes": {key: revised[key] for key in changes},
                           "reason": _text(details["reason"], "amendment reason", required=True)}
            elif kind in {"entry", "exit"}:
                expected_state = "planned" if kind == "entry" else "open"
                if state != expected_state:
                    raise JournalConflict(f"A paper {kind} requires a {expected_state} decision.")
                allowed = {"price", "costs", "note"} | ({"contract"} if kind == "entry" else {"adherence"})
                if details.keys() - allowed or "price" not in details:
                    raise ValueError("Check paper price, total costs and notes.")
                details["price"] = _number(details["price"], "paper price", zero=kind == "exit")
                details["costs"] = _number(details.get("costs", 0), "costs", zero=True)
                details["note"] = _text(details.get("note", ""), "note")
                details["fill_basis"] = "manual_paper_assumption"
                if kind == "entry":
                    contract = _contract(details.get("contract") or plan.get("contract"), plan["symbol"])
                    if not contract:
                        raise ValueError("Choose the exact option contract before paper entry.")
                    if plan.get("contract") and plan["contract"] != contract:
                        raise ValueError("Amend the planned contract first.")
                    if plan["record_type"] == "prospective" and contract.split(":")[2] < at[:10]:
                        raise ValueError("A prospective paper entry cannot use an expired contract.")
                    if plan["record_type"] == "prospective" and plan.get("target_session") and plan["target_session"] != at[:10]:
                        raise ValueError("Prospective entry must be on the plan's target date. Amend the date or create a retrospective record.")
                    details["contract"] = contract
                else:
                    details.setdefault("adherence", "unspecified")
                    if not isinstance(details["adherence"], str) or details["adherence"] not in {"followed", "deviated", "unspecified"}:
                        raise ValueError("Choose an adherence assessment.")
            else:
                if kind == "cancel" and state != "planned":
                    raise JournalConflict("Only an unentered plan can be cancelled.")
                if set(details) != {"note"}:
                    raise ValueError("Supply a note.")
                details["note"] = _text(details["note"], "note", required=True)
            db.execute("INSERT INTO paper_decision_events VALUES(?,?,?,?,?,?)",
                       (identity, expected_revision+1, at, kind, _json(details), _json(evidence)))
            return self._get(db, identity)

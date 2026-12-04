"""Offline, immutable OI discovery independent of momentum ranking.

No broker calls, watchlist mutations or invented completeness. Unreviewed
imports produce provisional diagnostics, never verified eligibility.
"""
import hashlib
import json
import math
import re
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean

from .feed import IST
from .screening import canonical
from .session_phases import session_policy
from .sessions import previous_sessions

LEGACY_VERSION = "oi-discovery-1"
VERSION = "oi-discovery-2"
ASSESSMENT_VERSION = "oi-source-assessment-1"


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def aware(value):
    value = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if value.utcoffset() is None:
        raise ValueError("A timezone-aware cutoff is required")
    return value.astimezone(IST)


def numeric(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value if value > 0 or (value == 0 and not positive) else None


@dataclass(frozen=True)
class DiscoveryConfig:
    min_combined_oi: int = 1_000_000
    min_cash_turnover: int = 100_000_000
    history_sessions: int = 20
    global_levels: int = 3
    nearby_each_side: int = 2
    local_min_lots: int = 50
    local_min_share: float = .05

    def __post_init__(self):
        for name in ("min_combined_oi", "min_cash_turnover", "history_sessions", "global_levels",
                     "nearby_each_side", "local_min_lots"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError("Discovery settings must be positive integers")
        if not 1 <= self.history_sessions <= 60 or not 0 < self.local_min_share <= 1:
            raise ValueError("Unsupported discovery history/share")


def input_refs(imports):
    return [{key: row.get(key) for key in ("import_id", "session", "imported_at", "content_hash",
                                         "cash_sha256", "fo_sha256")} for row in sorted(imports, key=lambda r: r["session"])]


def dataset_hash(imports):
    return digest(input_refs(imports))


def validate_assessment(assessment, imports, cutoff):
    if assessment is None:
        return None
    if (not isinstance(assessment, dict) or assessment.get("version") != ASSESSMENT_VERSION
            or assessment.get("dataset_hash") != dataset_hash(imports)
            or not isinstance(assessment.get("reference"), str) or not assessment["reference"].strip()):
        raise ValueError("Source assessment must reference this exact dataset and its evidence")
    if not isinstance(assessment.get("known_at"), str):
        raise ValueError("Source assessment needs an aware known_at timestamp")
    if aware(assessment["known_at"]) > cutoff:
        raise ValueError("Source assessment was not available at the cutoff")
    if assessment.get("oi_unit") not in {"underlying_units", "contracts", "unknown"}:
        raise ValueError("Unsupported assessed OI unit")
    if assessment.get("cash_turnover_unit") not in {"INR", "unknown"}:
        raise ValueError("Unsupported assessed cash-turnover unit")
    inventory = assessment.get("expiry_inventory", {})
    if not isinstance(inventory, dict):
        raise ValueError("Expected an explicit expiry inventory")
    for key, ids in inventory.items():
        if (not isinstance(key, str) or not isinstance(ids, list) or not ids
                or any(not isinstance(x, str) for x in ids) or len(set(ids)) != len(ids)):
            raise ValueError("Expiry inventory must contain unique contract identities")
    return assessment


def level_inventory(options, price, oi_unit, config, *, allow_local_references=True):
    """Keep every positive level, including distant and opposite-side levels."""
    levels = []
    for side in ("CE", "PE"):
        rows = [row for row in options if row["kind"] == side and numeric(row.get("oi"), positive=True) is not None]
        def normalized(row):
            return row["oi"] * row["lot_size"] if oi_unit == "contracts" else row["oi"]
        rows.sort(key=lambda row: (-normalized(row), float(row["strike"]), row["identity"]))
        denominator = sum(normalized(row) for row in rows)
        side_levels = []
        for rank, row in enumerate(rows, 1):
            value = normalized(row)
            known_units = oi_unit in {"contracts", "underlying_units"}
            share = value / denominator if denominator else None
            level = dict(identity=row["identity"], symbol=row["symbol"], expiry=row["expiry"], side=side,
                         strike=row["strike"], lot_size=row["lot_size"], raw_oi=row["oi"],
                         normalized_oi=value if known_units else None,
                         oi_lots=value / row["lot_size"] if known_units else None,
                         rank=rank, observed_side_share=share, share_scope="observed_expiry_rows",
                         distance_pct=100*(price-float(row["strike"]))/float(row["strike"]) if price else None,
                         reference_reasons=["global_top_oi"] if rank <= config.global_levels else [])
            side_levels.append(level)
        if price and allow_local_references:
            for relation in ("above", "below"):
                near = [r for r in side_levels if r["oi_lots"] is not None
                        and r["oi_lots"] >= config.local_min_lots and r["observed_side_share"] >= config.local_min_share
                        and (float(r["strike"]) >= price if relation == "above" else float(r["strike"]) < price)]
                near.sort(key=lambda r: (abs(float(r["strike"])-price), float(r["strike"])))
                for item in near[:config.nearby_each_side]:
                    item["reference_reasons"].append("nearby_"+relation)
        levels.extend(side_levels)
    return levels


# Frozen v1 calculations remain available for immutable saved-run replay.
def _build_v1(imports, target_session, as_of, *, config=None, assessment=None):
    config = config or DiscoveryConfig()
    cutoff = aware(as_of)
    required = previous_sessions(target_session, config.history_sessions)
    if len(required) != config.history_sessions:
        raise ValueError("Configured calendar cannot supply the required history")
    if any(row["session"] not in required or aware(row["imported_at"]) > cutoff for row in imports):
        raise ValueError("Inputs include an out-of-window or not-yet-known revision")
    if len({r["session"] for r in imports}) != len(imports):
        raise ValueError("Choose one immutable revision for each source date")
    by_date = {row["session"]: row for row in imports}
    if required[-1] not in by_date:
        raise ValueError("The immediately preceding session's import is required")
    assessment = validate_assessment(assessment, imports, cutoff)
    oi_unit = (assessment or {}).get("oi_unit", "unknown")
    cash_unit = (assessment or {}).get("cash_turnover_unit", "unknown")
    inventories = (assessment or {}).get("expiry_inventory", {})
    source = by_date[required[-1]]
    options_by_symbol = defaultdict(list)
    identities = set()
    for row in source["derivatives"]:
        if row.get("kind") not in {"CE", "PE"} or row["expiry"] < target_session:
            continue
        if row["identity"] in identities:
            raise ValueError("Duplicate option identity in discovery inputs")
        identities.add(row["identity"])
        if (numeric(row.get("lot_size"), positive=True) is None or row["lot_size"] != int(row["lot_size"])
                or numeric(float(row["strike"]), positive=True) is None):
            raise ValueError("Invalid option strike/lot specification")
        options_by_symbol[row["symbol"]].append(row)
    cash_maps = {}
    for day, imported in by_date.items():
        cash_maps[day] = {}
        for row in imported["cash"]:
            if row["symbol"] in cash_maps[day]:
                raise ValueError("Duplicate cash symbol in discovery inputs")
            cash_maps[day][row["symbol"]] = row
    results = []
    for symbol, all_options in sorted(options_by_symbol.items()):
        expiry = min(row["expiry"] for row in all_options)
        options = [row for row in all_options if row["expiry"] == expiry]
        expected = inventories.get(symbol+":"+expiry)
        actual = {row["identity"] for row in options}
        missing = sorted(set(expected or []) - actual)
        unexpected = sorted(actual - set(expected or [])) if expected is not None else []
        complete = expected is not None and not missing and not unexpected
        lots = {row["lot_size"] for row in options}
        missing_oi = [row["identity"] for row in options if numeric(row.get("oi")) is None]
        raw_call = sum(row["oi"] for row in options if row["kind"] == "CE" and numeric(row.get("oi")) is not None)
        raw_put = sum(row["oi"] for row in options if row["kind"] == "PE" and numeric(row.get("oi")) is not None)
        units_valid = oi_unit in {"underlying_units", "contracts"} and len(lots) == 1
        normalized = {side: sum(row["oi"]*(row["lot_size"] if oi_unit == "contracts" else 1)
                               for row in options if row["kind"] == side and numeric(row.get("oi")) is not None)
                      for side in ("CE", "PE")} if units_valid else None
        total = sum(normalized.values()) if normalized and not missing_oi else None
        values = [numeric(cash_maps.get(day, {}).get(symbol, {}).get("turnover")) for day in required]
        price = numeric(cash_maps.get(required[-1], {}).get(symbol, {}).get("close"), positive=True)
        cash_mean = mean(values) if all(v is not None for v in values) else None
        exclusions, issues = [], []
        if cash_mean is None:
            issues.append("insufficient_cash_history")
        elif cash_unit == "INR" and cash_mean < config.min_cash_turnover:
            exclusions.append("cash_turnover_below_minimum")
        if cash_unit != "INR": issues.append("cash_turnover_unit_unverified")
        if not units_valid: issues.append("oi_unit_or_lot_unverified")
        if missing_oi: issues.append("missing_oi_values")
        if not complete: issues.append("expiry_inventory_unverified_or_incomplete")
        if price is None: issues.append("cash_close_unavailable")
        if total is not None and total <= config.min_combined_oi:
            # With missing contracts this is not evidence that the complete
            # expiry is below the threshold.
            (exclusions if complete else issues).append("observed_oi_not_above_threshold")
        status = "excluded" if exclusions else "provisional" if issues else "eligible"
        levels = level_inventory(options, price, oi_unit if len(lots) == 1 else "unknown", config)
        results.append(dict(symbol=symbol, company=cash_maps.get(required[-1], {}).get(symbol, {}).get("name",symbol),
                            expiry=expiry, status=status, exclusions=exclusions, issues=issues,
                            previous_close=price, observed_call_oi_raw=raw_call, observed_put_oi_raw=raw_put,
                            observed_combined_oi_units=total, total_expiry_oi_units=total if complete else None,
                            threshold_pass=total > config.min_combined_oi if total is not None and complete else None,
                            oi_unit=oi_unit, cash_turnover_unit=cash_unit, mean_cash_turnover_raw=cash_mean,
                            mean_cash_turnover_inr=cash_mean if cash_unit == "INR" else None,
                            history_count=sum(v is not None for v in values), expected_history=len(required),
                            observed_contracts=len(options), expected_contracts=len(expected) if expected is not None else None,
                            missing_contracts=missing, unexpected_contracts=unexpected, missing_oi=missing_oi,
                            coverage_status="assessed_inventory_complete" if complete else "unverified_or_incomplete",
                            option_tradability="not_evaluated_from_eod", levels=levels))
    counts = Counter(row["status"] for row in results)
    target_open = datetime.fromisoformat(target_session+"T09:15:00").replace(tzinfo=IST)
    result = dict(version=LEGACY_VERSION, kind="offline_oi_discovery", target_session=target_session,
                  preparation_timing="before_regular_open" if cutoff < target_open else "late_or_retrospective",
                  source_session=required[-1], as_of=cutoff.isoformat(), config=asdict(config),
                  input_refs=input_refs(imports), dataset_hash=dataset_hash(imports),
                  source_assessment=assessment, source_assessment_hash=digest(assessment),
                  missing_sessions=[day for day in required if day not in by_date],
                  universe_scope="Stock options present in the prior-session imported file; not certified exchange-wide membership",
                  phase_policy={"cash": session_policy(target_session,"cash",cas_eligible=True),
                                "options": session_policy(target_session)},
                  counts={key: counts[key] for key in ("eligible", "provisional", "excluded")},
                  results=results, automatic_monitoring=False,
                  notice="Offline research only. Provisional means source units, inventory or history need assessment; no watchlist changes.")
    return dict(result, id=digest(result))


def _assessed_expiries(inventories, target_session):
    """Validate independently declared identities before using their universe."""
    result = defaultdict(set)
    for key, identities in inventories.items():
        match = re.fullmatch(r"([A-Z0-9][A-Z0-9&.\-]{0,29}):(\d{4}-\d{2}-\d{2})", key)
        if match is None:
            raise ValueError("Invalid assessment expiry inventory key")
        symbol, expiry = match.groups()
        if date.fromisoformat(expiry).isoformat() != expiry:
            raise ValueError("Invalid assessment expiry date")
        for identity in identities:
            parts = identity.split(":")
            if (len(parts) != 5 or parts[:3] != ["NFO", symbol, expiry]
                    or parts[3] not in {"CE", "PE"}):
                raise ValueError("Assessed contract identity must match its symbol/expiry inventory")
            try:
                strike = Decimal(parts[4])
                if not strike.is_finite() or strike <= 0 or format(strike.normalize(), "f") != parts[4]:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                raise ValueError("Assessed contract identity needs a canonical positive strike") from None
        if expiry >= target_session:
            result[symbol].add(expiry)
    return result


def build_discovery(imports, target_session, as_of, *, config=None, assessment=None):
    config = config or DiscoveryConfig()
    cutoff = aware(as_of)
    required = previous_sessions(target_session, config.history_sessions)
    if len(required) != config.history_sessions:
        raise ValueError("Configured calendar cannot supply the required history")
    if any(row["session"] not in required or aware(row["imported_at"]) > cutoff for row in imports):
        raise ValueError("Inputs include an out-of-window or not-yet-known revision")
    if len({r["session"] for r in imports}) != len(imports):
        raise ValueError("Choose one immutable revision for each source date")
    by_date = {row["session"]: row for row in imports}
    if required[-1] not in by_date:
        raise ValueError("The immediately preceding session's import is required")
    assessment = validate_assessment(assessment, imports, cutoff)
    oi_unit = (assessment or {}).get("oi_unit", "unknown")
    cash_unit = (assessment or {}).get("cash_turnover_unit", "unknown")
    inventories = (assessment or {}).get("expiry_inventory", {})
    declared_expiries = _assessed_expiries(inventories, target_session)
    source = by_date[required[-1]]
    options_by_symbol = defaultdict(list)
    identities = set()
    for row in source["derivatives"]:
        if row.get("kind") not in {"CE", "PE"} or row["expiry"] < target_session:
            continue
        if row["identity"] in identities:
            raise ValueError("Duplicate option identity in discovery inputs")
        identities.add(row["identity"])
        if (numeric(row.get("lot_size"), positive=True) is None or row["lot_size"] != int(row["lot_size"])
                or numeric(float(row["strike"]), positive=True) is None):
            raise ValueError("Invalid option strike/lot specification")
        options_by_symbol[row["symbol"]].append(row)
    cash_maps = {}
    for day, imported in by_date.items():
        cash_maps[day] = {}
        for row in imported["cash"]:
            if row["symbol"] in cash_maps[day]:
                raise ValueError("Duplicate cash symbol in discovery inputs")
            cash_maps[day][row["symbol"]] = row
    results = []
    for symbol in sorted(set(options_by_symbol) | set(declared_expiries)):
        all_options = options_by_symbol[symbol]
        expiry = min({row["expiry"] for row in all_options} | declared_expiries.get(symbol, set()))
        options = [row for row in all_options if row["expiry"] == expiry]
        expected = inventories.get(symbol+":"+expiry)
        actual = {row["identity"] for row in options}
        missing = sorted(set(expected or []) - actual)
        unexpected = sorted(actual - set(expected or [])) if expected is not None else []
        complete = expected is not None and not missing and not unexpected
        lots = {row["lot_size"] for row in options}
        missing_oi = [row["identity"] for row in options if numeric(row.get("oi")) is None]
        raw_sides = {side: [row["oi"] for row in options if row["kind"] == side
                            and numeric(row.get("oi")) is not None] for side in ("CE", "PE")}
        raw_call = sum(raw_sides["CE"]) if raw_sides["CE"] else None
        raw_put = sum(raw_sides["PE"]) if raw_sides["PE"] else None
        units_valid = oi_unit in {"underlying_units", "contracts"} and len(lots) == 1
        normalized = {side: sum(row["oi"]*(row["lot_size"] if oi_unit == "contracts" else 1)
                               for row in options if row["kind"] == side and numeric(row.get("oi")) is not None)
                      for side in ("CE", "PE")} if units_valid else None
        total = sum(normalized.values()) if normalized and not missing_oi else None
        values = [numeric(cash_maps.get(day, {}).get(symbol, {}).get("turnover")) for day in required]
        price = numeric(cash_maps.get(required[-1], {}).get(symbol, {}).get("close"), positive=True)
        cash_mean = mean(values) if all(v is not None for v in values) else None
        exclusions, issues = [], []
        if cash_mean is None:
            issues.append("insufficient_cash_history")
        elif cash_unit == "INR" and cash_mean < config.min_cash_turnover:
            exclusions.append("cash_turnover_below_minimum")
        if cash_unit != "INR": issues.append("cash_turnover_unit_unverified")
        if not units_valid: issues.append("oi_unit_or_lot_unverified")
        if missing_oi: issues.append("missing_oi_values")
        if not complete: issues.append("expiry_inventory_unverified_or_incomplete")
        if price is None: issues.append("cash_close_unavailable")
        if total is not None and total <= config.min_combined_oi:
            # With missing contracts this is not evidence that the complete
            # expiry is below the threshold.
            (exclusions if complete else issues).append("observed_oi_not_above_threshold")
        status = "excluded" if exclusions else "provisional" if issues else "eligible"
        local_qualification = "assessed_complete" if complete and not missing_oi else "unavailable_incomplete_inventory_or_oi"
        levels = level_inventory(options, price, oi_unit if len(lots) == 1 else "unknown", config,
                                 allow_local_references=complete and not missing_oi)
        for level in levels:
            level["share_qualification_status"] = local_qualification
        results.append(dict(symbol=symbol, company=cash_maps.get(required[-1], {}).get(symbol, {}).get("name",symbol),
                            expiry=expiry, status=status, exclusions=exclusions, issues=issues,
                            previous_close=price, observed_call_oi_raw=raw_call, observed_put_oi_raw=raw_put,
                            observed_combined_oi_units=total, total_expiry_oi_units=total if complete else None,
                            threshold_pass=total > config.min_combined_oi if total is not None and complete else None,
                            oi_unit=oi_unit, cash_turnover_unit=cash_unit, mean_cash_turnover_raw=cash_mean,
                            mean_cash_turnover_inr=cash_mean if cash_unit == "INR" else None,
                            history_count=sum(v is not None for v in values), expected_history=len(required),
                            observed_contracts=len(options), expected_contracts=len(expected) if expected is not None else None,
                            missing_contracts=missing, unexpected_contracts=unexpected, missing_oi=missing_oi,
                            coverage_status="assessed_inventory_complete" if complete else "unverified_or_incomplete",
                            option_tradability="not_evaluated_from_eod", levels=levels))
    counts = Counter(row["status"] for row in results)
    target_open = datetime.fromisoformat(target_session+"T09:15:00").replace(tzinfo=IST)
    result = dict(version=VERSION, kind="offline_oi_discovery", target_session=target_session,
                  preparation_timing="cutoff_before_regular_open" if cutoff < target_open else "cutoff_at_or_after_open",
                  source_session=required[-1], as_of=cutoff.isoformat(), config=asdict(config),
                  input_refs=input_refs(imports), dataset_hash=dataset_hash(imports),
                  source_assessment=assessment, source_assessment_hash=digest(assessment),
                  missing_sessions=[day for day in required if day not in by_date],
                  universe_scope="Stock options observed or declared by the source assessment; not certified exchange-wide membership",
                  phase_policy={"cash": session_policy(target_session,"cash",cas_eligible=True),
                                "options": session_policy(target_session)},
                  counts={key: counts[key] for key in ("eligible", "provisional", "excluded")},
                  results=results, automatic_monitoring=False,
                  notice="Offline research only. The information cutoff does not prove this report existed then. Provisional means source units, inventory or history need assessment; no watchlist changes.")
    return dict(result, id=digest(result))


def load_inputs(path, target_session, as_of, count=20, refs=None):
    """Read one snapshot; select revisions by actual receipt time, never MAX(id) alone."""
    cutoff = aware(as_of)
    required = previous_sessions(target_session, count)
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True, timeout=10)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if refs is None:
            rows = db.execute("SELECT id,session,imported_at,payload,cash_json,fo_json FROM eod_imports "
                              "WHERE session IN ("+",".join("?" for _ in required)+") ORDER BY id", required).fetchall()
        else:
            ids = [ref["import_id"] for ref in refs]
            if not ids or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
                raise ValueError("Replay needs unique immutable import IDs")
            rows = db.execute("SELECT id,session,imported_at,payload,cash_json,fo_json FROM eod_imports "
                              "WHERE id IN ("+",".join("?" for _ in ids)+") ORDER BY id", ids).fetchall()
            if len(rows) != len(ids):
                raise ValueError("A replay source import is missing")
    selected = {}
    for identity, session, stamp, summary, cash, fo in rows:
        if aware(stamp) <= cutoff:
            selected[session] = (identity, stamp, summary, cash, fo)
    def unpack(value):
        return json.loads(zlib.decompress(value).decode() if isinstance(value, bytes) else value)
    result = [dict(json.loads(row[2]), import_id=row[0], imported_at=row[1], session=day,
                 cash=unpack(row[3]), derivatives=unpack(row[4]) if day == required[-1] else [])
            for day, row in sorted(selected.items())]
    if refs is not None and input_refs(result) != refs:
        raise ValueError("Replay source metadata differs from its frozen references")
    return result


def save_run(path, result):
    """Append only the derived run, leaving imports, publications and pins intact."""
    if result.get("version") not in {LEGACY_VERSION, VERSION} or result.get("id") != digest({k:v for k,v in result.items() if k != "id"}):
        raise ValueError("Invalid discovery result identity")
    payload = canonical(result)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS oi_discovery_runs (id TEXT PRIMARY KEY, target_session TEXT NOT NULL, version TEXT NOT NULL, payload TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS oi_discovery_target ON oi_discovery_runs(target_session)")
        db.execute("INSERT OR IGNORE INTO oi_discovery_runs VALUES(?,?,?,?)",
                   (result["id"], result["target_session"], result["version"], payload))
        if db.execute("SELECT payload FROM oi_discovery_runs WHERE id=?", (result["id"],)).fetchone()[0] != payload:
            raise ValueError("Conflicting immutable discovery result")
    return result["id"]


def main(args, root):
    """CLI preview is read-only unless --save is explicitly supplied."""
    path = Path(root)/"data"/"research.sqlite3"
    if args.replay:
        if args.as_of or args.assessment or args.save:
            raise ValueError("Replay uses the saved cutoff/assessment and does not save a new run")
        result = replay_run(path, args.replay)
    else:
        cutoff = args.as_of or datetime.now(IST).isoformat()
        inputs = load_inputs(path, args.target, cutoff)
        assessment = json.loads(args.assessment.read_text("utf-8")) if args.assessment else None
        result = build_discovery(inputs, args.target, cutoff, assessment=assessment)
    if args.output:
        report_json = json.dumps(result, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(report_json)
    if args.save:
        save_run(path, result)
    print(json.dumps({key:result[key] for key in ("id","target_session","source_session","dataset_hash","counts","notice")}, indent=2))
    print(f"Information cutoff: {result['as_of']}. This does not prove the report existed then.")
    print("Saved to local research.sqlite3." if args.save else "Preview only; no records or watchlists changed.")
    return 0


def replay_run(path, identity):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=10)) as db:
        row = db.execute("SELECT payload FROM oi_discovery_runs WHERE id=?",(identity,)).fetchone()
    if row is None:
        raise ValueError("Saved discovery run not found")
    saved = json.loads(row[0])
    builders = {LEGACY_VERSION: _build_v1, VERSION: build_discovery}
    if saved.get("version") not in builders:
        raise ValueError("Replay requires the recorded discovery version")
    inputs = load_inputs(path, saved["target_session"], saved["as_of"], saved["config"]["history_sessions"],saved["input_refs"])
    result = builders[saved["version"]](inputs,saved["target_session"],saved["as_of"],
                             config=DiscoveryConfig(**saved["config"]),assessment=saved["source_assessment"])
    if result != saved:
        raise ValueError("Replay differs from the immutable saved run")
    return result

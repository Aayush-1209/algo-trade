"""Uploaded UDiFF daily inputs and deterministic, uncalibrated research ranking.

No network or broker calls. Schema validation cannot certify file authenticity,
exchange-wide completeness, corporate actions, bans or executable spreads.
"""
import csv
import hashlib
import io
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from statistics import mean

from .feed import IST
from .screening import canonical
from .sessions import calendar_info, next_session, previous_sessions

LEGACY_VERSION = "eod-upload-research-0.1"
COVERAGE_VERSION = "eod-upload-research-0.2"
VERSION = "eod-upload-research-0.3"
MAX_CSV_BYTES = 24 * 1024 * 1024
MAX_ROWS = 150_000
COMMON = {"BizDt", "Sgmt", "Src", "FinInstrmTp", "TckrSymb", "OpnPric", "HghPric",
          "LwPric", "ClsPric", "PrvsClsgPric", "TtlTradgVol", "TtlTrfVal", "SsnId"}
FO_COLUMNS = {"XpryDt", "StrkPric", "OptnTp", "OpnIntrst", "ChngInOpnIntrst", "NewBrdLotQty"}


def _number(value, field, *, signed=False, optional=False):
    if value is None or not value.strip():
        if optional:
            return None
        raise ValueError(f"Missing {field}.")
    try:
        number = float(value)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid numeric {field}.") from None
    if not math.isfinite(number) or (not signed and number < 0):
        raise ValueError(f"Invalid numeric {field}.")
    return number


def parse_udiff(text, segment, session):
    """Read one final CM/FO CSV; zero and missing OI remain distinct."""
    date.fromisoformat(session)
    if segment not in {"CM", "FO"}:
        raise ValueError("Expected CM or FO UDiFF segment.")
    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("Supply a nonempty UTF-8 CSV of at most 24 MiB per segment.")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    fields = reader.fieldnames or []
    if len(fields) != len(set(fields)):
        raise ValueError("Duplicate CSV column headers.")
    missing = (COMMON | (FO_COLUMNS if segment == "FO" else {"SctySrs"})) - set(fields)
    if missing:
        raise ValueError("Unsupported UDiFF header; missing: " + ", ".join(sorted(missing)))
    rows, identities, source_rows, ignored = [], set(), 0, 0
    for line, row in enumerate(reader, 2):
        source_rows += 1
        if source_rows > MAX_ROWS:
            raise ValueError("CSV row limit exceeded.")
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"Malformed CSV row {line}.")
        row = {key: value.strip() for key, value in row.items()}
        if row["BizDt"] != session or (row.get("TradDt") and row["TradDt"] != session):
            raise ValueError(f"Session mismatch at CSV row {line}.")
        if row["Sgmt"] != segment or row["Src"] != "NSE" or row["SsnId"] != "F1":
            raise ValueError(f"Expected NSE {segment} final-session F1 data at CSV row {line}.")
        kind = row["FinInstrmTp"]
        if (segment == "CM" and (kind != "STK" or row["SctySrs"] != "EQ")) or (segment == "FO" and kind not in {"STF", "STO"}):
            ignored += 1
            continue
        symbol = row["TckrSymb"]
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]{0,29}", symbol):
            raise ValueError(f"Invalid stock symbol at CSV row {line}.")
        prices = {target: _number(row[source], source, optional=True)
                  for target, source in (("open", "OpnPric"), ("high", "HghPric"), ("low", "LwPric"),
                                         ("close", "ClsPric"), ("previous_close", "PrvsClsgPric"))}
        prices = {key: value if value and value > 0 else None for key, value in prices.items()}
        if prices["high"] and prices["low"] and prices["high"] < prices["low"]:
            raise ValueError(f"Inverted high/low at CSV row {line}.")
        item = {"symbol": symbol, "session": session, **prices,
                "volume": _number(row["TtlTradgVol"], "TtlTradgVol"),
                "turnover": _number(row["TtlTrfVal"], "TtlTrfVal"),
                "name": row.get("FinInstrmNm", symbol)[:100], "kind": "EQ"}
        if segment == "FO":
            expiry = row.get("FininstrmActlXpryDt") or row["XpryDt"]
            date.fromisoformat(expiry)
            if expiry < session:
                raise ValueError(f"Expired derivative in final-session file at row {line}.")
            if kind == "STO" and row["OptnTp"] not in {"CE", "PE"}:
                raise ValueError(f"Invalid stock option side at CSV row {line}.")
            strike = "0"
            if kind == "STO":
                try:
                    value = Decimal(row["StrkPric"])
                    if not value.is_finite() or value <= 0:
                        raise InvalidOperation
                    strike = format(value.normalize(), "f")
                except (InvalidOperation, ValueError):
                    raise ValueError(f"Invalid strike at CSV row {line}.") from None
            lot_size = _number(row["NewBrdLotQty"], "NewBrdLotQty")
            if lot_size <= 0 or lot_size != int(lot_size):
                raise ValueError(f"Invalid lot size at CSV row {line}.")
            item.update(kind="FUT" if kind == "STF" else row["OptnTp"], expiry=expiry,
                        strike=strike, lot_size=int(lot_size),
                        oi=_number(row["OpnIntrst"], "OpnIntrst", optional=True),
                        reported_oi_change=_number(row["ChngInOpnIntrst"], "ChngInOpnIntrst", signed=True, optional=True))
            identity = f"NFO:{symbol}:{expiry}:{item['kind']}:{strike}"
        else:
            identity = f"NSE:{symbol}:EQ"
        if identity in identities:
            raise ValueError(f"Duplicate canonical instrument at CSV row {line}.")
        identities.add(identity)
        item["identity"] = identity
        rows.append(item)
    if not rows:
        raise ValueError(f"No supported stock {segment} observations in this file.")
    return {"rows": rows, "source_rows": source_rows, "ignored_rows": ignored,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def parse_pair(cash_csv, fo_csv, session):
    cash, fo = parse_udiff(cash_csv, "CM", session), parse_udiff(fo_csv, "FO", session)
    return {"session": session, "cash": cash["rows"], "derivatives": fo["rows"],
            "cash_sha256": cash["sha256"], "fo_sha256": fo["sha256"],
            "cash_count": len(cash["rows"]), "derivative_count": len(fo["rows"]),
            "source_cash_rows": cash["source_rows"], "source_fo_rows": fo["source_rows"],
            "source": "User-uploaded NSE UDiFF final CM and FO files",
            "units": "NSE file-native OI and volume units; no conversion to lots or capital at stake",
            "provenance": "Schema-validated upload; authenticity and whole-exchange completeness are not independently certified."}


@dataclass(frozen=True)
class EodConfig:
    limit: int = 15
    prior_sessions: int = 20
    min_turnover: float = 100_000_000
    min_relative_volume: float = 1.2
    min_score: float = 40


LIMITATIONS = [
    "Research shortlist only: executable spread and depth are not present in daily files.",
    "Ban list, corporate actions, results events and sector/benchmark filters are not integrated.",
    "OI concentrations do not identify writers defending a price or institutional intent.",
    "Ranking covers the uploaded-file stock universe; whole-exchange completeness is not independently certified.",
]


def _pct(current, previous):
    return 100 * (current / previous - 1) if current is not None and previous is not None and previous > 0 else None


def _evaluate(symbol, current, previous, prior_cash, required_sessions, config, *, classify_member_history):
    cash = current["cash_by_symbol"].get(symbol)
    if not cash or any(cash.get(k) is None for k in ("close", "high", "low", "previous_close")):
        return None, ["Missing usable current cash price/high/low/previous close"], "missing_data"
    history = [prior_cash.get(day, {}).get(symbol) for day in required_sessions]
    price_fields = ("high", "low", "close", "previous_close")
    incomplete_rows = any(row is not None and any(row.get(k) is None for k in price_fields) for row in history)
    absent_rows = any(row is None for row in history)
    if len(history) < config.prior_sessions or (not classify_member_history and (absent_rows or incomplete_rows)):
        return None, [f"Need {config.prior_sessions} consecutive prior trading sessions of cash history"], "insufficient_history"
    if incomplete_rows:
        return None, ["A retained cash row lacks a required historical price"], "missing_data"
    for prior, following in zip(history, history[1:]+[cash]):
        if prior is None or following is None:
            continue
        if not math.isclose(following["previous_close"], prior["close"], rel_tol=1e-4, abs_tol=.01):
            return None, ["Cash previous close differs from retained history; review corporate action/revision"], "missing_data"
    futures = sorted((r for r in current["fo_by_symbol"].get(symbol, []) if r["kind"] == "FUT" and r["expiry"] > current["session"]), key=lambda r:r["expiry"])
    if not futures:
        return None, ["No stock future expiring beyond the scan session"], "missing_data"
    future = futures[0]
    old = previous["fo_by_identity"].get(future["identity"]) if previous else None
    if not old or old["lot_size"] != future["lot_size"] or any(r.get("oi") is None or r.get("close") is None for r in (future, old)):
        return None, ["Previous-session price/OI missing or lot size changed for this exact future"], "missing_data"
    if old["oi"] <= 0:
        return None, ["Previous futures OI is zero; percentage confirmation unavailable"], "missing_data"
    oi_change = future["oi"] - old["oi"]
    reported = future.get("reported_oi_change")
    if reported is not None and abs(reported - oi_change) > max(1, abs(oi_change)*1e-8):
        return None, ["Reported futures OI change conflicts with retained same-contract baseline; review revisions"], "missing_data"
    if absent_rows:
        return None, [f"Member lacks cash rows in the {config.prior_sessions} complete prior daily imports"], "insufficient_member_history"
    mean_volume, mean_turnover = mean(row["volume"] for row in history), mean(row["turnover"] for row in history)
    if mean_volume <= 0:
        return None, ["No positive prior cash-volume baseline"], "insufficient_history"
    rv = cash["volume"] / mean_volume
    atr = mean(max(row["high"]-row["low"], abs(row["high"]-row["previous_close"]), abs(row["low"]-row["previous_close"])) for row in history[-14:])
    if atr <= 0:
        return None, ["No positive ATR baseline"], "missing_data"
    reasons = []
    if mean_turnover < config.min_turnover:
        reasons.append("Prior mean cash turnover below research threshold")
    if rv < config.min_relative_volume:
        reasons.append("Relative volume below research threshold")
    future_change, day_change = _pct(future["close"], old["close"]), _pct(cash["close"], cash["previous_close"])
    oi_pct = _pct(future["oi"], old["oi"])
    if not day_change or not future_change or day_change * future_change <= 0:
        reasons.append("Cash and same-contract futures do not share a directional move")
    if reasons:
        return None, reasons, "filtered"
    bias = "bullish" if day_change > 0 else "bearish"
    support, resistance = min(r["low"] for r in history[-5:]), max(r["high"] for r in history[-5:])
    breakout = cash["close"] > resistance if bias == "bullish" else cash["close"] < support
    level = (resistance if bias == "bullish" else support) if breakout else (support if bias == "bullish" else resistance)
    distance_atr = abs(cash["close"] - level) / atr
    setup = "breakout_watch" if breakout else "level_reaction_watch"
    if distance_atr > (2 if breakout else 1.5):
        return None, ["Price too far from the setup's price-derived level in ATR units"], "filtered"
    expiry = future["expiry"]
    options = [r for r in current["fo_by_symbol"].get(symbol, []) if r["kind"] in {"CE", "PE"} and r["expiry"] == expiry]
    calls, puts = [r for r in options if r["kind"] == "CE"], [r for r in options if r["kind"] == "PE"]
    ready = bool(calls and puts) and all(r["oi"] is not None and r["lot_size"] == future["lot_size"] for r in options)
    call_oi, put_oi = (sum(r["oi"] for r in calls), sum(r["oi"] for r in puts)) if ready else (None, None)
    pcr = put_oi / call_oi if ready and call_oi > 0 else None
    call_wall = max(calls, key=lambda r:r["oi"]) if ready and call_oi > 0 else None
    put_wall = max(puts, key=lambda r:r["oi"]) if ready and put_oi > 0 else None
    families = {"price": min(30, abs(cash["close"]-cash["previous_close"])/atr*20),
                "volume": min(30, max(0,rv-1)*30), "futures": min(20,max(0,oi_pct)*4),
                "location": max(0,20*(1-distance_atr/(2 if breakout else 1.5)))}
    families = {k:round(v,2) for k,v in families.items()}
    score = round(sum(families.values()),2)
    conflicts = list(LIMITATIONS[:2])
    if oi_pct <= 0:
        conflicts.append("Futures OI is flat/falling; no fresh OI-addition confirmation.")
    if pcr is None:
        conflicts.append("PCR unavailable: incomplete file-native chain or zero call-OI denominator.")
    invalidation = level-.25*atr if bias == "bullish" else level+.25*atr
    metrics = {"close":cash["close"], "day_change_pct":day_change, "volume":cash["volume"],
        "relative_volume":rv, "mean_turnover_20":mean_turnover, "atr_14":atr,
        "future_close":future["close"], "future_oi":future["oi"], "future_oi_change":oi_change,
        "future_oi_change_pct":oi_pct, "future_price_change_pct":future_change,
        "future_identity":future["identity"], "future_expiry":expiry, "oi_baseline_session":previous["session"],
        "pcr":pcr, "call_oi":call_oi, "put_oi":put_oi,
        "pcr_scope":f"Uploaded-file {symbol} {expiry} option rows; {len(options)} contracts",
        "call_oi_concentration":float(call_wall["strike"]) if call_wall else None,
        "put_oi_concentration":float(put_wall["strike"]) if put_wall else None,
        "support":support, "resistance":resistance, "relevant_level":level,
        "distance_atr":distance_atr, "invalidation":invalidation,
        "option_spread_pct":None, "relative_strength_pct":None}
    evidence = [f"Cash close ₹{cash['close']:.2f}, {day_change:+.2f}% versus previous-session close",
        f"Cash volume {rv:.2f}× the mean of {config.prior_sessions} prior sessions",
        f"Same-contract futures price {future_change:+.2f}%; OI {oi_change:+,.0f} ({oi_pct:+.2f}%)",
        f"{setup.replace('_',' ')}: {distance_atr:.2f} ATR from price-derived level ₹{level:.2f}"]
    next_day = (f"Observe whether price {'holds above/retests' if bias=='bullish' else 'holds below/retests'} "
        f"₹{level:.2f}; the scenario weakens beyond ₹{invalidation:.2f}. "
        "Confirm fresh price/volume and contract liquidity; this is not an entry order.")
    if score < config.min_score:
        reasons.append("Score below research threshold")
    return {"bias":bias, "setup":setup, "score":score, "families":families, "metrics":metrics,
        "evidence":evidence, "conflicts":conflicts, "next_day":next_day, "trade_eligible":False}, reasons, "evaluated"


def scan_imports(imports, session, *, next_session_value=None, calendar_sessions=None, config=None, calendar_snapshot=None,
                 strategy_version=VERSION):
    if strategy_version not in (VERSION, COVERAGE_VERSION, LEGACY_VERSION):
        raise ValueError("Unsupported EOD ranking version.")
    legacy = strategy_version == LEGACY_VERSION
    config = config or EodConfig()
    if not isinstance(config.limit,int) or isinstance(config.limit,bool) or not 1 <= config.limit <= 20 or config.prior_sessions != 20:
        raise ValueError("Use a limit from 1 to 20 and 20 prior sessions.")
    for value in (config.min_turnover,config.min_relative_volume,config.min_score):
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid EOD research configuration.")
    target = next_session(session,calendar_sessions)
    if next_session_value and next_session_value != target:
        raise ValueError("Target date differs from the next declared trading session.")
    required = previous_sessions(session,config.prior_sessions,calendar_sessions)
    by_session = {}
    for payload in imports:
        if payload["session"] > session:
            continue
        prepared = {**payload, "cash_by_symbol":{r["symbol"]:r for r in payload["cash"]},
                    "fo_by_identity":{r["identity"]:r for r in payload["derivatives"]}, "fo_by_symbol":{}}
        for row in payload["derivatives"]:
            prepared["fo_by_symbol"].setdefault(row["symbol"],[]).append(row)
        by_session[payload["session"]] = prepared
    if session not in by_session:
        raise ValueError("Import this session's cash and FO files before scanning.")
    current = by_session[session]
    previous = by_session.get(required[-1]) if required else None
    prior_cash = {day:by_session.get(day,{}).get("cash_by_symbol",{}) for day in required}
    complete_history = len(required) == config.prior_sessions and all(day in by_session for day in required)
    missing_members = set()
    if not legacy and previous is not None:
        prior_members = {r["symbol"] for r in previous["derivatives"] if r["kind"] == "FUT" and r["expiry"] >= session}
        missing_members = prior_members.difference(current["fo_by_symbol"])
    universe = sorted(set(current["fo_by_symbol"]) | missing_members)
    from .eligibility import POLICY, contract_exit
    exits = {symbol: notice for symbol in universe
             if strategy_version == VERSION and (notice := contract_exit(symbol, session, target))}
    accepted_exits = []
    results, eligible = [], []
    for symbol in universe:
        if symbol in exits:
            notice = exits[symbol]
            contradiction = any(r["kind"] == "FUT" and r["expiry"] >= target
                                for r in current["fo_by_symbol"].get(symbol, []))
            if contradiction:
                analysis, reasons, stage = None, ["Reported future conflicts with the recorded NSE contract-exit notice; verify membership and files"], "missing_data"
            else:
                accepted_exits.append(notice)
                analysis, reasons, stage = None, [f"Not eligible for target session: NSE contract exit effective {notice['effective_from']} ({notice['circular']})"], "contract_exit"
        elif symbol in missing_members:
            analysis, reasons, stage = None, ["Current FO rows absent for a prior-session member with an outstanding future; verify expiry, rename or file coverage"], "missing_data"
        else:
            analysis,reasons,stage = _evaluate(symbol,current,previous,prior_cash,required,config,
                                                classify_member_history=complete_history and not legacy)
        cash = current["cash_by_symbol"].get(symbol,{})
        row = {"symbol":symbol, "company_name":cash.get("name",symbol), "rank":None,
            "status":"rejected" if reasons else "eligible", "stage":stage,
            "analysis":analysis, "reasons":reasons, "input":{"close":cash.get("close")}}
        results.append(row)
        if not reasons:
            eligible.append(row)
    eligible.sort(key=lambda row:(-row["analysis"]["score"],row["symbol"]))
    for i,row in enumerate(eligible):
        row["status"] = "selected" if i < config.limit else "reserve"
        row["rank"] = i+1 if i < config.limit else None
    missing = [r["symbol"] for r in results if r["stage"] in {"missing_data","insufficient_history"}]
    used = [by_session[day] for day in required+[session] if day in by_session]
    # Immutable import IDs/hashes allow replay without copying every option row
    # from 21 sessions into each browser response and saved run.
    stored_calendar = calendar_snapshot or {
        **calendar_info(), "kind":"declared" if calendar_sessions is not None else "NSE-2026",
        "sessions": required + [session, target]}
    input_dataset = {"session":session,"target_session":target,"universe":universe,
        "imports":[{k:p.get(k) for k in ("import_id","session","cash_sha256","fo_sha256","imported_at","source")} for p in used],
        "calendar":stored_calendar}
    ready = not missing and len(required)==config.prior_sessions and bool(universe)
    coverage = {}
    if not legacy:
        history_exclusions = [r["symbol"] for r in results if r["stage"] == "insufficient_member_history"]
        evaluated_count = sum(r["stage"] in {"evaluated", "filtered"} for r in results)
        ready = complete_history and not missing and evaluated_count > 0
        coverage = {
            "scope": "Current uploaded stock FO symbols plus prior-session members whose futures had not expired. Membership and exchange-wide completeness lack independent verification.",
            "absent_prior_sessions": [day for day in required if day not in by_session],
            "prior_sessions_present": sum(day in by_session for day in required),
            "missing_prior_fo_members": sorted(missing_members),
            "insufficient_member_history": history_exclusions,
            "evaluated_members": evaluated_count,
        }
        if strategy_version == VERSION:
            coverage["known_contract_exits"] = accepted_exits
            coverage["eligibility_policy"] = POLICY
            coverage["missing_prior_fo_members"] = sorted(missing_members - {r["symbol"] for r in accepted_exits})
        input_dataset.update(coverage=coverage, strategy_version=strategy_version)
    return {"kind":"real_eod", "source":current["source"], "session":session,"target_session":target,"next_session":target,
        "cutoff":datetime.now(IST).isoformat(), "strategy_version":strategy_version,"config":asdict(config),
        "input_hash":hashlib.sha256(canonical(input_dataset).encode()).hexdigest(),"input_dataset":input_dataset,
        "universe_count":len(universe),"received_count":sum(s in current["cash_by_symbol"] and s in current["fo_by_symbol"] for s in universe),
        "eligible_count":len(eligible),"selected_count":min(len(eligible),config.limit),
        "rejected_count":len(universe)-len(eligible),"results":results,
        "data_status":"data_ready" if ready else "insufficient_history_or_coverage",
        "publication_ready":ready,"publication_eligible":ready, "missing_symbols":missing,"limitations":LIMITATIONS,
        "notice":"Uploaded-file research; uncalibrated rules, not trading signals. "+LIMITATIONS[3]}

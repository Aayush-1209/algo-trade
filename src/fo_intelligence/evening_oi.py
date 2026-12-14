"""Versioned evening OI reversal watch ranking, independent of momentum gates."""
import copy
import math
from dataclasses import asdict, dataclass
from statistics import mean

from .eod import EodConfig, scan_imports, _pct, LIMITATIONS
from .oi_discovery import digest, numeric

VERSION = "evening-oi-reversal-1"
DOMINANT_VERSION = "evening-oi-reversal-2"
MIN_DOMINANCE = 1.5


def original_strikes(store, run):
    """Display-only audit of the legacy choice. Never edit the frozen run or its bias."""
    ref = next((p for p in run["input_dataset"]["imports"] if p["session"] == run["session"]), None)
    if not ref:
        return {}
    data = store.import_for(run["session"], ref["import_id"], include_derivatives=True)
    if not data or data.get("fo_sha256") != ref.get("fo_sha256"):
        return {}
    values = {(c["symbol"],c["expiry"],float(c["strike"]),c["kind"]):c["oi"]
              for c in data["derivatives"] if c["kind"] in ("CE","PE")}
    result = {}
    for row in run["results"]:
        metrics = (row.get("analysis") or {}).get("metrics",{})
        level = metrics.get("oi_reversal")
        if level:
            key = (row["symbol"], metrics["expiry"], level["strike"])
            ce, pe = (values.get((*key,side)) for side in ("CE","PE"))
            if ce is not None and pe is not None:
                result[row["symbol"]] = dict(call_oi=ce, put_oi=pe)
    return result


def _dominance(level, opposite, windows):
    """Use only the same daily strike and expiry. Zero and missing are different."""
    if opposite is None or opposite["oi"] is None:
        return None
    own, other = level["oi"], opposite["oi"]
    if own < MIN_DOMINANCE * other:
        return None
    changes = [w["change"] for w in windows.values()
               if w.get("status") == "available" and w.get("change_pct") is not None]
    if not changes:
        trend = "unavailable"
    elif min(changes) < 0 < max(changes):
        trend = "mixed"
    elif max(changes) > 0:
        trend = "rising"
    elif min(changes) < 0:
        trend = "falling"
    else:
        trend = "flat"
    recent = windows.get("15", {})
    supported = (trend == "rising" and len(changes) >= 2 and recent.get("status") == "available"
                 and recent.get("change_pct") is not None and recent["change"] > 0)
    return dict(call_oi=own if level["kind"]=="CE" else other,
                put_oi=own if level["kind"]=="PE" else other,
                ratio=own/other if other else None, opposite_zero=other == 0,
                minimum=MIN_DOMINANCE, trend=trend, comparable_windows=len(changes), supported=supported)


@dataclass(frozen=True)
class ReversalConfig:
    limit: int = 15
    min_turnover: float = 100_000_000
    min_oi: int = 1_000_000
    max_distance_pct: float = 1.0
    max_distance_atr: float = .5
    min_side_share: float = .05
    top_levels: int = 3
    min_score: float = 35

    def __post_init__(self):
        if type(self.limit) is not int or not 1 <= self.limit <= 20:
            raise ValueError("Use a shortlist limit from 1 to 20")
        for key,value in asdict(self).items():
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0:
                raise ValueError("Invalid reversal ranking configuration")
        if self.min_oi != 1_000_000 or self.top_levels != 3 or self.min_side_share > 1:
            raise ValueError("Unsupported reversal ranking policy")


def rank_evening(imports, session, context, *, config=None, calendar_sessions=None, calendar_snapshot=None,
                 dominant=False):
    config = config or ReversalConfig()
    # Retain established import/calendar/membership coverage checks; replace the
    # momentum-specific selections, not their immutable historical versions.
    base = scan_imports(imports,session,config=EodConfig(limit=config.limit),
                        calendar_sessions=calendar_sessions,calendar_snapshot=calendar_snapshot)
    if context.get("session") != session:
        raise ValueError("Evening evidence session mismatch")
    current = next(p for p in imports if p["session"] == session)
    cash = {r["symbol"]:r for r in current["cash"]}
    history = sorted((p for p in imports if p["session"] < session),key=lambda p:p["session"])
    prior = [{r["symbol"]:r for r in p["cash"]} for p in history]
    options = {}
    for r in current["derivatives"]:
        if r["kind"] in {"CE","PE"} and r["expiry"] >= base["next_session"]:
            options.setdefault(r["symbol"],[]).append(r)
    evidence = context.get("recording",{})
    for row in base["results"]:
        old_analysis = row["analysis"]
        row.update(rank=None,status="rejected",analysis=None)
        reasons = []
        symbol = row["symbol"]
        c = cash.get(symbol,{})
        rows = options.get(symbol,[])
        if row["stage"] in {"missing_data","insufficient_history","insufficient_member_history","contract_exit"}:
            continue
        if not rows or not numeric(c.get("close"),positive=True):
            row["reasons"] = ["Missing current cash close or next-session options"]
            continue
        expiry = min(r["expiry"] for r in rows)
        rows = [r for r in rows if r["expiry"] == expiry]
        h = [p.get(symbol) for p in prior]
        if len(h) != 20 or any(not r for r in h):
            row["reasons"] = ["Need 20 prior cash sessions"]
            continue
        turnover = mean(r["turnover"] for r in h)
        if context.get("cash_unit") != "INR" or turnover < config.min_turnover:
            reasons.append("20-session assessed cash turnover must be at least INR 10 crore")
        basket = evidence.get("expiries",{}).get(symbol+":"+expiry,{})
        if (basket.get("unit") != "underlying_quantity" or basket.get("threshold_pass") is not True
                or (numeric(basket.get("observed_combined_oi")) or 0) <= config.min_oi):
            reasons.append("No saved near-close Kite CE+PE quantity above 10 lakh for this expiry")
        if len({r["lot_size"] for r in rows}) != 1 or any(numeric(r.get("oi")) is None for r in rows):
            reasons.append("Daily option OI missing or inconsistent lot sizes")
        if {r["kind"] for r in rows} != {"CE","PE"}:
            reasons.append("Daily file lacks both option sides")
        if reasons:
            row.update(reasons=reasons,stage="oi_filter")
            continue
        atr = mean(max(r["high"]-r["low"],abs(r["high"]-r["previous_close"]),abs(r["low"]-r["previous_close"])) for r in h[-14:])
        sums = {side:sum(r["oi"] for r in rows if r["kind"]==side) for side in ("CE","PE")}
        candidates = []
        all_levels = {}
        excluded = []
        by_strike = {(r["kind"],float(r["strike"])):r for r in rows} if dominant else {}
        for side in ("CE","PE"):
            levels = sorted((r for r in rows if r["kind"]==side and r["oi"]>0),key=lambda r:(-r["oi"],float(r["strike"])))
            all_levels[side] = levels
            for rank,level in enumerate(levels[:config.top_levels],1):
                strike = float(level["strike"])
                distance = strike-c["close"] if side=="CE" else c["close"]-strike
                distance_pct = distance/strike*100
                share = level["oi"]/sums[side]
                if (distance < 0 or distance_pct > config.max_distance_pct or atr<=0
                        or distance/atr > config.max_distance_atr or share<config.min_side_share):
                    continue
                recorded = evidence.get("contracts",{}).get(level["identity"],{})
                windows = recorded.get("windows",{})
                values = [v for v in windows.values() if v.get("status")=="available" and v.get("change_pct") is not None]
                # Correlated intervals are averaged, never summed or best-picked.
                late = mean(max(-1,min(1,v["change_pct"]/10)) * min(1,abs(v["change"])/(100*level["lot_size"])) for v in values)*20 if values else 0
                families = dict(proximity=35*(1-max(distance_pct/config.max_distance_pct,distance/atr/config.max_distance_atr)),
                    concentration=15*min(1,share/.25)+15*{1:1,2:.7,3:.4}[rank],
                    late_oi=late, cash_liquidity=5+10*min(1,math.log2(turnover/config.min_turnover)/5))
                comparison = {}
                if dominant:
                    other = "PE" if side=="CE" else "CE"
                    opposite = by_strike.get((other,strike))
                    check = _dominance(level, opposite, windows)
                    if check is None:
                        reason = (f"{side} {level['oi']:,.0f} vs {other} {opposite['oi']:,.0f} falls short of {MIN_DOMINANCE}×"
                                  if opposite else f"No matching {other} observation")
                        excluded.append(f"INR {strike:g} · {reason}")
                        continue
                    comparison["dominance"] = check
                    # Shift 15 points from proximity and turnover into same-strike separation.
                    families["proximity"] *= 25/35
                    families["cash_liquidity"] *= 10/15
                    families["dominance"] = 15*min(1, (check["ratio"] or 2.5)-1)
                    # Half the late score measures recent additions in lots. A fall offsets
                    # earlier growth. No credit for missing or zero-base intervals.
                    recent_lots = sum(weight*max(-1,min(1,w["change"]/(10*level["lot_size"])))
                                      for m,weight in (("15",.5),("30",.3),("60",.2))
                                      if (w:=windows.get(m,{})).get("status")=="available"
                                      and w.get("change_pct") is not None)
                    families["late_oi"] = late/2 + 10*recent_lots
                families = {k:round(v,2) for k,v in families.items()}
                candidates.append(dict(side=side,identity=level["identity"],strike=strike,rank=rank,
                    share=share,raw_oi=level["oi"],distance_pct=distance_pct,distance_atr=distance/atr,
                    windows=windows,score=round(sum(families.values()),2),families=families,**comparison))
        candidates.sort(key=lambda v:(-v["score"],v["distance_pct"],v["side"],v["strike"]))
        if not candidates:
            row.update(stage="oi_filter",reasons=excluded or ["Close is not on the approach side within 1% and 0.5 ATR of a top-three CE/PE level with at least 5% side share"])
            continue
        choice = candidates[0]
        side,level = choice["side"],choice["strike"]
        bias = "bearish" if side=="CE" else "bullish"
        metrics = copy.deepcopy((old_analysis or {}).get("metrics",{}))
        metrics.update(close=c["close"],day_change_pct=_pct(c["close"],c["previous_close"]),volume=c["volume"],
            relative_volume=c["volume"]/mean(r["volume"] for r in h) if mean(r["volume"] for r in h)>0 else None,
            mean_turnover_20=turnover,atr_14=atr, future_expiry=expiry,expiry=expiry,oi_baseline_session=history[-1]["session"],
            call_oi=sums["CE"],put_oi=sums["PE"],pcr=sums["PE"]/sums["CE"] if sums["CE"]>0 else None,
            pcr_scope=f"Imported {symbol} {expiry} option rows; file-native units; inventory not independently certified",
            call_oi_concentration=level if side=="CE" else float(all_levels["CE"][0]["strike"]) if all_levels["CE"] else None,
            put_oi_concentration=level if side=="PE" else float(all_levels["PE"][0]["strike"]) if all_levels["PE"] else None,
            relevant_level=level,distance_atr=choice["distance_atr"],oi_reversal=choice,oi_quantity_gate=basket,
            invalidation=level+(.25*atr if side=="CE" else -.25*atr))
        conflicts = ["OI concentration does not prove option selling or a future reversal; option spread/depth not assessed."]
        if any(v["side"]!=side for v in candidates):
            conflicts.append("Both call and put levels are nearby; two-sided positioning may produce range trading.")
        if not any(v.get("status")=="available" for v in choice["windows"].values()):
            conflicts.append("Late 15/30/60-minute OI changes unavailable; no late-OI score awarded.")
        if choice["families"]["late_oi"] < 0:
            conflicts.append("Comparable late OI is unwinding; the level's ranking is reduced.")
        notes = [f"{side} rank {choice['rank']} at INR {level:.2f}; close {choice['distance_pct']:.2f}% away on approach side",
            f"Level holds {choice['share']*100:.1f}% of observed {side} OI for {expiry}",
            f"Saved near-close CE+PE quantity {basket['observed_combined_oi']:,.0f} exceeds 10 lakh; partial observed basket",
            f"20-session mean cash turnover INR {turnover/10_000_000:.2f} crore"]
        if dominant:
            check = choice["dominance"]
            strength = f"{check['ratio']:.2f}×" if check["ratio"] is not None else "opposite OI zero"
            notes.insert(1, f"Same strike · CE {check['call_oi']:,.0f} vs PE {check['put_oi']:,.0f} · {side} {strength}")
            priority = "Recent additions" if check["supported"] else "Level only"
            notes.insert(2, f"{priority} · late {side} OI {check['trend']} · {check['comparable_windows']}/3 comparable windows")
            conflicts.extend(excluded)
        for minutes in (15,30,60):
            v=choice["windows"].get(str(minutes),{})
            notes.append(f"Last {minutes}m {side} OI: {v['change']:+,.0f} ({v['change_pct']:+.2f}%)" if v.get("status")=="available" and v.get("change_pct") is not None else f"Last {minutes}m OI unavailable / incomparable")
        row.update(stage="evaluated",reasons=[] if choice["score"]>=config.min_score else ["OI watch score below threshold"],
            analysis=dict(bias=bias,setup="call_rejection_watch" if side=="CE" else "put_bounce_watch",score=choice["score"],
                families=choice["families"],metrics=metrics,evidence=notes,conflicts=conflicts,alternatives=candidates[1:],
                next_day=f"Watch a fresh test of INR {level:.2f} and confirmed {'downward rejection' if side=='CE' else 'upward bounce'}. A gap beyond it requires a new reclaim/retest; do not enter from this evening rank alone.",trade_eligible=False))
    eligible = sorted((r for r in base["results"] if r["analysis"] and not r["reasons"]),key=lambda r:(-r["analysis"]["score"],r["symbol"]))
    if dominant:
        # Stable order keeps the score and symbol tiebreaks inside each group.
        eligible.sort(key=lambda r: not r["analysis"]["metrics"]["oi_reversal"]["dominance"]["supported"])
    for i,row in enumerate(eligible):
        row.update(status="selected" if i<config.limit else "reserve",rank=i+1 if i<config.limit else None)
    base["input_dataset"]["evening_context"] = copy.deepcopy(context)
    version = DOMINANT_VERSION if dominant else VERSION
    base["input_dataset"]["strategy_version"] = version
    ready = base["publication_eligible"] and context.get("cash_unit")=="INR" and bool(evidence.get("contracts"))
    base.update(strategy_version=version,config=asdict(config),input_hash=digest(base["input_dataset"]),
        selected_count=min(len(eligible),config.limit),eligible_count=len(eligible),rejected_count=len(base["results"])-len(eligible),
        publication_ready=ready,publication_eligible=ready,data_status="data_ready" if ready else "insufficient_history_or_close_recording",
        notice="OI reversal watch ranking; score is not reversal probability. Near-close Kite quantity gate; daily concentration shares are file-native. Missing late intervals receive no bonus. Existing momentum scans remain separate.",
        limitations=LIMITATIONS+["Only stocks with saved near-close Kite quantities can pass the absolute OI gate; no daily-file unit conversion is assumed."])
    if dominant:
        base["notice"] = "Same-strike reversal watch · at least 1.5× opposing OI. Rejection or bounce still needs confirmation. Missing changes earn no bonus."
    return base

"""Effective-dated phases for NEW research; legacy protocols retain their clocks.

Only regular 2026 sessions are covered. Cash CAS eligibility must be supplied
from the instrument context; an unknown eligibility must not guess a phase.
"""
from datetime import date, datetime

from .feed import IST
from .sessions import SPECIAL_SESSIONS_2026, is_session

VERSION = "nse-research-phases-2026-1"
SOURCES = [
    "https://zerodha.com/z-connect/general/everything-you-need-to-know-about-closing-auction-session-cas",
    "https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf",
]


def session_policy(session, segment="stock_options", *, cas_eligible=None,
                   index_expiry_day=False, futures_preopen_eligible=False):
    day = date.fromisoformat(session)
    if segment not in {"cash", "stock_options", "stock_futures", "index_options", "index_futures"}:
        raise ValueError("Unsupported research segment")
    result = dict(version=VERSION, session=session, segment=segment, sources=SOURCES,
                  status="verified_regular", continuous_start=None, continuous_end=None,
                  preopen_start=None, closing_process_end=None)
    try:
        scheduled = is_session(day)
    except ValueError:
        return dict(result, status="calendar_unverified")
    if not scheduled:
        return dict(result, status="closed_day")
    if session in SPECIAL_SESSIONS_2026:
        return dict(result, status="special_hours_unverified")
    if segment == "cash" and type(cas_eligible) is not bool:
        return dict(result, status="cash_cas_eligibility_unknown")
    start, end = "09:15", "15:30"
    closing_end = None
    if day >= date(2026, 8, 3):
        if segment == "cash":
            if cas_eligible:
                end = "15:15" if day < date(2026, 12, 7) else "15:30"
                closing_end = "15:35" if day < date(2026, 12, 7) else "15:45"
        else:
            end = "15:40" if day < date(2026, 12, 7) else "15:45"
            if day >= date(2026, 12, 7) and segment.startswith("index_") and index_expiry_day:
                end = "15:30"
    def stamp(clock):
        return datetime.fromisoformat(session + "T" + clock).replace(tzinfo=IST).isoformat() if clock else None
    preopen = segment == "cash" or (segment.endswith("futures") and futures_preopen_eligible)
    return dict(result, continuous_start=stamp(start), continuous_end=stamp(end),
                preopen_start=stamp("09:00") if preopen else None,
                closing_process_end=stamp(closing_end))


def phase_at(value, segment="stock_options", **context):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("An aware observation timestamp is required")
    value = value.astimezone(IST)
    policy = session_policy(value.date().isoformat(), segment, **context)
    if policy["status"] != "verified_regular":
        return dict(policy, phase=policy["status"])
    def at(key):
        return datetime.fromisoformat(policy[key]) if policy[key] else None
    if at("continuous_start") <= value < at("continuous_end"):
        phase = "continuous"
    elif at("preopen_start") and at("preopen_start") <= value < at("continuous_start"):
        phase = "preopen_indicative"
    elif at("closing_process_end") and at("continuous_end") <= value < at("closing_process_end"):
        # This window includes transitions and auction matching. Random close
        # times cannot be inferred from the local wall clock.
        phase = "closing_process"
    else:
        phase = "outside_continuous_session"
    return dict(policy, phase=phase)


# Additive live metadata: do not change VERSION/SOURCES above, which are embedded
# in immutable discovery-1 reports. This is scoped to matched stock F&O only.
LIVE_VERSION = "stock-fo-live-phases-1"
LIVE_SOURCE = "https://zerodha.com/z-connect/general/changes-to-closing-auction-session-cas"


def stock_session_context(value):
    """Live transport hours, independent of the frozen v1 research clocks.

    Cash refers to a matched stock F&O underlying (CAS eligible), not arbitrary
    NSE equities. Recovery expects ticks during continuous trading only; a quiet
    indicative auction is not evidence of a broken transport.
    """
    cash = phase_at(value, "cash", cas_eligible=True)
    derivatives = phase_at(value, "stock_options")
    recovery_expected = cash["phase"] == "continuous" or derivatives["phase"] == "continuous"
    capture_window = recovery_expected or cash["phase"] in {"preopen_indicative", "closing_process"}
    return dict(version=LIVE_VERSION, as_of=value.astimezone(IST).isoformat(),
                scope="matched_stock_fo_underlyings", cash=cash, derivatives=derivatives,
                capture_window=capture_window, recovery_expected=recovery_expected,
                reference=LIVE_SOURCE,
                legacy_research_clock="v1 research retains its recorded 09:15–15:30 protocol")


def observation_session(record, *, cash_cas_eligible=None):
    """Small provenance tag; phase uses SOURCE time, never just receipt time."""
    segment = {"EQ": "cash", "FUT": "stock_futures", "CE": "stock_options", "PE": "stock_options"}.get(record.get("kind"))
    if segment is None:
        raise ValueError("Unsupported stock observation kind")
    context = {"cas_eligible": cash_cas_eligible} if segment == "cash" else {}
    source = phase_at(datetime.fromisoformat(record["exchange_time"]), segment, **context)
    receipt = phase_at(datetime.fromisoformat(record["received_at"]), segment, **context)
    return dict(version=LIVE_VERSION, policy_version=VERSION, segment=segment,
                cash_cas_eligible=cash_cas_eligible if segment == "cash" else None,
                source_phase=source["phase"], receipt_phase=receipt["phase"],
                continuous_start=source["continuous_start"], continuous_end=source["continuous_end"])

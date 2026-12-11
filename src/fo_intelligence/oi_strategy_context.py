"""Frozen, descriptive match to the user's OI-rejection research hypothesis.

No price/OI detector thresholds or outcomes are changed. A match describes
evidence available at confirmation; it is not an executable option entry.
"""
from math import isfinite

VERSION = "oi-reaction-context-1"


def classify_reaction(event, parent):
    result = dict(version=VERSION, status="not_applicable", label="Other observation",
                  reason="This event is not a confirmed rejection or opening reaction.",
                  oi_window_minutes=5, oi_change_pct=None, side=event.get("side"),
                  direction=event.get("direction"), source_qualification=parent.get("eligibility"),
                  reference_reasons=list(parent.get("reference_reasons") or []),
                  evaluated_at=event.get("confirmed_at"))

    def outcome(status, label, reason):
        return dict(result, status=status, label=label, reason=reason)

    if event.get("state") not in {"rejection", "opening_reaction"}:
        return result
    expected = {"CE": "bearish", "PE": "bullish"}.get(event.get("side"))
    if not expected or event.get("direction") != expected:
        return outcome("not_matched", "Different reaction direction",
                       "The hypothesis requires a downward call-level rejection or an upward put-level bounce.")
    if not event.get("observed_contact"):
        return outcome("insufficient_evidence", "Contact not observed",
                       "A sampled crossing alone does not establish that the price touched the level.")
    if not result["reference_reasons"]:
        return outcome("insufficient_evidence", "OI reference unavailable", "No frozen OI concentration reference is recorded.")
    window = (event.get("oi_windows") or {}).get("5") or {}
    change, pct = window.get("change"), window.get("change_pct")
    valid = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
    if (event.get("oi_quality") != "available" or not window.get("available")
            or not valid(change) or not valid(pct)):
        return outcome("insufficient_evidence", "OI comparison unavailable",
                       "Comparable same-contract five-minute OI is required; missing OI is not zero.")
    result["oi_change_pct"] = pct
    if change <= 0 or pct <= 0:
        return outcome("not_matched", "Rejection without OI addition",
                       "Price reacted, but same-contract five-minute OI was flat or fell.")
    label = "Call-level rejection + OI addition" if event["side"] == "CE" else "Put-level bounce + OI addition"
    return outcome("observed_match", label,
                   "Observed contact and confirmed price reaction with positive five-minute same-contract OI change. "
                   "This does not prove option writing, executable liquidity, continued OI growth or a profitable trade.")

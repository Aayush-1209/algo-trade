"""Forward outcomes for prospectively frozen OI-change filter observations."""
import math
import sqlite3

from .oi_trials import OITrials, TRIAL_VERSION


def comparison_report(path, mode, session, now, cash, hours, session_scope):
    # Import here so forward_paths can call this module without an import cycle.
    from .forward_paths import _flag_path, _stamp

    result = {"version": TRIAL_VERSION, "status": "empty", "count": 0, "symbols": 0,
              "groups": [], "recent": [], "session": session}
    try:
        candidates = OITrials.read_session(path, mode, session, now)
    except (sqlite3.Error, OSError, ValueError):
        result["status"] = "unavailable"
        return result
    outcomes = []
    try:
        for candidate in candidates:
            if not isinstance(candidate["passes_oi_gate"], bool):
                raise ValueError("Missing comparison group")
            known = _stamp(candidate["confirmed_at"])
            evaluated = _flag_path(candidate, known, cash.get(candidate["symbol"], []),
                                   now, hours, session_scope)
            outcomes.append({**evaluated, "passes_oi_gate": candidate["passes_oi_gate"],
                             "strike": candidate["strike"], "expiry": candidate["expiry"],
                             "side": candidate["side"], "baseline_oi": candidate["baseline_oi"],
                             "end_oi": candidate["end_oi"]})
    except (KeyError, TypeError, ValueError, OverflowError):
        result["status"] = "unavailable"
        return result
    for passes in (True, False):
        group = [row for row in outcomes if row["passes_oi_gate"] is passes]
        horizons = {}
        for minutes in (5, 15, 30):
            values = [row["horizons"].get(str(minutes), {}) for row in group]
            moves = [h["directional_pct"] for h in values if h.get("status") == "observed"
                     and isinstance(h.get("directional_pct"), (float, int))
                     and math.isfinite(h["directional_pct"])]
            horizons[str(minutes)] = {
                "measured": len(moves), "favourable": sum(move > 0 for move in moves),
                "flat": sum(move == 0 for move in moves),
                "mean_pct": sum(moves) / len(moves) if moves else None,
                "unmeasured": len(group) - len(moves)}
        result["groups"].append({"passes_oi_gate": passes, "count": len(group),
                                 "symbols": len({row["symbol"] for row in group}), "horizons": horizons})
    result.update(status="observed" if outcomes else "empty", count=len(outcomes),
                  symbols=len({row["symbol"] for row in outcomes}),
                  recent=list(reversed(outcomes[-20:])))
    return result

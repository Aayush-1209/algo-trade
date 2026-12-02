"""Cash outcomes for a list explicitly monitored from its actual activation time."""

from .forward_paths import _flag_path, _iso, _stamp


def late_report(cohort, mode, session, now, cash, hours, session_scope):
    """Keep late monitoring separate from prior-evening and full-day outcomes.

    The reference is the first timely completed cash-minute endpoint after
    activation (or the regular open for a pre-open activation). No earlier
    recorded price, daily high/low or official closing result enters the path.
    """
    if mode != "live" or not cohort or not hours:
        return None
    try:
        now = _stamp(now)
        activated = _stamp(cohort["activated_at"])
        if (cohort.get("mode", "live") != "live" or cohort["target_session"] != session
                or activated.date().isoformat() != session or activated > now
                or activated.timestamp() >= hours[1]):
            return None
        rows = cohort["rows"]
        if (not rows or len(rows) > 20
                or len({r["symbol"] for r in rows}) != len(rows)
                or any(r["bias"] not in {"bullish", "bearish"} for r in rows)):
            return None
        start = max(activated.timestamp(), hours[0])
        anchor = _stamp(_iso(start))
        result = dict(id=cohort["id"], run_id=cohort["run_id"],
                      source_session=cohort["source_session"], target_session=session,
                      activated_at=activated.isoformat(), monitoring_from=anchor.isoformat(),
                      classification="late_monitoring", version="late-cash-path-1", rows=[])
        for row in rows:
            # Also enforce as-of here so callers cannot accidentally include a
            # future or forming minute when using this helper outside report().
            samples = [sample for sample in cash.get(row["symbol"], [])
                       if hours[0] <= sample["source"] < hours[1]
                       and sample["source"] <= now.timestamp()
                       and sample["received"] <= now.timestamp()
                       and sample["minute"] < int(now.timestamp() // 60)]
            samples.sort(key=lambda sample: sample["source"])
            flag = dict(symbol=row["symbol"], direction=row["bias"],
                        as_of=anchor.isoformat(), confirmed_at=anchor.isoformat())
            evaluated = _flag_path(flag, anchor, samples, now, hours, session_scope)
            if now.timestamp() < hours[0]:
                evaluated["path"]["status"] = "awaiting_session_open"
            elif evaluated["path"]["status"] == "awaiting_post_flag_sample":
                evaluated["path"]["status"] = "awaiting_post_activation_sample"
            result["rows"].append(dict(symbol=row["symbol"], rank=row.get("rank"),
                                       bias=row["bias"], path=evaluated["path"],
                                       horizons=evaluated["horizons"]))
        return result
    except (KeyError, TypeError, ValueError, OverflowError):
        return None

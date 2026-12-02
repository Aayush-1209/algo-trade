"""Bounded, source-dated session calendar; never invent future-year holidays."""
from datetime import date, timedelta

SOURCE = "https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf"
VERIFIED_ON = "2026-11-07"
HOLIDAYS_2026 = frozenset({"2026-01-15", "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31",
    "2026-04-03", "2026-04-14", "2026-05-01", "2026-05-28", "2026-06-26", "2026-09-14",
    "2026-10-02", "2026-10-20", "2026-11-10", "2026-11-24", "2026-12-25"})
SPECIAL_SESSIONS_2026 = frozenset({"2026-02-01", "2026-11-08"})


def calendar_info():
    return {"year": 2026, "source": SOURCE, "verified_on": VERIFIED_ON,
            "supplements": ["https://www.nseindia.com/resources/exchange-communication-holidays?apiversion=v2",
                            "https://nsearchives.nseindia.com/content/circulars/FAOP72352.pdf"],
            "special_sessions": sorted(SPECIAL_SESSIONS_2026),
            "notice": "Dates only; intraday hours and later exchange amendments need separate verification."}


def is_session(value):
    day = date.fromisoformat(value) if isinstance(value, str) else value
    if day.year != 2026:
        raise ValueError("Calendar coverage is limited to 2026. Supply an explicit calendar for other years.")
    return day.isoformat() in SPECIAL_SESSIONS_2026 or (day.weekday() < 5 and day.isoformat() not in HOLIDAYS_2026)


def next_session(value, calendar_sessions=None):
    session = date.fromisoformat(value)
    if calendar_sessions is not None:
        if not isinstance(calendar_sessions, list) or not 2 <= len(calendar_sessions) <= 2000:
            raise ValueError("Supply a bounded list of trading-session dates.")
        dates = [date.fromisoformat(d) for d in calendar_sessions]
        if len(set(dates)) != len(dates) or session not in dates:
            raise ValueError("Declared calendar must contain the scan session without duplicates.")
        following = sorted(day for day in dates if day > session)
        if not following:
            raise ValueError("Declared calendar has no following trading session.")
        return following[0].isoformat()
    if not is_session(session):
        raise ValueError("Requested scan date is not a configured trading session.")
    day = session + timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day.isoformat()


def previous_sessions(value, count=20, calendar_sessions=None):
    session = date.fromisoformat(value)
    if calendar_sessions is not None:
        next_session(value, calendar_sessions)
        return sorted(d for d in calendar_sessions if date.fromisoformat(d) < session)[-count:]
    if not is_session(session):
        raise ValueError("Requested scan date is not a configured trading session.")
    result, day = [], session - timedelta(days=1)
    while len(result) < count:
        if day.year != 2026:
            break
        if is_session(day):
            result.append(day.isoformat())
        day -= timedelta(days=1)
    return sorted(result)

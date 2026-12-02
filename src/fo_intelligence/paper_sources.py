"""Read-only, mode-isolated saved discovery evidence for paper decisions."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from .feed import IST


MAX_SOURCE_BYTES = 12 * 1024
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9&.-]{0,29}\Z")
_IDENTITY = re.compile(r"[a-f0-9]{64}\Z")
_CONFIRMED_STATES = {
    "Observed change", "Put OI increase near support", "Call OI increase near resistance",
}


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def _aware(value):
    if not isinstance(value, str):
        raise ValueError("An aware observation timestamp is required.")
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("An aware observation timestamp is required.")
    return stamp.astimezone(IST)


def _clock(now):
    now = now or datetime.now(IST)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("An aware current timestamp is required.")
    return now.astimezone(IST)


class EventSources:
    """View confirmed events without creating or changing the source database."""

    def __init__(self, path, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Choose a live or demo workspace.")
        self.path, self.mode = Path(path), mode

    def _rows(self, symbol=None, keys=None):
        if not self.path.is_file():
            return []
        query = "SELECT symbol,window,stamp,payload FROM events WHERE mode=?"
        params = [self.mode]
        if symbol is not None:
            query += " AND symbol=?"
            params.append(symbol)
        # Dashboard annotations use indexed exact keys, not a history scan.
        if keys is not None:
            if not keys:
                return []
            query += " AND (" + " OR ".join("(symbol=? AND window=? AND stamp=?)" for _ in keys) + ")"
            for key in keys:
                params.extend(key)
        try:
            with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True,
                                        timeout=5)) as db:
                return db.execute(query, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table: events" in str(exc):
                return []
            raise ValueError("Saved discovery events could not be read.") from None
        except sqlite3.DatabaseError:
            raise ValueError("Saved discovery events could not be read.") from None

    def _source(self, row, now):
        """Reject incomplete/corrupt rows rather than invent missing evidence."""
        try:
            symbol, window, stamp, raw = row
            if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
                return None
            if type(window) is not int or not 1 <= window <= 1440:
                return None
            if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_SOURCE_BYTES:
                return None
            event = json.loads(raw)
            if not isinstance(event, dict):
                return None
            if (event.get("symbol") != symbol or type(event.get("window_minutes")) is not int
                    or event["window_minutes"] != window or event.get("as_of") != stamp):
                return None
            as_of, confirmed = _aware(stamp), _aware(event.get("confirmed_at"))
            if as_of > now or confirmed > now or confirmed < as_of:
                return None
            session = as_of.date().isoformat()
            if event.get("session", session) != session:
                return None
            if (event.get("direction") not in {"bullish", "bearish"}
                    or event.get("state") not in _CONFIRMED_STATES
                    or not isinstance(event.get("rule_version"), str)
                    or not 1 <= len(event["rule_version"]) <= 100):
                return None
            if (not isinstance(event.get("evidence"), list)
                    or not all(isinstance(item, str) for item in event["evidence"])
                    or ("comparison" in event and not isinstance(event["comparison"], dict))):
                return None
            # allow_nan=False validates finite values throughout nested evidence,
            # while retaining genuine zeros and nulls.
            identity = hashlib.sha256(_canonical([
                "paper-discovery-source-1", self.mode, symbol, window, stamp, event,
            ]).encode("utf-8")).hexdigest()
            limitations = [
                "Saved discovery observation, not an entry instruction or proof of a fill.",
                "Its direction may differ from the user's independent trade interpretation.",
            ]
            if "input_snapshot" not in event:
                limitations.append("Only originally saved event evidence is available; missing quote endpoints are not reconstructed.")
            source = dict(id=identity, mode=self.mode, symbol=symbol, session=session, as_of=stamp,
                          confirmed_at=event["confirmed_at"], direction=event["direction"],
                          state=event["state"], window_minutes=window,
                          rule_version=event["rule_version"], event=event, limitations=limitations)
            if len(_canonical(source).encode("utf-8")) > MAX_SOURCE_BYTES:
                return None
            return source
        except (ValueError, TypeError, OverflowError, RecursionError):
            return None

    def list(self, symbol=None, session=None, limit=100, now=None):
        now = _clock(now)
        if symbol is not None and (not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol)):
            raise ValueError("Choose a valid stock symbol.")
        if session is not None:
            try:
                if not isinstance(session, str) or date.fromisoformat(session).isoformat() != session:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError("Choose a session in YYYY-MM-DD format.") from None
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("The event limit must be between 1 and 500.")
        sources = []
        for row in self._rows(symbol=symbol):
            source = self._source(row, now)
            if source and (session is None or source["session"] == session):
                sources.append(source)
        sources.sort(key=lambda item: (_aware(item["as_of"]), _aware(item["confirmed_at"]), item["id"]), reverse=True)
        return sources[:limit]

    def get(self, identity, now=None):
        if not isinstance(identity, str) or not _IDENTITY.fullmatch(identity):
            raise ValueError("Choose a valid saved discovery event.")
        now = _clock(now)
        for row in self._rows():
            source = self._source(row, now)
            if source and source["id"] == identity:
                return source
        raise ValueError("Saved discovery event not found in this workspace.")

    def annotate(self, events, now=None):
        """Copy current cards; link only the exact evidence saved by the radar.

        A later rolling card must not inherit the original confirmed event ID.
        The catalog remains available after an original alert leaves live cards.
        """
        now = _clock(now)
        copies = [dict(event) for event in events]
        keys = set()
        for event in copies:
            event.pop("source_event_id", None)
            if (isinstance(event.get("symbol"), str) and _SYMBOL.fullmatch(event["symbol"])
                    and type(event.get("window_minutes")) is int and isinstance(event.get("as_of"), str)):
                keys.add((event["symbol"], event["window_minutes"], event["as_of"]))
        sources = {}
        ordered_keys = sorted(keys)
        try:
            for offset in range(0, len(ordered_keys), 100):
                for row in self._rows(keys=ordered_keys[offset:offset + 100]):
                    source = self._source(row, now)
                    if source:
                        sources[(row[0], row[1], row[2])] = source
        except ValueError:
            # Optional linking must not make the live quote snapshot unavailable.
            # Explicit catalog/get actions still report the storage failure.
            return copies
        for event in copies:
            key = (event.get("symbol"), event.get("window_minutes"), event.get("as_of"))
            source = sources.get(key)
            if source is None:
                continue
            saved = dict(source["event"])
            current = dict(event)
            # save_confirmed supplies confirmed_at to persisted futures cards.
            if "confirmed_at" not in current:
                saved.pop("confirmed_at", None)
            try:
                if _canonical(current) == _canonical(saved):
                    event["source_event_id"] = source["id"]
            except (TypeError, ValueError, RecursionError):
                continue
        return copies

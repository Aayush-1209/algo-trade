"""Prospective, durable opening context for monitored stock F&O cash underlyings.

``capture`` accepts the runtime's fresh NSE cash observations, in observed order.
It is not a historical import API. The first usable continuous observation is
immutable, including a missing provider open; later quotes cannot backfill it.
An opening-minute observation proves neither the exchange's first tick nor a
complete opening path. Pre-open prices and reported opens are indicative only.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from .feed import IST
from .market import number, percent
from .session_phases import phase_at


VERSION = "opening-context-1"


def _time(value):
    if not isinstance(value, (str, datetime)):
        raise ValueError("An aware timestamp is required")
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if stamp.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    return stamp.astimezone(IST)


def _difference(value, baseline):
    return value - baseline if value is not None and baseline is not None else None


class OpeningContext:
    """Freeze one continuous cash observation per mode/session/symbol.

    ``summary(session, symbols)`` is read-only and omits symbols with no stored
    observations. ``status`` is ``preopen_only`` or ``captured``. Returned fields:

    * ``provider_session_open`` is the first continuous quote's reported open,
      not an independently verified official price. Its ``source_at``/``known_at``
      fields describe the carrying quote, not when the market actually opened.
      ``opening_gap``/``opening_gap_pct`` use only this reported reference.
    * ``first_observed_*`` describe the actual first accepted continuous quote,
      with separate price gaps and continuity ID. ``delay_seconds`` measures
      receipt delay from the policy's 09:15 start; source delay is separate.
    * ``coverage`` is ``opening_minute_observed`` only when both source and
      receipt fall in [09:15, 09:16); otherwise it is ``late_start``. An initial
      ``preopen_only`` record has no continuous coverage or opening reference.
    * ``opening_path_observed`` and ``true_first_tick_observed`` are always false:
      a first sample cannot establish either claim. ``flags`` retains these
      limitations and distinguishes unavailable reference values from zero gaps.
    * ``preopen_first``/``preopen_last`` contain separately labelled indicative
      observations. The first is first accepted, the last advances only with
      source time and nondecreasing receipt time. Both freeze at first continuous
      capture, so delayed/out-of-order pre-open quotes cannot change that record.
    * ``version``, ``phase_policy_version`` and ``continuous_end`` retain the
      effective policy used at capture. No phase-policy migration is implicit.

    Invalid, stale, mismatched-session and non-cash rows are skipped and counted
    in ``rejected``. ``capture`` returns the number of stored changes. A rejected
    optional reference value becomes unavailable; an invalid price rejects the
    observation. Live and demo records never share a key.
    """

    def __init__(self, path, mode="live"):
        if mode not in {"live", "demo"}:
            raise ValueError("Opening context mode must be live or demo")
        self.path, self.mode = Path(path), mode
        self.rejected = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS opening_context (
                mode TEXT NOT NULL CHECK(mode IN ('live','demo')),
                session TEXT NOT NULL, symbol TEXT NOT NULL,
                frozen INTEGER NOT NULL CHECK(frozen IN (0,1)),
                preopen_source_epoch REAL, preopen_received_epoch REAL,
                payload TEXT NOT NULL,
                PRIMARY KEY(mode,session,symbol))""")

    @contextmanager
    def connection(self, *, readonly=False):
        if readonly:
            db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        else:
            db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _normalize(self, record):
        if not isinstance(record, dict) or record.get("quality") != "fresh":
            raise ValueError("Only fresh observations can establish opening context")
        if record.get("mode", self.mode) != self.mode or record.get("kind", "EQ") != "EQ":
            raise ValueError("Opening context requires same-mode cash observations")
        symbol = record["symbol"]
        if not isinstance(symbol, str) or not symbol or symbol != symbol.strip() or ":" in symbol:
            raise ValueError("Invalid underlying symbol")
        if record["identity"] != f"NSE:{symbol}:EQ":
            raise ValueError("Canonical cash identity does not match symbol")
        strike = record.get("strike", 0)
        if record.get("expiry") is not None or isinstance(strike, bool) or strike not in (None, 0):
            raise ValueError("Cash observation has derivative metadata")
        source, received = _time(record["exchange_time"]), _time(record["received_at"])
        session = source.date().isoformat()
        if received.date() != source.date() or record.get("session", session) != session:
            raise ValueError("Source and receipt must belong to the same session")
        if not -5 <= (received - source).total_seconds() <= 60:
            raise ValueError("Source timestamp is not fresh at receipt")
        policy = phase_at(source, "cash", cas_eligible=True)
        receipt_policy = phase_at(received, "cash", cas_eligible=True)
        if policy["phase"] not in {"preopen_indicative", "continuous"}:
            raise ValueError("No verified opening capture phase")
        if policy["phase"] == "continuous" and receipt_policy["phase"] != "continuous":
            raise ValueError("Continuous source and receipt phases are required")
        price = number(record.get("price"), positive=True)
        if price is None:
            raise ValueError("Invalid cash price")
        continuity = record.get("continuity_id")
        if continuity is not None and (not isinstance(continuity, str) or len(continuity) > 200):
            raise ValueError("Invalid continuity identifier")
        return dict(symbol=symbol, identity=record["identity"], session=session,
                    price=price, session_open=number(record.get("session_open"), positive=True),
                    previous_close=number(record.get("previous_close"), positive=True),
                    source=source, received=received, continuity_id=continuity,
                    policy=policy)

    def _empty(self, row):
        policy = row["policy"]
        return dict(version=VERSION, mode=self.mode, session=row["session"],
                    symbol=row["symbol"], identity=row["identity"], status="preopen_only",
                    phase_policy_version=policy["version"],
                    phase_policy_status=policy["status"], cash_cas_eligible=True,
                    continuous_start=policy["continuous_start"], continuous_end=policy["continuous_end"],
                    provider_session_open=None, provider_open_source=None,
                    provider_open_source_at=None, provider_open_known_at=None,
                    provider_open_verified=False, previous_close=None,
                    opening_gap=None, opening_gap_pct=None,
                    first_observed_price=None, first_observed_source_at=None,
                    first_observed_received_at=None, first_observed_continuity_id=None,
                    first_observed_gap=None, first_observed_gap_pct=None,
                    delay_seconds=None, source_delay_seconds=None,
                    opening_minute_observed=False, coverage="preopen_only",
                    opening_path_observed=False, true_first_tick_observed=False,
                    preopen_first=None, preopen_last=None,
                    flags=["preopen_indicative_only", "opening_path_unobserved", "first_tick_unverified"])

    def _freeze(self, row, context):
        policy = row["policy"]
        start = _time(policy["continuous_start"])
        opening_minute = (start <= row["source"] < start + timedelta(minutes=1)
                          and start <= row["received"] < start + timedelta(minutes=1))
        coverage = "opening_minute_observed" if opening_minute else "late_start"
        reported, previous = row["session_open"], row["previous_close"]
        flags = [coverage, "opening_path_unobserved", "first_tick_unverified"]
        flags.append("provider_open_reported_unverified" if reported is not None else "provider_open_unavailable")
        if previous is None:
            flags.append("previous_close_unavailable")
        context.update(status="captured", phase_policy_version=policy["version"],
                       phase_policy_status=policy["status"],
                       continuous_start=policy["continuous_start"], continuous_end=policy["continuous_end"],
                       provider_session_open=reported,
                       provider_open_source="quote.session_open" if reported is not None else None,
                       provider_open_source_at=row["source"].isoformat() if reported is not None else None,
                       provider_open_known_at=row["received"].isoformat() if reported is not None else None,
                       previous_close=previous, opening_gap=_difference(reported, previous),
                       opening_gap_pct=percent(reported, previous), first_observed_price=row["price"],
                       first_observed_source_at=row["source"].isoformat(),
                       first_observed_received_at=row["received"].isoformat(),
                       first_observed_continuity_id=row["continuity_id"],
                       first_observed_gap=_difference(row["price"], previous),
                       first_observed_gap_pct=percent(row["price"], previous),
                       delay_seconds=(row["received"] - start).total_seconds(),
                       source_delay_seconds=(row["source"] - start).total_seconds(),
                       opening_minute_observed=opening_minute, coverage=coverage, flags=flags)

    def capture(self, records):
        """Persist prospective observations; never replace a frozen first sample."""
        normalized = []
        for record in records:
            try:
                normalized.append(self._normalize(record))
            except (KeyError, TypeError, ValueError, OverflowError):
                self.rejected += 1
        if not normalized:
            return 0
        with self.connection() as db:
            # Serialize read/modify/freeze across worker instances and restarts.
            db.execute("BEGIN IMMEDIATE")
            before = db.total_changes
            for row in normalized:
                key = (self.mode, row["session"], row["symbol"])
                existing = db.execute("""SELECT frozen,preopen_source_epoch,
                    preopen_received_epoch,payload FROM opening_context
                    WHERE mode=? AND session=? AND symbol=?""", key).fetchone()
                if existing and existing[0]:
                    continue
                context = json.loads(existing[3]) if existing else self._empty(row)
                preopen_source = existing[1] if existing else None
                preopen_received = existing[2] if existing else None
                continuous = row["policy"]["phase"] == "continuous"
                if continuous:
                    # A reordered receipt cannot make already-seen indicative
                    # evidence appear available before it was actually known.
                    if preopen_received is not None and row["received"].timestamp() < preopen_received:
                        continue
                    self._freeze(row, context)
                else:
                    source, received = row["source"].timestamp(), row["received"].timestamp()
                    if preopen_source is not None and (source <= preopen_source or received < preopen_received):
                        continue
                    indicative = dict(phase="preopen_indicative", price=row["price"],
                                      provider_indicative_open=row["session_open"],
                                      previous_close=row["previous_close"],
                                      source_at=row["source"].isoformat(),
                                      received_at=row["received"].isoformat(),
                                      continuity_id=row["continuity_id"])
                    if context["preopen_first"] is None:
                        context["preopen_first"] = indicative
                    context["preopen_last"] = indicative
                    preopen_source, preopen_received = source, received
                db.execute("""INSERT INTO opening_context VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(mode,session,symbol) DO UPDATE SET
                    frozen=excluded.frozen,preopen_source_epoch=excluded.preopen_source_epoch,
                    preopen_received_epoch=excluded.preopen_received_epoch,payload=excluded.payload
                    WHERE opening_context.frozen=0""",
                           (*key, int(continuous), preopen_source, preopen_received,
                            json.dumps(context, allow_nan=False, separators=(",", ":"))))
            return db.total_changes - before

    def summary(self, session, symbols):
        """Return existing contexts only; querying cannot seed or mutate capture."""
        session = date.fromisoformat(str(session)).isoformat()
        requested = list(dict.fromkeys([symbols] if isinstance(symbols, str) else symbols))
        if any(not isinstance(symbol, str) for symbol in requested):
            raise ValueError("Symbols must be strings")
        result = {}
        if not requested:
            return result
        with self.connection(readonly=True) as db:
            for offset in range(0, len(requested), 500):
                chunk = requested[offset:offset + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = db.execute(f"""SELECT symbol,payload FROM opening_context
                    WHERE mode=? AND session=? AND symbol IN ({placeholders})""",
                                  (self.mode, session, *chunk)).fetchall()
                result.update((symbol, json.loads(payload)) for symbol, payload in rows)
        return result

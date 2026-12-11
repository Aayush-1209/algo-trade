"""Single-user local runtime. Live ingestion never depends on an AI request."""

import json
import logging
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from .auth import parse_callback
from .config import read_settings
from .demo import DEMO_STOCKS, demo_ticks, demo_universe
from .feed import IST
from .market import QuoteBook, percent, quadrant, summarize_chain
from .universe import build_universe
from .observation_store import ObservationStore
from .monitoring import Radar
from .option_radar import OptionRadar
from .level_research import LevelResearch
from .forward_paths import ForwardPaths, in_continuous_session
from .power_guard import RecordingPowerGuard
from .stream_recovery import StreamJournal, StreamRecovery
from .session_phases import observation_session, stock_session_context
from .opening_context import OpeningContext
from .discovery_monitor import allocate
from .oi_encounters import OIEncounters
from .oi_candidate_filter import screen_candidates


class UserError(ValueError):
    """Only intentionally safe messages may reach the browser."""


def clean_watchlist(values):
    if not isinstance(values, list) or len(values) > 20:
        raise UserError("Choose no more than 20 stock symbols.")
    result = []
    for value in values:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]{0,29}", value.strip().upper()):
            raise UserError("Use exchange stock symbols, separated by commas.")
        name = value.strip().upper()
        if name not in result:
            result.append(name)
    return result


class Runtime:
    def __init__(self, root: Path, mode=None, client_factory=None, ticker_factory=None):
        self.root = root
        self.mode = read_settings(root, mode).mode
        self.lock = threading.RLock()
        self.book = QuoteBook()
        self.universe = None
        self.by_stock = {}
        self.stock_names = []
        self.stock_set = set()
        self.watchlist = self._load_watchlist()
        self.manual_watchlist = self.watchlist[:]
        self.publication_symbols = []
        self.late_symbols = []
        self.late_monitoring = None
        self.selected = ""
        self.expiry = ""
        self.chain_contracts = []
        self.monitoring_contracts = {}
        self.tokens = set()
        self.ticker = None
        self.client_factory = client_factory
        self.ticker_factory = ticker_factory
        self.pending = None
        self.generation = 0
        self.authenticated = False
        self.connecting = False
        self.nfo_enabled = None
        self.error = None
        self.stopped = threading.Event()
        self.demo_thread = None
        self.observation_thread = None
        self.capture_session = secrets.token_hex(8)
        self.observations = ObservationStore(root / "data" / "observations.sqlite3", mode=self.mode)
        self.radar_engine = Radar(root / "data" / "events.sqlite3", mode=self.mode)
        self.option_radar = OptionRadar(self.observations, self.radar_engine)
        self.level_research = LevelResearch(self.observations, root / "data" / "level_research.sqlite3",
                                            mode=self.mode, run_id=self.capture_session)
        self.forward_paths = ForwardPaths(root / "data", mode=self.mode)
        self.opening_context = None
        self.opening_context_status = "waiting for observations"
        try:
            self.opening_context = OpeningContext(root / "data" / "opening_context.sqlite3", mode=self.mode)
        except Exception:
            self.opening_context_status = "Opening recorder unavailable"
        self.discovery_report = None
        self.discovery_references = ()
        self.discovery_activation_lock = threading.Lock()
        self.discovery_monitoring = {}
        self.discovery_activation = dict(state="waiting", report_id=None, target_session=None,
                                         checked_at=None, reason="Waiting for today's prepared discovery report")
        self.oi_encounters = OIEncounters(self.observations, root / "data" / "oi_encounters.sqlite3",
                                         mode=self.mode, run_id=self.capture_session)
        self.oi_encounter_status = "Waiting for a prepared discovery report"
        self.option_events = []
        self.window_cache = {}
        self.radar = []
        self.archive_status = {"status": "waiting", "file": "data/observations.sqlite3", "sample_seconds": 60}
        self.publication = None
        self.publication_callback = None
        self.power_guard = RecordingPowerGuard()
        self.stream_recovery = StreamRecovery()
        self.last_guard_poll = None
        self.stream_journal = StreamJournal(root / "data" / "events.sqlite3", self.mode, self.capture_session)
        self.events = self.stream_journal.recent()
        self._record("Workspace ready", "Credentials are read only by the local Python server.")

    def _record(self, title, detail):
        with self.lock:
            event = {"time": datetime.now(IST).isoformat(), "title": title, "detail": detail}
            self.stream_journal.add(event)
            self.events.insert(0, event)
            self.events = self.events[:20]

    def _load_watchlist(self):
        if self.mode == "demo":
            return list(DEMO_STOCKS)
        try:
            return clean_watchlist(json.loads((self.root / "runtime" / "watchlist.json").read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            return []

    def start(self):
        if self.mode == "demo":
            self._install_universe(demo_universe(datetime.now(IST).date()))
            self.selected = self.watchlist[0]
            self._configure_selection()
            self.book.connection(True)
            self._record("Synthetic feed started", "Fictional symbols and prices. No broker connection.")
            self.demo_thread = threading.Thread(target=self._demo_loop, daemon=True)
            self.demo_thread.start()
        self.observation_thread = threading.Thread(target=self._observation_loop, daemon=True, name="market-observation-writer")
        self.observation_thread.start()

    def _observation_loop(self):
        try:
            while not self.stopped.is_set():
                self._check_stream()
                self.stream_journal.flush()
                try:
                    if self.publication_callback and self.mode == "live":
                        self.publication_callback()
                    self.capture_observations()
                except Exception:
                    # Storage failure must not interrupt quotes or expose file/broker details.
                    with self.lock:
                        self.archive_status["status"] = "Recording needs attention; rolling comparisons paused"
                        self.window_cache = {}
                        self.radar = []
                self.stopped.wait(5)
        finally:
            self.power_guard.update(False)

    def _check_stream(self):
        wall, now = datetime.now(IST), time.monotonic()
        with self.lock:
            phases = stock_session_context(wall)
            open_session = (self.mode == "live" and self.authenticated and bool(self.tokens)
                            and phases["recovery_expected"])
            self.power_guard.update(self.mode == "live" and self.authenticated and bool(self.tokens)
                                    and phases["capture_window"])
            guard = self.stream_recovery
            session = wall.date() if open_session and len(self.tokens) >= 2 else None
            if session and guard.armed_day == session and self.last_guard_poll is not None:
                gap = (wall - self.last_guard_poll).total_seconds()
                if gap > guard.silence_seconds:
                    self._record("Recorder pause observed", f"{int(gap)} seconds elapsed between recorder checks.")
                    # Allow pending transport callbacks to run immediately after a machine resumes.
                    guard.armed_since = max(guard.armed_since, now - guard.silence_seconds + 15)
            self.last_guard_poll = wall
            guard.arm(session, now)
            action = guard.action(now)
            if not action or guard.queued or self.ticker is None:
                return
            guard.queued = True
            ticker, generation = self.ticker, self.generation

        def recover():
            with self.lock:
                guard.queued = False
                now = time.monotonic()
                if (generation != self.generation or ticker is not self.ticker or self.stopped.is_set()
                        or len(self.tokens) < 2 or not stock_session_context(datetime.now(IST))["recovery_expected"]
                        or guard.action(now) != action):
                    return
                if (action == "drop") != ticker.is_connected():
                    return
                guard.attempts += 1
                guard.last_attempt = now
                self._record("Automatic stream recovery", "Cycling the silent transport through Kite retry."
                             if action == "drop" else "Starting another connection after native retries ended.")
                try:
                    if action == "drop":
                        # Kite uses this same protocol method for missed pongs. KiteTicker.close()
                        # disables retry, so using it here would leave the ticker disconnected.
                        ticker.ws.dropConnection(abort=True)
                    else:
                        # Only reached after on_noreconnect: no native retry remains scheduled.
                        ticker.stop_retry()
                        guard.transition("SDK reconnecting", now)
                        ticker.connect(threaded=True)
                except Exception:
                    self._record("Stream recovery needs attention", "The connection could not be recycled.")
                    guard.transition("waiting for quotes" if ticker.is_connected() else "SDK retries exhausted", now)

        try:
            from twisted.internet import reactor
            reactor.callFromThread(recover)
        except Exception:
            with self.lock:
                guard.queued = False
                guard.last_attempt = now
                self._record("Stream recovery needs attention", "The transport loop did not accept the reconnect request.")

    def capture_observations(self):
        """Capture outside the ticker callback; persistence never holds the quote lock."""
        with self.lock:
            self._configure_selection()
            baskets = dict(self.monitoring_contracts)
            book = self.book.snapshot()
            records = []
            identities = {}
            generation = self.generation
            candidate_filters = screen_candidates(self.discovery_report, self.universe, book["quotes"], datetime.now(IST)) if self.mode == "live" else {}
            if self.universe:
                contracts = {c.token: c for c in self.universe.contracts}
                equities = {token: name for name, token in self.universe.equities.items()}
                for token, quote in book["quotes"].items():
                    if quote["quality"] != "fresh":
                        continue
                    contract = contracts.get(token)
                    name = contract.underlying if contract else equities.get(token)
                    if not name:
                        continue
                    identity = contract.identity if contract else f"NSE:{name}:EQ"
                    records.append(dict(quote, identity=identity, symbol=name,
                        kind=contract.kind if contract else "EQ", expiry=contract.expiry.isoformat() if contract else None,
                        strike=float(contract.strike) if contract else 0, lot_size=contract.lot_size if contract else 1,
                        continuity_id=self._continuity_id(quote)))
                    records[-1]["market_session"] = observation_session(
                        records[-1], cash_cas_eligible=name in self.stock_set if not contract else None)
                    if contract and contract.kind == "FUT":
                        identities[name] = contract
        written = self.observations.record(records)
        captured_at = datetime.now(IST).isoformat()
        with self.lock:
            self.archive_status.update(last_capture=captured_at, observed=len(records), written=written)
            if written:
                self.archive_status["last_write"] = captured_at
        self.forward_paths.capture(records)
        try:
            if self.opening_context is not None:
                self.opening_context.capture(records)
                self.opening_context_status = "recording sampled opening context"
        except Exception:
            # Opening research cannot interrupt market recording or legacy alerts.
            self.opening_context_status = "Opening recorder unavailable"
        try:
            self.oi_encounters.evaluate(candidate_filters=candidate_filters)
            self.oi_encounter_status = "Observing completed cash minutes"
        except Exception:
            self.oi_encounter_status = "OI encounter research unavailable"
        cash_continuity = {r["symbol"]: r["continuity_id"] for r in records if r["kind"] == "EQ"}
        try:
            self.level_research.evaluate(baskets, {s:c for s,c in cash_continuity.items() if s in self.watchlist})
        except Exception:
            # Optional research must never stop the recorder or existing alerts.
            self.level_research.status = "Research tracker unavailable"
        option_events = self.option_radar.evaluate(baskets, cash_continuity) if cash_continuity else []
        windows = {name: {str(minutes): self.observations.comparison(contract.identity, minutes=minutes)
                          for minutes in (5, 15, 30)} for name, contract in identities.items()}
        with self.lock:
            if generation != self.generation:
                return
            latest = self.book.snapshot()["quotes"]
            as_of = datetime.now(IST)
            windows = {name: self._current_windows(contract, latest.get(contract.token), windows[name], as_of)
                       for name, contract in identities.items()}
        radar_windows = windows
        if self.mode == "live":
            radar_windows = {
                name: {key: comparison for key, comparison in choices.items()
                       if in_continuous_session(comparison.get("current_time"))
                       and in_continuous_session(comparison.get("baseline_time"))}
                for name, choices in windows.items()
            } if in_continuous_session(as_of) else {}
        radar = self.radar_engine.evaluate(radar_windows)
        with self.lock:
            if generation != self.generation:
                return
            self.window_cache = windows
            self.radar = radar
            self.option_events = option_events
            self.archive_status["status"] = "recording" if records else "waiting for observations"

    def _continuity_id(self, quote):
        return f"{self.capture_session}:{self.generation}:{quote['connection_id']}:{quote['subscription_id']}"

    def _current_windows(self, contract, quote, windows, as_of):
        if not quote or quote["quality"] != "fresh":
            return {}
        continuity = self._continuity_id(quote)
        current_windows = {}
        for minutes, comparison in windows.items():
            endpoint = comparison.get("current")
            if endpoint and endpoint["identity"] == contract.identity and endpoint["continuity_id"] == continuity:
                age = (as_of - datetime.fromisoformat(endpoint["exchange_time"])).total_seconds()
                if 0 <= age <= 60:
                    current_windows[minutes] = comparison
        return current_windows

    def _install_universe(self, universe):
        self.universe = universe
        self.by_stock = {}
        for contract in universe.contracts:
            self.by_stock.setdefault(contract.underlying, []).append(contract)
        self.stock_names = sorted(self.by_stock)
        self.stock_set = set(self.stock_names)

    def _demo_loop(self):
        start = time.monotonic()
        while not self.stopped.is_set():
            with self.lock:
                self.book.update(demo_ticks(self.universe, self.tokens, time.monotonic() - start))
                if not self.chain_contracts:
                    self._configure_selection()
            self.stopped.wait(1)

    def close(self):
        self.stopped.set()
        if self.observation_thread:
            self.observation_thread.join(timeout=10)
        self.disconnect()
        self.stream_journal.flush()
        if self.demo_thread:
            self.demo_thread.join(timeout=2)

    def begin_login(self):
        if self.mode == "demo":
            raise UserError("Demo mode uses synthetic data. Start in live mode to connect Kite.")
        settings = read_settings(self.root, "live")
        if not settings.configured:
            raise UserError("Add KITE_API_KEY and KITE_API_SECRET to your local .env, save it, then connect again.")
        with self.lock:
            if self.connecting or self.authenticated:
                raise UserError("Disconnect the current session before starting another login.")
            state = secrets.token_urlsafe(32)
            self.pending = (state, time.monotonic() + 300, settings)
        query = urlencode({"v": 3, "api_key": settings.api_key,
                           "redirect_params": urlencode({"state": state})})
        return "https://kite.zerodha.com/connect/login?" + query, state

    def complete_login(self, path, cookie):
        with self.lock:
            pending = self.pending
            if not pending or time.monotonic() > pending[1]:
                self.pending = None
                raise UserError("Login expired. Start the Kite login again.")
            if not cookie or not secrets.compare_digest(cookie.encode(), pending[0].encode()):
                raise UserError("Login must finish in the same browser that started it.")
            try:
                request_token = parse_callback(path, pending[0])
            except (ValueError, TypeError):
                raise UserError("Kite login callback was not accepted. Start the login again.") from None
            self.pending = None  # One use, even if the broker later rejects the token.
            self.connecting = True
            self.error = None
            self.generation += 1
            generation = self.generation
        # The HTTP handler runs in a worker; the UI and feed continue independently.
        self._connect(request_token, pending[2], generation)

    def _connect(self, request_token, settings, generation):
        try:
            from kiteconnect import KiteConnect, KiteTicker
            for name in ("kiteconnect", "kiteconnect.ticker", "kiteconnect.connect"):
                logger = logging.getLogger(name)
                logger.addHandler(logging.NullHandler())
                logger.propagate = False
            client = (self.client_factory or KiteConnect)(api_key=settings.api_key, timeout=15)
            session = client.generate_session(request_token, api_secret=settings.api_secret)
            access_token = session["access_token"]
            client.set_access_token(access_token)
            profile = client.profile()
            universe = build_universe(client.instruments("NSE"), client.instruments("NFO"), datetime.now(IST).date())
            if not universe.stocks:
                raise UserError("No stock F&O contracts matched. The instrument mapping needs inspection.")
            ticker = (self.ticker_factory or KiteTicker)(settings.api_key, access_token,
                       reconnect=True, reconnect_max_tries=10, reconnect_max_delay=30, connect_timeout=15)
            with self.lock:
                if generation != self.generation:
                    return
                self._install_universe(universe)
                self.nfo_enabled = "NFO" in profile.get("exchanges", [])
                self.authenticated = True
                self.connecting = False
                self.ticker = ticker
                self.stream_recovery = StreamRecovery()
                valid = [name for name in self.watchlist if name in self.stock_set]
                self.selected = valid[0] if valid else ""
                self._configure_selection()
                self._wire_ticker(ticker, generation)
                ticker.connect(threaded=True)
                self._record("Kite login verified", "Stock F&O master loaded. Waiting for subscribed market data.")
        except Exception as exc:
            failed_ticker = None
            with self.lock:
                if generation != self.generation:
                    return
                failed_ticker, self.ticker = self.ticker, None
                self.connecting = False
                self.authenticated = False
                self.book.connection(False)
                self.error = str(exc) if isinstance(exc, UserError) else f"Kite connection failed ({type(exc).__name__}). Check the data plan, login and network."
                self._record("Connection needs attention", self.error)
            if failed_ticker:
                from twisted.internet import reactor
                reactor.callFromThread(failed_ticker.close)

    def _wire_ticker(self, ticker, generation):
        def connected(ws, response):
            with self.lock:
                if generation != self.generation:
                    return
                self.book.connection(True)
                self.stream_recovery.transition("waiting for quotes", time.monotonic())
                self.error = None
                # A watchlist may change while disconnected. Reconcile the SDK's
                # remembered subscriptions before its automatic resubscription.
                obsolete = set(ws.subscribed_tokens) - self.tokens
                if obsolete:
                    ws.unsubscribe(list(obsolete))
                if self.tokens:
                    ws.subscribe(list(self.tokens))
                    ws.set_mode(ws.MODE_FULL, list(self.tokens))
            self._record("Market stream connected", "Fresh observations establish new session baselines.")

        def ticks(ws, values):
            received, received_at = time.monotonic(), datetime.now(IST)
            with self.lock:
                if generation != self.generation or not self.book.connected:
                    return
                if self.book.update(values, now=received, wall=received_at):
                    self.stream_recovery.tick(received, received_at)
                if not self.chain_contracts:
                    self._configure_selection()

        def disconnected(ws, *args):
            with self.lock:
                if generation != self.generation:
                    return
                if self.book.connected:
                    self._record("Market stream disconnected", "Waiting for the broker client's automatic retry.")
                self.book.connection(False)
                self.stream_recovery.transition("SDK reconnecting", time.monotonic())

        def retrying(ws, attempts):
            with self.lock:
                if generation != self.generation:
                    return
                disconnected(ws)
                self.stream_recovery.sdk_retries = attempts
                self._record("Kite reconnect attempt", f"Native retry {attempts}.")

        def exhausted(ws):
            with self.lock:
                if generation != self.generation:
                    return
                self.book.connection(False)
                self.stream_recovery.transition("SDK retries exhausted", time.monotonic())
                self._record("Kite retries exhausted", "Recovery checks continue during the regular market session.")

        def error(ws, code, reason):
            disconnected(ws)
            with self.lock:
                if generation == self.generation:
                    self.error = "Stream interrupted. Check paid market-data access, session validity and network."

        ticker.on_connect, ticker.on_ticks = connected, ticks
        ticker.on_close, ticker.on_reconnect, ticker.on_noreconnect = disconnected, retrying, exhausted
        ticker.on_error = error

    def _set_tokens(self, tokens):
        before = self.tokens
        self.tokens = set(tokens)
        self.book.subscriptions(self.tokens)
        if self.ticker and self.tokens != before:
            ticker, generation = self.ticker, self.generation
            removed, added = before - self.tokens, self.tokens - before

            def apply():
                with self.lock:
                    if generation != self.generation or not ticker.is_connected():
                        return
                    if removed:
                        ticker.unsubscribe(list(removed))
                    if added:
                        ticker.subscribe(list(added))
                        ticker.set_mode(ticker.MODE_FULL, list(added))
            # SDK WebSocket writes must run on Twisted's own event-loop thread.
            from twisted.internet import reactor
            reactor.callFromThread(apply)

    def _configure_selection(self, refresh=False):
        if not self.universe:
            return
        today = datetime.now(IST).date()
        if self.discovery_report and self.discovery_report.get("target_session") != today.isoformat():
            self.discovery_report = None
            self.discovery_references = ()
        valid = [name for name in self.watchlist if name in self.stock_set]
        self.monitoring_contracts = {name: contracts for name, contracts in self.monitoring_contracts.items()
                                    if name in valid and contracts and contracts[0].expiry >= today}
        quotes = self.book.snapshot()["quotes"]
        tokens = []
        for name in valid:
            tokens.append(self.universe.equities[name])
            futures = sorted((c for c in self.by_stock[name] if c.kind == "FUT" and c.expiry >= today), key=lambda c: c.expiry)
            if futures:
                tokens.append(futures[0].token)
            # Freeze each near-money basket until explicit refresh/expiry. Opening a
            # different detail page must not unsubscribe the other watched stocks.
            if name not in self.monitoring_contracts or (refresh and name == self.selected):
                options = [c for c in self.by_stock[name] if c.kind in {"CE", "PE"} and c.expiry >= today]
                quote = quotes.get(self.universe.equities[name])
                if options and quote and quote["quality"] == "fresh":
                    nearest = min(c.expiry for c in options)
                    options = [c for c in options if c.expiry == nearest]
                    strikes = sorted({c.strike for c in options}, key=lambda strike: (abs(float(strike) - quote["price"]), strike))[:11]
                    self.monitoring_contracts[name] = [c for c in options if c.strike in strikes]
            tokens.extend(c.token for c in self.monitoring_contracts.get(name, []))
        previous_chain = self.chain_contracts
        self.chain_contracts = []
        if self.selected and self.selected in valid:
            options = [c for c in self.by_stock[self.selected] if c.kind in {"CE", "PE"} and c.expiry >= today]
            expiries = sorted({c.expiry.isoformat() for c in options})
            self.expiry = self.expiry if self.expiry in expiries else (expiries[0] if expiries else "")
            options = [c for c in options if c.expiry.isoformat() == self.expiry]
            quote = quotes.get(self.universe.equities[self.selected])
            if (not refresh and previous_chain and previous_chain[0].underlying == self.selected
                    and previous_chain[0].expiry.isoformat() == self.expiry):
                self.chain_contracts = previous_chain
            elif quote and quote["quality"] == "fresh":
                strikes = sorted({c.strike for c in options}, key=lambda strike: (abs(float(strike) - quote["price"]), strike))[:11]
                self.chain_contracts = [c for c in options if c.strike in strikes]
            tokens.extend(c.token for c in self.chain_contracts)
        tokens, self.discovery_monitoring = allocate(
            self.discovery_report, self.universe, tokens, quotes, today.isoformat(),
            priority_symbols=self.manual_watchlist+self.publication_symbols,
            installed_references=self.discovery_references)
        self._set_tokens(tokens)

    def use_discovery(self, report):
        """Activate today's independent cohort without replacing lists or pins."""
        # Preparation and a manual refresh may race. Keep install/read/cache
        # publication in order without blocking quote callbacks on SQLite IO.
        with self.discovery_activation_lock:
            return self._use_discovery(report)

    def _use_discovery(self, report):
        now=datetime.now(IST)
        cash_policy=stock_session_context(now)["cash"]
        if (self.mode != "live" or not report or report.get("target_session") != now.date().isoformat()
                or not cash_policy.get("continuous_end")):
            return False
        if now >= datetime.fromisoformat(cash_policy["continuous_end"]):
            self._discovery_activation("session_closed", report, "Cash session ended; new references will not be activated today")
            return False
        with self.lock:
            if self.discovery_report and self.discovery_report.get("id")==report.get("id"):
                self._discovery_activation("active", report, "Frozen references installed; subscriptions follow available capacity")
                return True
        try:
            self.oi_encounters.install(report,now.isoformat())
            installed = self.oi_encounters.report(report["target_session"], limit=1)
            parents = installed.get("parents", [])
            if installed.get("parent_count") != len(parents):
                raise ValueError("Installed discovery references are unavailable")
            references = tuple({key: parent[key] for key in ("session", "symbol", "identity", "level")}
                               for parent in parents)
        except Exception:
            # Do not expose arbitrary database/provider exception text. This
            # state is independent of the per-minute observer status, which can
            # legitimately say it is evaluating even with no installed parents.
            self._discovery_activation("failed", report, "Discovery references could not be installed; broad OI monitoring is inactive. The app will retry automatically.")
            return False
        with self.lock:
            previous = self.discovery_report, self.discovery_references
            self.discovery_report=report
            self.discovery_references=references
            try:
                self._configure_selection()
            except Exception:
                self.discovery_report, self.discovery_references = previous
                self._discovery_activation("failed", report, "Discovery subscriptions could not be configured. The app will retry automatically.")
                return False
            self._discovery_activation("active", report, "Frozen references installed; subscriptions follow available capacity")
        return True

    def _discovery_activation(self, state, report, reason):
        with self.lock:
            changed = (self.discovery_activation.get("state"), self.discovery_activation.get("report_id")) != (state, (report or {}).get("id"))
            self.discovery_activation = dict(state=state, report_id=(report or {}).get("id"),
                                             target_session=(report or {}).get("target_session"),
                                             checked_at=datetime.now(IST).isoformat(), reason=reason)
            if changed and state == "failed":
                self._record("OI discovery activation needs attention", reason)

    def discovery_preparation_failed(self):
        with self.lock:
            # A later preparation failure must not imply an already installed
            # cohort stopped recording. Status remains separate from capture.
            if not self.discovery_report:
                self._discovery_activation("failed", None, "Discovery preparation could not complete; broad OI monitoring is inactive. The app will retry automatically.")

    def discovery_coverage(self):
        with self.lock:
            result=dict(self.discovery_monitoring)
            quotes=self.book.snapshot()["quotes"]
            result["quotes"]={symbol:quotes.get(self.universe.equities.get(symbol))
                              for symbol in result.get("cash_symbols",[])} if self.universe else {}
            result["observer_status"]=self.oi_encounter_status
            result["activation"]=dict(self.discovery_activation)
            result["active_report_id"]=(self.discovery_report or {}).get("id")
            result["active_session"]=(self.discovery_report or {}).get("target_session")
            result["candidate_filters"]=screen_candidates(self.discovery_report, self.universe, quotes, datetime.now(IST)) if self.mode == "live" else {}
            return result

    def set_watchlist(self, values):
        names = clean_watchlist(values)
        with self.lock:
            if self.universe:
                invalid = [name for name in names if name not in self.stock_set]
                if invalid:
                    raise UserError("Not in the current stock F&O master: " + ", ".join(invalid))
            if self.mode == "live":
                folder = self.root / "runtime"
                folder.mkdir(exist_ok=True)
                temporary = folder / "watchlist.tmp"
                temporary.write_text(json.dumps(names), encoding="utf-8")
                temporary.replace(folder / "watchlist.json")
            self.manual_watchlist = names
            self.watchlist = list(dict.fromkeys(self.publication_symbols + self.late_symbols + names))
            if self.selected not in self.watchlist:
                self.selected = self.watchlist[0] if self.watchlist else ""
                self.expiry = ""
            self._configure_selection()
            self._record("Watchlist updated", f"{len(names)} selected stocks; up to 11 nearby option strikes monitored for each stock.")

    def use_publication(self, publication):
        """Published selections and manual pins have separate ownership and storage."""
        names = clean_watchlist(publication.get("symbols", [])) if publication else []
        with self.lock:
            self.publication = publication
            self.publication_symbols = names
            self.watchlist = list(dict.fromkeys(names + self.late_symbols + self.manual_watchlist))
            if self.selected not in self.watchlist:
                self.selected = self.watchlist[0] if self.watchlist else ""
                self.expiry = ""
            self._configure_selection()

    def use_late_monitoring(self, cohort):
        """Add a separately timed scan without replacing evening selections or manual pins."""
        names = clean_watchlist(cohort.get("symbols", [])) if cohort else []
        with self.lock:
            self.late_monitoring = cohort
            self.late_symbols = names
            self.watchlist = list(dict.fromkeys(self.publication_symbols + names + self.manual_watchlist))
            if self.selected not in self.watchlist:
                self.selected = self.watchlist[0] if self.watchlist else ""
                self.expiry = ""
            self._configure_selection()

    def select(self, symbol, expiry=""):
        with self.lock:
            if not self.universe or symbol not in self.watchlist or symbol not in self.stock_set:
                raise UserError("Select a stock from the connected watchlist.")
            expiries = {c.expiry.isoformat() for c in self.by_stock[symbol] if c.kind != "FUT" and c.expiry >= datetime.now(IST).date()}
            if expiry and expiry not in expiries:
                raise UserError("Select an available expiry for this stock.")
            self.selected, self.expiry = symbol, expiry
            self._configure_selection(refresh=True)

    def disconnect(self):
        with self.lock:
            self.generation += 1
            ticker, self.ticker = self.ticker, None
            if ticker:
                self._record("Broker session ended", "Server stopped." if self.stopped.is_set() else "Disconnected locally.")
            self.stream_recovery = StreamRecovery()
            self.pending = None
            self.authenticated = self.connecting = False
            self.nfo_enabled = None
            self.universe = None
            self.by_stock = {}
            self.stock_names = []
            self.stock_set = set()
            self.chain_contracts = []
            self.monitoring_contracts = {}
            self.window_cache = {}
            self.radar = []
            self.selected = self.expiry = ""
            self.tokens = set()
            self.book.subscriptions([])
            self.book.connection(False)
        if ticker:
            from twisted.internet import reactor
            reactor.callFromThread(ticker.close)

    def snapshot(self):
        as_of = datetime.now(IST)
        with self.lock:
            opening_symbols = self.watchlist[:]
        openings = {}
        try:
            if self.opening_context is not None:
                openings = self.opening_context.summary(as_of.date().isoformat(), opening_symbols)
        except Exception:
            self.opening_context_status = "Opening recorder unavailable"
        with self.lock:
            book = self.book.snapshot()
            quotes = book.pop("quotes")
            rows = []
            visible_windows = {}
            today = as_of.date()
            session_context = stock_session_context(as_of)
            for name in self.watchlist:
                equity = quotes.get(self.universe.equities.get(name)) if self.universe else None
                futures = sorted((c for c in self.by_stock.get(name, []) if c.kind == "FUT" and c.expiry >= today), key=lambda c: c.expiry)
                contract = futures[0] if futures else None
                future = quotes.get(contract.token) if contract else None
                eligible = future and future["quality"] == "fresh"
                basis = None
                if equity and future and equity["quality"] == future["quality"] == "fresh":
                    skew = abs((datetime.fromisoformat(equity["exchange_time"]) - datetime.fromisoformat(future["exchange_time"])).total_seconds())
                    if skew <= 5:
                        basis = percent(future["price"], equity["price"])
                monitored = self.monitoring_contracts.get(name, [])
                monitor_count = sum(c.kind in {"CE", "PE"} and bool(monitored) and c.expiry == monitored[0].expiry
                                    for c in self.by_stock.get(name, []))
                chain_status = summarize_chain(monitored, quotes, monitor_count)
                visible_windows[name] = self._current_windows(contract, future, self.window_cache.get(name, {}), as_of)
                rows.append({"symbol": name, "company_name": self.universe.company_names.get(name, name) if self.universe else name,
                             "opening_context": openings.get(name),
                             "equity": equity, "future": future, "windows": visible_windows[name],
                             "monitoring_chain": {k: v for k, v in chain_status.items() if k != "rows"},
                             "future_identity": contract.identity if contract else None,
                             "future_symbol": contract.symbol if contract else None,
                             "expiry": contract.expiry.isoformat() if contract else None,
                             "basis_pct": basis, "activity": quadrant(future["session_price_pct"], future["session_oi_pct"]) if eligible else "Unavailable"})
            selected_options = [c for c in self.by_stock.get(self.selected, []) if c.kind != "FUT" and c.expiry >= today]
            full_count = sum(c.expiry.isoformat() == self.expiry for c in selected_options)
            chain = summarize_chain(self.chain_contracts, quotes, full_count)
            settings = read_settings(self.root, self.mode)
            return {"mode": self.mode, "now": datetime.now(IST).isoformat(), "configured": settings.configured,
                    "authenticated": self.authenticated, "connecting": self.connecting,
                    "nfo_enabled": self.nfo_enabled, "error": self.error, "health": book,
                    "universe_count": len(self.stock_names),
                    "contract_count": len(self.universe.contracts) if self.universe else 0,
                    "unmatched_count": self.universe.unmatched_count if self.universe else 0,
                    "invalid_count": self.universe.invalid_count if self.universe else 0,
                    "watchlist": self.watchlist[:], "manual_watchlist": self.manual_watchlist[:],
                    "publication_symbols": self.publication_symbols[:], "rows": rows,
                    "candidate_filters": screen_candidates(self.discovery_report, self.universe, quotes, as_of) if self.mode == "live" else None,
                    "unmapped_watchlist": [name for name in self.watchlist if name not in self.stock_set] if self.universe else [],
                    "selected": self.selected, "expiry": self.expiry,
                    "expiries": sorted({c.expiry.isoformat() for c in selected_options}),
                    "chain": chain, "events": self.events[:],
                    "option_radar": [e for e in self.option_events if self.book.connected and e["symbol"] in self.watchlist
                                     and 0 <= (datetime.now(IST) - datetime.fromisoformat(e["confirmed_at"])).total_seconds() < 65],
                    "radar": [item for item in self.radar
                              if str(item["window_minutes"]) in visible_windows.get(item["symbol"], {})],
                    "observation_storage": dict(self.archive_status),
                    "cold_storage": dict(self.observations.cold_status),
                    "oi_trial_storage": self.option_radar.trials.status,
                    "level_research_storage": self.level_research.status,
                    "opening_context_storage": self.opening_context_status,
                    "session_context": session_context,
                    "stream_recovery": dict(self.stream_recovery.snapshot(time.monotonic()),
                                            regular_session=session_context["recovery_expected"]),
                    "sleep_guard": self.power_guard.status,
                    "publication": self.publication,
                    "late_monitoring": self.late_monitoring,
                    "baseline": "Price/OI changes since the first aligned observation in this connection; reset after reconnect.",
                    "units": "OI and volume shown in provider units; unit reconciliation is pending.",
                    "restrictions": "Broker master membership only; exchange calendar, bans and settlement eligibility are not yet reconciled."}

    def history(self, symbol, minutes=15):
        with self.lock:
            if symbol not in self.watchlist or minutes not in (5, 15, 30):
                raise UserError("Select a watched stock and a 5, 15 or 30 minute comparison.")
            futures = sorted((c for c in self.by_stock.get(symbol, []) if c.kind == "FUT"
                              and c.expiry >= datetime.now(IST).date()), key=lambda c: c.expiry)
            contract = futures[0] if futures else None
        if not contract:
            return {"symbol": symbol, "rows": [], "reason": "No active futures contract"}
        rows = self.observations.history(contract.identity, limit=240)
        comparison = self.observations.comparison(contract.identity, minutes=minutes)
        with self.lock:
            quote = self.book.snapshot()["quotes"].get(contract.token)
            current = self._current_windows(contract, quote, {str(minutes): comparison}, datetime.now(IST))
        return {"symbol": symbol, "identity": contract.identity, "rows": rows,
                "comparison": current.get(str(minutes), {"available": False, "status": "unavailable",
                    "reason_code": "live_endpoint_unavailable",
                    "reason": "Waiting for a fresh sample from the current futures subscription."})}

    def search(self, query):
        with self.lock:
            return [name for name in self.stock_names if query.upper() in name][:50]

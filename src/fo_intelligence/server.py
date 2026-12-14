"""Loopback-only dashboard API; no broker secrets or order methods are exposed."""

import secrets
import re
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from fastapi.exceptions import RequestValidationError

from .runtime import Runtime, UserError
from .research_store import ResearchStore
from .screening import sample_dataset, screen
from .feed import IST
from .bhavcopy import import_session
from .evening_job import EveningJob, preserved_publication
from . import evening_pairs
from .late_monitoring import LateMonitoring
from .archive_replay import ArchiveReplay
from .cold_archive import ArchiveError
from .paper_journal import JournalStore, JournalConflict, JournalNotFound, validate_plan
from .paper_evidence import capture_paper_evidence
from .paper_sources import EventSources
from .watch_research import WatchResearch
from .discovery_service import DiscoveryService
from .oi_review import event_trail, review_report

ORIGIN = "http://127.0.0.1:8765"


class WatchlistBody(BaseModel):
    symbols: list[str] = Field(max_length=20)


class EodImportBody(BaseModel):
    session: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    cash_csv: str = Field(min_length=1, max_length=12_000_000)
    fo_csv: str = Field(min_length=1, max_length=24_000_000)


class EodScanBody(BaseModel):
    session: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    limit: int = Field(default=15, ge=1, le=20)
    strategy: Literal["oi_reversal", "oi_dominance", "momentum"] = "oi_reversal"


class ScheduleBody(BaseModel):
    enabled: bool = Field(strict=True)


class PairReplayBody(BaseModel):
    session: date
    limit: int = Field(default=15, ge=1, le=20)
    dominant: bool = Field(default=True, strict=True)


class BacktestBody(BaseModel):
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    limit: int = Field(default=15, ge=1, le=20)
    cost_bps: float = Field(default=0, ge=0, le=1000, allow_inf_nan=False)
    holdout_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class SelectionBody(BaseModel):
    symbol: str = Field(max_length=30)
    expiry: str = Field(default="", max_length=10)


class FavouriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)


class JournalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: dict


class JournalEventBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["amend", "entry", "exit", "cancel", "note"]
    details: dict
    expected_revision: int = Field(strict=True, ge=0)


def create_app(root=None, mode=None, runtime=None):
    root = Path(root or Path.cwd()).resolve()
    runtime = runtime or Runtime(root, mode)
    research = ResearchStore(root / "data" / "research.sqlite3")
    late_monitoring = LateMonitoring(research, mode=runtime.mode)
    archive_replay = ArchiveReplay(root / "data" / "recording_archive", runtime.mode)
    journal = JournalStore(root / "data" / "workspace.sqlite3", mode=runtime.mode)
    paper_sources = EventSources(runtime.radar_engine.path, mode=runtime.mode)
    watch_research = WatchResearch(root / "data" / "workspace.sqlite3", mode=runtime.mode)
    discovery = DiscoveryService(root, mode=runtime.mode)
    discovery_stopped = threading.Event()
    discovery_wake = threading.Event()
    review_lock = threading.Lock()
    csrf = secrets.token_urlsafe(32)
    publication_lock = threading.Lock()

    def activate_today():
        if runtime.mode != "live":
            return
        today = datetime.now(IST).date().isoformat()
        with publication_lock:
            publication = research.publication_for(today)
            if publication and (not runtime.publication or runtime.publication.get("run_id") != publication.get("run_id")):
                active = research.activate_publication(today)
                runtime.use_publication(active or publication)
            elif not publication and runtime.publication and runtime.publication.get("target_session") != today:
                runtime.use_publication(None)
            cohort = late_monitoring.for_session(today)
            if ((cohort or {}).get("id") != (runtime.late_monitoring or {}).get("id")):
                runtime.use_late_monitoring(cohort)

    runtime.publication_callback = activate_today

    def prepare_discovery(force=False):
        result=discovery.refresh(force=force)
        today=datetime.now(IST).date().isoformat()
        active=discovery.status(today)
        if active.get("report") and not active.get("stale"):
            runtime.use_discovery(active["report"])
        return result

    def discovery_loop():
        while not discovery_stopped.is_set():
            discovery_wake.clear()
            try:
                prepare_discovery()
            except Exception:
                # Independent preparation must not stop the original feed.
                runtime.discovery_preparation_failed()
            discovery_wake.wait(60)

    discovery_thread=threading.Thread(target=discovery_loop,daemon=True,name="oi-discovery-preparation")

    replay_lock = threading.Lock()

    def record_pair(result):
        # A missing archive must never invalidate the primary watchlist.
        try:
            pair = evening_pairs.record_scan(research, result)
            study = "Forward" if pair["study"] == "forward" else "Replay"
            counts = [len(pair[side]["picks"]) for side in evening_pairs.SIDES]
            note = pair.get("reason") or "Compare under Forward record."
            result["pair_message"] = f"{study} comparison · {counts[0]} momentum · {counts[1]} reversal. {note}"
        except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
            result["pair_message"] = "Comparison unavailable. Check saved daily files and OI coverage, then rescan."

    def run_and_publish(session, limit=15, preserve=False, strategy="oi_dominance"):
        result = research.scan_eod(session, limit=limit, strategy=strategy)
        if (runtime.mode == "live" and result.get("publication_eligible")
                and result["next_session"] > datetime.now(IST).date().isoformat()):
            with publication_lock:
                retained = preserved_publication(research, session) if preserve else None
                if retained:
                    result = retained
                else:
                    result["publication"] = research.publish(result["id"])
        if runtime.mode == "live":
            record_pair(result)
        activate_today()
        discovery_wake.set()
        return result

    def fetch_session(session):
        result=import_session(research, root / "data" / "bhavcopy", session)
        discovery_wake.set()
        return result

    job = EveningJob(research, fetch_session, lambda session: run_and_publish(session, preserve=True),
                     live=runtime.mode == "live", record_retained=record_pair)

    @asynccontextmanager
    async def lifespan(app):
        runtime.start()
        if runtime.mode == "live":
            # Handle a server update or an interrupted scan after a successful publication.
            queued = research.next_publication(datetime.now(IST).date().isoformat())
            if queued:
                pending = research.get(queued["run_id"])
                if pending:
                    record_pair(pending)
        job.start()
        discovery_thread.start()
        try:
            yield
        finally:
            discovery_stopped.set()
            discovery_wake.set()
            discovery_thread.join(timeout=10)
            job.close()
            try:
                runtime.close()
            finally:
                archive_replay.close()

    app = FastAPI(title="F&O Intelligence", docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.runtime = runtime
    app.state.archive_replay = archive_replay

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        if request.headers.get("host") != "127.0.0.1:8765":
            return JSONResponse({"detail": "Open the dashboard at http://127.0.0.1:8765."}, status_code=403)
        if request.method not in {"GET", "HEAD"}:
            token = request.headers.get("x-csrf-token", "")
            if request.headers.get("origin") != ORIGIN or not secrets.compare_digest(token.encode(), csrf.encode()):
                return JSONResponse({"detail": "Refresh this dashboard before trying again."}, status_code=403)
            limit = 40_000_000 if request.url.path == "/api/research/import" else 16384
            try:
                size = int(request.headers.get("content-length", "0"))
            except ValueError:
                size = limit + 1
            if size < 0 or size > limit or request.headers.get("transfer-encoding"):
                return JSONResponse({"detail": "Request is too large."}, status_code=413)
            if len(await request.body()) > limit:
                return JSONResponse({"detail": "Request is too large."}, status_code=413)
        try:
            response = await call_next(request)
        except Exception:
            # Broker exceptions and URLs must never reach HTTP logs or responses.
            response = JSONResponse({"detail": "The local operation failed. Check the connection panel and retry."}, status_code=500)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(UserError)
    async def user_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        return JSONResponse({"detail": "Invalid input. Check dates, file size and selection limits."}, status_code=422)

    assets = Path(__file__).parent / "web"
    app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/")
    def index():
        return FileResponse(assets / "index.html")

    @app.get("/api/bootstrap")
    def bootstrap():
        return {"csrf": csrf, "redirect_url": ORIGIN + "/kite/callback", "version": "0.4.0",
                "features": {"late_monitoring": True, "paper_journal": True, "watch_research": True,
                             "paper_event_links": True, "level_research": True, "oi_discovery": True,
                             "oi_discovery_pattern_filter": True, "oi_review": True, "oi_review_minute": True,
                             "evening_pairs": runtime.mode == "live"}}

    @app.get("/api/oi-review")
    def oi_review(session: date | None = None, count: int = 1, timing: Literal["strict", "minute"] = "strict"):
        # A slow cold replay must not occupy the recorder lock or block streaming.
        if not review_lock.acquire(blocking=False):
            raise UserError("An OI review is still being read. Retry when it finishes.")
        try:
            return JSONResponse(review_report(root / "data", runtime.mode, session.isoformat() if session else None,
                                              count, timing=timing))
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, OverflowError):
            raise UserError("Unable to read this OI review. Check the recording and review period.") from None
        finally:
            review_lock.release()

    @app.get("/api/oi-review/path")
    def oi_review_path(event: str):
        if not re.fullmatch(r"[0-9a-f]{64}", event):
            raise UserError("Choose a saved OI observation.")
        try:
            return event_trail(root / "data", runtime.mode, event)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, OverflowError):
            raise UserError("This recorded cash path could not be read.") from None

    @app.get("/api/oi-discovery")
    def oi_discovery_status(session: str | None = None, offset: int = 0, pattern_only: bool = False):
        try:
            result=discovery.status(session)
            result["monitoring"]=runtime.discovery_coverage()
            result["active_session"]=result["monitoring"].get("active_session")
            result["encounters"]=runtime.oi_encounters.report(
                session or datetime.now(IST).date().isoformat(), offset=offset, pattern_only=pattern_only)
            return result
        except ValueError:
            raise UserError("Choose a valid discovery session date.") from None

    @app.post("/api/oi-discovery/refresh")
    def refresh_oi_discovery():
        prepare_discovery(force=True)
        return oi_discovery_status()

    @app.get("/api/level-research")
    def level_research(session: str | None = None, symbol: str | None = None, episode: str | None = None,
                       family: str | None = None):
        if symbol and (len(symbol) > 30 or not re.fullmatch(r"[A-Z0-9&.\-]+", symbol)):
            raise UserError("Use an exact exchange stock symbol.")
        if episode and not re.fullmatch(r"[a-f0-9]{64}", episode):
            raise UserError("Choose a saved level observation.")
        if family not in (None, "oi_concentration", "price_only"):
            raise UserError("Choose an OI or price-only research group.")
        try:
            return runtime.level_research.report(session, symbol, connected=runtime.book.connected, episode_id=episode, family=family)
        except ValueError:
            raise UserError("Choose a valid session date.") from None

    @app.get("/api/watch-research")
    def watch_research_board():
        return watch_research.board(research)

    @app.put("/api/favourites/{symbol}")
    def favourite(symbol: str, body: FavouriteBody):
        try:
            return {"favorites": watch_research.set_favorite(symbol, body.enabled)}
        except ValueError as exc:
            raise UserError(str(exc)) from None

    def journal_failure(exc):
        if isinstance(exc, JournalNotFound):
            return JSONResponse({"detail": "Paper decision not found."}, status_code=404)
        if isinstance(exc, JournalConflict):
            return JSONResponse({"detail": str(exc)}, status_code=409)
        raise UserError(str(exc)) from None

    def journal_evidence(plan, original_evidence=None):
        evidence = capture_paper_evidence(runtime, plan)
        # The original discovery is frozen. Later actions must not re-read a changed
        # source row or fail because historical source data has been moved offline.
        if plan.get("source_event_id"):
            discovery = ((original_evidence or {}).get("discovery")
                         if original_evidence is not None else paper_sources.get(plan["source_event_id"]))
            if (not discovery or discovery.get("id") != plan["source_event_id"]
                    or discovery.get("symbol") != plan["symbol"] or discovery.get("mode") != runtime.mode):
                raise ValueError("Choose a saved discovery event for this stock and workspace.")
            evidence["discovery"] = discovery
        run_id = plan.get("source_run_id")
        if run_id:
            run = research.get(run_id) if isinstance(run_id, str) else None
            expected_kind = "real_eod" if runtime.mode == "live" else "synthetic"
            selected = [row for row in (run or {}).get("results", [])
                        if row.get("status") == "selected" and row.get("symbol") == plan.get("symbol")]
            if not run or run.get("kind") != expected_kind or not selected:
                raise ValueError("Choose a stock selected in a saved scan from this workspace.")
            if plan.get("target_session") and plan["target_session"] != run.get("next_session"):
                raise ValueError("The target session must match the linked scan.")
            evidence["scan"] = {key: run.get(key) for key in
                                ("id", "session", "next_session", "strategy_version", "created_at")}
            evidence["scan"]["symbol"] = plan.get("symbol")
        return evidence

    @app.get("/api/journal")
    def journal_list():
        return {"entries": journal.list(limit=100)}

    @app.get("/api/journal/sources")
    def journal_sources(symbol: str | None = None, session: str | None = None):
        try:
            return {"sources": paper_sources.list(symbol=symbol or None, session=session or None),
                    "mode": runtime.mode}
        except ValueError as exc:
            return journal_failure(exc)

    @app.get("/api/journal/sources/{source_id}")
    def journal_source(source_id: str):
        try:
            return paper_sources.get(source_id)
        except ValueError as exc:
            return journal_failure(exc)

    @app.post("/api/journal")
    def journal_create(body: JournalBody):
        try:
            plan = validate_plan(body.plan)
            return journal.create(plan, evidence=journal_evidence(plan))
        except (ValueError, JournalNotFound) as exc:
            return journal_failure(exc)

    @app.get("/api/journal/{identity}")
    def journal_get(identity: str):
        try:
            return journal.get(identity)
        except (ValueError, JournalNotFound) as exc:
            return journal_failure(exc)

    @app.post("/api/journal/{identity}/events")
    def journal_event(identity: str, body: JournalEventBody):
        try:
            current = journal.get(identity)
            plan = dict(current["current_plan"])
            if body.kind == "amend" and isinstance(body.details.get("changes"), dict):
                plan.update(body.details["changes"])
            if body.kind == "entry" and body.details.get("contract"):
                plan["contract"] = body.details["contract"]
            plan = validate_plan(plan)
            return journal.append(identity, body.kind, body.details, body.expected_revision,
                                  evidence=journal_evidence(plan, original_evidence=current["evidence"]))
        except (ValueError, JournalNotFound) as exc:
            return journal_failure(exc)

    @app.get("/api/research")
    def research_status():
        return {"storage": "data/research.sqlite3", "runs": research.recent(),
                "live_scanning": False, "real_eod_scanning": True, "evening_oi_ranking": True,
                "evening_dominance": True,
                "eod": research.eod_status(), "schedule": job.state(),
                "message": "Import official NSE cash and derivatives UDiFF CSVs for completed sessions. Real EOD research uses imported files; broker history downloading is not yet connected."}

    @app.post("/api/research/import")
    def import_eod(body: EodImportBody):
        try:
            result=research.import_eod(body.cash_csv, body.fo_csv, body.session)
            discovery_wake.set()
            return result
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.post("/api/research/scan")
    def scan_eod(body: EodScanBody):
        try:
            return run_and_publish(body.session, body.limit, strategy=body.strategy)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.post("/api/research/fetch")
    def fetch_eod(body: EodScanBody):
        try:
            return fetch_session(body.session)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.put("/api/research/schedule")
    def schedule(body: ScheduleBody):
        try:
            return job.set_enabled(body.enabled)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.get("/api/research/calendar")
    def calendar(session: str):
        from .sessions import next_session, calendar_info
        try:
            return {"next_session": next_session(session), "calendar": calendar_info()}
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.post("/api/backtests")
    def backtest(body: BacktestBody):
        from .backtest import run_backtest
        try:
            return run_backtest(research, body.start, body.end, body.limit, body.cost_bps, body.holdout_start)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.get("/api/evening-pairs")
    def compare_evenings(study: Literal["forward", "replay"] = "forward", limit: int = 15,
                         cost_bps: float = 0, start: date | None = None, end: date | None = None,
                         dominant: bool = True):
        if runtime.mode != "live":
            raise UserError("Open the live workspace to compare evening research.")
        try:
            return evening_pairs.report(research, study, limit, cost_bps,
                                        start and start.isoformat(), end and end.isoformat(), dominant=dominant)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.get("/api/evening-pairs/dates")
    def replayable_evenings():
        if runtime.mode != "live":
            raise UserError("Open the live workspace to compare evening research.")
        return evening_pairs.replay_dates(research)

    @app.post("/api/evening-pairs/replay")
    def replay_evening(body: PairReplayBody):
        if runtime.mode != "live":
            raise UserError("Open the live workspace to compare evening research.")
        if not replay_lock.acquire(blocking=False):
            raise UserError("Another evening replay is running. Retry when it finishes.")
        try:
            return evening_pairs.replay(research, body.session.isoformat(), body.limit, dominant=body.dominant)
        except ValueError as exc:
            raise UserError(str(exc)) from None
        finally:
            replay_lock.release()

    @app.get("/api/forward")
    def forward_results():
        from .forward import study
        return {**study(research), "recorded_sessions": sorted(set(runtime.forward_paths.sessions()) |
                set(late_monitoring.sessions()), reverse=True)}

    @app.get("/api/forward/paths")
    def forward_paths(session: date):
        from .forward import study
        day = session.isoformat()
        published = study(research, day)["sessions"] if runtime.mode == "live" else []
        return runtime.forward_paths.report(day, published[0] if published else None,
                                            late=late_monitoring.for_session(day))

    def archive_failure():
        return JSONResponse({"detail": "Saved archive unavailable or incomplete. Refresh its inventory and check "
                             "the archive files. Working recordings have not been substituted."}, status_code=409)

    def replay_store(source, session):
        if source == "working":
            return runtime.observations
        if session is None:
            raise UserError("Choose a saved archive session first.")
        return archive_replay.store_for(session.isoformat())

    @app.get("/api/recording-archive/catalog")
    def archived_recordings():
        try:
            return archive_replay.catalog()
        except (ArchiveError, OSError, sqlite3.Error):
            return archive_failure()

    @app.get("/api/oi-range/catalog")
    def recorded_options(source: Literal["working", "archive"] = "working", session: date | None = None):
        from .oi_range import recorded_catalog
        try:
            store = replay_store(source, session)
            result = recorded_catalog(store)
            result["source"] = source
            if source == "archive":
                result["archive"] = store.archive_metadata
            return result
        except (ArchiveError, OSError, sqlite3.Error):
            return archive_failure()

    @app.get("/api/oi-range")
    def recorded_oi(symbol: str, expiry: date, session: date | None = None,
                    start_minute: int | None = None, end_minute: int | None = None, window: str | None = None,
                    source: Literal["working", "archive"] = "working"):
        from .oi_range import strike_range
        try:
            store = replay_store(source, session)
            result = strike_range(store, symbol, expiry.isoformat(),
                                  session.isoformat() if session else None, start_minute, end_minute, window=window)
            result["source"] = source
            if source == "archive":
                result["archive"] = store.archive_metadata
            return result
        except (ArchiveError, OSError, sqlite3.Error):
            return archive_failure()
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.get("/api/backtests")
    def backtests():
        from .backtest import recent_backtests
        return {"runs": recent_backtests(research)}

    @app.get("/api/backtests/{identity}")
    def backtest_details(identity: str, offset: int = 0, limit: int = 100, symbol: str | None = None,
                         signal_session: str | None = None, selected_only: bool = False):
        from .backtest import get_backtest
        try:
            result = get_backtest(research, identity, offset=offset, limit=limit, symbol=symbol,
                                  signal_session=signal_session, selected_only=selected_only)
            return result if result else JSONResponse({"detail": "Backtest not found."}, status_code=404)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.post("/api/research/demo")
    def run_sample_scan():
        return research.save(screen(sample_dataset()))

    def preview_dominance(saved):
        from .evening_oi import VERSION as ORIGINAL, rank_evening, ReversalConfig
        if not saved or saved.get("strategy_version") != ORIGINAL:
            raise UserError("Choose an original reversal scan for the same-strike preview.")
        dataset = saved["input_dataset"]
        cal = dataset["calendar"].get("sessions")
        result = rank_evening(research._inputs(saved["session"],cal,dataset["imports"]), saved["session"],
                              dataset["evening_context"], config=ReversalConfig(**saved["config"]),
                              calendar_sessions=cal, calendar_snapshot=dataset["calendar"], dominant=True)
        return dict(result, preview_of=saved["id"], cutoff=saved["cutoff"], publication_eligible=False)

    @app.get("/api/research/runs/{identity}")
    def scan_result(identity: str, preview: bool = False):
        result = research.get(identity)
        if not result:
            return JSONResponse({"detail": "Scan run not found."}, status_code=404)
        if result["kind"] == "real_eod":
            if preview:
                return preview_dominance(result)
            from .evening_oi import VERSION as ORIGINAL, original_strikes
            if result["strategy_version"] == ORIGINAL:
                result["strike_audit"] = original_strikes(research, result)
            result["publication_state"] = research.publication_from_run(identity)
            result["late_monitoring_available"] = runtime.mode == "live"
        return result

    @app.post("/api/research/runs/{identity}/monitor")
    def monitor_scan(identity: str):
        if runtime.mode != "live":
            raise UserError("Late-scan monitoring is available only in the live workspace.")
        with publication_lock:
            existing = late_monitoring.for_session(datetime.now(IST).date().isoformat())
            if not existing or existing["run_id"] != identity:
                if not runtime.authenticated or not runtime.book.connected:
                    raise UserError("Connect Kite first, then choose Monitor from now.")
                if runtime.publication and runtime.publication.get("run_id") == identity:
                    raise UserError("This evening shortlist is already active and monitored.")
            try:
                cohort = late_monitoring.activate(identity)
            except ValueError as exc:
                raise UserError(str(exc)) from None
            runtime.use_late_monitoring(cohort)
        return cohort

    @app.get("/api/research/runs/{identity}/options/{symbol}")
    def historical_option_chain(identity: str, symbol: str, preview: bool = False):
        from .eod_chain import saved_chain
        try:
            return saved_chain(research, identity, symbol,
                               preview=preview_dominance(research.get(identity)) if preview else None)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    @app.post("/api/research/backup")
    def backup_research():
        path = research.backup()
        return {"file": str(path.relative_to(root))}

    @app.get("/api/snapshot")
    def snapshot():
        result = runtime.snapshot()
        try:
            options = paper_sources.annotate(result.get("option_radar", []))
            radar = (paper_sources.annotate(result["radar"])
                     if isinstance(result.get("radar"), list) else result.get("radar"))
            result["option_radar"], result["radar"] = options, radar
        except ValueError:
            # Optional journal links must not interrupt live quotes or radar cards.
            result["paper_event_link_status"] = "Saved discovery links are temporarily unavailable."
        result["queued_publication"] = (research.next_publication(result["now"][:10])
                                         if runtime.mode == "live" else None)
        return result

    @app.get("/api/history")
    def history(symbol: str, minutes: int = 15):
        return runtime.history(symbol, minutes)

    @app.get("/api/events")
    def event_history():
        return {"events": runtime.radar_engine.recent(), "mode": runtime.mode}

    @app.get("/api/instruments")
    def instruments(q: str = ""):
        return {"symbols": runtime.search(q[:30])}

    @app.put("/api/watchlist")
    def watchlist(body: WatchlistBody):
        runtime.set_watchlist(body.symbols)
        return {"ok": True}

    @app.post("/api/selection")
    def selection(body: SelectionBody):
        runtime.select(body.symbol, body.expiry)
        return {"ok": True}

    @app.post("/api/auth/login")
    def login():
        url, state = runtime.begin_login()
        response = JSONResponse({"url": url})
        response.set_cookie("kite_login_state", state, httponly=True, samesite="lax", max_age=300, path="/kite/callback")
        return response

    @app.get("/kite/callback")
    def callback(request: Request):
        try:
            runtime.complete_login(request.url.path + "?" + request.url.query, request.cookies.get("kite_login_state"))
        except UserError as exc:
            runtime.error = str(exc)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("kite_login_state", path="/kite/callback")
        return response

    @app.post("/api/auth/disconnect")
    def disconnect():
        if runtime.mode == "demo":
            raise UserError("Demo mode has no broker session to disconnect.")
        runtime.disconnect()
        return {"ok": True}

    return app


def run(root, demo=False):
    import uvicorn
    app = create_app(root, "demo" if demo else None)
    print("F&O Intelligence: http://127.0.0.1:8765", flush=True)
    print("Keep this terminal open. Press Ctrl+C to stop. No order placement is implemented.", flush=True)
    # Never enable access logging: callback URLs contain short-lived credentials.
    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False, log_level="warning")

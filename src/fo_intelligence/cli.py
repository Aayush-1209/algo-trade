"""Interactive first-mile connectivity. Only official SDK read methods are used."""

import argparse
import getpass
import importlib.metadata
import logging
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from .auth import browser_login, REDIRECT_URL
from .feed import IST, monitor
from .universe import build_universe


def parser():
    result = argparse.ArgumentParser(description="Read-only Indian F&O data diagnostics")
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Check local prerequisites without contacting Kite")
    commands.add_parser("scan-demo", help="Run a synthetic evening screen and save its audit record locally")
    discovery = commands.add_parser("oi-discovery", help="Preview independent OI discovery from saved daily imports")
    discovery_source = discovery.add_mutually_exclusive_group(required=True)
    discovery_source.add_argument("--target", metavar="YYYY-MM-DD")
    discovery_source.add_argument("--replay", metavar="RUN_ID", help="Reproduce one saved discovery run from its frozen imports")
    discovery.add_argument("--as-of", help="Timezone-aware information cutoff; defaults to now")
    discovery.add_argument("--assessment", type=Path, help="Reviewed source units/inventory evidence bound to the exact dataset")
    discovery.add_argument("--output", type=Path, help="New JSON report path; existing files are not overwritten")
    discovery.add_argument("--save", action="store_true", help="Append the immutable discovery report to local SQLite")
    archive = commands.add_parser("archive-recordings", help="Preserve, verify or recover sampled recording history locally")
    archive.add_argument("--action", choices=("snapshot", "verify", "restore"), default="snapshot")
    archive.add_argument("--mode", choices=("live", "demo"), default="live")
    archive.add_argument("--output", type=Path, help="New SQLite database path for restore; existing files are never replaced")
    history = commands.add_parser("bhavcopy", help="Download or import paired official daily archives")
    history.add_argument("--from", dest="start", required=True, metavar="YYYY-MM-DD")
    history.add_argument("--to", dest="end", required=True, metavar="YYYY-MM-DD")
    history.add_argument("--folder", type=Path, help="Read standard NSE final ZIP filenames from this folder")
    history.add_argument("--refresh", action="store_true", help="Check NSE for revisions of cached dates")
    study = commands.add_parser("backtest", help="Replay evening selections against the following trading session")
    study.add_argument("--from", dest="start", required=True)
    study.add_argument("--to", dest="end", required=True)
    study.add_argument("--limit", type=int, default=15)
    study.add_argument("--cost-bps", type=float, default=0.0, help="Assumed round-trip basis points for the underlying proxy")
    study.add_argument("--holdout-start")
    serve = commands.add_parser("serve", help="Start the local dashboard at 127.0.0.1:8765")
    serve.add_argument("--demo", action="store_true", help="Use explicitly synthetic sample data; no broker access")
    inspect = commands.add_parser("inspect", help="Log in, inspect masters and optionally check streaming")
    inspect.add_argument("--watch", nargs="*", default=[], metavar="SYMBOL", help="Up to 10 stock symbols; cash and nearest futures only")
    inspect.add_argument("--prompt-watch", action="store_true", help="Ask for diagnostic stock symbols locally")
    inspect.add_argument("--seconds", type=int, default=60, help="Streaming duration, 10–900 seconds")
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == "oi-discovery":
        from .oi_discovery import main as discovery_main
        try:
            return discovery_main(args, Path.cwd())
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(f"Discovery stopped: {exc}", file=sys.stderr)
            return 1
    if args.command == "archive-recordings":
        from .archive_commands import main as archive_main
        return archive_main(args, Path.cwd())
    if args.command in {"bhavcopy", "backtest"}:
        import json
        from .research_store import ResearchStore
        store = ResearchStore(Path.cwd() / "data" / "research.sqlite3")
        try:
            if args.command == "backtest":
                from .backtest import run_backtest
                run = run_backtest(store, args.start, args.end, args.limit, args.cost_bps, args.holdout_start)
                print(json.dumps({"id": run["id"], "report": run["report"]}, indent=2))
                return 0
            from .bhavcopy import import_session, trading_dates
            dates = trading_dates(args.start, args.end)
            if not dates:
                raise ValueError("The range contains no configured trading sessions.")
            cache = Path.cwd() / "data" / "bhavcopy"
            for session in dates:
                imported = import_session(store, cache, session, args.folder, args.refresh)
                state = "already imported" if imported["already_imported"] else "imported"
                print(f"{session} {state}  {imported['cash_count']} equities  {imported['derivative_count']} stock contracts", flush=True)
            return 0
        except (ValueError, OSError) as exc:
            print(f"Research operation stopped: {exc}", file=sys.stderr)
            return 1
    from .config import read_settings
    settings = read_settings(Path.cwd())
    if args.command == "scan-demo":
        from .research_store import ResearchStore
        from .screening import screen, sample_dataset
        store = ResearchStore(Path.cwd() / "data" / "research.sqlite3")
        result = store.save(screen(sample_dataset()))
        print(f"SYNTHETIC RESEARCH ONLY: evaluated {result['universe_count']}, selected {result['selected_count']}, rejected {result['rejected_count']}.")
        print(f"Saved run: {result['id']}. Database: {store.path}")
        return 0
    if args.command == "serve":
        from .server import run
        run(Path.cwd(), args.demo)
        return 0
    if args.command == "doctor":
        print(f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
        try:
            print(f"Official Kite SDK {importlib.metadata.version('kiteconnect')}")
        except importlib.metadata.PackageNotFoundError:
            print("Kite SDK missing. Install this project in its virtual environment.")
            return 1
        print(f"Redirect URL: {REDIRECT_URL}")
        print("Order execution: absent. Credentials: prompted locally or supplied via environment.")
        print("Session tokens stay in memory. Daily Bhavcopy and sampled market observations use local storage.")
        print(f"Project mode: {settings.mode}. API key/secret configured: {settings.configured}.")
        print("Not yet checked: paid data entitlement, login, actual instruments or streaming.")
        return 0
    if args.prompt_watch:
        print("Optional: enter stock symbols separated by spaces to test live equity/futures data.")
        print("Leave blank to check login and instrument discovery only. This is not a trading recommendation.")
        try:
            args.watch = input("Symbols: ").split()
        except (KeyboardInterrupt, EOFError):
            print("\nStopped before connecting.")
            return 130
    if not 10 <= args.seconds <= 900 or len(args.watch) > 10:
        print("Choose 10–900 seconds and no more than 10 stocks.", file=sys.stderr)
        return 2
    names = list(dict.fromkeys(name.upper() for name in args.watch))
    if any(not name or not all(c.isalnum() or c in "&-." for c in name) for name in names):
        print("Use exchange stock symbols.", file=sys.stderr)
        return 2
    # SDK error strings/URLs may contain credentials. Suppress its diagnostic logs.
    for name in ("kiteconnect", "kiteconnect.ticker", "kiteconnect.connect"):
        logger = logging.getLogger(name)
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
    try:
        from kiteconnect import KiteConnect, KiteTicker

        api_key = settings.api_key or getpass.getpass("Kite API key (hidden): ").strip()
        api_secret = settings.api_secret or getpass.getpass("Kite API secret (hidden): ").strip()
        if not api_key or not api_secret:
            print("API key and secret are required. Enter them locally, never in chat.")
            return 2
        client = KiteConnect(api_key=api_key, timeout=10)
        token = browser_login(client, api_secret)
        del api_secret
        profile = client.profile()
        print("Kite session validated. Account details are not printed.")
        print(f"NFO listed among account exchanges: {'NFO' in profile.get('exchanges', [])}")
        as_of = datetime.now(IST).date()
        universe = build_universe(client.instruments("NSE"), client.instruments("NFO"), as_of)
        print(f"Matched stock F&O underlyings: {len(universe.stocks)}; contracts: {len(universe.contracts)}")
        print(f"Expired excluded: {universe.expired_count}; unmatched/index candidates: {universe.unmatched_count}; invalid: {universe.invalid_count}")
        print("Membership is a broker-master match; exchange eligibility/restriction reconciliation is a later step.")
        if not universe.stocks:
            print("No stock derivatives matched. Inspect adapter mapping before proceeding.")
            return 1
        if not names:
            print("No streaming requested. Add --watch with chosen stock symbols for a short feed check.")
            return 0
        tokens = universe.diagnostic_tokens(names, as_of)
        labels = {value: name for name, value in universe.equities.items()}
        labels.update({c.token: c.symbol for c in universe.contracts})
        ticker = KiteTicker(api_key, token, reconnect=True, reconnect_max_tries=3,
                            reconnect_max_delay=10, connect_timeout=10)
        result = monitor(ticker, tokens, labels, args.seconds)
        complete = result["connected"] and result["observed"] == result["expected"]
        print("Feed smoke check complete." if complete else "Feed check incomplete. Verify entitlement, session status and connectivity.")
        return 0 if complete else 1
    except KeyboardInterrupt:
        print("Stopped. No orders were placed.")
        return 130
    except Exception as exc:
        # Do not print broker exception messages: they may embed credentials/URLs.
        print(f"Connection check failed ({type(exc).__name__}). No sensitive error details were printed.", file=sys.stderr)
        print("Check paid data access, redirect URL, daily login, network and whether port 8765 is free.", file=sys.stderr)
        return 1

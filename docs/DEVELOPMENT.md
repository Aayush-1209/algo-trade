# Development status and continuation

Updated 2 December 2026. This is the portable project handoff. Private account data, trade reviews, raw conversations and the original machine's detailed `CONTINUATION.md` are intentionally local and excluded from Git.

## Implemented

- Local FastAPI dashboard, loopback-only server on 8765, read-only Kite market-data adapter, reconnect/quality monitoring and source/receipt timestamps.
- NSE CM/FO Bhavcopy imports, revision-aware daily research, explainable evening scans, publication checks and next-session watchlist activation.
- Persistent daily research lists and heart favourites, with manual stocks kept separate from scheduled publications.
- Option chain and strike OI replay with time windows, call/put totals, comparable changes, scoped PCR, timestamps and coverage.
- Minute observations, confirmed discovery evidence, cash forward paths, next-session outcomes, archive snapshots/manifests and saved-archive replay.
- Manual paper plans, recorded assumptions, entry/exit/cost journal and links to frozen discovery events. Discovery direction and the user's own direction remain distinct.
- New `level-sequence-1` tracker: frozen nearby OI levels, approach/zone/reaction/break/timeout/interruption evidence, cumulative 5/10/15-minute OI, independent sampled-price controls and 5/15/30-minute cash follow-through. See [the protocol](LEVEL-RESEARCH.md).

Historical and observational reviews have not established a reliable tradable edge. Current ranking and What changed parameters were deliberately preserved. New sequences gather prospective evidence; they do not convert a few successful discretionary examples into validated rules.

## Architecture and persistence

`runtime.py` coordinates capture and optional research; failures in the optional level tracker must not stop the original alert/capture pipeline. `server.py` exposes local APIs. `level_research.py` owns the new protocol and append-only evidence; its dashboard code is `web/level-research.js` and `.css`. The browser feature flag allows new assets to coexist with an older server during updates.

All durable state is local under `data/`, with manual monitoring pins in `runtime/watchlist.json`. Kite access tokens stay in server memory. A restart requires reconnecting Kite. GitHub contains source, tests, blank configuration and public development documentation; it is not a backup of recordings or credentials. Follow [Daily workflow](DAILY-WORKFLOW.md) for full data backup and archiving.

## Verification at this milestone

- 297 Python tests passed, including 19 level-research tests: state ordering, both directions, breaks, gaps, reconnects, changed scope/lots, zero values, source/receipt cutoffs, persistence, restart behaviour, session close, cash follow-through and API validation.
- JavaScript checks cover feature flags, stale response races, filtering, safe rendering, missing data and true zeros. The level, paper and archive UI harnesses are standalone Node scripts under `tests/`.
- TestClient currently emits a dependency deprecation warning and occasional socket ResourceWarnings after a passing run. These warnings are not a claim that live reconnect behaviour has been accepted under every Windows sleep/lock scenario.
- Browser checked the new panel on the existing dashboard. The first real prospective session is still required; no fabricated live sequences or trades were inserted to populate it.

## Next implementation order

1. Verify the new recorder during a real regular session: stage progression, SQLite writes, missing-data handling, reconnect/lock recovery and retained history. Keep the protocol fixed while collecting evidence.
2. Add exact-contract bid/ask paths to manual paper decisions, with quote availability, source/receipt cutoffs, expiry/lot continuity, spreads/costs and sampled excursions. Manual fills remain separate. Partial exits need a position ledger.
3. Build aggregate level-sequence comparisons with overlap suppression, session-weighted summaries, coverage denominators and a reserved future validation period. Do not promote thresholds based on in-sample results alone.
4. Add a separately labelled evening nearby-concentration research ranking over the eligible F&O universe; preserve the existing momentum/liquidity shortlist and independent controls. Current live level research covers monitored stocks only.
5. Add predeclared stop/target/time-exit experiments, optional paper links to these new sequences and broader discovery only after data quality is measured.
6. Complete point-in-time membership/lot history and verify the next exchange calendar year before using it. Current calendar support is 2026.

## Working rules

Read root [AGENTS.md](../AGENTS.md). Preserve originals, revisions, IDs and local data. Null is not zero. Do not place broker orders or turn sampled cash outcomes into option P&L. Run the relevant tests and final checks before a milestone:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m pip check
Get-ChildItem src/fo_intelligence/web/*.js | ForEach-Object { node --check $_.FullName }
node tests/check_level_ui.cjs
node tests/check_paper_ui.cjs
node tests/check_archive_ui.cjs
```

No external database connection is needed for local use. Always inspect the staged file list before pushing; never force-add ignored private artifacts. Public status belongs here, account-specific evidence belongs in local notes.

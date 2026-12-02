> Archived milestone. For shipped features, measured results and remaining work, see [the current project handoff](DEVELOPMENT.md).

# Research stage — 5 November 2026

The user has not subscribed to paid Kite Connect yet and will do so later. No live login, historical collection or actual stock shortlist has been verified.

## Implemented

- `screening.py`: provider-independent, deterministic prototype for daily candidate evaluation. Runs on explicit synthetic datasets only. Uses prior-session futures OI rather than connection-start OI; rejects mismatched contract baselines, incomplete chains/units, missing members and known-after-cutoff observations. Uses a declared manifest, not the manually selected live watchlist.
- `research_store.py`: SQLite schema version 1, atomic run saves, parameterized queries, persistent recent history and SQLite's backup API.
- `data/research.sqlite3`: local scan records containing synthetic inputs, parameters, cutoff, version/hash and full candidate results. No credentials, broker access tokens or real market archive.
- Evening scanner tab: run a 36-symbol fictional dataset, inspect up to 15 selections and all exclusions, reopen saved runs, and create a backup under `data/backups/`.
- `scan-demo` CLI command. No new runtime dependencies or database service credentials.

The standard sample selected 15, rejected 9, and left 12 eligible candidates in reserve. This is only a workflow test. The four scoring families and numerical cutoffs are uncalibrated research hypotheses. Supplied price levels and chain completeness are fixture inputs, not independently computed/verified market facts. No trading trigger, fill, exit or performance simulation is implemented.

## Checks

66 offline tests passed, including all previous tests plus cutoff/contract guards, no forced quota, all-universe coverage accounting, deterministic reproduction, database reopening, consistent backups and protected research API endpoints. JavaScript syntax and dependency consistency checks passed. Existing upstream test deprecation/socket-cleanup warnings remain.

The previous visual-browser verification limitation remains; browser layout and new controls still need a visual acceptance pass. Real data must never be described as verified based on these fixture tests.

## What is still needed outside the code

1. User: activate paid Kite data access, set the registered redirect, keep key/secret only in local `.env`, and complete browser login.
2. Joint: confirm permission and coverage for intended retention/history/backtesting, including expired stock options. A subscription alone does not resolve those questions.
3. User later: decide trading capital and risk limits before sizing/paper evaluation. No trading capital is required for the current diagnostic.
4. User later: choose always-on hosting if the Windows PC cannot remain running during the intended monitoring period. No cloud database, static IP, GPU or AI subscription is needed for this offline prototype.

## Next development order

1. Verify actual Kite cash/future/option payloads, units, timestamps and reconnection behavior.
2. Implement point-in-time eligibility/calendar/reference data and a daily-input provider with at least 20 prior valid sessions; preserve same-contract futures baselines and declared option expiry coverage.
3. Enable permitted real data persistence and connect the prototype to a full eligible-universe EOD scan. Independently derive and validate levels; evaluate score/filter choices offline.
4. Save a real next-session shortlist, then add live setup confirmation and rejection/expiry states.
5. Add option selection, risk controls, journaling, historical replay and out-of-sample evaluation. AI/news remain asynchronous and outside the live decision path.

SQLite currently fits one local user and small research runs. Reassess PostgreSQL and separate time-series/object storage when concurrent services, deployment or retained market-data volume justify them.

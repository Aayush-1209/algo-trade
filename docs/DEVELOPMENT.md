# Development status and continuation

Updated 14 December 2026. This is the portable project handoff. Private account data, trade reviews, raw conversations and the original machine's detailed `CONTINUATION.md` are intentionally local and excluded from Git.

## 14 December 2026 — Paired evening studies and same-strike ranking

The [paired evening study](EVENING-COMPARISON.md) records momentum, original reversal and [same-strike reversal](EVENING-OI-RANKING.md) automatically for live evening scans. The dashboard and schedule default to the same-strike version. Direct Python scans retain their original defaults. Older API requests that omit the ranking retain original reversal. The UI sends the selected strategy explicitly. The earlier milestones below describe the defaults at the time.

The comparison uses local research SQLite and keeps study versions, dates and stock limits separate. Historical replay can reuse the saved OI evidence across versions or load verified available archive chunks. Fixed relative archive paths and verified the read-only original-run preview. Both live-mode dashboard studies were checked in Chrome, including the two ranking versions and unchanged queue. Verification passed 476 Python tests, seven JavaScript UI checks, JavaScript syntax and package consistency. Test teardown can emit loopback socket resource warnings.

Next, check automatic settlement after the next final daily import, monitor coverage by strike and collect fresh dates before considering threshold changes. Study price rejection and bounce timing separately from daily stock returns. Executable option P&L still requires timed entries, exit prices, spreads and depth.

## 14 December 2026 — Recorded-minute comparison

Forward record → OI reaction review now offers a separate [cash timing comparison](OI-REACTION-REVIEW.md). A minute sample can arrive just before the strict elapsed-time target and the following sample too late. The strict result stays unavailable in that case. The new comparison can still measure the stock move if all required exchange minutes were captured.

GET `/api/oi-review?timing=minute` returns `oi-cash-minute-review-1`. The default `strict` returns `oi-contact-review-1`. Both use the original post-confirmation anchor. The read-only comparison records actual elapsed seconds in the response and preserves strict status. It excludes gaps, feed changes, invalid clocks, incomplete minutes and later replacements. It never estimates option fills or changes stored observations, live triggers or rankings.

Verified 463 Python tests, six JavaScript UI checks, JavaScript syntax, dependency consistency and both modes on a local recorded session. Continue comparing independent dates with fixed criteria, inspect missing quotes and keep overlapping observations separate from portfolio returns.

## 14 December 2026 — OI reaction review

[Forward record → OI reaction review](OI-REACTION-REVIEW.md) adds a separate screened near-level observation without changing the contact detector. The recorder freezes sampled extremes and paired option evidence in new available outcomes. The review reads historical events and outcomes, checks old peak times against cash minutes, and resolves older opposite option quotes across working storage and verified archive chunks. Existing records and published selections remain unchanged.

The dashboard compares first and second halves by alert time and shows the time of the best and worst moves. The separate session path stops on missing minutes or changed continuity. Two recorded sessions were replayed locally. A session without the saved live screen cannot certify historical eligibility. Verification covers both sides, timing, repeated events, interrupted paths, unavailable quotes, archive corruption, costs and data isolation. New Python functionality activates on a normal restart. The older backend can continue recording and shows an upgrade notice.

Next work should measure post-upgrade near-alert coverage, compare predeclared cohorts on fresh dates and audit quote and depth coverage before considering execution modelling. Same-strike quote estimates cannot establish realised profitability.

## 14 December 2026 — Evening OI reversal watch

The dashboard, scan API and optional 18:30 schedule default to [OI reversal watch](EVENING-OI-RANKING.md). The earlier daily momentum screen remains selectable and the daily backtest still measures momentum. Direct Python calls to `ResearchStore.scan_eod` retain the previous default for compatibility. Pass `strategy="oi_reversal"` when testing the new version. Normal use requires no terminal commands.

`evening_evidence.py` reads recorded Kite option samples and verifies comparable intervals. `evening_oi.py` checks turnover and observed one-expiry quantity, then scores nearby call and put levels independently. `ResearchStore` saves the evidence with the daily import references for replay. Publications, late monitoring and saved research lists accept both current versions. A later research preview for the same date stays separate from the active evening list. The UI reads the exact active run when the latest saved snapshot differs.

Verification included 451 passing Python tests, five JavaScript harnesses, syntax checks and dependency checks. A real 15-name list replayed exactly and activated for 14 December. A separate check against the original daily imports and recorded samples confirmed the selected levels, OI quantities and usable changes. Browser verification covered the live list and a later 20-name preview. Two retrospective sessions gave mixed directional cash results. The small sample, recording gaps and absence of option fills prevent a profitability conclusion.

Next, compare forward outcomes at the original chosen strike and side against similar unranked levels. Track comparable-window coverage, opening gaps, missed touches and interrupted sequences separately. Collect executable option spreads, depth and costs before evaluating option returns. Keep the present ranking fixed during this comparison.

## Current repair — discovery activation and strategy context

Real daily-import reports serialize strike prices as canonical decimal strings. The encounter installer accepted only numbers, so it rejected every real prepared report even though isolated numeric fixtures passed. The correction validates decimal identity agreement and converts only the observer's level; immutable source reports and hashes remain unchanged. Cross-module tests now use the actual discovery builder and saved-report shape through runtime activation/subscription allocation.

Activation failure is now tracked separately from the observer's minute-processing status. A periodic evaluation must never erase an activation error or imply broad monitoring is working with zero installed parents. The dashboard distinguishes current-session inactive monitoring from historical reports.

The user's pattern is a call-level downward rejection or put-level upward bounce with comparable positive five-minute same-contract OI change. A separate `oi-reaction-context-1` classification records that context at confirmation without changing detector thresholds, rewriting old alerts, or using future outcomes. It requires observed contact and preserves source qualification. A match is a research observation, not proof of option selling, executable liquidity or profitable entry.

Final verification on 11 December passed **438 Python tests**, all five JavaScript harnesses, seven browser-script syntax checks and `pip check`. The earlier activation-only repair passed 428 tests on 10 December. On 11 December, live API, browser and read-only SQLite checks confirmed automatic activation and durable events from the first completed regular-session minutes. Monitoring coverage and qualification are displayed separately. This verifies capture and activation, not a profitable strategy or every sleep/reconnect scenario. The earlier 417-test suite lacked the real-format integration regression and did not establish working automatic activation.

## 11 December follow-up: visibility, liquidity and retained references

- Full-session SQL pattern filtering precedes pagination; matching events can no longer be hidden behind the newest 200 routine observations. A partial index supports saved classification lookup. Old unclassified events remain unchanged.
- Subscription allocation follows actual installed immutable references after report replacement/restart, even when a newer pre-open report changes its preferred strikes. Manual pins retain priority.
- `oi_candidate_filter.py` screens fresh Kite quantity in one expiry plus assessed 20-session INR cash turnover. A sampled partial sum above 10 lakh proves the observed floor; no full total or file certification is invented. The current watchlist view hides failing/unavailable candidates while preserving saved pins and research recordings. New encounter events freeze the screen evidence available at confirmation.
- Separate top-three call/put proximity cards surface stocks within 1% before a confirmed reaction. These are watch candidates, not order signals. Historical pattern matches remain accessible after price moves away.
- The 11 December additions were activated on port 8765 during market hours. Kite was reconnected and Chrome verified full-session pattern history, the live liquidity/OI screen and nearby call/put cards. A capture restart is an explicit continuity break; no missing interval was reconstructed. At the final evening handoff the app was no longer running and its Chrome tab was closed; the next normal Start.cmd launch loads these changes.

## Current milestone — automatic discovery and persistent encounters

The user explicitly requires a dashboard workflow, not terminal commands to prepare or activate discovery. New work is now connected through `DiscoveryService`, `/api/oi-discovery`, a background preparation worker, a bounded shared subscription allocator and the `OI opportunities` panel. The worker prepares from saved imports at startup and after import/scan notifications; pending lists activate on their target session. This cohort is separate from the momentum shortlist and manual favourites.

`oi-discovery-2` fixes missing-declared-expiry/symbol completeness, local reference qualification and misleading historical cutoff labels. Original v1 replay is preserved. INR turnover can be assessed automatically only against all 20 checksum-matched official cached file pairs. OI units and independent complete-expiry inventory remain unverified; these candidates remain **provisional research observations**, not a certified >10-lakh liquid-option pool. No manual JSON assessment is required to inspect the dashboard.

`stock-fo-live-phases-1` applies dated live recovery/sleep monitoring and source/receipt phase metadata, including the 7 December CAS changes. `opening-context-1` persists provider-reported open separately from the first captured continuous cash sample and explicitly marks late starts. Legacy alert/outcome clocks remain unchanged. `oi_encounters.py` adds persistent references, opening relation, price encounters, separate OI changes/bursts and sampled cash outcomes. Crosses do not delete the reference; continuity gaps interrupt a sequence. Exact option execution/P&L remains separate and unimplemented for this cohort.

The earlier interrupted integration work and UI are now verified with the real-format regression above. The initial retention-boundary error was confined to a test fixture and corrected without changing retention. Existing source had been committed as `cddb19c` between resumed sessions; preserve that history. Never reset it to an earlier handoff.

Remaining priorities: independent OI-unit/inventory assessment; measured live acceptance under load/reconnect; option liquidity and exact-contract bid/ask paper paths; additional horizons and independent controls/holdout evaluation. A functioning observer does not establish a profitable edge. Read [recommendations review](RECOMMENDATIONS-REVIEW.md) for the accepted/deferred Opus suggestions.

## Latest implementation — 3 December: offline OI discovery foundation

The user has now authorized implementation. Added `oi_discovery.py`, `session_phases.py`, and the `oi-discovery` CLI command. See [usage and current limits](OI-DISCOVERY.md). Discovery reads raw prior-session option imports independently of momentum ranking, freezes all positive levels, selects one expiry, preserves source/receipt cutoffs and supports immutable save/replay. Strict normalized CE+PE and cash-liquidity gates require an explicit dataset-bound source assessment; unverified inputs remain provisional. No watchlist, broker session or recording is changed by a preview.

Effective-dated phase policies are attached to new reports. Legacy capture and v1 historical outcome clocks have not been migrated; changing their common helper would alter replay semantics. The independent live OI-unit comparison and complete-expiry assessment remain pending. P0/P1 are therefore a foundation with explicit source-validation limits, not fully accepted live discovery. P2–P6 remain unimplemented.

Validation: **317 Python tests passed**, including 16 discovery tests and four phase-policy tests. Dependency checks, `app.js` syntax and CLI help passed. The initial full run stalled in Windows loopback creation; after granting local-network access, the complete suite passed in 47 seconds. Existing TestClient deprecation and socket ResourceWarnings remain. No live restart or deployment is needed for this offline command. Next: finish independent source-unit/inventory assessment and the versioned live phase migration before P2 monitoring integration.

## Planning milestone — 3 December

The user requested analysis and a handoff, not implementation. Read [the opening OI discovery plan](OI-DISCOVERY-IMPLEMENTATION-PLAN.md) and [the reusable model prompt](OI-DISCOVERY-MODEL-PROMPT.md). These specify a separate liquid-stock pool with combined CE+PE OI strictly greater than 1,000,000 for one expiry; frozen prior-close levels; opening context; broad discovery; persistent cross/retest encounters; all-event outcomes; and exact-contract paper quote paths. Proposed settings are research defaults, not validated trading thresholds.

Read-only checks observed the v1 recorder persisting real-session sequences. Full opening coverage was not available for the inspected examples. Controlled reconnect/lock acceptance and profitability validation remain unfinished. No application source, strategy settings, broker session or live records were changed during this planning milestone.

The immediate implementation order is **P0 units/completeness/effective-dated session phases, then P1 offline discovery**, followed by P2 live coverage/opening, P3 encounters/bursts, P4 outcomes/UI, P5 option paper paths and P6 validation. This refines the earlier order below. Preserve v1 and existing watchlists/ranking as comparison baselines. Verify official phase changes effective 7 December 2026 before extending session outcomes.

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

1. Extend the observed live activation/SQLite acceptance to a full-session coverage audit and sleep/reconnect recovery. Keep the protocol fixed while collecting evidence. Independently establish source OI units and complete-expiry inventory before calling the provisional pool a certified greater-than-10-lakh filter.
2. Add exact-contract bid/ask paths to manual paper decisions, with quote availability, source/receipt cutoffs, expiry/lot continuity, spreads/costs and sampled excursions. Manual fills remain separate. Partial exits need a position ledger.
3. Build aggregate level-sequence comparisons with overlap suppression, session-weighted summaries, coverage denominators and a reserved future validation period. Do not promote thresholds based on in-sample results alone.
4. Evaluate the new broad OI cohort separately from the legacy watchlist-only level tracker. The independent cohort, frozen references and dashboard encounters are implemented; executable-liquidity qualification and independent comparison/holdout research remain pending. Preserve the existing momentum/liquidity shortlist and controls.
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

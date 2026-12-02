# Repository feature evaluation — Indian F&O platform

Planning review · 3 November 2026 · No product implementation or integration performed

## Recommendation

Build the platform around our own Indian F&O data model, calculations, risk controls and event processing. Use the repository only as an optional reference. No whole-repository dependency, installation, architecture transplant or sequential AI trading workflow is recommended.

**No repository component qualifies for immediate A — INTEGRATE on the evidence available.** The code has useful engineering ideas, but its incremental trading value for Indian stock options has not been demonstrated. Several ideas are already in the proposed platform. Avoid charging the same functionality twice in complexity, latency or development scope.

Repository reviewed: [Jakeschincariol/day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill), commit `3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd`.

Scope: inventory of all eleven modules and skill definitions; source structure, imports, configuration, plugin manifests, test inventory, and targeted source inspection, particularly replay/simulation, sizing, risk accounting and approval fingerprints. This is a feasibility and feature review, not a complete line-by-line security audit. The 315 discovered test functions were not executed; fixture provenance and sample performance were not independently validated. A read-only research copy was downloaded before the selective-reuse clarification; nothing was installed into the platform or run as a trading tool.

## Decision matrix

Trading benefits below are hypotheses to test, not measured improvements. Latency estimates describe the proposed native implementation, not benchmark results for the repository.

| Feature | Trading value | Latency impact | Existing equivalent | Decision | Reason |
|---|---|---|---|---|---|
| Trader Scanner | May reduce manual screening; no demonstrated additional edge | Incremental native features should be cheap; original remote chart scans unsuitable for live path | Whole-universe EOD scanner and live ranking | C — IMPLEMENT INDEPENDENTLY | Indian contracts, OI, liquidity and bearish setups require our own scanner; duplicate scanning adds no value |
| Trader News | Source links, deduplication and event context can reduce research time | Background only; no synchronous news/LLM call | News and corporate-event service | B — MODIFY AND ADAPT | Adopt provenance and deduplication concepts inside the existing service; replace sources |
| Trader Entry | Closed-bar state handling can reduce ambiguous triggers | Computation small; choosing a bar-close rule deliberately delays entry | Quantitative entry engine | B — MODIFY AND ADAPT | Test closed-bar confirmation as one strategy variant; do not stack another confirmation service |
| Trader Exit | Explicit invalidation and predefined exits improve process consistency | Constant-time checks plus cached option valuation | Trade evaluator and exit engine | B — MODIFY AND ADAPT | Retain plan-before-entry idea; extend to option premium, IV, Greeks and underlying invalidation |
| Time Machine — historical replay | Essential for checking whether selection and exits have value | Offline; live reads versioned cached aggregates | Backtester and historical research | C — IMPLEMENT INDEPENDENTLY | Rebuild for point-in-time NSE universes, fixed contracts, option fills, costs and regimes |
| Time Machine — Monte Carlo | Possible robustness and drawdown insight | Potentially substantial offline compute; zero live simulation | Research robustness testing | D — DEFER | Historical replay and realistic fills come first; existing bar resampling is not an options-market simulator |
| Risk Manager | Enforces capital and trading limits | Small deterministic checks; no network or AI waits inside local rules | Central risk engine | C — IMPLEMENT INDEPENDENTLY | One risk authority; actual P&L, open risk, pending commitments and Indian constraints differ |
| Budget Manager | Whole-lot sizing and explaining the binding constraint | Negligible extra work when part of central risk engine | Position sizing | C — IMPLEMENT INDEPENDENTLY | No second budget service; replace shares/USD with lots/INR and premium risk |
| Alerts | Reduces missed conditions and duplicate notifications | Event publication quick; Telegram/email delivery asynchronous | Native alerts/outbox | C — IMPLEMENT INDEPENDENTLY | Reuse ideas about deduplication, not polling architecture |
| Broker workflow | Exact-ticket approval and audit linkage are valuable | Human approval necessarily adds execution delay; no effect on research signal creation | Optional execution gateway | D — DEFER | No execution in MVP; later implement native approval with quote/risk revalidation |
| Earnings Analyst | Can reduce event research time | Background/offline | News/event intelligence | D — DEFER | Keep basic earnings-risk flags now; deeper financial parsing later, after Indian source licensing |
| Pelosi / congressional tracker | No established value for this strategy | Adds irrelevant fetching and parsing | None needed | E — REJECT | US-specific, delayed disclosures unrelated to the main NSE stock-options workflow |
| Original providers, calendar, file workflow | No incremental market insight | Remote polling and repeated processes add avoidable delay | Broker adapters, exchange calendar, database | E — REJECT | Do not import Yahoo unofficial endpoints, US calendars, Alpaca payloads or shared JSON state |

## Feature-by-feature assessment

### Scanner

Original purpose and operation: Nasdaq symbol lists define a US equity universe; daily closing-price rules identify breakouts, flags, average reclaims and oversold conditions. Its intraday scanner first screens simplified price series and then confirms candidates using full OHLC bars. It reports incomplete scans. See [scanner source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-scanner/scan.py).

Indian relevance: staged evaluation and explicit coverage counts are useful. The original selection logic is not evidence that OI or options selection works. We already plan a scanner, so the native version owns every feature and ranking output.

Inputs: point-in-time eligible stocks, equity/futures OHLCV, contract-specific OI, option snapshots, sector/index history and event flags. Overhead: batch vectorised EOD calculations and incremental live updates; no extra provider or process for a second scanner. Success: compare shortlisted stocks against the same entry rules applied to the eligible universe, including matched liquidity/sector controls and after-cost results.

### News

Original operation: Yahoo RSS, SEC feeds and price queries; ticker matching, event tags, fingerprints and a seen-item store. See [news source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-news/news.py).

Adapt concepts into one news service. Use official published feeds where permitted, licensed corporate announcements, board-meeting/earnings schedules and licensed sector/global news. Store publication, dissemination, first-received and revision times. Deduplicate by source identifier and content hash, preserving meaningful corrections.

Overhead is primarily vendor fees, document processing and LLM usage. It has **no live blocking dependency**. Known scheduled-event restrictions are preloaded deterministic flags. Missing optional summaries do not stop price/OI signals; missing a required event-risk feed can mark a strategy ineligible without waiting for AI. Measure review minutes saved, entity-link accuracy, missed material events and incremental strategy results.

### Entry

Original operation: a long-only opening-range or fixed-level breakout on a completed one- or five-minute bar, with optional volume confirmation and waiting/triggered/expired states. See [entry source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-entry/entry.py).

Adapt the state discipline, not its polling loop. Build bullish and bearish underlying setups that may lead to CE or PE purchases. Inputs: price, VWAP, relative volume, relevant OI changes, levels, market/sector state, option spread and available risk budget.

Compare tick-cross, one-minute close and five-minute close variants. A five-minute close may improve confirmation but can surrender several minutes of price movement. Measure delay from the initial crossing, option premium deterioration, missed trades, false breaks and net expectancy. Several trend indicators representing the same price information must not count as independent confirmations.

### Exit

Original operation: long-equity stops based on opening range, explicit price, percentage or ATR; fixed reward/risk targets and a session cutoff. See [exit source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-exit/exit.py).

Adapt within our existing exit engine. A put purchase is a long option position even though its underlying thesis is bearish. Distinguish underlying stop, option-premium stop, time exit and scenario target. Required inputs include executable bids, spread/depth, Greeks/IV estimates, OI reversals and session rules. Cache valuation inputs and recalculate on material changes. Stop checks must not wait for OI or news confirmation.

Measure exits on the same entries, including realised spread, time decay, missed target fills, adverse excursions and drawdown. Never choose a target merely to display an attractive ratio. Two targets require enough lots for the proposed split.

### Risk and budget

The original sizing function chooses the smallest whole-share quantity allowed by stop risk, capital cap, order cap and cash. Useful concept: report the binding constraint and reject zero-size trades. Its risk function checks a batch as if prior passing orders consumed resources. See [sizing](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-budget/size.py) and [risk](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-risk/check.py).

Source finding: its daily-loss calculation accumulates planned maximum loss from logged entries. That is a risk-budget convention, not a complete mark-to-market daily P&L ledger. Do not copy it as our daily-loss control. Its optional price-freshness tolerance is also inappropriate as the live stock-option threshold.

Implement one native service for INR, current effective lot sizes, premium outlay, costs, actual realised/unrealised P&L, open risk, pending capital reservations, sectors and trade limits. Maintain separate stop-based planned loss and full-premium-at-risk amounts. Stops can fail to fill at their intended price. Unknown funds/positions block new execution; reducing a reconciled position must remain possible without accidentally creating a short option.

Operational benefit is fewer rule violations, not necessarily greater returns. Acceptance: concurrent proposals cannot overspend the same budget; stale state and one-lot-too-large cases fail; risk-reducing exits work when entry limits are exhausted.

### Alerts

Original operation: price/time conditions and once-only state, with US calendars and quote polling. See [alerts source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-alerts/alerts.py).

Native implementation uses an outbox, idempotent deliveries and a key of session, setup version, instrument and state transition. A fresh independent setup may rearm; an unchanged price condition may not. Notifications include generation time, expiry and invalidation. Dashboard publication is independent of external delivery retries. Measure missed events, duplicate rate, publish latency and delivery delay separately.

### Broker workflow

Source distinction: `ticket.py` prepares tickets and records approvals/results; it does not itself talk to a broker. Skill instructions delegate actual placement to a connector. It fingerprints selected Alpaca order fields. See [broker source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-broker/ticket.py).

Later native gateway: short-lived approval bound to account, instrument, expiry, side, lots, price limits, plan version and risk snapshot; change invalidates approval. Revalidate immediately before submission. Reconcile uncertain responses before any retry, and handle partial fills and rejections. Ordinary append-to-JSON behavior is not immutable or tamper-proof auditing. Human approval does not waive broker/exchange API requirements. No claim of portable bracket-order support across Indian brokers.

### Earnings and congressional analysis

The earnings parser uses SEC XBRL, derives some fourth-quarter values and prefers later restated figures. That last behavior would leak revisions into historical decisions unless publication time is enforced. Rebuild Indian event analysis later using licensed results, distinguishing consolidated/standalone results, reported/derived values and revisions. See [earnings source](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-analyst/facts.py).

Reject the [congressional module](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-pelosi/ptr.py). It reads US disclosure indexes/PDFs and optionally uses an external PDF-to-text program. Neither it nor its dependency is required.

## Time Machine: what to retain and what to replace

The [source implementation](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/trader-timemachine/timemachine.py) constructs a pool of complete past sessions, normalises each bar's OHLC to the preceding close, and draws a historical bar around each future time slot. It generates seeded paths and also reruns an opening-range rule on actual previous sessions. A bar touching both stop and target is counted stop-first. Simulated stop outcomes receive minus one R, including gaps.

Useful: reproducibility, separate empirical and simulated results, explicit no-hit outcomes, excluding the current session from the pool, and refusing insufficient history.

Limits: independent bar draws weaken serial/regime dependence; a larger simulation count does not create more historical evidence; fixed minus-one-R stop losses miss gap/slippage effects; no joint underlying/IV/spread/liquidity simulation; original historical replay focuses on opening-range rules rather than similar OI/volume states. Keeping only complete sessions can exclude precisely the outages, halts and illiquidity that matter. Its conditional target-versus-stop verdict does not alone describe overall net expectancy.

**Native design:** replay the full previous-evening selection and next-day monitoring process; generate labels using later prices while keeping features strictly as-of; retain the option contract selected at entry. Calculate target-first, stop-first, neither, time-to-event, MFE, MAE and net returns, separately for underlying and option. Similarity uses only training-period-scaled features: OI/volume percentiles, price structure, time of day, sector, volatility regime and days to expiry. Avoid excessive buckets that leave tiny samples.

Publish a versioned statistics table keyed by setup family, side, regime and maturity band, with sample size, uncertainty interval, training cutoff, cost model and expiry time. Load it into memory before the session. An unavailable/mismatched table invokes a documented baseline strategy or NO TRADE; it never triggers a simulation or remote query on the signal path.

Monte Carlo, if later justified, should use session/block bootstrap and joint market-state scenarios, preserving relevant dependencies. Separate trade-sequence drawdown simulation from price-path simulation. Mark all outputs as scenario estimates.

## Latency and failure contract

| Processing category | Work | Service rule |
|---|---|---|
| A: live critical path | Ingestion, validation, incremental indicators, OI/volume/PCR/strike aggregates, ranking, entry/exit, contract eligibility, risk | No LLM, HTTP research, database scan or simulation; use in-memory state and durable event publication |
| B: asynchronous intelligence | News, document extraction, explanations, optional pattern retrieval | Separate worker queue and CPU/memory limits; attach results with evidence time and TTL |
| C: offline research | Replay, Monte Carlo, feature calibration, training, reporting | Separate scheduled resources; publish validated model/statistics versions atomically |

Initial engineering targets, to be tested: optional cached statistics lookup p95 below 1 ms; total internal feed-receipt-to-signal-publication p95 below 100 ms and p99 below 250 ms under the agreed workload. These are targets, not measured results or exchange-to-screen guarantees. Feed cadence, strategy bar duration and human response are separate delays.

Simulate complete AI outage, stalled LLM calls, queue overload, cache expiry and news-service downtime. Valid deterministic strategies continue; required missing market/risk inputs produce explicit ineligibility. Background work must not consume reserved live-worker capacity.

## Evidence required before promoting any optional feature

Run paired feature-on/feature-off tests on identical point-in-time datasets, trade constraints and costs. Freeze thresholds on training data; use rolling out-of-sample windows and an untouched final period. Measure net expectancy, target-first probability, false positives under a predefined outcome rule, drawdown, opportunity count, entry delay, processing latency, research time and cost. Cluster uncertainty estimates by trading day; overlapping intraday events are not independent samples.

A feature is retained only if it provides a repeatable decision-quality or research-time benefit that exceeds its operational burden, without violating latency or risk limits. Document neutral and negative findings. Do not promote based solely on win rate, a single regime, or a repository example.

## Dependencies, security, license and costs

The inspected Python imports are standard-library modules. The congressional PDF path optionally invokes `pdftotext`; broker placement depends on external connectors rather than the ticket script. No package dependency manifest was identified in the inspected tree. Lightweight dependencies do not prove production reliability.

Before reusing any function: perform a focused code/security review, add Indian fixtures, verify edge cases and input validation, remove unofficial providers and US assumptions, and measure it against a simpler native implementation. Do not include repository fixture market/news data in distributable training datasets without appropriate rights.

The [MIT license](https://github.com/Jakeschincariol/day-trader-skill/blob/3d0f4ef6986f4984b7c6bd46f7ff4f87744c3abd/LICENSE) names Jake Schincariol, copyright 2026. Preserve the notice and permission text when copying substantial code. MIT coverage of code does not grant market-data redistribution rights.

**Incremental cost:** no repository subscription or dedicated runtime is recommended. Adapted deterministic ideas fit the planned engine. Allow an estimated ₹1,000–₹5,000/month for occasional offline research compute once enabled, and a separately capped ₹500–₹3,000/month for optional AI research. These are planning allowances, not vendor quotations; data licenses and existing infrastructure are additional.

## Implementation disposition

1. **Integrate immediately:** none of the repository code. Adopt engineering requirements now: provenance, completed-bar discipline, explicit invalidation, no-trade outcomes and exact-ticket identity.
2. **Adapt:** news provenance/deduplication, entry state transitions and predefined exit planning inside the already-planned native modules.
3. **Implement independently:** scanner, replay, central risk/lot sizing and alerts; one owner per calculation.
4. **Defer:** Monte Carlo, deeper earnings parsing and broker execution.
5. **Reject:** congressional tracking, US provider/calendar/format assumptions, duplicate services and the serial scanner-to-LLM-to-simulation-to-order pipeline.
6. **Live-latency effect:** no synchronous AI or replay delay; measure native incremental work before activation.
7. **Infrastructure effect:** no always-on repository infrastructure; isolate optional offline/AI work.
8. **Release order:** reliable data → deterministic analytics → reproducible backtest → paper evaluation on permitted data → optional enrichments → separately approved execution scope.

# Indian F&O intelligence platform — feasibility and implementation plan

Research checked 3 November 2026 · Planning only · No platform code, account connection, purchase, deployment or order placement

## 1. Executive recommendation

Proceed with a broker-independent research platform, subject to data quality and licensing gates. Build an event-driven quantitative engine for Indian stock F&O first. Keep live calculations independent of AI, use historical research to validate strategies before live recommendations, and make paper evaluation the initial trading mode on data licensed for that purpose.

Separate three procurement decisions: **live market data**, **historical research data**, and **future execution broker**. A single provider need not win all three. Existing Kite/Groww accounts reduce setup work but do not justify accepting inadequate coverage, latency or usage rights.

Provisional shortlist: compare **Dhan and Kite** first for live data, include **Kotak Neo and Upstox** in the benchmark, retain **Angel One** as an alternative, and clarify **5paisa** subscription capacity before investing in an adapter. Evaluate **Groww's newer historical endpoints** for fixed-contract F&O research. Obtain licensed-feed proposals from **TrueData and Global Datafeeds**, and consider NSE Data & Analytics for archival datasets. None is declared fastest: no authenticated feed benchmark was performed.

Five assumptions to challenge:

1. A correct underlying direction does not guarantee a profitable option purchase; IV, spread, theta, strike and entry timing matter.
2. OI and volume reveal activity, not institutional identity or net cash inflow. Every outstanding derivative has both sides.
3. Fast HTTP responses, high order limits and many subscriptions do not establish fresh market data. Measure usable quote and OI delivery separately.
4. Backtesting belongs near the beginning, not after live recommendations. Historical completeness is a dependency, not a later enhancement.
5. More indicators and AI steps can duplicate evidence and delay entry. Start with a small, testable feature set.

## 2. Scope and functional requirements

Initial operating assumption: one private user, own capital, stock-option buying, intraday research, no unattended execution. Index instruments provide context; index trading is a later separate universe. Positional research is supported later with separate settlement and overnight-risk rules.

| Requirement group | Required behavior | Initial acceptance evidence |
|---|---|---|
| Dynamic universe | Current eligible stock F&O, distinct index universe, effective-dated contracts/lot sizes/expiries, additions/removals and rollover | Reconstruct instruments on a selected historical date; no expired contract presented as tradable |
| Market analysis | Price/volume, futures OI, option chain, volatility, levels and sector context | Versioned deterministic calculations with source/time/quality metadata |
| EOD selection | Bullish, bearish, neutral and rejected candidates, evidence/conflicts/levels/triggers/invalidation | Reproducible as-of scan; display evaluated and excluded counts |
| Live monitoring | Prior-evening watchlist gets priority; broad equity/futures context remains monitored | State transitions, cooldowns, stale-data rejection and revised setup versions |
| Contract comparison | Compare actual CE/PE contracts by spread, liquidity, maturity, Greeks, scenario returns and cost | Can reject every contract despite a strong stock setup |
| Trade evaluation | Entry, invalidation, premium estimates, stops, targets, costs, lot sizing and NO TRADE | All constraints checked centrally; no risk uplift from AI confidence |
| Research | Historical replay, selection ablations, costs, regimes and uncertainty | Reproducible dataset/strategy/cost versions; no future-data joins |
| Paper/journal | Realistic fills, partial fills, rejected proposals, decisions and outcomes | Uses a permitted dataset and explicit fill assumptions |
| AI/news | Cited, timestamp-aware explanations and events | Core signals work with AI disabled; missing values never fabricated |
| Operations | Data health, authentication, reconciliation, recovery, audit and delivery monitoring | Recovery drills and measurable freshness/latency |

Resolve the watchlist inconsistency in the original brief as follows: default **10–15 total active names**, with separate bullish/bearish candidate lists that may each contain up to 15. The user can change the active cap. Never force the quota when quality or liquidity is weak.

The twenty requested dashboard modules remain in scope, grouped into five workspaces: Market & Scanner; Stock & Options Detail; Watchlist & Live Signals; Trade/Risk/Journal; Research & Data Health. Underlying and option prices remain visually separate. Every major metric displays source, effective time and whether it is observed, calculated, model-estimated, delayed or unavailable.

## 3. Data providers: expanded comparison

This is a documentation-based comparison. Availability in a document is not evidence of complete account entitlement, uninterrupted delivery or historical accuracy. Prices are displayed charges checked on the review date, not purchase quotations.

| Provider | Verified capabilities and constraints | Proposed role |
|---|---|---|
| Kite Connect | Full market quotes, instrument master, streaming, candles with optional OI; 3,000 instruments/connection and up to 3 connections/key. Historical continuous support is daily futures, not a complete expired-options archive. Connect displayed at ₹500/month | Existing-account benchmark and possible primary live adapter, subject to use rights |
| Groww | Live quotes, chain/Greeks, LTP/depth feed; documented feed cap 1,000 instruments. New historical discovery/candles advertise F&O history from 2020. Displayed ₹499/month plus tax | Fixed-contract history candidate; secondary quotes/chain validation after sampling |
| Dhan | Event-driven feed, up to 5 connections and 5,000 instruments each. Option-chain endpoint includes OI, prior OI, IV, Greeks and top bid/ask. Data subscription displayed ₹499/month plus tax | Strong candidate for broader live coverage; benchmark against Kite |
| Kotak Neo | New Srishti/native feed; current guide caps total subscribed tokens at 3,000. New expiry, option-chain and historical APIs announced. Free Trade API offering advertised; account terms apply | Live benchmark candidate; verify exact historical coverage and OI semantics |
| Angel One SmartAPI | Up to 3 concurrent sockets; 1,000 subscriptions/socket, with multiple modes on one token consuming multiple subscriptions. Historical OI explicitly covers live F&O contracts; Greeks API documented | Alternative live adapter; do not assume complete expired-options history |
| 5paisa Xstream | Documents market feed, depth and OI over WebSocket plus candles. Landing page advertises 200 subscriptions and free data/trading APIs, with inconsistent displayed order-rate figures | Clarify entitlement and limits first; advertised cap is too small for the proposed full workload |
| Upstox | V3 streaming with OI, depth and Greeks; normal limits include 2 connections and 2,000 Full-mode instruments when used alone, lower mixed-mode limits. Expired-instrument API family exists | Strong alternate live/history candidate; verify plan-specific access and history |
| TrueData | Offers authorised market-data APIs and corporate/news products; latency marketing is not a benchmark | Request a technical trial and license covering storage, research and paper use; API tariff needs quotation |
| Global Datafeeds | Listed in NSE's authorised vendor material; API offering includes chains and historical data. Published standard live API cadence is one second, L1 best bid/ask | Licensed alternative where one-second cadence suffices; not automatically faster than broker streaming |
| NSE Data & Analytics | Official EOD/history and order/trade data products with specified delivery channels | Archival/reference-data procurement when broker datasets cannot support validation |

Sources: [Kite streaming](https://kite.trade/docs/connect/v3/websocket/), [Kite history](https://kite.trade/docs/connect/v3/historical/), [Kite pricing](https://zerodha.com/products/api/); [Groww feed](https://groww.in/trade-api/docs/python-sdk/feed), [Groww backtesting](https://groww.in/trade-api/docs/curl/backtesting), [Groww pricing](https://groww.in/trade-api); [Dhan feed](https://dhanhq.co/docs/v2/live-market-feed/), [Dhan chain](https://dhanhq.co/docs/v2/option-chain/), [Dhan subscription](https://dhan.co/support/platforms/dhanhq-api/how-to-access-dhan-api/); [Kotak feed guide](https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/market-data-apis/websocket.md), [Kotak API update](https://www.kotakneo.com/bulletins/kotak-neo-trade-apis-just-got-more-powerful/), [Kotak offer](https://www.kotakneo.com/uploads/Media_Release_Kotak_Neo_introduces_zero_brokerage_zero_fee_TRADE_AP_Is_for_retail_traders_1_204ae3488a.pdf); [SmartAPI](https://smartapi.angelbroking.com/docs); [5paisa](https://xstream.5paisa.com/), [5paisa feed](https://xstream.5paisa.com/dev-docs/market-data-system/web-socket); [Upstox V3](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/), [Upstox expired instruments](https://upstox.com/developer/api-documentation/expired-instruments/); [TrueData API](https://www.truedata.in/market-data-apis), [Global Datafeeds coverage](https://globaldatafeeds.in/global-datafeeds-apis/global-datafeeds-apis/introduction/type-of-data-available/), [NSE authorised vendors](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Authorized_Realtime_Data_Vendors.pdf), [NSE historical products](https://www.nseindia.com/static/market-data/eod-historical-data-subscription).

Important historical distinction: Dhan's rolling expired-option API covers up to five years, but stock contracts fall under its narrower ATM ±3 range. A changing ATM series is not a single held contract. It cannot by itself establish full historical strike-wall coverage or fixed-contract trade P&L. Preserve returned strike/expiry identity and verify fixed-contract reconstruction before use. [Dhan expired options](https://dhanhq.co/docs/v2/expired-options-data/)

Kotak's old HS market feed was scheduled for deprecation on 15 September 2026. A future implementation must follow the new protocol, not older tutorials. Its lower-latency claim still needs measurement. [Kotak migration bulletin](https://www.kotakneo.com/bulletins/trade-api-market-feed-migration-15-september-2026/)

### Selection experiment

After account access and data-use permissions are settled, collect the same representative instruments concurrently from shortlisted feeds for 10–20 trading sessions, including open, close, an expiry/rollover period and busy sessions. Include liquid and less-liquid stock options; index-only testing is insufficient.

Measure: source-event-to-receipt delay where timestamps are comparable; otherwise relative arrival of matched events; last-trade time separately from quote time; OI update cadence; p50/p95/p99 receipt latency and jitter; quote completeness; stale intervals; crossed books; disconnects; recovery time; CPU/network load; instrument mapping failures; daily reconciliation differences.

Synchronise clocks and record monotonic receive timestamps. A broker timestamp may describe generation time rather than exchange event time. Without comparable exchange timestamps, do not claim absolute exchange latency. Do not compare ping times as a substitute for quote freshness. Validate OI units and depth modes before comparing providers.

First enforce hard requirements: legal usage, relevant stock-option fields, capacity with 30% headroom, sufficient timestamps and reliable recovery. Then compare quality, freshness, operational reliability and total cost. Select one primary source per data stream with a documented fallback. Do not silently mix a price from one provider and OI from another into the same feature baseline.

## 4. Field-by-field feasibility: existing accounts

Endpoint paths below belong to official documentation; platform endpoints later in this document are proposed internal routes.

| Data / metric | Kite source | Groww source | Cadence/history and gap |
|---|---|---|---|
| Instruments, expiry, strike, lot/tick size, IDs | `GET /instruments` or `/instruments/NFO` | Official `https://growwapi-assets.groww.in/instruments/instrument.csv` | Archive daily effective-dated masters; a current file is not historical universe membership |
| Price and daily OHLC | `/quote`, `/quote/ohlc`, `/quote/ltp`; stream | `/v1/live-data/quote`, `/ltp`, `/ohlc` under live-data | Event stream or REST snapshot; candle history is separate |
| Volume and traded average | Full quote/stream `volume`, average-price fields | Quote `volume`, `average_price` | Establish units, cumulative reset and provider semantics; do not sum cumulative volume |
| Futures/options OI | Full quote/stream `oi` | Quote `open_interest`, `previous_open_interest` | OI cadence is empirical; unchanged OI is not automatically stale |
| Daily OI change | Difference from saved/reconciled baseline | `oi_day_change`, percentage, previous OI | Recompute after validating baseline meaning; intraday deltas require snapshots |
| Bid/ask and depth | Quote depth/full stream, five levels | Quote depth and documented depth feed | Live executable-quote filtering; historical book reconstruction not established |
| OHLCV/OI history | `/instruments/historical/{token}/{interval}?oi=1` | `/v1/historical/candles` | Test stocks, futures and expired options individually; gaps cannot be invented |
| Historical expiry/contract discovery | Cache masters; continuous daily futures path | `/v1/historical/expiries`, `/v1/historical/contracts` | Groww advertises availability from 2020; sample coverage first |
| Complete option chain | Assemble master plus contract quotes; no standalone chain endpoint verified | `/v1/option-chain/exchange/{exchange}/underlying/{underlying}?expiry_date=...` | Preserve expiry, per-contract time and completeness; chain response need not be atomic |
| IV and Greeks | Compute locally; not verified as native quote fields | Chain Greeks; `/v1/live-data/greeks/exchange/{exchange}/underlying/{underlying}/trading_symbol/{trading_symbol}/expiry/{expiry}` | Broker outputs are model estimates; normalise units and validate independently |
| Weekly/monthly OI, heatmaps | Stored contract snapshots | Stored snapshots or validated history | Same contract/expiry only; not a broker-supplied universal metric |
| PCR, max pain, OI walls | Local chain aggregation | Local chain aggregation | Require defined strike coverage; partial-chain PCR must be labelled |
| IV rank/percentile and skew history | Own consistent IV series or licensed history | Same | Contract lifespan and changing maturity make naive historical comparisons misleading |
| Exact volume-at-price / aggressor order flow | Not established from broker snapshot feed | Not established | Need an appropriate licensed trade/book dataset; candle-derived profile is an estimate |
| News, corporate actions, rates/dividends, historical constituents, F&O bans | Separate source | Separate source | Broker price APIs do not establish these inputs |
| Actual institutional identity | Not supplied by these quote APIs | Not supplied by these quote APIs | Do not infer identity from OI; published participant totals have limited scope |

API evidence: [Kite instruments and quotes](https://kite.trade/docs/connect/v3/market-quotes/), [Kite history](https://kite.trade/docs/connect/v3/historical/), [Groww instruments](https://groww.in/trade-api/docs/curl/instruments), [Groww live data](https://groww.in/trade-api/docs/curl/live-data), [Groww historical discovery/candles](https://groww.in/trade-api/docs/curl/backtesting).

Kite documents full-quote batches up to 500, quote requests at 1/second and historical requests at 3/second. Groww groups quote/LTP/OHLC under 10 requests/second and 300/minute. Its newer chain/history limits and entitlements need explicit confirmation where not stated. Dhan documents a three-second restriction per unique chain request, permitting different underlyings/expiries concurrently as described; use streaming for critical prices. [Kite limits](https://kite.trade/docs/connect/v3/exceptions/), [Groww limits](https://groww.in/trade-api/docs/curl), [Dhan chain limits](https://dhanhq.co/docs/v2/option-chain/)

Do not build against Groww's deprecated `/v1/historical/candle/range`. The old page and marketing mention shorter history while newer backtesting documentation describes data from 2020; resolve account-level coverage with samples, not assumptions. [Deprecation notice](https://groww.in/trade-api/docs/curl/historical-data)

## 5. Data rights, news and reference data

**Procurement gate:** API availability and permission to retain/use data are different. Kite's published terms restrict public display and virtual/mock trading apps, and impose restrictions on permanent copies and redistribution. Obtain written clarification/permission for the intended private storage, analytics and paper evaluation, or choose a license expressly permitting them. Do not assume “private” removes all restrictions. [Kite terms](https://kite.trade/terms/)

For every selected provider, record permitted users, display/non-display use, retention, historical research, derived statistics, ML training, transmission to an external LLM, paper trading, backup, redistribution and deletion obligations. A backup provider also needs appropriate rights. A desktop/charting subscription is not automatically an API or redistribution license.

News plan: official published NSE RSS announcements/board meetings/corporate actions where terms allow, with first-seen storage; licensed announcement/news products when timeliness, coverage or historical revisions are required. Store links and allowed extracts, not unrestricted copies by default. [NSE RSS](https://www.nseindia.com/static/rss-feed), [NSE corporate-data product](https://nsearchives.nseindia.com/content/press/CorporateData.pdf)

Bulk/block deals and FII/DII totals are published context with publication timestamps, not real-time proof that a named participant is trading a particular option. Earnings dates require a maintained event calendar. Include RBI/SEBI notices and major global events through authorised sources. Historical index/sector constituents may require a separate subscription. [NSE Indices data](https://www.niftyindices.com/offerings/data-subscription)

## 6. Recommended architecture and alternatives

Use a modular Python application with separate ingestion/live, background and research processes. Add deployment boundaries only where they isolate resources or failure. Avoid a microservice for every indicator.

```mermaid
flowchart LR
  P[Broker or licensed feeds] --> A[Provider adapters]
  A --> N[Normalise and validate]
  N --> L[In-memory market state]
  L --> Q[Incremental quant engine]
  Q --> S[Setup state and contract eligibility]
  S --> R[Central risk rules]
  R --> O[Durable signal outbox]
  O --> U[Dashboard and alerts]
  N --> D[Permitted historical store]
  D --> B[Offline replay and training]
  B --> C[Versioned precomputed statistics]
  C --> Q
  E[News and event sources] --> I[Background intelligence]
  I --> U
  I --> F[Validated event flags with TTL]
  F --> S
  O --> T[Paper engine on permitted data]
  O -. Later scope .-> H[Human-approved execution gateway]
```

| Layer | Choice | Alternative and trade-off |
|---|---|---|
| Live/quant backend | Python, typed schemas, asynchronous ingestion, NumPy/Polars batch work | Go/Rust for measured ingestion bottlenecks later; rewriting early increases cost |
| API | FastAPI-style HTTP service and UI WebSocket | Node is viable for UI-facing APIs but duplicates the quantitative runtime |
| UI | TypeScript/React, chart library selected after license review | Streamlit for internal research prototypes only; less control over a sustained live terminal |
| Operational store | PostgreSQL; time partitioning, optional Timescale extension | ClickHouse when measured snapshot volume warrants a separate analytical store |
| Research store | Compressed Parquet in object storage; DuckDB/Polars queries | Relational-only history is simpler initially but costlier for large scans |
| Current state | In-memory state, Redis for shared cache where necessary | Do not require a network cache lookup for every price tick |
| Jobs/events | Durable queue/outbox and separate background/research workers | Kafka/Redpanda only if replay volume or multiple independent consumers justify operations |
| Deployment | Containerised Linux server near measured provider/network routes, automated backups | Local Windows development is fine; sleeping desktops are poor unattended collectors |

The design supports the live calculations even when every external AI service is unavailable. Resource limits keep background work from starving ingestion. A failed market feed or missing risk input can suppress a signal; an unavailable explanation cannot.

## 7. Ingestion and latency design

Three subscription tiers:

1. Broad universe: equity, representative futures expiries and market/sector indexes for context and EOD evidence.
2. Watchlist: richer futures/option quotes and relevant expiries/strikes. Example capacity only: 15 stocks × 2 expiries × 21 strikes × 2 sides = 1,260 option contracts, plus equity/futures/context. Actual contracts are discovered, never generated from assumed naming rules.
3. Candidate/held option: fastest available quote/depth processing and tighter freshness checks. Discover surrounding strikes without repeatedly resetting all subscriptions.

Full-chain EOD research and narrow live monitoring are different workloads. A narrow ATM subscription cannot produce an honest full-chain PCR. Capture all required strikes through a permitted batch/chain source, attach a coverage manifest, and prevent incomplete aggregates from masquerading as complete.

Maintain exchange event time when provided, provider time, receive time, ingestion time, calculation time and availability time. Use UTC storage and Asia/Kolkata display. Use exchange session calendars/status, including exceptional sessions and auctions; never hardcode an expiry weekday.

On reconnect: mark the affected stream degraded, resubscribe, recover snapshots, reconcile baselines, backfill supported candles and record irrecoverable gaps. Do not invent historical depth or OI events. Quarantine malformed records and cumulative-volume resets. Deduplicate messages without deleting evidence that the feed is still alive. Separate “last observed,” “last changed” and “last traded.”

Initial targets, unmeasured: internal receipt-to-signal p95 <100 ms and p99 <250 ms at the agreed load; cached statistics lookup p95 <1 ms; UI updates typically 4–10 times/second; event checks every incoming relevant update; completed-bar rules only after bar finalisation. These targets exclude exchange/provider latency, waiting for a bar to close and human execution delay. Measure OI cadence independently; a price stream at millisecond cadence does not imply equally fresh OI.

Do not write one synchronous database transaction per raw tick. Use buffered append/checkpoints for permitted raw history and durable signal/risk records. If critical audit publication fails, mark trading eligibility unavailable. Feed switching starts a new source epoch and reseeds OI/volume baselines to prevent artificial jumps.

## 8. Analytics and OI methodology

The companion [analytics specification](analytics-specification.md) defines metric formulas, inputs, intervals, interpretation, limitations and required tests. One calculation owner per feature; online and offline implementations share definitions/versioning.

OI uses actual contract identity, price-change and OI-change intervals aligned in time, minimum absolute/relative thresholds and valid starting OI. Long build-up, short build-up, covering and unwinding are descriptive price/OI quadrants. They are not observed buy/sell aggressor flow.

Each chain snapshot identifies underlying, expiry, expected contracts, observed contracts, timestamp spread and missing/stale fields. Preserve expiry-specific daily, weekly and monthly comparisons. If a contract did not exist at the comparison time, return unavailable. Rollover analysis can separately show migration between expiries; do not create an unlabeled stitched OI series.

Option model baseline: dividend-aware European pricing using a spot/dividend model or forward-based formulation with a documented discount factor. Validate rates, dividends, expiry timestamp and quote quality. European stock options on NSE are physically settled; physical-delivery risk needs separate policy even when the mathematical payoff model is European. [NSE contract specification](https://www.nseindia.com/static/products-services/equity-derivatives-individual-securities)

## 9. Stock selection and next-day monitoring

Start with two separate outputs: directional opportunity score and data/tradability eligibility. A high opportunity score cannot cancel a liquidity, stale-data or risk rejection.

Initial research baseline: equal 25% weights across four feature families—price/relative strength, volume participation, futures positioning, and option/level structure. Each family contains a small normalised set, avoiding repeated EMA/RSI/MACD votes for the same trend. These weights are transparent hypotheses, not optimised or proven weights. Compare against equal-weight price/volume-only and OI-only baselines. News sentiment initially explains; known event risk constrains eligibility.

Use robust historical percentiles by relevant time-of-day and maturity group; apply directional transformations separately for bullish and bearish scores. Missing essential families reject the full model; a separately versioned reduced-data baseline may operate, rather than silently redistributing weights. Winsorisation, normalisers and thresholds are fitted only on the training period.

EOD workflow: wait for source finalisation → validate coverage → reconcile → compute features → apply liquidity/event filters → rank → diversify by sector → freeze a versioned watchlist for the next trading session. Store supporting/conflicting evidence, levels, OI zones, trigger, invalidation and rejection reason. Later news creates a new version, not an overwritten historical record.

Next day: validate new masters, events and gaps before market opening. Evaluate opening range, VWAP, relative volume, futures/option changes and sector context. Use states `WATCHING → ARMED → TRIGGERED → INVALIDATED/EXPIRED`, followed by separate paper-position states where relevant. Conditions are strategy-versioned; unchanged conditions do not emit repeated signals. A setup must genuinely reset before rearming.

Compare premarket candidates to broad market changes without automatically chasing every new mover. A new intraday candidate must be explicitly tagged as an intraday discovery, so the previous-day selection study remains interpretable.

## 10. Contract selection and risk

Filter expired/invalid contracts, zero or stale bids, crossed books, excessive spreads, inadequate depth, insufficient volume and unacceptable event/settlement exposure. Compare liquid ATM and nearby ITM/OTM choices across eligible expiries; do not require every stock to have a tradeable option.

Use a scenario grid for underlying price, elapsed time and IV change. Compare expected bid-side liquidation value against ask-side entry plus estimated fees/slippage. Calculate delta/gamma/theta/vega exposure, premium outlay and how much underlying movement is needed within the holding period. Expiry breakeven is not an intraday target.

Every trade plan has an underlying trigger/invalidation, selected contract, option entry quote/time, premium protection rule, target scenarios, time exit, session cutoff, planned loss, full-premium exposure, risk/reward, lot count and binding constraint. Fees are effective-dated and distinguish instrument, side and settlement; do not hardcode current tax schedules into historical tests.

Risk caps are configured by the user before trading: trade risk, daily drawdown/loss, premium exposure, open positions, trades/day, sector exposure, liquidity, minimum net reward/risk and no-entry windows. Paper runs may use clearly labelled research defaults. AI confidence never increases a budget. Multiple targets need executable whole-lot allocations.

## 11. Initial database and retention

| Entity | Principal keys and fields |
|---|---|
| `underlying` | Stable ID, ISIN where available, name, stock/index type |
| `universe_membership`, `sector_membership` | Underlying, category, valid-from/to, known-at, source |
| `contract`, `contract_spec_version` | Internal ID, underlying, exchange, kind, expiry timestamp, strike, CE/PE, lot/tick size and settlement rules with validity |
| `provider_mapping` | Provider, token/symbol, contract/underlying ID, valid-from/to; tokens are not durable contract identities |
| `session_calendar`, `corporate_action`, `event` | Effective date/time, publication/first-seen time, revisions and sources |
| `market_observation`, `candle` | Instrument/source/epoch/event time, receive time, price/volume/OI/depth, quality; candle interval and version |
| `chain_snapshot`, `chain_member` | Snapshot ID, underlying/expiry, capture window, expected coverage, per-contract observations |
| `feature_value`, `feature_definition` | Instrument/underlying, as-of, available-at, version, units, inputs, quality |
| `scan_run`, `watchlist_member` | Decision cutoff, universe/data versions, scores, biases, conflicts and rejections |
| `signal`, `trade_plan`, `risk_decision` | Setup instance/version, timestamps, scenario/cost versions, central eligibility decision |
| `paper_order`, `fill`, `position`, `journal` | Account mode, contract, lots, simulated fill evidence, costs and decisions |
| `dataset_manifest`, `backtest_run`, `model_version`, `setup_statistics` | Data hashes, training cutoff, parameters, seeds, metrics, uncertainty and artifacts |
| `audit_event`, `notification_outbox` | Append-only events, actor, correlation/idempotency keys and delivery state |

```mermaid
erDiagram
  UNDERLYING ||--o{ CONTRACT : has
  UNDERLYING ||--o{ UNIVERSE_MEMBERSHIP : qualifies
  CONTRACT ||--o{ PROVIDER_MAPPING : maps
  CONTRACT ||--o{ OBSERVATION : records
  CHAIN_SNAPSHOT ||--o{ CHAIN_MEMBER : contains
  CONTRACT ||--o{ CHAIN_MEMBER : identifies
  SCAN_RUN ||--o{ WATCHLIST_MEMBER : selects
  UNDERLYING ||--o{ WATCHLIST_MEMBER : appears
  WATCHLIST_MEMBER ||--o{ SIGNAL : produces
  SIGNAL ||--o{ TRADE_PLAN : proposes
  TRADE_PLAN ||--o{ RISK_DECISION : checked
  TRADE_PLAN ||--o{ PAPER_ORDER : simulates
  PAPER_ORDER ||--o{ FILL : receives
  DATASET_MANIFEST ||--o{ BACKTEST_RUN : reproduces
  BACKTEST_RUN ||--o{ SETUP_STATISTICS : publishes
```

Partition observations by time with instrument/time indexes; candles by interval/date; object-store files by trading date, exchange and instrument type. Add indexes for underlying/expiry/time chain retrieval and availability-time historical joins. Batch files to avoid millions of tiny objects. Use decimal/tick-safe price representation, not binary float equality for order validation.

Proposed retention, always bounded by license: raw selected-stream data 7–30 days hot, snapshots 90 days hot then compressed archive, minute research data 2–5 years where permitted; preserve instrument/reference history and reproducibility artifacts. Audit retention follows actual broker/legal obligations separately from market-data retention; Kite terms include a five-year audit-record requirement. Validate backup restoration and deletion policies.

Capacity example, not actual universe size: 1,800 instruments × 375 minute checkpoints = 675,000 rows/session, or 168.75 million over 250 sessions. At an assumed compressed 80–160 bytes/row: roughly 13.5–27 GB/year for those rows before indexes, depth, raw data, replicas and backups. Budget 3–5× for the database/storage environment and measure. At one-second sampling there would be 40.5 million rows/day: do not store every unchanged full snapshot. Store changes plus periodic state/checkpoint and freshness records.

## 12. Proposed internal API

| Route | Purpose |
|---|---|
| `GET /v1/universe?as_of=...` | Eligible membership and effective specs |
| `GET /v1/instruments/{id}/candles` | Time interval/source/quality-aware candles |
| `GET /v1/chains/{underlying}/{expiry}?as_of=...` | Snapshot, coverage, age, per-contract values |
| `GET /v1/watchlists/{session}` | Versioned bullish/bearish/neutral candidates and rejections |
| `GET /v1/stocks/{id}/research` | Structured observations, calculations, conflicts and cited enrichment |
| `GET /v1/signals` | Cursor-based signal events and invalidations |
| `POST /v1/trade-plans/evaluate` | Deterministic scenario/risk calculation; no order placement |
| `POST /v1/backtests` | Enqueue reproducible research job; return job ID immediately |
| `GET /v1/backtests/{id}` | Progress and versioned results |
| `POST /v1/paper-orders` | Licensed paper simulation with idempotency key |
| `GET /v1/data-health` | Coverage, freshness, source state, gaps and quota use |
| `/v1/stream` | UI subscriptions to quotes/features/signals/health; sequence numbers and reconnect snapshot |

Envelope: source, observed-at, received-at, available-at, calculation/model version, units, quality and correlation ID. Historical queries require as-of semantics. Authenticated access, pagination, bounded queries and backpressure protect the live engine. Optional execution gets a separate service and API contract later.

## 13. AI/ML design

Quantitative code owns all prices, indicators, scores, scenarios, position sizing and eligibility. LLMs receive a bounded, validated evidence bundle containing IDs, timestamps, facts, calculations and uncertainty. Their task is explanation, news classification and contradiction detection. Validate references and numeric assertions before displaying output; treat external text as untrusted content, never instructions.

Start without ML. When sufficient representative data exists, compare regularised logistic regression against Random Forest, LightGBM or XGBoost. Predict separately defined outcomes and horizons—target-before-stop, failed breakout, next-horizon return/volatility—not a vague “stock will rise.” Calibrate probabilities, monitor drift and keep a deterministic fallback. An ML score may affect ranking only after out-of-sample validation; it cannot override hard risk rules.

Training and tuning are offline. Small validated inference can later be local and bounded; no live model API dependency. Model registry tracks feature definitions, training data/cutoff, costs, calibration, test results and rollback. Provider/model choice and live API implementation are deferred; no model subscription is required in Phase 1.

## 14. Backtesting and Time Machine

Build a common event-replay interface early so live and historical calculations use the same definitions. Recreate each evening's eligible universe and shortlist, then next-day signals and contract choices using only information available at that time. Evaluate the stock-selection contribution separately from contract-selection and exit contributions.

Historical option trade simulation must hold the actual selected contract. Enter after signal formation at the next available eligible ask plus slippage; exit at an eligible bid. Where only candles exist, label results as candle-based estimates, use conservative fills and stress costs. If stop and target fall inside one candle, use finer data or report conservative/optimistic bounds with stop-first as the conservative convention. Do not assign a guaranteed stop fill through a gap. Include partial fills, no liquidity, rejected trades, time exits and non-trades.

Measure win rate, average win/loss, net expectancy, profit factor, maximum drawdown, consecutive losses, frequency, exposure, MFE/MAE, target time and Sharpe where defensible. Segment by stock, setup, market regime and expiry distance. Include no-hit outcomes and confidence intervals. Bootstrap by day/block, not independent tick events.

Compare OI-only, price/volume, technical-only, combined, combined plus news, and later ML versions. Use chronological walk-forward splits, purging/embargo for overlapping labels, train-only normalisation and nested parameter selection. Reserve an untouched final period. Account for delisted/removed F&O names, corporate actions, historical fees, unavailable events and unsuccessful data collection.

Time Machine is a separate offline historical research service. Precompute setup/regime statistics and load them before the session. No simulation on each live signal. Optional similarity research can attach later. Monte Carlo is secondary robustness analysis, not proof of prediction. Detailed repository decisions appear in [repository-feature-evaluation.md](repository-feature-evaluation.md).

## 15. Security, execution and compliance

Server-side secrets, encrypted storage/backups, secret redaction, least privilege, authenticated private dashboard, dependency pinning and auditable configuration changes. Tokens never enter browser code or LLM context. Plan for documented daily authentication requirements and safe reconnects; no cookie extraction or undocumented endpoints.

Optional execution requires a complete, short-lived human-approved order ticket, fresh risk/funds/position checks, correct contract/expiry, broker limits, partial-fill handling, reconciliation and tamper-evident audit. No automatic order retry after an ambiguous response. Keep research permissions separate from trading credentials.

SEBI's retail-algo framework and subsequent implementation circulars require a specific deployment review; human confirmation alone is not an exemption. Zerodha currently documents registered static IP requirements for API order placement from 1 April 2026, while market-data access can use other IPs. [SEBI framework](https://www.sebi.gov.in/legal/circulars/feb-2025/safer-participation-of-retail-investors-in-algorithmic-trading_91614.html), [SEBI implementation extension](https://www.sebi.gov.in/legal/circulars/sep-2025/extension-of-timeline-for-implementation-of-sebi-circular-dated-february-04-2025-on-safer-participation-of-retail-investors-in-algorithmic-trading-_96979.html), [Zerodha static IP rules](https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/static-ip)

Before distribution, paid recommendations or third-party execution, obtain a scope-specific review of research/advisory registration, exchange permissions, data redistribution and privacy obligations. This plan is not a legal clearance. For stock options, include expiry delivery/margin rules, F&O ban/restriction flags and broker square-off policies in eligibility; never assume “long option” removes settlement obligations.

## 16. Phased roadmap

Durations are effort estimates for a small experienced team; some work overlaps. Completion is defined by gates, not dates.

| Phase | Duration | Dependencies | Deliverable and exit gate |
|---|---|---|---|
| 0. Feasibility and procurement | 1–2 weeks | Scope/budget assumptions | Usage-rights checklist, provider shortlist, samples and acceptance criteria; no unresolved permission assumption for planned uses |
| 1. Connectivity and dynamic universe | 2–3 weeks | Phase 0 | Two trial adapters, masters/mappings/calendar, feed comparison and data-health view; correct units/expiry identity and restart recovery |
| 2. History and replay foundation | 2–3 weeks | Phase 1 and archival rights | Permitted ingestion/storage, quality reports, point-in-time joins, reproducible event replay; deterministic replay results |
| 3. Price/volume/futures analytics | 2–3 weeks | Phase 2 | Incremental OI, relative volume, levels/indicators and market heatmap; formula fixtures pass |
| 4. Options and OI history | 2–3 weeks | Phases 1–3 | Expiry-aware chains, snapshots, PCR, walls and heatmaps; complete/partial coverage explicit |
| 5. EOD ranking | 2 weeks | Phases 3–4 | Configurable candidate lists, evidence, rejection reasons and locked watchlists; selection tested against baselines |
| 6. Live monitoring | 2–3 weeks | Phases 3–5 | Setup states, confirmations, invalidation/cooldowns, alerts; latency and AI-outage tests pass |
| 7. IV/Greeks and trade evaluation | 2–3 weeks | Phases 3–4, validated quotes | Model assumptions, contract comparisons, costs/scenarios/lot risk; pricing and stress checks pass |
| 8. Full strategy validation | 3–4 weeks | Phases 2,5–7 | Fixed-contract replay, walk-forward tests, Time Machine aggregates and limitations; no promotional performance claim without evidence |
| 9. Paper trading and journal | 4–8 weeks observation | Phase 8 and explicit paper-data rights | Paper/live-replay reconciliation, incident review, actual fill-quality assumptions; independent readiness assessment |
| 10. Optional AI/ML enrichment | 2–4 weeks, can overlap | Validated event data and adequate history | Background explanations; ML only if justified; core remains functional during outage |
| 11. Production hardening | 2–3 weeks | Operating evidence | Backups, restore/failover, access controls, monitors and runbooks; measured service targets |
| 12. Optional execution | Separate project | Explicit user scope and regulatory/provider review | Native approval gateway; simulated failure tests before any real order |

Planning scale: useful private research MVP roughly 8–12 weeks; robust paper-research platform roughly 5–8 months with 2–3 experienced engineers and part-time quant/QA input; broader production scope can take 6–9+ months. Solo delivery can be materially longer. Historical procurement and observation windows are independent constraints. No duration implies that a profitable strategy will emerge.

## 17. Testing strategy and release criteria

Unit/property tests: formula edge cases, zero denominators, units, incomplete windows, expiry identities, corporate-action effects, lot rounding and contract cash flows. Golden fixtures must be independently calculated; comparing a function to itself is not validation.

Integration tests: authentication expiry, rate limits, stream reconnect, partial payloads, duplicate/out-of-order records, master changes, stale and malformed quotes, incomplete chains and incompatible provider units. Contract-test each adapter against saved permitted payloads.

Replay tests: future-event perturbations must not alter earlier decisions; signal recomputation is deterministic; old scan/model/data versions remain reproducible; rewritten historical data is versioned. Keep a clear distinction between corrected research history and the originally observed live history.

Risk tests: multiple concurrent proposals, full-premium loss, gap-through-stop, zero-affordable-lots, funds unknown, stale positions, partial fills, sector caps and safe reduction of exposure. Alerts deduplicate and preserve invalidation ordering.

Operational tests: target subscription load plus bursts, AI outage, database/storage slowdown, disk pressure, clock skew, feed failover, backup restore and restart during a session. Track latency distributions, not averages alone. No live recommendation promotion before realistic backtests and paper observation pass predeclared thresholds.

## 18. Recurring costs and complexity

| Item | Planning amount | Qualification |
|---|---|---|
| Broker data | Roughly ₹500–₹1,500/month for 1–3 paid subscriptions | Kite displayed ₹500; Groww and Dhan ₹499 plus applicable tax; do not subscribe to all candidates permanently |
| App/live worker hosting | ₹3,000–₹8,000/month | Estimate for modest private workload, not a measured capacity quotation |
| Database/storage/backups | ₹1,000–₹4,000/month | Estimate; raw ticks/full depth and retention can increase it substantially |
| Optional LLM research | ₹500–₹3,000/month cap | Usage-based planning allowance; zero is acceptable initially |
| Monitoring/notifications | ₹500–₹1,500/month | Estimate, some tools can share infrastructure |
| Occasionffline computeal o | ₹1,000–₹5,000/month when enabled | Keep separate from always-on resources |
| Licensed API/archive/news rights | Quote required | Coverage, symbols, retention, non-display and paper/redistribution rights determine price |

Broker-based private infrastructure planning envelope: approximately **₹6,000–₹18,000/month**, excluding dedicated offline compute, licensed datasets, development, taxes, brokerage and statutory trading charges. It is not an all-inclusive budget for the full brief. Vendor-assisted production cost remains unresolved until written quotations arrive; do not substitute a charting-product price for an API license.

Complexity is high primarily because of point-in-time data, option-market microstructure, reliable ingest, realistic fills and operational risk. The LLM explanation layer is not the hardest component. A paid historical dataset may save development effort but still requires validation.

## 19. Decisions, limitations and recommended Phase 1

Decisions to settle before implementation: private-only versus future commercial use; acceptable monthly data/infrastructure ceiling; active watchlist size; desired historical span and quote resolution; hosting preference; which additional broker accounts are acceptable; capital/risk limits for future evaluation. No answer is required to use this plan, and no purchase is authorised by it.

Still unverified: authenticated account coverage; actual feed latency/uptime; exact historical completeness and depth; historical universe/lot-size changes; permissions for retention, AI and paper use; plan-specific alternative-provider limits; news revision history; vendor quotations; strategy profitability. A complete procurement acceptance report depends on samples and access that were not available during this planning review.

**Recommended first implementation, when requested:** a provider comparison and data-quality foundation, not an AI stock-picker. Start with a read-only private service, dynamic stock F&O universe, canonical contract IDs, permitted observation storage, feed health dashboard, quota controls and deterministic replay. Test Dhan/Kite first and add Kotak/Upstox trials if accessible. Select the live winner by measured evidence; evaluate Groww and licensed archives separately for historical research. Keep the broker adapter replaceable and all execution endpoints absent from this phase.

This plan plus the two companion reports covers the nineteen requested planning areas: executive overview; functional requirements; architecture; data feasibility and broker matrix; analytics formulas and OI methodology; ranking; schema/ER; API/ingestion; AI/ML; repository evaluation; backtesting; security; roadmap; testing; costs; limitations. It is a design baseline with explicit validation gates, not a claim that provider capabilities or trading results have already been demonstrated.

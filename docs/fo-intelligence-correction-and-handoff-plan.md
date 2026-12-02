# F&O Intelligence: correction plan and implementation handoff

Planning only — 5 November 2026. No application changes were made for this review.

Active application: the project checkout.

This plan follows the user's screenshots and a read-only source audit. Screenshots establish what was visible at capture time; they do not independently certify data accuracy or account entitlements. Proposed features below are not implemented features. The Sensibull screenshots are references for readable analysis and interaction, not a request to copy the product or its branding.

## 1. The outcome to build

After the market session ends, evaluate the eligible stock F&O universe, explain a shortlist of up to 15–20 real stocks, and save it for the next trading session. During that session, monitor every member and explain which setups are strengthening, weakening, turning bullish or turning bearish, using comparable price, volume and positioning observations.

The user should be able to answer four questions without interpreting internal diagnostics:

1. Why was this stock selected yesterday?
2. What is happening in it now, and what changed over the chosen interval?
3. Which price levels and conflicting evidence matter?
4. Why is this stock receiving attention ahead of the others?

An evening selection is a research candidate. It is not an instruction to enter at the next open. A morning gap, changed positioning, missing data or failed level can invalidate the original idea.

Target journey: **Evening scan → Saved next-session shortlist → Live watchlist/radar → Stock evidence and OI charts → Review and journal.**

## 2. What the current application actually does

| Finding | Evidence and consequence | Required correction |
|---|---|---|
| Live quotes exist separately from the scanner | Screenshots show RELIANCE/CDSL cash and futures observations. The loaded master reports 218 underlyings in that capture. | Keep the working connection, but derive the eligible universe for each session; do not hard-code 218. |
| Evening candidates are fictional | `screening.py:sample_dataset()` creates SYN01–SYN36 with invented prices and levels. `screen()` accepts only synthetic inputs. | Build a real daily-input adapter. Renaming SYN04 to a real stock would misrepresent the data. |
| Scores are prototype rules | Four uncalibrated score components produce the displayed ranking. No AI model selects these names. PCR is context, not a score component. | Show the actual rule contributions, conflicts and version. A score of 91 is not a 91% success probability. |
| No scan-to-watchlist workflow exists | The research endpoint saves a fixture run; it does not publish its members through the live watchlist. | Add session-specific publication and automatic activation. |
| Daily price and connection OI are mixed | Cash day % uses previous close. Futures OI % and activity use the first aligned observation since connection; reconnect clears it. | Introduce durable, explicitly named comparison baselines and show the matching futures price change. |
| Charts and chain fields are incomplete | A simple current-OI distribution exists, but there is no recorded time series for the requested OI-change, OI-%, PCR and volume history. Volume is collected but not displayed. | Record comparable observations and expose the missing metrics and charts. |
| PCR can be unavailable even with 22/22 fresh observations | `market.py:summarize_chain()` also checks paired sides, timestamp span at most five seconds, and a positive call-OI denominator. The screenshot alone does not identify which gate failed. | Explain the exact unavailable reason; do not weaken the gate just to display a number. |
| The chain is a limited selection | `runtime.py:_configure_selection()` follows up to 11 nearby strikes for the selected stock. It does not follow all shortlisted option chains. | Separate monitoring subscriptions from whichever detail page is open. |
| Storage is not a market archive | Latest market observations live in memory. `research_store.py` stores synthetic scan JSON in SQLite. | Add historical observations, baselines, real run provenance, published watchlists and events. |
| The UI gives technical status too much space | Large repeated KPI cards, small text and long reason paragraphs hide relevant metrics. | Give the user price, positioning, levels and reasons first; move detailed diagnostics to settings. |

The existing `docs/research-stage.md` says the user has not subscribed or seen live data. That statement is now inconsistent with the supplied live-data screenshots. Update the status documentation during implementation after checking the current capability; do not repeatedly ask the user to redo setup based on that old statement.

## 3. The three primary screens

### A. Evening shortlist

Show the market session, data cutoff, run status and target trading session prominently. Provide “Run evening scan,” plus a scheduled run when the backend is operating. Show progress through actual collection and evaluation, with explicit failure and retry states.

Display separate counts for expected universe, received inputs, valid evaluations, liquidity-qualified names, candidates evaluated in depth, selected names, reserves and missing-data exclusions. A stock excluded by a preliminary filter is different from one deeply evaluated and rejected.

Default to 15 algorithmic selections, configurable up to 20. Return fewer when fewer qualify. The intermediate 25–45-name pool is a practical target for deeper analysis, not another quota to fill.

The default table should fit the decision on one screen: rank; company and symbol; cash closing price; daily price %; setup/bias; relative volume; same-contract futures OI change %; distance to the relevant level; and a short reason. Provide a selectable “Positioning” column preset for raw futures OI, absolute change, call/put OI, scoped PCR and actual volume. Keep all fields available in the row detail instead of forcing an unreadably wide default table.

Opening a row reveals:

- Three strongest numerical selection reasons and the score breakdown.
- Futures contract and option expiry, baseline dates/times, units and source coverage.
- Price-derived support/resistance zones and separately labelled option OI concentrations.
- Conflicts, missing context and known event flags.
- What to watch next session, what would confirm that scenario, and what would invalidate it.
- Why a nearby reserve candidate ranked lower, using actual component differences.

Keep the original explanation frozen with its run. Later developments belong in the next-day view, not a rewritten account of yesterday's reasoning.

### B. Today's watchlist and radar

Load the published shortlist for the current trading session automatically. Every member stays monitored regardless of which row is open.

Offer a table and an optional heatmap. Both show company/symbol, cash price, day %, selected interval price %, futures OI change, relative volume, distance to level, current state and data coverage. Heatmap colour must correspond to a named metric and interval. Text and arrows must carry the meaning without relying only on red/green.

At the top show strongest bullish changes, strongest bearish changes, setups approaching a level, and invalidated setups. Rank recent change separately from all-day performance: the largest daily gainer is not necessarily the most recent bullish development.

Each event contains the time, comparison window, exact before/after values, explanation, conflicting evidence and invalidation condition. Preserve the evening bias next to the current state so a reversal is visible.

Proposed states: Watching, Approaching level, Testing level, Confirmed by configured rules, Weakening, Invalidated, Insufficient data. “Confirmed” must mean the defined observation rule passed, not that a trade will succeed.

Manual pins belong in a visibly separate section and do not alter the saved algorithmic ranking. Deduplicate overlapping symbols. Reserve a separate configurable monitoring budget for pins; explain when adding one exceeds capacity. A failed evening run must not silently relabel an old list as today's new selections.

### C. Stock evidence and OI charts

Keep a clear header with company, symbol, cash price, day %, selected future/option expiries, as-of time and data status. Distinguish cash price, futures price and option premium visually and in labels.

| View | Required behaviour |
|---|---|
| OI by strike | Grouped call/put bars; real strike axis; cash-price marker; expiry and scope controls; hover values; explicit units. |
| OI change by strike | Signed bars around zero for additions/reductions; compare against a named baseline or interval. Negative changes must remain visible. |
| OI change % | Separate mode with denominator shown; flag tiny baselines; show unavailable percentage when the baseline is zero. |
| Option chain | CE and PE OI, absolute change, change %, volume, premium and bid/ask around a fixed strike column. Include underlying price, ATM marker and per-field status. |
| Price, futures OI and volume | Time-aligned panels with clearly separate axes and units. Show gaps instead of drawing continuous evidence through missing observations. |
| PCR history | One declared expiry/basket and comparable coverage. Show scope changes as breaks or annotations. |
| Later: multistrike history and replay | Selected strikes over time, strike-by-time heatmap, and a historical cursor tied to recorded observations. |

Initial comparison controls: previous-session close, session opening observation, last 5/15/30 minutes and custom captured interval. Show unavailable ranges honestly. A restart cannot manufacture the missing morning history.

Use call/put colours consistently across charts. Indicate additions/reductions through sign, pattern or labels; call-versus-put colouring alone must not imply a bullish/bearish conclusion. Use readable text, stronger contrast, compact headers, lakh/crore formatting with exact hover values, and short contextual explanations. Put provider diagnostics behind an expandable details panel.

## 4. Metric definitions that must be settled before charts

Every calculated value needs an instrument identity, expiry where relevant, unit, observation time, baseline time/type, scope identifier, formula version and quality status.

| Metric | Definition and constraint |
|---|---|
| Cash day % | `100 × (cash price / previous-session cash close − 1)`. Label corporate-action adjustments consistently. |
| Futures price change | Compare the same futures contract over the same interval used for its OI change. |
| OI change | `current OI − baseline OI`, with both endpoints for the same contract and unit. |
| OI change % | `100 × OI change / baseline OI` only for a positive baseline. Zero OI is a valid observation; missing OI is not zero. |
| OI PCR | Sum put OI divided by sum call OI for a declared expiry and contract basket. Positive denominator and required coverage must be satisfied. |
| Volume | Separate cash, futures and options volume; distinguish cumulative session volume from interval volume. |
| EOD relative volume | Session volume divided by the mean of prior valid sessions, excluding the session being evaluated. |
| Intraday relative volume | Compare the elapsed interval against equivalent historical times, not a partial morning against a full-day average. |
| Distance to a level | Show rupees and %; consider volatility-normalised distance for ranking. Retain level source and formation time. |

Additional correctness rules:

- Previous-session, opening-observation, rolling-window and connection baselines are different products. Never label a connection change “today's OI change.” Persist daily baselines across reconnects.
- Futures rollover must not compare one expiry's OI with another's. Preserve both contracts' identities and show an explicit roll status.
- Keep full-expiry PCR and near-ATM/selected-strike PCR distinct. Recentring a strike window can change PCR without any change in positioning. Compare a fixed basket within a change interval or mark it non-comparable.
- Store exchange observation time, retrieval time, market session and finalized/revised status separately. A freshly downloaded quote is not necessarily a current-session observation. A valid completed-session close should not be presented as a broken live feed after hours.
- Validate what provider OI/volume units mean before converting to lots or quantities. Preserve raw values and conversion metadata. Avoid comparing raw OI counts across stocks with different lot sizes as a measure of conviction.
- Distinguish feed health from a quiet contract. Define and verify timestamp/freshness policies for each field. Do not blindly relax today's five-second PCR comparison rule or silently reuse indefinitely old values.
- For an unavailable value show a reason such as “Previous-session OI missing,” “Incomplete expiry coverage,” “Quote timestamps not comparable,” or “30-minute window still warming up.”

OI describes outstanding positions; it does not identify who is a buyer, writer or institution, and an OI increase by itself does not establish direction. Treat price/OI quadrants and “writer support/resistance” as interpretations requiring corroboration, not observed participant intent. The general distinction is explained by the [Options Industry Council](https://www.optionseducation.org/referencelibrary/faq/general-information); this source is not a statement about Indian exchange reporting schedules.

## 5. Real-data pipeline and storage

Retain Kite as the initial provider. The existing application's missing persistence and analysis cannot be fixed merely by adding another broker. Add another source only for a demonstrated coverage, reliability or historical-data gap.

Kite documents streaming full-mode OI/depth and limits of 3,000 instruments per connection, with up to three connections per API key. Build a capacity-aware subscription manager with explicit priorities; these are capacity limits, not a guarantee of low latency or complete history. See [Kite WebSocket documentation](https://kite.trade/docs/connect/v3/websocket/).

Kite's full-quote endpoint accepts up to 500 instruments per request, and its daily instrument dump includes company names for equities. Preserve canonical contract identity separately from tokens, which can be reused after expiry. Source: [Kite market quotes and instruments](https://kite.trade/docs/connect/v3/market-quotes/). Budget requests centrally against the documented quote and historical rates, currently one and three requests per second respectively, with bounded retries and backoff: [Kite rate limits](https://kite.trade/docs/connect/v3/exceptions/).

Required collection layers:

1. Session-specific reference data: eligible stock underlyings, company names, sectors, canonical contracts, lot sizes, expiries, calendar and corporate-action/event context. Any additional reference source needs provenance and known-at timestamps.
2. Daily cash/futures inputs across the declared eligible universe, including sufficient prior sessions for the selected measures. Verify baseline contract identity rather than trusting supplied booleans.
3. Option OI and liquidity observations for the declared candidate scopes, with independently computed coverage. Collect or retrieve prior-session option baselines for newly qualifying names too; recording only yesterday's selected 15 is insufficient for screening a new universe tonight.
4. Continuous observations for all published members, with priority cash/futures coverage and a declared option scope. Extra detail-page subscriptions must not remove other members' monitoring data.
5. Reproducible feature snapshots, selection runs, publication records and evidence events.

Kite historical candles can include OI when requested. Its documented continuous-history facility covers daily futures history; it does not establish that a complete expired-options chain archive is available. Verify usable contract/date coverage before designing a long options backtest, and start collecting permitted observations needed for future replay. Source: [Kite historical data](https://kite.trade/docs/connect/v3/historical/).

Continue with local SQLite for the first single-user implementation; no remote DB login is required. This matches [SQLite's guidance for application-local storage](https://www.sqlite.org/whentouse.html). Proposed location remains inside the active application's `data` directory. Preserve the existing synthetic research history rather than deleting or relabelling it.

Proposed schema responsibilities:

- Instruments/contracts and session-specific universe manifests.
- Session calendars, daily bars and canonical prior-session baselines.
- Timestamped option/futures samples, capture-batch IDs and coverage manifests.
- Versioned feature snapshots and level maps with source references.
- Immutable scan runs, candidates, exclusions and component scores.
- Watchlist publications, members, session activation and manual-pin provenance.
- State transitions, alert evidence, acknowledgement and later journal records.

Begin with bounded, batched storage writes and minute-scale research samples; a quicker in-memory event cadence can remain independent. A one-minute stored series cannot honestly provide tick-by-tick replay. Measure retention size and query cost before choosing denser history. Consider partitioned analytical files or PostgreSQL later if measured volume/concurrency warrants them. Keep storage and AI work off the quote callback.

Use versioned migrations, indexes on identity/time, a tested backup/restore path and a retention policy. Never store credentials in research records. Preserve permitted data provenance; record gaps rather than backfilling them with invented observations.

## 6. Evening selection and automatic publication

Proposed algorithm stages:

1. Validate the session and expected universe. Distinguish ineligible, missing-data and quality-failed symbols.
2. Filter tradability using cash turnover, futures liquidity and usable option spread/depth/volume. A liquid stock does not automatically have a liquid option contract.
3. Form a smaller pool for deeper option/price analysis, retaining every filter and exclusion reason.
4. Evaluate explicitly named setup families, such as continuation/breakout and support/resistance reaction. Define separate confirmation/invalidation rules rather than rewarding every stock for generic proximity to a level.
5. Combine price structure, relative strength versus market/sector, relative volume and futures positioning. Add option concentration/PCR as evidence where valid. Avoid treating correlated OI, OI %, PCR and OI-based levels as independent votes.
6. Rank eligible candidates with a transparent, versioned score; apply documented diversification constraints and deterministic tie-breaking. Keep reserves visible. Do not force a balanced number of bullish and bearish names or fill an arbitrary quota.

The existing four-part score can remain an explicit research baseline for comparison. Do not assume its weights, thresholds or supplied levels are validated. Derive price zones from available prior price observations; show option concentration zones separately. Neither is automatically a strong tradable support/resistance level.

Publication design:

- A run records source session, collection cutoff, universe version, strategy version, input hash, completeness and target next trading session.
- Use the exchange calendar, including holidays and special sessions; never calculate the next session by adding one calendar day.
- Schedule after data for the completed session meets readiness rules. A clock time alone must not mark data final. After-hours liquidity assessment should use valid in-session observations, not assume the closing bid/ask is executable.
- Only a valid real run meeting a documented coverage policy can auto-publish. A partially collected universe stays visibly partial; it must not be described as the top candidates from the full market.
- Publish atomically and idempotently. Keep the saved run, published next-session version and active monitoring list as separate objects.
- Before next-session activation, a successful rerun may supersede the pending publication with an audit record. Once the session is active, do not silently reshuffle the list through background rescoring.
- If the scan fails, preserve the last good run with its original date and a failure explanation. Carry-forward monitoring, if enabled, must be labelled as such.

## 7. Intraday detection and explanations

Build deterministic comparisons over 5/15/30-minute windows. Evaluate price movement relative to normal volatility and market/sector movement, volume relative to time of day, same-contract futures OI, response to the saved levels, and changes in comparable option baskets.

Require sufficient history, minimum meaningful absolute activity and usable liquidity. Percentage spikes from tiny baselines must not dominate. A newly added stock cannot have a valid 30-minute event until comparable history is available. Reconnect gaps, volume counter resets and scope changes qualify or interrupt comparisons.

Add persistence/debounce, cooldown and re-arm rules to prevent repeated alerts for the same unchanged condition. Store event time and evidence before rendering an explanation. Show the strongest qualifying bullish/bearish developments within the watchlist. A future broad-market discovery panel may flag outsiders separately; it must not silently replace the evening list.

The explanation format is factual: “Over [window], futures price changed [value], same-contract OI changed [value], and interval volume was [multiple] of its comparison baseline. Price [held/broke/rejected] the saved [level]. Conflicting evidence: [facts]. The setup weakens if [defined condition].” Every bracket must come from recorded evidence or a versioned rule, not a model guess.

Use templates first. An optional AI layer can later summarise validated facts, answer “why this stock?” and explain terminology. Give it evidence IDs and timestamps. It must not invent prices, classify missing observations as neutral, override quality gates, infer institutional intent, or block the live engine while waiting for a response.

## 8. Implementation sequence and acceptance gates

| Milestone | Work | Required acceptance |
|---|---|---|
| 0: Correct the current presentation | Separate synthetic research from real views; show real identity/price; label existing baselines; explain missing PCR; remove repetitive diagnostic clutter. | No fixture candidate can appear as a real selection. Every visible change metric identifies its interval and instrument. |
| 1: Data foundation | Canonical reference data, historical adapter, durable baselines, collection/coverage policies and schema migrations. | A real stock's metrics can be reproduced from retained permitted inputs across an app restart and reconnect. |
| 2: Real evening workflow | Universe scan, actual levels, evidence table, publication and next-session activation. | Run on a completed session; inspect a real shortlist and exclusions; restart; see the same published list for the correct next session. |
| 3: Understandable stock analysis | OI/absolute-change/% charts, expanded chain, PCR scope, volume and interval controls. | Chart tooltip, table row and stored inputs agree for the same contract, timestamp, unit and scope. Missing coverage has a visible reason. |
| 4: Live radar | Monitor all members, rolling comparisons, ranked state changes, conflicts/invalidation and event history. | Changing the open stock does not stop other members' monitoring. Known recorded scenarios reproduce the same events without alert spam. |
| 5: Validation and optional AI | Replay, research comparisons, journal, usability verification, then optional language explanations. | Establish data and event correctness first; evaluate usefulness on unseen sessions. No success-rate or profitability claim from fixtures or software tests. |

UI contracts and layout work can proceed alongside data collection once metric definitions are agreed. Do not substitute a polished mock dashboard for completing the real scan → published watchlist → monitoring path.

## 9. Code handoff map

All paths in this table are relative to the active application, not the earlier Documents/Codex checkout.

| Existing module | Planned responsibility/change |
|---|---|
| `src/fo_intelligence/universe.py` | Retain token-independent identity; add reference metadata and session/expiry eligibility provenance. |
| `src/fo_intelligence/market.py` | Separate named metric baselines, absolute deltas, field quality, coverage reasons and scope-safe aggregates. |
| `src/fo_intelligence/runtime.py` | Separate detail-page selection from monitoring plans; preserve baseline services across reconnects; expose monitoring coverage and state. |
| `src/fo_intelligence/screening.py` | Retain deterministic calculation and reproducible inputs; add independently validated real inputs and explicit setup evidence. Do not just remove the synthetic-only guard. |
| `src/fo_intelligence/research_store.py` | Add explicit migrated real-data/run schemas while retaining clearly separated synthetic records and backup support. |
| New focused services | Provider/history adapter, calendar/reference service, observation store, metric/level calculations, evening coordinator, watchlist publisher and event detector. Names can follow project conventions. |
| `src/fo_intelligence/server.py` | Add scan lifecycle/status, publication, scoped history and event APIs; retain existing loopback/authentication/CSRF protections. |
| `src/fo_intelligence/web/index.html`, `app.js`, `app.css` | Implement the three primary screens, compact metrics, readable charts, evidence panels and explicit missing-data states. |
| `tests/`, `docs/`, `AGENTS.md` | Cover the new behaviour and document milestone changes. Existing scope exclusions describe earlier milestones; revise them explicitly when implementing the newly authorised scope. |

Keep the existing working login, secret handling, connection lifecycle and deterministic tests. No framework rewrite, imported trading bot or second broker is required to begin this work.

## 10. Verification that proves the requested behaviour

Automated cases should cover zero versus missing OI; zero denominators; negative OI changes; identical futures contracts across baselines; expiry rolls; changing strike baskets; incomplete chains; partial universes; holidays; late data revisions; repeated publication; pins; app restart; reconnects; time-window warmup; volume resets; and failure isolation from the live feed.

Use recorded permitted samples and fakes for automated tests, not real broker endpoints. Validate aggregation arithmetic independently of the implementation under test. Preserve original known-at times so revised data cannot leak backwards into historical decisions.

Manual acceptance needs both a completed-session scan and a live-session observation. Compare a handful of metrics to the source using the same expiry, strike basket, units, baseline and timestamp. A mismatch with Sensibull is not automatically a bug when those definitions differ; the app must expose the differences so they can be investigated.

Visually verify the screens at the user's display size. The user should find a stock's price, OI change, volume, level and selection reason without scrolling through diagnostics. Confirm both bullish and bearish changes, missing data, closed-market state and reversal of an evening bias.

After correctness, evaluate whether OI/PCR additions improve an explicit price/volume baseline on unseen sessions. Track alert usefulness, missed moves, false positives and lead time. For later trade simulation, specify instrument choice, entry/exit rules, spread, slippage, costs and risk before discussing profitability. A shortlist by itself has no trading return. Journaling should compare planned and actual actions rather than assuming every loss is emotional.

## 11. What the user needs outside the code

- Keep the backend computer on, connected and awake during the intended capture/monitoring window. Closing a dashboard tab should not stop the backend; shutting down the computer will stop local collection.
- Complete the normal broker login when required. The screenshots already show real observations, so the next check is actual history/coverage capability, not assuming the connection has never worked.
- Verify access and permitted retention for the required historical/option data. Buy another data service only if a specific missing requirement cannot be met by the current source.
- No cloud database connection or paid AI account is needed for these first milestones. Configure local backup destination and sensible retention.
- Capital, position size, loss limits and execution permissions belong to a later explicitly specified trading phase. They are not prerequisites for this analysis/watchlist correction.

## 12. Next-model instruction

Work in the project checkout, read its `AGENTS.md`, and recheck the current files before making changes. This document is a plan, not evidence that the proposed features exist. Implement only when the user asks to proceed. Prioritise reliable real-session data and the complete evening-selection-to-next-session-watchlist workflow, with readable numeric evidence and OI charts. Preserve existing security and synthetic/live separation. Do not disguise fixture results as real data, claim profitability from tests, or add order execution. Report each milestone against its acceptance criteria and clearly identify any real-data behaviour that has not been verified.

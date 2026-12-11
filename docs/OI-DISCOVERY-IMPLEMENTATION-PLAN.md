# Opening OI discovery and level-reaction research: implementation plan

Planning date: **3 December 2026, IST**. This specification was initially planning-only. Subsequent implementation has added the offline P0/P1 foundation; see [actual implemented behaviour and limits](OI-DISCOVERY.md). Source assessment and live phase migration remain pending; P2–P6 are still proposed. Read [development status](DEVELOPMENT.md), [the current v1 protocol](LEVEL-RESEARCH.md) and [the implementation prompt](OI-DISCOVERY-MODEL-PROMPT.md) together. On the original machine, the private continuation note contains the observed CUB/HDFCBANK evidence.

## 1. The user’s actual strategy

**Implementation update, 10 December:** this is the original specification. Automatic preparation, live phase/opening metadata, bounded broad subscriptions, all-day encounters, sampled cash outcomes and UI have since been implemented. Read [development status](DEVELOPMENT.md) for the strike-format activation repair, verification and remaining source/option-path/validation work; the older P2–P6 status in the planning introduction is historical.

Find a liquid stock with substantial option OI concentrated at meaningful prices. Observe where it opens relative to those prices. Keep watching as it approaches, touches, briefly crosses, rejects, breaks or retests a level. Combine that price behaviour with changes in call and put OI. The user may then buy an ATM option for a short directional move. The desired product is an explainable discovery and research assistant; a profitable option strategy has not yet been established.

The key example is a stock opening at 480 with a significant call level at 500. Keep 500 in the day’s level inventory even when price is far away. If price later reaches 500, briefly moves above it and turns down, record that sequence. If it continues up or retests from above and holds, record that alternative as well. A high-OI call strike is a candidate reference level, not guaranteed resistance.

Confirmed user preference: **combined call + put OI greater than 10 lakh for one expiry**. Do not add futures OI, other expiries or index options. Exactly 1,000,000 does not pass a strict greater-than filter.

OI additions do not identify whether buyers or sellers initiated positions. Do not label CE additions automatically “short buildup” or PE additions “long buildup.” Futures price/OI classifications belong to the exact futures contract and remain separate evidence. Price confirmation, option liquidity and subsequent outcomes are necessary to assess the hypothesis.

## 2. Current implementation versus the requested behaviour

| Area | Implemented v1 / current constraint | Planned change |
| --- | --- | --- |
| Discovery | Current monitored watchlist; evening momentum/liquidity ranking | Independent all-eligible-stock OI discovery, preserving the evening list and favourites |
| Level selection | Nearby within 0.75%, calls on/above cash and puts on/below cash; monitored basket | Prior-close expiry inventory, global and local concentrations, both sides of opening/current price |
| Opening | No explicit opening-to-level scenario record | Official-open reference, indicative-open history, opening coverage and first-observed price stored separately |
| First encounter | A post-freeze approach is needed before zone recognition | Opening inside the zone is a valid encounter origin without an artificial approach |
| Crossing | Confirmed crossing ends the episode | Keep the parent level alive; follow acceptance, return, retest, continuation and failure |
| OI evidence | Selected-contract cumulative 5/10/15-minute windows; existing What changed gates | Broad snapshot discovery, additions/unwinding, absolute and percentage changes, burst evidence and opposite-side context |
| Outcomes | 5/15/30-minute cash follow-through after reactions | Typed anchors and outcomes for opening, approach, burst, contact, crossing and reactions, with failures/missing cases retained |
| Price precision | Last sampled price in a minute, not an OHLC candle | Explicit sampled resolution; preserve observed price extrema/order for active encounters without inventing ticks |
| History | Durable sequences, latest-200 read view | Complete paginated session event history, filters, durable evaluation records |
| Option return | Manual paper plans and quote evidence | Exact-contract prospective bid/ask paths; separately labelled quote-based results |

Read integration points before editing: `runtime.py`, `level_research.py`, `option_radar.py`, `eod.py`, `research_store.py`, `observation_store.py`, `forward_paths.py`, `sessions.py`, `server.py`, `paper_journal.py`, `paper_evidence.py` and the corresponding web files. Paths here are relative to `src/fo_intelligence/`.

Do not retune or overwrite `level-sequence-1` or the existing production shortlist/What changed thresholds. Add versioned discovery and v2 research alongside them. Existing records must replay under their original version.

## 3. Data contracts and eligibility

### 3.1 Units, scope and time

Canonical threshold target: CE+PE OI in **underlying-unit quantity**, one stock, one expiry, across that expiry’s declared contract inventory. Keep `raw_oi`, `raw_unit`, `normalized_oi`, `normalization_version`, contract identity and dated lot size. Kite’s clarification describes OI in individual units, not lots; blindly multiplying its OI by lot size is incorrect. Verify the Bhavcopy adapter’s convention using official specifications and same-contract comparisons before enabling the normalized gate. A missing/unknown conversion yields `unverified`, not eligibility. [Kite OI clarification](https://kite.trade/forum/discussion/6347/oi-in-historical-data)

For every result, retain source/import hash, source date, received/known time, expiry, contract count, missing contracts, unit status and calculation version. Preserve true zero. Deduplicate by full contract identity, not a reusable instrument token. A partial monitored strike basket is not total expiry OI. Do not infer zero for an omitted Bhavcopy/API row unless the source’s omission semantics have been established.

Separate four clocks: market/source time, receipt time, level/reference known time, event confirmation time. Historical decisions may use only inputs received and available by their cutoff. A later revised Bhavcopy creates a new input version, never a backdated improvement to a morning decision.

### 3.2 Independent eligible pool

Build from point-in-time stock F&O membership and the latest valid official session import known before activation. Reuse raw imported derivatives **before** the current scanner’s direction, relative-volume and momentum filters.

Initial, versioned research configuration:

| Setting | Initial specification |
| --- | --- |
| Expiry | Nearest available stock-option expiry on/after the target session; on expiry day keep it explicit, with no silent intraday roll |
| OI gate | Validated whole-expiry CE+PE sum strictly >1,000,000 units |
| Cash liquidity | At least 20 completed prior sessions; mean cash turnover >= INR 100,000,000 (10 crore), using validated turnover units |
| Momentum/RV | Not required for this pool; retain as features |
| Corporate action / instrument mismatch | Flag and exclude from comparable historical features until mapped; do not silently splice quantities |
| Missing source / insufficient history | Explain the exclusion or provisional status; do not claim complete market coverage |

The cash-liquidity value reuses the current project scale as a starting research setting, not a proven profitability threshold. Freeze eligibility for the session. Record intraday eligibility changes as a separate cohort rather than rewriting the morning denominator.

**Underlying eligibility is distinct from option tradability.** Record option turnover/volume, lots, bid/ask depth and spread. A stock can be monitored while its proposed ATM option is illiquid. Display that distinction. Do not treat high OI or an active cash market as proof that an option can be filled cheaply.

### 3.3 Frozen level inventory

Save all valid positive-OI strikes for the chosen expiry from the known prior-close import. Compute global same-side rank, share of full-expiry same-side OI and distance from previous close/open/current cash. Preserve the full inventory all day.

Initial displayed/promoted references: top three CE and top three PE strikes by OI; additionally up to two nearest qualifying strikes above and two below cash for each option side. For these additional local references, use at least 50 lots and 5% of same-side expiry OI as **provisional, versioned research filters**. Global top-three references do not need those local filters. Break ties by numeric strike ascending, deduplicate exact contracts, and label global rank versus local proximity. Store underlying quantities and lots separately.

Never delete a stored level because it is more than 0.75% away. Proximity changes monitoring priority, not the existence of the reference. The nearest relevant level and the globally largest OI level may differ substantially.

New intraday concentrations can create additional immutable definitions with `known_at`, source and version. They must not replace the prior-close level or be presented as known at the open. Level definitions remain tied to their expiry and original evidence even if current ranking changes.

## 4. Premarket and opening context

Before trading, prepare the eligible pool, level inventory, expiry/lot mappings, subscription budget and data-health checks. Use prior-close option OI at this stage. Indicative cash/futures information is useful context; it is not fresh regular-session option OI. NSE’s derivatives pre-open scope is futures, not an assurance that options are producing live pre-open OI. [NSE pre-open description](https://www.nseindia.in/static/products-services/equity-derivatives-pre-open-session)

Keep an indicative-price series separate from the eventual session-open reference. Kite states that pre-open `ohlc.open` carries the indicative equilibrium price. Do not freeze the first such field as the final official open. [Kite pre-open API update](https://kite.trade/forum/discussion/comment/52719/)

At regular-session activation, save for every reference level:

- Provider-reported session open, its source and first receipt time; previous close and opening gap.
- `open_distance_pct = 100 * (open - level) / level`; below / in-zone / above classification.
- First actually observed cash price and timestamp, first usable OI observation and timestamp.
- Whether the opening path was captured, capture start, missing opening interval and any later correction to the provider’s open reference.
- Prior-close OI, first observed regular-session OI and subsequent rolling changes as separate baselines.

Zone boundaries are inclusive: with level 500 and zone 0.15%, 499.25 through 500.75 are in-zone. “Near” means within 0.75%; “in-zone” is tighter. A 480 open is neither, but 500 remains a reference for later observation.

If startup occurs at 09:32, a later quote can report the session’s open. It cannot recreate 09:15–09:31 price/OI evolution or an alert received at 09:15. Label **opening reference available; opening path unobserved**. Same-day historical backfill is retrospective evidence and cannot turn into a prospective alert.

### Required calendar correction before new session outcomes

Audit `sessions.py` and all hardcoded session boundaries across capture, screening and forward outcomes. Use effective-dated, instrument/segment-specific phases: pre-open, continuous trading, auction/transition and closed. Store the calendar/phase-policy version with records. Do not apply a future schedule to earlier recordings.

NSE’s CAS 2.0 FAQ is explicitly effective **7 December 2026** and specifies stock derivatives closing at 15:45, with a different exception for expiring index derivatives. This is a concrete reason to verify the schedule now rather than assume 15:30 everywhere. Recheck official circulars at implementation. Cash continuous-session returns, official closing-auction returns and derivative-session returns require separate endpoint labels. [NSE effective-dated FAQ](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)

## 5. Monitoring the pool without pretending every contract is streamed

Use one central subscription and REST-budget allocator shared by current monitoring, chart selections, manual pins, paper observations and new discovery. Do not build an independent client that silently exceeds the combined budget.

1. **Broad price coverage:** stream cash for every eligible stock; use a quote mode retaining the timestamps/fields required for evidence. Futures are additional context when budget permits.
2. **Broad OI discovery:** periodically obtain selected-expiry option snapshots, including currently unpromoted stocks/strikes. Target a 60-second cycle only when measured capacity allows. This is how a new concentration outside today’s active baskets can be found.
3. **Focused streaming:** promote important nearby levels, their opposite-side contracts and proposed ATM contracts to full quotes. Start richer price-path recording before contact when possible. Global far-away reference levels can remain under broad snapshots until approaching.

Kite documents 3,000 instruments per WebSocket and up to three connections per API key. Start with one allocator and one connection, with additional connections a separately tested capacity change. [WebSocket limits](https://kite.trade/docs/connect/v3/websocket/)

Full quote requests accept up to 500 instruments and missing keys are possible; the documented quote rate is one request per second. Proposed scheduler budget: at most 0.8 quote requests/second globally, including existing consumers, with backoff and interactive capacity reserved. Measure actual response/URL limits; 500 is an upper bound, not a requirement to fill every request. [Quote API](https://kite.trade/docs/connect/v3/market-quotes/), [rate limits](https://kite.trade/docs/connect/v3/exceptions/)

Calculate required batches and achievable cycle duration before activation. If a 60-second full sweep cannot fit, lengthen the declared cycle or explicitly defer contracts; never silently claim one-minute monitoring of all stocks. A sweep is not one simultaneous snapshot: keep per-contract source/receipt times and per-stock coverage. Prefer keeping a stock’s expiry together where feasible.

Reserve existing manual/paper/active-encounter subscriptions first; then all-pool cash; then additional options ordered by proximity and measured change. Use deterministic ties and show queued/deferred counts. Do not unsubscribe an active encounter just because a different stock’s ranking improved. Record promotion/demotion times and unavailable pre-promotion history.

Unchanged OI in a fresh quote is valid unchanged observed OI. Show quote freshness separately from the last observed OI value change. No API field here proves the exchange recalculated OI once each minute. A one-minute poll cannot promise a new exchange OI update every minute.

## 6. Level lifecycle and encounter engine

Use a **parent level-day record** plus **child encounters**. Parent references persist until session end or explicit instrument invalidation. Child encounters have bounded lifetimes and can be interrupted. Event evidence is append-only.

Suggested new module: `level_research_v2.py`. Keep pure deterministic transition functions separate from capture/storage. Initial version identifier: `level-sequence-2`; configuration must be hashed into its definition.

Initial research settings retain comparable v1 geometry: near 0.75%, zone 0.15%, approach distance reduction 0.05 percentage points, reaction 0.15%, confirmation on two consecutive usable completed-minute observations. These values are not validated trading rules.

Operational sequence:

1. Parent starts with a reference and opening classification. An encounter starts on entering the near area, opening in-zone with observed opening coverage, or the first observed in-zone price after late activation (the latter has a distinct origin).
2. Record approach and zone entry. Opening-in-zone bypasses the post-start approach prerequisite. A later first-seen-in-zone cannot be relabelled an opening event.
3. Record a **sampled crossing** when observed price passes the level. A jump over the zone is `crossed_without_observed_contact`, not a proven touch.
4. A confirmed break/acceptance requires two consecutive completed observations beyond the zone. One overshoot does not satisfy this rule.
5. Keep watching after crossing or acceptance. A return into the zone creates a retest event with its approach side. Leaving back toward the prior side can become a failed-cross/failed-break rejection; leaving in the break direction can become continuation after a retest.
6. Confirm a directional reaction only after two consecutive completed observations moving away, both outside the relevant zone, with the final observation at least 0.15% of the frozen level away from the current contact leg's observed extreme. Call-side resistance rejection is downward; put-side support rejection is upward. Retest-from-the-other-side events keep their actual direction, even if it conflicts with that usual hypothesis.
7. An encounter can record multiple linked milestones. After a reaction, continue its configured outcome window. A new encounter requires price to leave the near area and re-enter, or a return to the zone after at least 15 completed minutes. Otherwise retain the existing encounter and suppress repeated identical alerts.
8. Bound unresolved children at 60 minutes or the relevant phase close; save `expired_unresolved`. The parent survives, and a later independent encounter may start. Record initial rejection and subsequent failure as separate events; never rewrite earlier evidence.

Missing cash continuity interrupts ordered price confirmation. Missing option observations mark OI evidence unavailable but need not erase a continuously observed price path. Retain a price-only transition with an explicit OI-quality failure. Changed contract identity/lot specification, or an actual gap spanning a supposed confirmation, cannot be bridged silently. After a restart retain the parent reference and start a new child with a new capture segment.

Contact/counter rules must be explicit in code:

| Contact-leg origin | Confirmed return to origin side | Two observations beyond the opposite zone boundary |
| --- | --- | --- |
| Approached from below | Downward rejection | Upward acceptance/break, not a bounce without a retest |
| Approached from above | Upward bounce | Downward acceptance/break |
| Observed opening inside zone | Opening reaction up/down; preserve any predeclared hypothesis separately | Record opening departure/acceptance in the observed direction; do not invent a prior approach |
| Retest after an accepted break | Return in the accepted direction is continuation | Confirmed return through the other side is a failure of that accepted break |

A contact leg starts at first observed zone entry, observed opening-in-zone, or a new retest entry from outside. Track the running observed high and low only since that leg began: downward reaction uses its high, upward uses its low. Reset these extrema and reaction counters at a new retest; do not reuse an old breakout's extreme. Each confirming observation must be strictly farther away in the candidate reaction direction than the previous observation and outside that direction's zone boundary. An equal price, a move back toward the level, re-entry into the zone or a new extreme in the opposing direction resets that reaction counter. The break counter resets on any observation back inside/on the zone or on the original side. Missing continuity interrupts rather than advances either counter. Preserve the two observation IDs supporting each confirmation. Distinct milestones emitted together remain linked, not independent trade opportunities.

Minute endpoint data cannot reveal an unobserved 500→501→499 movement inside one minute. For active encounters, retain observed quote-price extrema with their timestamps and an ordered bounded event buffer. Call these **sampled** extrema, not exchange candle highs/lows or complete ticks. Completed-minute confirmations remain a separate deterministic layer. Historical OHLC may label a bar containing a level, but cannot resolve intrabar order when multiple conditions occurred.

## 7. OI changes and “unusual change” evidence

For each observed contract and frozen local basket, save CE and PE independently: current OI; previous-close delta; delta since first recorded regular-session observation; rolling 1/2/5/10/15-minute absolute and percentage change; lot-equivalent change; change in same-side share; nearby competing levels; option volume and spread; cash/futures context. Label every baseline and actual elapsed interval.

Use exact endpoints when present. For asynchronous snapshot research, a bounded as-of endpoint may be used only under a versioned policy: latest valid observation at/before the target endpoint, no more than one declared sweep interval old, same contract/unit/capture continuity, and already received by the calculation cutoff. Require distinct observations with strictly increasing source times. Initial actual-span tolerance: absolute difference from the requested window <= the smaller of 30 seconds and 25% of that window. The same snapshot at both endpoints means `insufficient_span`, not zero OI change; two distinct valid observations containing equal OI are a true zero change. Show actual endpoint timestamps and freshness; a 90-second-old observation is not “fresh 1-minute OI.” Strict comparable results and as-of results must not be pooled silently. No forward fill across a disconnect.

Initial research burst rule, deliberately provisional:

- Save features even when no burst fires; successful reactions cannot be the only retained samples.
- For 2/5/10/15-minute windows, tag an addition or unwind if absolute change is at least 20 lots **and** either absolute percentage change is at least 2%, or absolute change is at least 0.5% of frozen prior-close same-side expiry OI.
- Percentage uses at least 50 lots of starting OI; smaller/zero bases show percentage unavailable. The absolute-share branch can still classify a meaningful newly forming level.
- Both addition and unwinding are events. Do not discard negative changes. A positive CE burst and a positive PE burst can coexist; store both and show competing evidence.
- Collapse simultaneous windows for the same contract/sign into one notification containing all windows. Keep the measurements; suppress the same unchanged burst for five minutes. This is notification deduplication, not deletion of data.

Whole-side denominator must be valid and known at the event time. These settings aim to collect interpretable cases; do not optimize them using today’s successful examples. Later compare relative thresholds, absolute quantities, cumulative change and time-of-day-normalized anomalies on held-out sessions. Statistical surprise needs sufficient comparable historical observations; do not invent a z-score from sparse opening data.

## 8. Outcome measurement and paper options

Create typed anchors for: opening reference, first observed near, burst, zone/contact, sampled crossing, accepted break, retest, rejection/bounce and interruption/expiry. Preserve all eligible stock-days and unreached references in aggregate denominators; repeated quotes are not independent cases.

At each event, freeze `event_at`, `known_at`, confirmation time, actual direction if defined, feature evidence, coverage, source version and reference level. Opening reference events first learned late must remain retrospective reference records.

Two different return baselines are required:

- **Reference movement:** subsequent observed cash versus the official open/prior close. This explains the day; it is not a trade available after an alert.
- **After-alert movement:** first usable cash observation whose source and receipt times are both strictly after the alert is confirmed/available, received within 60 seconds of confirmation. Preserve the actual delay; otherwise record `missing_anchor`. A late-arriving quote sourced before confirmation cannot serve as this baseline.

Define after-alert horizons from that anchor's receipt/availability time, not from the earlier price touch. For horizon h, use the first qualifying cash observation with source and receipt times at/after anchor availability + h, received no later than 60 seconds after that target. Record actual elapsed time and endpoint delay; otherwise mark `missing_endpoint`. Never silently use the closest earlier quote or another session. Keep opening-reference horizons separately labelled and anchored to the verified session-open time. Initial 60-second tolerances support the current minute sampling; they must be configuration/version fields and must not hide the low precision of a two-minute result.

For 2/5/10/15/30/60-minute horizons and phase close, record raw cash change, signed change only when a hypothesis direction was declared, sampled maximum favourable/adverse excursion, time to those extrema, time to contact/cross/reaction, coverage and continuity. Neutral/burst/opening events may have both upward and downward excursions without an invented directional win. An interruption can have later raw movement recorded, but cannot acquire a fabricated ordered setup confirmation.

Use statuses such as `pending_horizon`, `complete`, `partial`, `missing_anchor`, `missing_endpoint`, `interrupted`, `phase_boundary` and `retrospective_only`. “Awaiting final Bhavcopy” belongs to the official EOD reconciliation, not to every live intraday outcome. A five-minute horizon should mature after five minutes plus its explicit observation tolerance.

Best subsequent sampled movement is not achievable profit. Minute samples underestimate true extrema; gaps may hide them. Aggregate strict, complete results separately from partial cases, with denominators for both.

For option paper research, freeze the exact contract at the declared decision time: bearish hypothesis → put, bullish → call; nearest ATM strike by absolute cash distance, lower numeric strike for an exact tie; expiry from that decision’s declared policy. Do not roll to a different ATM as cash changes.

Proposed initial quote-validity gate: verified lot size; valid positive bid and ask, ask >= bid; both sides show at least one lot; source and receipt ages <=5 seconds at quote evaluation; spread/mid <=2%. Entry requires source and receipt times strictly after the frozen decision time, and receipt within 60 seconds of that decision. Evaluate only quotes already received; if none qualifies within that window, save `missing_entry_quote` rather than waiting indefinitely for a favourable price. These are provisional gates, and unavailable quotes stay unavailable. Record declined cases and actual spread/depth rather than hiding them.

Use the first qualifying post-decision ask as a labelled entry proxy. Freeze one lot for the initial automatic research comparison; manual decisions may have another frozen quantity. Displayed ask quantity must cover the full proposed quantity at entry, and displayed bid quantity must cover it for an exit proxy. Do not assume a multi-lot fill from one-lot depth. Keep partial-capacity results unavailable until a position/depth ledger exists. Option horizons start at entry-proxy availability; use the first valid bid at/after the horizon, within 60 seconds, with source/receipt age gates applied at evaluation. Save actual endpoint delay or `missing_exit_quote`, the frozen quantity and explicit cost/slippage policy version. Timestamp uncertainty and displayed depth mean these remain paper quote proxies, not guaranteed fills. Actual/manual fills remain separate. Automatic order placement is outside scope.

## 9. Persistence and UI

Reuse SQLite and the existing raw recordings/archive machinery. No external DB account is required. Add migrations/new tables under the existing research storage design; do not modify old evidence in place. Proposed logical records:

| Record | Required identity / evidence |
| --- | --- |
| Discovery run and membership | Session, version/config hash, import IDs, chosen expiry, eligibility reasons, units, membership known time |
| Level definition | Stock/expiry/side/strike, frozen rank/share/OI, source, known time and revision parent |
| Opening context | Provider open, first-seen cash/OI, indicative/final distinction, phase, opening coverage |
| Encounter and transitions | Parent level, encounter ID, capture segment, ordered milestones, source/receipt/confirmation time |
| OI features / bursts | Exact contract/window endpoints, absolute/% changes, denominators, quality and burst-rule version |
| Event outcomes | Anchor type, horizon, direction, prices/excursions/timing, coverage, policy version |
| Capacity / capture intervals | Actual monitored instruments, deferred scope, sweep duration, pauses and reconnects |
| Option paths | Immutable paper decision/contract, subsequent bid/ask evidence, costs and quote-proxy policy |

Use uniqueness constraints and idempotent writes for retries/restarts. Store concise frozen evidence or immutable archive references sufficient to reproduce every event; do not reference only a mutable in-memory value. Derived results may gain new versioned evidence, never overwrite their historical as-of meaning.

“Keep alerts for one day” means keep the **entire session visible**, not delete them tomorrow. Add pagination instead of silently dropping everything beyond the latest 200. Preserve daily summaries, definitions and events indefinitely by default; keep the existing verified raw-archive retention process. Any new hot-data retention target, such as 90 days, needs disk estimates and verified archive availability before deletion. Do not replace today’s retention with an untested purge.

UI additions:

1. **Morning discovery:** all eligible stocks, source badges (evening/morning/manual), previous close, official open and gap, current price, nearby call/put levels, distances, expiry OI, liquidity and coverage. Separate highest OI from nearest relevant concentration.
2. **What changed / session timeline:** Near level, OI addition, OI unwinding, Entered zone, Crossed, Accepted break, Retest, Rejected, Bounced, Interrupted. Show the observed price/level, actual window and brief reason. Keep the evening bias separate from an intraday observation.
3. **Inspect encounter:** aligned cash/level path and CE/PE OI changes; markers for detection, contact and confirmations; data gaps; frozen evidence; outcomes at each horizon; links to exact-contract paper records.
4. **Daily research summary:** eligible/monitored/deferred counts, opening coverage, event counts, missing outcomes and session-weighted results. Clear text for waiting, outside session and unavailable evidence.

Keep the heart favourites, three-day-plus saved research lists and original ranking intact. Morning discovery is a separate source/cohort, not a destructive replacement for Today’s watchlist. Favourites affect presentation; their presence must not manufacture eligibility or alter historical ranks.

## 10. Implementation sequence and acceptance gates

Implement one milestone at a time. Suggested new module names are proposals; reuse existing abstractions where they fit.

| Milestone | Main work | Completion gate |
| --- | --- | --- |
| P0: data/phase contract | Audit units and import completeness; effective-dated session phases; versioned definitions | Verified unit fixtures, strict threshold boundaries, no auction/open confusion, pre/post-effective-date tests |
| P1: offline discovery | `oi_discovery.py`; raw-import pool, frozen full-expiry level catalog, membership/exclusion report | A stock excluded by momentum can qualify; no future imports; expiry and full-scope tests; immutable reproducible runs |
| P2: live opening and capacity | Shared allocator, broad snapshot adapter, opening context, measured sweep/coverage | Capacity simulation; no current subscription eviction; late-start labels; missing keys and rate-limit recovery |
| P3: encounters and bursts | `level_research_v2.py`, parent/children, cross/retest persistence, OI feature windows | Deterministic synthetic paths in both directions; gaps and source-time tests; v1 replay unchanged |
| P4: outcomes and daily UI | All-event anchors, intraday outcomes, full-day paginated history and explanation panels | Horizon maturation, raw/signed separation, all-case denominators, browser check with isolated fixtures |
| P5: option paper paths | Exact ATM identity and quote-based paths linked to events/manual plans | Post-decision quotes only; bid/ask/cost math; stale/no-depth failures; no automatic orders |
| P6: evaluation | Frozen cohorts, independent controls, overlap handling, walk-forward review | Session-weighted holdout report including failures, costs, coverage and uncertainty; no in-sample-only promotion |

Start implementation with **P0 then P1**, not a broad rewrite of the live dashboard. P1 can be reviewed offline without disconnecting live Kite capture. P2–P4 deliver the central workflow; P5 is required before claiming option profitability. Exact-contract paper work remains valuable but cannot substitute for the discovery correction.

### Acceptance scenarios that must be executable tests

- Combined OI 999,999 / 1,000,000 / 1,000,001: only the last passes. No mixing January/December or futures; duplicate rows cannot inflate it. Missing units/chain coverage remain unknown.
- Non-shortlisted liquid stock qualifies independently; manual pins/favourites are preserved. Revised source available later cannot affect an earlier cohort.
- Level500, open480, later500: reference survives until approach. Open500 followed by observed rejection does not require an invented approach. Open505 then retest500 and bounce is not forced bearish merely because the level is CE.
- 499→500→501→499 with one beyond-zone observation: raw crossing and possible rejection, not a confirmed accepted breakout. Two beyond-zone observations followed by retest and bounce: distinct linked milestones, parent still alive. Mirror every case for PE support/downward breaks.
- Reconnect between touch and reaction: no joined confirmation. Missing OI with continuous cash: price transition remains, OI qualification unavailable. Changing the monitored basket cannot move a frozen level or silently alter denominators.
- Connect at10:00 with provider open500: opening reference is known late; no09:15 alert. Sparse minute data cannot prove an intraminute touch or ordering.
- OI zero base, very small base, large absolute/small percentage change, negative unwind, simultaneous CE/PE additions, unchanged OI and aged source quote: all correctly distinguished.
- Every event/eligible reference retains an outcome or explicit unavailable/unreached status. At the phase boundary, do not extend an intraday continuous-session horizon through an auction as if identical trading continued.
- Quote received after an alert but sourced before it cannot become an entry anchor. No cash quote within 60 seconds means missing anchor; no qualifying option ask within 60 seconds means missing entry. Horizon origins and endpoint tolerances must match their stored policy. One-lot displayed depth cannot support a two-lot quote proxy.
- Synthetic long put: ask40, later bid43, quantity100, declared costs20 → gross300/net280; stale quote or unverified lot → unavailable. Cash percentage cannot replace this calculation; ATM identity remains fixed.
- Restart and API retry cannot duplicate events or revise old known times. History pagination reaches every event for a busy session. No broker calls in automated tests and no synthetic rows in real recordings.

Use the repository’s relevant Python and UI tests after each implementation milestone, and the full required checks before a release. Planning-only documentation does not require rerunning the application tests. Keep local private evidence out of Git.

## 11. How to evaluate and improve the strategy

Separate these questions: (a) did the scanner discover the stock early enough, (b) did a reproducible reaction follow the level encounter, (c) could a specified option entry/exit policy produce a positive net result? A later large fall answers none of them alone.

Compare prospectively frozen groups: same level/price context with and without OI bursts; OI references versus independently chosen price-only references; opening-near versus later approach; persistent additions versus unwinding; first versus repeated retests. Record sector/index movement, time of day, opening gap, volatility, event/expiry context and opposite-side OI as explanatory features before selecting extra entry filters. Avoid adding many correlated filters and then choosing whichever makes existing trades look best.

Suppress overlapping same-stock/hypothesis outcome windows in a predeclared evaluation view; retain the raw events. Report per-stock-day and equal-session results, event counts, missingness, drawdowns and spread/cost sensitivity. A high percentage of favourable maximum excursions is not a strategy win rate.

Use existing recordings for diagnostics and rule design. Freeze versions before collecting a new, untouched chronological validation block; 20 new sessions is a practical initial collection target, not proof of statistical sufficiency. Require enough independent qualifying encounters across different sessions/regimes, and report uncertainty. Compare fixed stop/target/time-exit and quick-profit versus longer-hold experiments using the same entry evidence and predeclared policies. Do not promote a rule from one CUB/HDFCBANK example or keep retuning on the validation block.

Useful later additions: ATR-scaled proximity as a separately tested version; persistence/rank migration of concentrations; sector-relative price reaction; event-day exclusions; option IV/Greeks when reliably sourced; independent price-only controls; new-stock/expiry/lot history; multi-connection capacity only when measured demand requires it. None should block the core discovery/encounter/outcome work or be described as guaranteeing improvement.

## 12. Completion status of this planning task

Completed: review of current code/protocol, read-only checks of live research records, inspection of the linked browser examples, API/exchange reference checks, phased plan and reusable implementation prompt.

Not completed or claimed: v2 implementation, fresh profitability validation, an observed opening path for recordings that began late, or a live order/automatic paper entry. Application settings, source code, broker connection and recordings were left unchanged. Today's stock-specific observations are in the original machine's ignored verification notes.

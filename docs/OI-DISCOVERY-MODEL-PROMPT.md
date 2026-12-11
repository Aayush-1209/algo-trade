# Reusable implementation prompt: OI discovery and price reactions

Prepared 3 December 2026. This is a handoff for a future implementation task, not evidence that the proposed features already exist.

Continuation update, 10 December: automatic preparation, versioned opening/session context, persistent encounters, cash outcomes and dashboard integration now exist. The real-report strike-format activation bug and strategy-context filter are covered in [development status](DEVELOPMENT.md). Inspect that current status before repeating this original plan. Source-unit/inventory certification, option execution paths and independent validation remain pending.

Copy the following prompt into the implementation model's chat. The authoritative detailed specification is [OI-DISCOVERY-IMPLEMENTATION-PLAN.md](OI-DISCOVERY-IMPLEMENTATION-PLAN.md).

---

You are continuing the existing Indian F&O research application. Read `AGENTS.md`, `docs/DEVELOPMENT.md`, `docs/LEVEL-RESEARCH.md`, `docs/OI-DISCOVERY-IMPLEMENTATION-PLAN.md`, and `docs/CONTINUATION.md` when present. Inspect the actual code before changing it. Use the existing repository and its virtual environment. On the original machine it is `C:\Users\aayus\Desktop\AI Projects\ai-algo-trade`; the dashboard uses port 8765.

My strategy is to find liquid stocks near significant option OI concentrations and observe the price reaction. Example: stock opens 480, important call OI is at 500; keep watching 500 throughout the day. If price approaches 500, touches or briefly crosses it, and then shows a confirmed downward reaction, flag the observed sequence for my research/possible ATM-put decision. Also record sustained breaks, retests, bounces, failures and cases with no move. Mirror this for put-side levels. Opening directly near a level and unusually large OI changes should be visible too.

The stock pool must extend beyond my evening shortlist. My confirmed OI filter is **combined CE+PE OI strictly greater than 1,000,000 for one stock expiry**. Futures and other expiries do not count. Use validated underlying-unit quantities; preserve raw units and dated lot sizes. Do not multiply Kite OI by lot size blindly. Whole-expiry totals need declared completeness; missing is not zero. High OI is distinct from cash and option liquidity.

Build a separate discovery cohort from raw official Bhavcopy imports before the current momentum/RV ranking filters. Preserve evening lists, favourites, manual pins, all source revisions and existing strategy versions. Keep full prior-close level inventory, with global versus nearby concentrations clearly distinguished. A far-away important level must not vanish because the current v1 near filter is 0.75%.

Separate indicative pre-open prices, official session-open reference, first observed price, prior-close OI, first observed regular-session OI and rolling OI changes. A connection starting 09:32 cannot claim to have observed the opening path. Store source time, receipt time, reference-known time and confirmation time. Use only information available at each event cutoff. Verify effective-dated session phases, including the official changes effective 7 December 2026, before coding outcome cutoffs.

Implement new behaviour as versioned research alongside `level-sequence-1`. Keep a parent level alive all session and bounded child encounters. Record approach, zone entry, sampled crossing, confirmed acceptance, retest, rejection/bounce, continuation, interruption and expiry. A single overshoot is not a sustained breakout. An opening-in-zone encounter need not manufacture a preceding approach. Crossing must not end observation of the parent level. Keep price-only transitions when OI is unavailable, while making their missing OI evidence explicit. Never bridge a capture gap to assert a continuous pattern.

Collect OI additions and unwinding on both sides with absolute changes, percentages, actual endpoints, units, coverage and changing concentration. Follow the provisional versioned settings in the plan; do not optimize them around a remembered winning trade. OI addition alone cannot prove option selling or directional intent. Quote freshness and last observed OI change are different concepts.

Use one shared capacity allocator. Broad cash monitoring and periodic option snapshots discover candidates across the eligible pool; focused streaming covers near/active levels and exact paper contracts. Respect combined API limits and current subscriptions. Report actual sweep duration and deferred coverage; do not claim every option is streamed once per minute if it is not.

Persist all eligible references and typed event anchors, not only successful rejections. For 2/5/10/15/30/60-minute horizons and session/phase close, record raw/signed cash movement, sampled favourable/adverse excursions, timings and missing-data states. Separate movement from official open from movement after an alert became available. The entire session's event history must be accessible with pagination; Today is a view filter, not a deletion policy.

Keep cash results separate from option results. Exact-contract paper research freezes ATM identity/expiry/quantity at the declared decision time and uses subsequent valid bid/ask evidence, explicit costs and quote-validity gates. Do not roll to a new ATM while measuring the old decision. Paper quote proxies are not guaranteed fills. Do not place broker orders.

Implement **P0 and P1 first**, as specified in the plan: unit/completeness/calendar audit, then offline eligible-pool and frozen-level generation. Complete their acceptance tests and handoff before proceeding to live capture integration. If an earlier milestone is already completed and documented, verify it and continue the next uncompleted milestone. Do not redo completed work or rewrite the application unnecessarily.

Use isolated fixtures for tests. Cover strict OI boundary, expiry isolation, missing/zero values, late startup, open-at-level reaction, 480→500 approach, one-observation overshoot, accepted break/retest, PE mirror cases, reconnects, source/receipt cutoffs, immutable revisions, all-event outcomes and persistence. Keep v1 replay unchanged. Run relevant repository checks; no real Kite requests in automated tests.

After each milestone update public `docs/DEVELOPMENT.md` and local `docs/CONTINUATION.md` with changed files, exact tests/results, limitations, activation status and the next concrete task. Keep personal evidence, tokens, databases and recordings out of Git. Preserve the live recorder; do not restart it casually during capture. Clearly distinguish implemented, tested, activated, and still planned.

---

If only analysis is requested in the new chat, review/refine this plan without executing the implementation instructions above.

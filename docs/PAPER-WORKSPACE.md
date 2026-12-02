# Paper decisions and personal research lists

Implemented 27 November 2026; discovery-event links added 28 November. Start the app with `Start.cmd` in the project folder and open `http://127.0.0.1:8765`. The saved research and journal work without Kite login. Live quotes require Connect Kite.

## Daily use

1. Import completed NSE cash and F&O Bhavcopies and run the evening shortlist. The latest eligible real scan appears under **Today's watchlist → Saved research watchlists**, with its closing-data date and target trading session. Diagnostic or incomplete scans do not replace an eligible list.
2. Select an earlier target session to review its closing evidence. All accepted versions are retained locally; the selector shows the latest accepted version per target session. It is not limited to three days.
3. Click a heart in the saved research, evening shortlist or monitored table. The favourite stays saved across days and app restarts and appears first whenever that stock is in the displayed list. Scanner ranks stay unchanged. A heart does not add an absent stock to live subscriptions, remove other selections, or create a paper position.
4. Click **Plan a paper decision** or **Paper decisions → New plan**. Enter your own direction, entry condition, invalidation, exit rule, quantity in units and gap scenario. Choose option expiry, call/put and strike before recording entry. The underlying level and option premium are separate fields. Scanner bias is context and may differ from your intraday rejection idea.
5. Save the plan. Record a manual paper entry only when you decide the condition occurred. Enter the assumed option premium and total costs for this action. Then record the paper exit, its costs, why you exited and whether you followed the plan. This version supports one full entry and one full exit per decision; partial fills/exits are pending.
6. Add review notes or amend a plan with a reason. The original remains visible. The plan at entry is frozen separately, so changing the target afterwards does not rewrite what you intended when entering. Refresh the decision if another tab has already changed it.

## What is recorded

`data/workspace.sqlite3` stores favourites, immutable daily research snapshots, paper plans and append-only decision events, separately for live and demo workspaces. No separate database account or cloud connection is needed. Keep this database in the complete-data backup along with the other databases and archive folders. The existing **Back up research** button backs up only `research.sqlite3`, not this database. For the complete backup, stop the server and copy the entire `data` folder plus `runtime/watchlist.json` to another drive.

Each action uses the server's current timestamp. A retrospective recollection remains labelled retrospective; a historical trade cannot be backdated into a prospective record. Prospective entry must use an unexpired contract and, when specified, the plan's target date. A plan linked to a scan retains its exact scan identity and target date; create a new plan for a different session.

When the exact contract is in the loaded master and a quote has arrived, the record saves observed price, bid/ask, spread, source/receipt time, freshness, lot size and market-hours status. Missing, disconnected or stale quotes remain explicit. It does not subscribe to a different contract, fabricate missing prices or use another expiry as a substitute. Quote evidence is context, not proof that the entered paper price was executable. Quantities are entered in units; the observed lot size is context, not an automatic sizing rule.

Paper result = signed premium difference × entered quantity, less entered entry and exit costs. Costs are manual totals, not a current tax/fee calculator. Slippage is reflected only if included in the entered price or costs. This is neither broker P&L reconciliation nor a validated strategy return.

## Link the discovery to your decision

Open **Paper decisions** and use the saved-event search with a stock and optional session date. Select a saved event to begin a plan. A matching persisted **What changed?** card also offers a plan button. Cards still confirming persistence, or rolling observations that were not saved as that exact event, do not get this button. The historical catalog remains available after live cards disappear. Results are the latest 100 matching saved events; narrow the date/stock filters to find older ones. This search is explicit, without background archive polling.

The event's direction describes the detector observation. You choose your own bullish or bearish decision separately. For example, bullish futures movement may lead you to investigate a call-resistance rejection and record a bearish plan. Selecting an alert does not supply an entry condition, stop, target or proof of a reversal.

Saving a linked plan freezes the saved event payload, source/confirmation time, detector version, and the evidence actually recorded by that detector. Option events include the strike, expiry, OI endpoints and paired-strike coverage where recorded. Futures observations retain their same-contract comparison. Older events cannot acquire missing option snapshots or coverage by substitution from today's market. Current quote context is captured separately and labelled with its own time.

The original link cannot be attached or replaced later through an amendment. Add a review note or create another plan if a different event prompted a new decision. The frozen discovery remains with subsequent paper entry/exit records even if the original event row later becomes unavailable. Source lookup checks the stock, workspace mode, finite evidence and timestamps. A historical alert linked to a new plan does not backdate the plan or establish a prospective historical trade. Use **Retrospective recollection** for a review of a trade already taken.

The source events stay in `data/events.sqlite3`; the frozen plan evidence stays in `data/workspace.sqlite3`. No additional database connection is required. These links do not change the existing detector thresholds or forward-study cohorts, and they do not capture unrecorded ticks.

Some early saved alerts have no recorded confirmation timestamp. They remain in storage but cannot be linked; the application does not invent when they became known. A later rolling futures card may differ from its first saved confirmation and have no direct-link button; find the original through the catalog.

## Research context

One hypothesis is a quick bearish reaction near a nearby call-OI concentration; its mirror is a bounce near put OI. Price must actually approach and react to the level. The largest concentration across an expiry can be far from the current price, and an evening bullish bias can coexist with a separate bearish intraday hypothesis.

Preserve discovery evidence separately from the manual thesis. Personal examples and trade reviews remain in local private documentation. Do not turn recollections into prospective paper trades or optimize a detector around a few favourable examples. Large OI alone does not identify participants' intentions.

The separate [OI approach & reaction protocol](LEVEL-RESEARCH.md) now records frozen levels, cumulative OI windows, observed stages and independent price-only sequences. Existing What changed thresholds remain unchanged.

## Next development

1. Follow the exact option's quote context after paper entry: observed bid/ask-based paths, missing-quote gaps, maximum favourable/adverse movement and explicit costs. Keep this separate from manual fills and existing underlying-stock forward paths. Add partial exits only with a defined position ledger.
2. Validate the new frozen-level sequences on prospective sessions, retaining the existing one-minute gate. Opening-gap scenarios and explicit retest subtypes need their own predeclared rules.
3. Evaluate the new independent price-only sequences by session and time of day, accounting for correlated alerts. Add volume matching as a separate version; neither existing comparison establishes causality.
4. Validate Windows lock/unlock recovery and genuine late-cohort activation in an observed session. Broader universe discovery, complete point-in-time membership/lot history and verified 2027 calendar remain pending.

No automatic order placement, automatic paper trigger entry/exit, continuous option P&L marking or claimed profitability was added in this milestone.

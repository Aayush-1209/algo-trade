# OI approach & reaction research

Implemented 2 December 2026. Protocol version: `level-sequence-1`.

The hypothesis is that price sometimes approaches a nearby concentration of call OI and then moves down, or approaches a put concentration and moves up. OI itself does not identify whether buyers or sellers initiated the positions. The panel records the sequence and its failures so the hypothesis can be evaluated on future observations.

## Use the panel

1. Start the app on port 8765 and connect Kite during regular market hours. The computer must remain awake with network access. Closing the browser is different from stopping the server or putting the laptop to sleep.
2. Open **Today's watchlist → OI approach & reaction**. It uses the currently monitored stocks and option baskets, not every F&O contract in the market.
3. Select a session, optionally enter a stock, and press **Refresh observations**. Choose **Price-only comparison** to inspect independent cash-level sequences.
4. **Inspect sequence** shows the original frozen level, input coverage, cumulative OI windows, minute observations and the reason a sequence ended.

The panel refreshes about every 30 seconds while Today's watchlist is open. Recording happens in the server, independently of which page is visible. It needs usable completed-minute observations; quotes do not guarantee that OI changed every minute. Missing history stays unavailable. Previously recorded sessions are not retroactively called prospective signals.

## Predeclared protocol

These are initial research settings, not parameters proven to be profitable. Existing evening ranking and What changed thresholds are unchanged.

| Setting | Version 1 behaviour |
| --- | --- |
| OI level | Highest OI among eligible nearby strikes on the proper side of cash: calls above/equal, puts below/equal |
| Nearby | Within 0.75% of the frozen level |
| Coverage | At least two paired strikes and 60% of the monitored basket; one expiry and lot size |
| Concentration | At least 10% of available same-side OI in that basket |
| Approach | Distance closes by at least 0.05 percentage points from an observed earlier distance |
| Zone | Within ±0.15% of the frozen level after approach |
| Reaction | Two consecutive completed observations moving away, at least 0.15% away from the closest approach and back on the original side outside the zone |
| Break | Two completed observations beyond the opposite side of the zone |
| Lifetime | Up to 30 minutes, bounded by the regular session close |
| Cooldown | 15 minutes after reaction/break/expiry; an interrupted sequence may begin anew after one minute |

The level and contract basket are frozen at sequence creation. A later change in the highest-OI strike does not move that sequence's level. The recorder saves watching, approach, zone, reaction, break, timeout and interruption states; it does not discard non-reactions.

An interruption ends the sequence if a minute is skipped, the selected option or cash observation is missing, or its capture continuity, lot size or monitored scope changes. On restart, prior sequences remain inspectable as an earlier capture and are not resumed. The last 15:29 regular-session bucket can be evaluated after 15:30, but no new post-close sequence is started.

## Cumulative OI and the comparison group

5-, 10- and 15-minute OI changes compare the same selected contract across continuous minute buckets. Hover the percentage to see absolute change, actual endpoint timestamps and elapsed seconds. Zero remains zero; a zero baseline has no percentage. A missing minute or changed continuity makes that window unavailable. OI growth is recorded as evidence, not required as a new production entry gate.

The price-only group freezes the high or low of eleven sampled cash prices spanning ten minutes. It needs no option quotes or OI. It then follows the same price-stage protocol. These are sampled prices, not candle highs/lows. The two groups may choose different levels and times; this is a research comparison, not a randomized test or proof that OI adds value.

## Follow-through and storage

After a recorded reaction, the panel reads the existing cash-minute archive to show signed 5/15/30-minute movement and sampled favourable/adverse excursions. The baseline is the first usable cash observation after confirmation, not an assumed fill at the earlier signal price. Missing minutes and capture changes remain visible. Positive means movement in the hypothesis direction. These measurements are before costs and are not option returns, executable maximum profits or paper fills.

Definitions and minute evidence are appended to `data/level_research.sqlite3`. Cash follow-through is derived from `data/forward_paths.sqlite3`. No external database is required. The full data folder must be backed up separately; Git ignores it. The read endpoint is `/api/level-research`, with optional session, symbol, family and episode filters. Results show the latest 200 sequences for the filter; use stock/date filters to narrow the view.

## Evaluation still required

Collect new sessions with this version frozen. Report non-reactions, breaks, interruptions and coverage alongside reactions. Suppress overlapping stock episodes when estimating performance and report results by session as well as by event. Compare the independent price group and cumulative-OI subsets without repeatedly optimizing thresholds on the same sample. Reserve later sessions for validation.

Exact-contract option bid/ask paths, executable spread/cost assumptions, stop/target/time-exit comparisons and a separate full-universe nearby-level evening ranking remain future work. No order placement or automatic paper entry is performed by this panel.

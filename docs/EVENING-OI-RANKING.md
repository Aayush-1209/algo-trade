# Evening OI reversal watch — version 1

The default dashboard evening scan and the enabled evening schedule now use `evening-oi-reversal-1`. Choose **Momentum comparison** to run the previous ranking explicitly. Old runs, publications and forward records remain unchanged. A newly published future list replaces only its pending list, never an already active session; favourites remain saved.

## Eligibility

- Twenty prior cash sessions with assessed INR turnover averaging at least INR 10 crore.
- Combined CE+PE **strictly above 1,000,000 underlying quantity in one expiry**, proved by saved Kite observations within three minutes of the regular derivatives close. Both sides must be observed. This is an observed partial-basket lower bound, not a claimed full-expiry total.
- Options must survive into the next target session. Daily OI values and lot sizes must be usable. Existing daily history, membership and revision checks remain in force.
- Use the top three concentrations on each side separately, with at least 5% of that side's observed daily OI. A call level must be at/above the cash close; a put level at/below it. Distance must be at most 1% **and** 0.5 ATR. A broken level is not labelled a reversal candidate.
- Missing close recording or unresolved cash units excludes the stock with a reason. Daily OI units are not silently converted or certified. This first version cannot produce a qualified quantity shortlist from Bhavcopy alone on a day with no usable Kite recording.

## Ranking, fixed before outcome review

| Component | Points | Meaning |
|---|---:|---|
| Proximity | 0–35 | Distance relative to both 1% and 0.5 ATR limits |
| Concentration | 0–30 | Same-side share and rank; never combined CE+PE level ranking |
| Late OI | −20 to +20 | Average comparable 15/30/60-minute same-contract OI changes; large absolute additions and percentage additions both matter |
| Cash liquidity | 5–15 | Twenty-session turnover above the eligibility floor |

For each comparable interval, divide the signed change percentage by 10 and cap the result between −1 and +1. Multiply by the absolute change in quantity divided by 100 lots of that contract, capped at 1. Average these products across usable intervals and multiply by 20. This limits the effect of large percentages on tiny bases and avoids counting overlapping intervals three times. Unwinding reduces the score. A zero starting OI has no percentage. Missing intervals are marked unavailable and excluded from the average. With no usable percentages, the contribution is zero. The score ranks research priorities and has no probability interpretation.

One highest-scoring level is selected per stock. Another nearby opposing level is retained as a conflict. Select up to 15 or 20 stocks with score at least 35; no forced quota. The daily watchlist uses the chosen concentration, including when it is the second/third highest, and shows the selected side/level in its reasons.

## Time and persistence

Late OI ends at the last captured source sample before the effective-dated derivatives close. Every interval preserves actual start/end timestamps, OI quantities, percentage, continuity identifier, maximum sample gap and evidence hash. A reconnect, changed scope/lot or gap over 120 seconds makes the interval unavailable. Later receipts and out-of-session rows cannot enter an earlier cutoff. There is no inferred continuous increase between sampled endpoints.

Saved scans freeze their daily import IDs, ranking settings, cash-unit assessment, close quantity basket and late-window evidence in `data/research.sqlite3`. Replay uses these frozen inputs even after the working minute database is pruned. The loader can read checksum-verified available cold chunks for a date; this does not certify all expected chunks exist. Missing coverage remains visible. Credentials and recordings are excluded from GitHub.

## Workflow

Use **Evening shortlist → OI reversal watch → Run real scan** after importing the final daily files. The prior 20 sessions must match the cached official downloads for the INR assessment. An eligible future scan queues the next trading session automatically. The optional 18:30 schedule uses this mode too. Start the app and connect Kite before the session to gather evidence. No separate discovery command is needed.

The strike column shows the shortest comparable closing window and the level's share of same-side daily OI. Expand the row to compare all three intervals and the separate near-close call and put quantities. **Today's watchlist** distinguishes the active evening publication from a later research preview for the same day. Favourites can appear first while retaining their original ranks.

In the next session, wait for a new test and observed rejection/bounce. A gap beyond the level needs a fresh reclaim/retest assessment. Stock liquidity does not establish a particular option's bid/ask spread or executable depth. Cash forward moves are not put/call returns. The existing historical Bhavcopy backtest remains a **momentum comparison**; it does not backtest this new ranking. Retrospective checks of the new version must keep missing recordings, receipt cutoffs and outcome timing explicit; future sessions are the validation set.

Kite quantity convention: [Zerodha support](https://support.zerodha.com/category/trading-and-markets/trading-faqs/f-otrading/articles/option-chain-on-kite). This convention is not silently applied to the imported daily OI fields.

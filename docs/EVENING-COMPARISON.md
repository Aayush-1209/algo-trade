# Comparing evening shortlists

Open **Forward record → Evening strategy comparison**. Choose **Forward test** for lists frozen before the target trading date or **Historical replay** for reconstructions. Choose the reversal rule, maximum stock count, optional signal dates and round-trip cost. Expand an evening to inspect both sets of ranks, directions, scores, cash prices and individual outcomes.

## What runs automatically

The enabled evening schedule or a live-workspace evening scan captures momentum and the two [reversal rules](EVENING-OI-RANKING.md) using the same imported daily revisions and stock cap. Only the selected primary scan can supply a watchlist. Favourites, manual selections and the other strategy's instruments do not change the portfolios. The comparison alone does not subscribe to extra instruments. Next-day outcomes use the first imported final cash file, even when the server was off during that trading day. The OI ranking still needs a recording near the signal day's close.

The first data-ready pair is frozen separately for each signal date, cap, study type and ranking version. This includes a valid scan that selected zero stocks. Subsequent changes to the published list cannot rewrite the first comparison. A missing-data diagnostic can be followed by a valid attempt before the forward cutoff. An interrupted publication can be recovered at startup while its target date is still in the future.

## Historical replay

Select **Historical replay → Replay recorded dates**. The app checks imported dates with a following daily file and local recording evidence. It saves each date as it finishes. Leave the page open until the selected dates finish. A repeat uses frozen data-ready results. If the browser closes mid-run, start the same replay again. Missing archive dates cannot be reconstructed from daily OI alone.

The historical calculation uses first-ingested revisions for the prior 20 sessions, the signal and the outcome. It limits OI receipts to the signal day and never uses target prices in the ranking. A reconstructed list may depend on files imported later. Historical data includes only recorded coverage and is subject to selection bias. It cannot establish what a live user observed. Switching between original and same-strike rankings can change which dates qualify. Compare the actual dates before comparing headline figures.

## Reading the results

- A bullish stock return is 100 × (target close / target open − 1). A bearish pick reverses that sign. Overnight gaps are outside the measurement.
- The model equally weights selected stocks within each list. For example, a list with three candidates assigns each one third of capital. A list with one candidate concentrates the full amount in that one stock. Both strategies can hold the same symbol. Each portfolio follows its own directional bias.
- Enter an assumed round-trip cost in basis points. Ten basis points deduct 0.10 percentage points from each stock's directional return. The default is zero. This assumption is a sensitivity check.
- Only dates with two ready, nonempty lists and valid observations for every selected stock enter the aggregate. A day with a partial list, an inconsistent previous close, a missing target file or an invalid bar is identified separately. An observed zero move is retained.
- The app compounds equal-weight daily returns in chronological order, shows the mean and median day, counts positive days, and measures maximum drawdown from the running peak including starting capital. The gap is reversal minus momentum in percentage points. Compounding and drawdown are unavailable if any daily loss reaches 100%.
- These hypothetical returns test shortlist direction using stock prices. They do not model a timed reversal entry, premium return, option slippage, real fills or leverage. A single extreme day or a small basket can dominate the result.

## Local records

The `evening_pairs` table in `data/research.sqlite3` stores the paired snapshots, compressed ranking inputs, target import IDs and outcomes. No external database or scheduled terminal command is required. The local research backup includes this table. The existing published-only forward table and daily momentum backtest remain separate.

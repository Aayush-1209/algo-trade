# Analytics specification — Indian F&O research platform

Design baseline · 3 November 2026 · Proposed calculations and tests, not implemented results

## Common contract

Every metric records its definition/version, required inputs, instrument/expiry scope, input units, as-of and available-at timestamps, calculation interval, source, quality and limitations. Missing is distinct from zero. Do not forward-fill across session boundaries, provider switches, contract changes or excessive gaps. A current quote joined to an old underlying price is not a valid option valuation.

Notation: `S` spot, `F` futures/forward, `P` instrument price, `K` strike, `V` traded volume, `O` OI, `L` lot size, `h` comparison interval. Prices are INR per underlying unit unless explicitly labelled otherwise. Normalise OI/volume to documented units; retain original values. Contracts versus units cannot be inferred from field names alone.

Default research periods below are conventional starting definitions, not validated trading parameters. Completed bars drive closed-bar indicators. Rolling windows require sufficient history; report warmup rather than invent early values. Features and historical baselines use only information available before the decision.

Data categories: **B** = broker observations/history after coverage checks; **S** = our permitted stored snapshots; **R** = reference/licensed data; **M** = model estimate. Tests listed are requirements for implementation.

## 1. Price, volume and technical structure

| Metric | Formula / algorithm | Inputs, availability and interval | Interpretation, limitations and required tests |
|---|---|---|---|
| OHLCV | First/max/min/last eligible traded price; interval volume from trades or cumulative-volume differences | B; 1-minute base plus 5/15/30-minute and daily | Incomplete tick streams may not reproduce exchange bars. Test ordering, duplicate ticks, resets, auction/session policy and missing intervals |
| Price change | `P(t)/P(t-h)-1`; absolute change separately | B; tick, bar and EOD | Match the reference close and adjustment policy. Test zero/missing denominator, splits and gaps |
| Daily relative volume | Session V / mean V of prior n comparable sessions; initial n=20 | B; EOD | Do not compare partial-day V with full-day baseline. Test today excluded from denominator |
| Same-time cumulative RVOL | Today's V through session slot u / median historical V through u | B/S; update on volume changes | Compare equivalent session slots; exclude incompatible exceptional sessions. Test morning baseline, holidays, missing days and auction treatment |
| Interval volume spike | Interval V / median prior comparable-slot V; robust z-score in parallel | B/S; 1/5-minute | Low baselines create unstable ratios. Test zero median, low activity, outliers and minimum sample count |
| Volume acceleration | Current volume rate minus previous equal-window volume rate; normalised percentile separately | B/S; 1/5/15-minute | Rates use actual elapsed trading time, not wall time through breaks. Test cumulative resets and nonuniform intervals |
| VWAP | Exact: `sum(trade price × quantity)/sum(quantity)`; candle proxy: `sum(((H+L+C)/3)×V)/sum(V)` | B if validated average-price field; otherwise S/trades or candle proxy; session reset | Label the proxy. Never count cumulative volume repeatedly or treat sampled quotes as complete prints. Test weighted example, zero volume and daily reset |
| Volume profile | Sum trade quantity into tick-aligned price bins; POC is max-volume bin; value area algorithm/version explicit | Accurate trades require R or adequate trade feed; candle approximation is M; incremental/session | Quote snapshots cannot establish exact volume-at-price. Test conservation of allocated V, bin edges, ties and approximation label |
| Previous day/week/month high-low | Max H / min L across the last completed exchange period | B plus calendar; preload daily | Do not include current unfinished period. Test month/week boundary, holiday and corporate action |
| Opening range | Max H / min L during first configured normal-session minutes, initially 15 | B; establish once, monitor tick/bar crossings | Breakout variant must specify wick versus completed close. Test incomplete range, equality, missing bars and bearish mirror |
| True range / ATR | `TR=max(H-L,abs(H-prevC),abs(L-prevC))`; Wilder mean of TR, n=14 | B; completed bar/EOD | Overnight gap policy explicit; no silent partial-window substitute. Test gap-up/down, seed and warmup |
| SMA / EMA | `SMA=sum(last n closes)/n`; `EMA=αC+(1-α)prevEMA`, α=2/(n+1), SMA seed | B; each closed bar | Trend descriptions, not independent confirmations. Test flat/linear sequence and seed alignment |
| RSI | Wilder averages of gains U and losses D; `100-100/(1+avgU/avgD)` | B; n=14; closed bar | Define flat-series convention as 50, loss-only=0, gain-only=100; library differences documented. Test all cases and hand-calculated sequence |
| ADX | Positive/negative directional movement from successive highs/lows; keep only larger positive move; `DI±=100×Wilder(DM±)/ATR`; `DX=100×abs(DI+-DI-)/(DI++DI-)`; Wilder mean DX | B; n=14; closed bar | ADX measures trend strength, not direction. Test tied moves, zero denominator, seed/warmup and trend reversal |
| MACD | EMA12−EMA26; signal=EMA9 of MACD; histogram=MACD−signal | B; closed bar | Correlated with moving averages. Test constant series, warmup and consistent seed |
| Bollinger bands | SMA20 ±2×population standard deviation over same 20 closes | B; closed bar | Band crossing alone has no predetermined direction. Test constant series, variance convention and window boundaries |
| Relative strength vs Nifty/sector | Stock log return over h minus corresponding index log return over h | B/R; 5/15/30-minute, daily/weekly | Match timestamps and return/adjustment convention; historical sector membership must be point-in-time. Test flat benchmark and missing index |
| Sector participation / breadth | Eligible constituent fraction meeting a defined direction/volume rule; report available/expected count | B/R; minute | Not interchangeable with whole-market breadth. Test missing constituents and membership changes |
| Price support/resistance | Prior period levels, opening range, confirmed swing pivots, optional profile zones; merge nearby levels within versioned ATR/tick tolerance | B/S; bar/session | A pivot needing future bars becomes available only after confirmation. Test no future leakage, tolerance and equality |

Technical-indicator reference implementations for later comparison: [TA-Lib function definitions](https://ta-lib.org/functions/). Our seeding, zero-handling and session rules must remain explicit even where a library is used.

## 2. Futures OI and unusual activity

| Metric | Formula / algorithm | Inputs, availability and interval | Interpretation, limitations and required tests |
|---|---|---|---|
| Current/previous OI | Latest valid O; prior O at chosen baseline | B/S; each OI update | Show baseline identity and age. Test repeated unchanged values versus lost feed |
| Absolute/percent OI change | `ΔO=O(t)-O(t-h)`; `%ΔO=100×ΔO/O(t-h)` where prior O>0 | B/S; 5/15/30-minute, open-to-now, previous session | Zero prior O means percent unavailable, not infinity. Test units, missing boundary and exact contract match |
| OI acceleration | `ΔO_h(t)/h - ΔO_h(t-h)/h`, optionally divided by a predeclared normaliser | S; 5/15/30-minute | Changes in outstanding contracts; not net buying money. Test irregular timestamps and provider transition |
| Price/OI quadrant | Meaningful price ± and OI ±: long buildup (+,+), short buildup (−,+), short covering (+,−), long unwinding (−,−); otherwise neutral/uncertain | B/S; aligned 5/15/30-minute/daily windows | Descriptive heuristic, not participant intentions. Use minimum absolute and percentile thresholds. Test all quadrants and noise band |
| Futures volume/OI | Interval traded contract volume / average or opening OI, definition fixed | B/S; bar/daily | Turnover proxy, not count of new positions. Test unit conversion and near-zero OI |
| Futures basis | `F-S`; percentage `(F/S-1)×100`; annualised log basis `ln(F/S)/T` only away from expiry | B/R; aligned updates | Carry, dividends and stale quotes affect basis. Test timestamp skew, expiry and known dividend scenarios |
| Rollover | Separate same-expiry changes; optional share `O_next/sum(O_by_expiry)` labelled cross-expiry allocation | B/S; daily | Never treat rollover as new bullish exposure. Test near-expiry disappearance and contract addition |
| Robust anomaly score | `z=(x-median(history))/(1.4826×MAD)`; empirical percentile as fallback when valid | B/S/R; slot/maturity-conditioned windows | Require absolute liquidity thresholds; MAD=0 needs explicit fallback. Test constant series, spikes, outliers and tiny samples |
| Composite unusual activity | Family-level combination of OI, volume, price, basis and participation anomalies; weights versioned | Above inputs; minute/EOD | Separate direction from anomaly magnitude; distinguish rollover/event/illiquidity/data-quality flags. Test duplicates of correlated evidence |
| Price/OI divergence | Directional price breakout with flat/opposite meaningful OI classification, according to explicit setup rule | B/S; bar | A conflicting observation, not proof of false breakout. Test unavailable OI does not become divergence |

## 3. Options chain and multiple timeframes

| Metric | Formula / algorithm | Inputs, availability and interval | Interpretation, limitations and required tests |
|---|---|---|---|
| Strike CE/PE OI, volume and premium | Observed values keyed by underlying/expiry/strike/type; premium change relative to defined baseline | B/S; incoming updates and snapshots | LTP can be stale; distinguish last-trade and quote times. Test missing side and duplicate contract |
| OI additions/unwinding | Positive/negative ΔO for the same contract, with percentage only for positive baseline | B/S; snapshot, 5/15/30-minute and EOD | Does not identify writers versus buyers. Test negative changes and newly listed strikes |
| OI concentration | Strike OI / sum OI of same side/expiry/defined universe | B/S; chain update | Coverage affects denominator. Test total shares sum to one and partial-chain flag |
| Maximum OI / OI-change strikes | Argmax O or positive ΔO, retain all ties; separate call and put | B/S; chain update | Potential zones, not guaranteed barriers. Test ties and no positive change |
| Shifting OI walls | Track concentration-zone identity and mass over comparable snapshots; optionally OI-weighted strike | S; 5/15-minute/daily | Strike-list expansion can move an aggregate without positioning change. Test stable contract intersection and coverage changes |
| Near-spot buildup | OI changes inside a fixed moneyness/delta rule; record included contracts | B/S/M; chain update | A rolling ATM window changes membership. Report like-for-like and window-composition changes separately |
| OI potential support/resistance | Put/call concentration zones combined with subsequent price reaction and liquidity | B/S; bar/chain | Avoid interpreting every put addition as bullish. Test no price-confirmation leakage and rejected walls |
| OI PCR | `sum(PE OI)/sum(CE OI)` per expiry and declared strike set | B/S; chain update | Total means complete intended chain; zero denominator unavailable. Test scale invariance, expiry separation and missing strikes |
| Volume PCR | `sum(PE volume)/sum(CE volume)` with common cumulative or interval definition | B/S; minute/EOD | Churn and spreads can dominate. Test cumulative/interval mismatch |
| Strike PCR | PE OI(K)/CE OI(K), only when denominator/liquidity meaningful | B/S; chain update | Extremely unstable at inactive strikes. Test zero, missing side and liquidity threshold |
| Historical PCR change | PCR(t)−PCR(baseline), retaining chain-definition version | S or valid history; daily/weekly/monthly | Chain membership changes must be visible. Test ratio-of-sums versus sum-of-ratios |
| Max pain | Minimise over settlement prices x: `ΣK [CE_OI(K)×max(x-K,0)+PE_OI(K)×max(K-x,0)]`, converted to economic units once | B/S; per expiry, 1/5-minute or EOD | Static payout proxy; ignores paid premiums, hedging and future OI. Not a directional guarantee. Test hand-sized chain, ties and unit conversion |
| OI heatmap | Matrix of O or ΔO by actual strike and time, separated by expiry/type | S; selected snapshot grid | Missing cells stay missing. Test colour scaling, missing vs zero and expiry boundaries |
| Snapshot comparisons | Latest versus prior snapshot, first valid opening snapshot, prior session close, prior week-end and month-end observation | S/validated history; on demand/EOD | Preserve original expiry; if absent at baseline, unavailable. Test holiday period boundaries and unavailable opening print |
| Spread/liquidity | Spread=ask−bid; relative spread=spread/mid; depth available for proposed quantity; contract volume/OI/quote-age filters | B; each quote update | High OI alone does not prove an executable market. Test zero bids, crossed books, sparse depth and partial fills |

Multiweek stock-level IV or OI summaries are separate derived products with explicit maturity/moneyness definitions. They must never be presented as changes in one continuously existing option contract.

## 4. Option pricing, volatility and Greeks

Baseline model for continuous dividend yield q:

`d1=[ln(S/K)+(r-q+σ²/2)T]/(σ√T)`; `d2=d1−σ√T`.

`Call=S exp(-qT) N(d1)−K exp(-rT) N(d2)`.

`Put=K exp(-rT) N(-d2)−S exp(-qT) N(-d1)`.

Use continuously compounded rates and annualised decimal σ; T is actual calendar seconds to the contract's effective expiry timestamp divided by the configured year convention. With material discrete dividends, evaluate a validated dividend/forward formulation; do not use an arbitrary constant dividend yield. A forward-based European formula uses a consistent forward and discount factor. A tree or numerical model is justified when contract/dividend assumptions require it; an American-exercise model is not the default for NSE European stock options.

Price-model assumptions include no-arbitrage, a simplified volatility process and frictionless valuation. Actual markets violate these approximations. Broker Greeks are independently tagged estimates. Reference: [Options Industry Council on pricing models](https://prd-web.optionseducation.org/advancedconcepts/black-scholes-formula), [Greeks and volatility inputs](https://prd-web.optionseducation.org/advancedconcepts/volatility-the-greeks), [NSE individual-security contracts](https://www.nseindia.com/static/products-services/equity-derivatives-individual-securities).

| Metric | Formula / algorithm | Inputs, availability and interval | Interpretation, limitations and required tests |
|---|---|---|---|
| IV | Bounded root solve `model_price(σ)=observed price`; prefer fresh valid midpoint for mark, bid/ask IV interval for uncertainty | B+R+M; material quote change, typically up to once/second per active contract | Midpoint is not execution. Reject violated no-arbitrage bounds, zero vega, stale inputs and failed convergence. Test model-to-IV round trip |
| Delta | `∂price/∂S`; call `exp(-qT)N(d1)`, put `exp(-qT)(N(d1)-1)` | M; with IV refresh | Local sensitivity, not a calibrated physical win probability. Test finite differences and call-put relation |
| Gamma | `∂²price/∂S²=exp(-qT)φ(d1)/(Sσ√T)` | M; with IV refresh | Large near expiry; numerical instability. Test finite differences, positivity and near-expiry rejection policy |
| Theta | `−∂price/∂T`, scaled to INR/unit/calendar day | M; with IV refresh/time checkpoint | Holding-time decay also interacts with IV/price. Test finite difference and year/day units |
| Vega | `∂price/∂σ=S exp(-qT)φ(d1)√T`; divide by 100 for one volatility percentage point | M; with IV refresh | Preserve decimal versus percentage-point convention. Test 1-point bump and shared call/put vega |
| Rho | `∂price/∂r`; divide by 100 for one rate percentage point | M/R; with valuation | Rate-curve/model assumptions matter. Test rate bump and put/call signs under baseline |
| Historical volatility | Sample stdev of daily log returns ×√252, with window n recorded | B/R; daily | Intraday return annualisation needs its own sampling definition. Test flat series, adjustment policy and sample/population convention |
| ATM IV | Interpolate valid neighbouring strikes around forward/spot ATM under declared rule | B/M; minute | Do not pick the cheapest premium or a stale nearest strike. Test missing neighbours and expiry selection |
| IV rank | `100×(current IV−past min)/(past max−past min)` | S/R/M; daily consistent-maturity series, initially 252 prior sessions | Report insufficient history; flat range unavailable. Test roll consistency and outlier sensitivity |
| IV percentile | `100×count(past IV < current IV)/N`, declared tie policy | S/R/M; same baseline as rank | Not interchangeable with rank. Test ties and strict historical cutoff |
| Skew | Example: matched-expiry 25-delta put IV minus 25-delta call IV; strike-IV curve retained | B/M; minute | Interpolation and sparse quotes matter. Test sign/delta convention and missing target deltas |
| Expected move | Approximate one-sigma magnitude `S×σ×sqrt(horizon years)` | M; minute/scenario | Not a calibrated confidence band or target. Test horizon/volatility scaling and IV maturity match |
| Expiry breakeven | Long call `K+premium+allocated costs/unit`; long put `K-premium-allocated costs/unit` | B/R; proposed fill | Expiry-only payoff concept. Test lot/fee allocation; not used as required intraday spot target |
| Premium scenario | Reprice at scenario S, IV and remaining T; approximate small move by delta, gamma, theta and vega terms | M plus quotes; cached scenario refresh | Stress IV crush, adverse IV expansion, sideways decay and failed breakout. Test local approximation against full repricing; use full model for large changes |

Pricing tests also include put-call parity under matched assumptions, monotonicity, intrinsic/upper bounds, deep ITM/OTM, expired contracts, zero/negative invalid inputs, dividend dates, timestamp skew and bid/ask consistency. No model-generated price is labelled an observed market quote.

## 5. Ranking, execution assumptions and risk mathematics

| Metric | Formula / algorithm | Inputs, availability and interval | Interpretation, limitations and required tests |
|---|---|---|---|
| Initial ranking score | Mean of four family percentiles: price/relative strength, volume, futures, option/level structure | Earlier features; EOD and incremental live | Separate bullish/bearish transforms; weights are hypotheses. Test missing families, double-counted features and train-only normalisers |
| Data eligibility | All strategy-required inputs meet age, coverage, units and liquidity rules | B/S/R; every relevant update | AI availability is never a required input. Test AI outage and required market-feed outage separately |
| Net scenario reward | Quantity ×(scenario exit bid−entry ask) minus all costs/slippage | B/M/R; plan refresh | Never assume midpoint fills. Test both directions of underlying with long CE/PE premium P&L |
| Planned stop loss | Quantity ×(entry ask−planned exit premium) plus fees/slippage, with stressed fill alternative | B/M/R; plan refresh | Stop price is not guaranteed. Test gap beyond stop and unavailable exit bid |
| Premium exposure | Quantity ×entry premium plus costs for long option | B/R; plan refresh | Separate from planned stop loss; settlement obligations handled separately. Test complete premium loss |
| Net reward/risk | Positive net target reward / positive planned loss, separately for target scenarios | Above; plan refresh | A ratio is not expectancy. Test nonpositive reward/risk and costs dominating small target |
| Whole-lot sizing | Largest integer n≥0 satisfying `n×L` quantity, loss budget, premium/cash cap, sector/open-position limits and exact cost function | B/R plus account state; each proposal | Fees may not scale linearly. If n=0, NO TRADE; do not move stop simply to force size. Test one lot over budget and lot-size changes |
| Daily risk control | Track realised net P&L, current marked P&L, drawdown, open stress loss and pending commitments separately | Account/fill/quote ledger; each event | Not sum of intended losses alone. Test concurrent reservations, partial fills, exits and unknown account state |
| Contract suitability | Filter hard constraints, then compare net scenario utility and robustness for the same underlying setup | B/M/R; selected contracts | No cheap-premium preference; no forced contract. Test all rejected and wide-spread apparent bargain |
| News/event labels | Structured entity/event/direction classification with source, known-at and uncertainty | R; asynchronous | Not numeric market truth. Test later publication, revised announcement, contradictory sources and unsupported claims |

All entry/exit rule variants specify their exact thresholds, minimum observation age, cooldown, rearm condition, event windows and bar timing in versioned configuration. Threshold calibration is offline. A cancelled, expired or invalidated signal cannot retain an actionable status in the UI.

## 6. Historical evaluation metrics

Inputs are reproducible fixed-contract simulations or separately labelled observed paper outcomes, with cost model, fill policy and dataset version. Compute after each research run and daily for operational reporting.

| Metric | Definition | Limitation and test |
|---|---|---|
| Win rate | Positive-net-P&L closed trades / all closed trades; zero outcomes explicit | Report sample size and uncertainty; test zero trades |
| Average win/loss | Mean positive P&L; mean absolute negative P&L | Empty class unavailable; costs included |
| Expectancy | Mean net P&L/trade and mean net R/trade; report both | R denominator is pre-entry planned risk; test differing trade sizes and no-hit exits |
| Profit factor | Sum gains / absolute sum losses | No losses gives undefined/unbounded flag, not a promotional finite value |
| Maximum drawdown | Max peak-to-subsequent-trough decline in marked equity; INR and percentage | Intraday marks and capital convention matter; test gaps and deposits separately |
| Sharpe | Mean daily excess portfolio return / sample stdev ×√252 | Include no-trade days; dependence and short samples limit inference. Test zero variance |
| Target-first / stop-first / neither | First valid exit condition after fill and before horizon; ambiguity policy explicit | Candle ordering is unknown; test both levels inside one bar |
| MFE / MAE | Max favourable/adverse executable-mark excursion from fill to exit/horizon, in INR and R | Option and underlying measured separately; test long PE while underlying falls |
| Time to target/stop/exit | Trading-time elapsed from executable fill | Neither observations are censored, not zero time. Test session close |
| Consecutive losses / frequency | Longest loss run; counts by day and eligible opportunity | Ordering and no-trade periods explicit |
| Selection lift | Paired next-day outcomes for ranked shortlist versus preregistered eligible-universe controls | Separate better selection from fewer trades; test point-in-time membership |
| Feature contribution | Paired feature-on/off out-of-sample change in expectancy, drawdown, delay and false positives | Multiple testing and changing opportunity sets matter |
| Probability quality | Brier/log loss plus calibration by held-out probability bin | Class balance and label definition explicit; probabilities unavailable with inadequate evidence |

For every new optional feature, record processing p95/p99, signal delay, missed trades, review minutes saved and infrastructure/API cost alongside trading statistics. A feature may be retained for reducing research work even without a proven return increase, provided it does not impair live decisions.

## 7. Required verification package before use

Each module ships with a metric contract, independent numeric fixtures, failure fixtures, online-versus-replay consistency checks, input-availability report, timing benchmark and change log. Formula tests establish correctness; out-of-sample experiments establish whether a strategy using them has useful predictive value. Neither substitutes for the other.

Unresolved provider-dependent details remain explicit: OI unit/cadence, historical completeness, auction volume treatment, dividend/rate source, exact calendar semantics, historical bid/ask availability and data-use rights. Any metric relying on missing inputs remains unavailable or clearly model-estimated.

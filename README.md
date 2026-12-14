# F&O Intelligence

A local Indian stock futures and options research app. It screens completed trading sessions using NSE Bhavcopies, explains each evening selection, carries eligible lists into the next trading session and records how the underlying stocks behaved. The live workspace uses Kite for watchlist prices and open interest.

See [Daily workflow](docs/DAILY-WORKFLOW.md) for the morning and evening routine, forward records and shutdown instructions.

**Evening shortlist** defaults to [same-strike reversal](docs/EVENING-OI-RANKING.md). It looks for liquid F&O stocks closing near a leading call or put concentration. The observed call and put OI together must exceed 10 lakh for one expiry. The selected side needs at least 1.5× the opposite OI at the same strike. Recent additions rank first.

**Forward record → Evening strategy comparison** compares momentum against the original or same-strike reversal ranking for matching dates. Both shortlists are recorded during a real evening scan. Only the chosen list can become the active watchlist. See [paired study and historical replay](docs/EVENING-COMPARISON.md) for how the app measures directional stock returns.

**OI opportunities:** Today's watchlist also prepares a separate pool from saved Bhavcopies automatically. It retains large call/put references throughout the session, records approaches, contacts, rejections, breaks and retests, and follows sampled cash outcomes. **My OI-rejection pattern** filters confirmed call-level downward reactions or put-level bounces with positive comparable five-minute OI change. Qualification and monitoring activation are shown separately. No discovery terminal commands are needed; read [the dashboard workflow and current limits](docs/OI-DISCOVERY.md).

**Forward record → [OI reaction review](docs/OI-REACTION-REVIEW.md)** compares near alerts, contacts, confirmed reactions and breaks. Follow cash moves through both trading halves and compare 5, 15 and 30 minute outcomes with one-lot option estimates where comparable bid and ask quotes exist.

Choose **Timing → Recorded minutes · cash only** for a separate comparison using consecutive minutes of stock prices. The default keeps the original timing checks and eligible paper option estimates.

## Start and view real data

1. Clone this repository and open its folder. Install Python 3.11, then run `Setup.cmd`. It creates `.venv`, installs the pinned dependencies and creates a local `.env` from the blank template. Node.js is needed only for JavaScript development checks.
2. Run `Start.cmd` and open `http://127.0.0.1:8765`. If an older version is running, stop it with Ctrl+C and restart. The server reads its installed source from this checkout.
3. Open **Evening shortlist**. A fresh clone has no personal data or saved runs. Fetch completed sessions first. **Closing OI chart** shows call/put OI, change, percentage change and volume by strike. You can review saved runs offline. OI reversal watch requires saved Kite observations near the derivatives close and 20 prior sessions of verified cash turnover.
4. To update the archive, use the fetch control for a completed session or import its final CM and FO CSV pair. Choose **Run real scan**. An eligible run made before its target date queues that list for the next exchange session. The optional **Fetch and scan after 18:30 IST** setting works while the live-mode server runs.
5. For **Today's watchlist** and **Stock & OI evidence**, configure the project `.env` with `APP_MODE=live`, `KITE_API_KEY` and `KITE_API_SECRET`. Register `http://127.0.0.1:8765/kite/callback` for this Kite app and complete **Connect Kite** locally with market-data access. Live evidence needs observations of the monitored instruments on comparable timestamps. `Demo.cmd` runs the explicitly fictional preview.

## Data and research

The app uses local SQLite. No external database account is required. `data/research.sqlite3` holds daily imports and revisions, rankings, publications and historical replay outcomes. Original ZIPs live under `data/bhavcopy/`. `data/observations.sqlite3` holds minute samples for strike replay, `data/events.sqlite3` holds radar evidence, and `data/forward_paths.sqlite3` preserves cash-minute endpoints for tracking published stocks and alerts. `data/workspace.sqlite3` stores heart favourites, saved daily research lists and manual paper decisions with their audit history. `data/level_research.sqlite3` stores frozen levels and subsequent observed sequences. User pins live in `runtime/watchlist.json`. The research backup button covers only the research database. To back up the complete record, stop the server and copy the full `data` folder and `runtime/watchlist.json`. GitHub tracks the application, not these private databases or credentials.

**OI approach & reaction:** Today's watchlist includes a separate research panel that freezes nearby OI concentrations, observes price approaches, reactions and breaks, and displays cumulative 5/10/15-minute OI changes. An independent price-only group uses recent sampled cash highs/lows. Confirmed reactions have 5/15/30-minute cash follow-through when recorded observations are available. It starts collecting prospectively while the app and Kite run; old recordings are not relabelled as new signals. Read [the protocol and limits](docs/LEVEL-RESEARCH.md).

**Paper decisions and favourites:** the main watchlist includes saved research lists with target-date selection and persistent hearts. Open **Paper decisions** to find a saved discovery alert by stock/date, link it to your own plan, manually record entry/exit and costs, and review adherence. The alert evidence is frozen; its observed direction remains separate from your chosen trade direction. Unlinked manual plans remain available. Read [the paper workspace guide](docs/PAPER-WORKSPACE.md). These are paper assumptions, not broker orders or automatic fills.

**Momentum comparison** keeps the earlier daily screen using same-contract futures price/OI, relative cash volume, turnover and proximity to price-derived levels. It remains available without intraday recordings. The Bhavcopy backtest tests that momentum screen. Use **Forward record** to review outcomes of published OI lists. A score ranks research candidates under the saved rules. Incomplete inputs can produce a diagnostic scan that cannot supply a future session's active list.

`Archive-recordings.cmd` saves a consistent snapshot of currently retained live minute samples while Kite stays connected. Retention archives samples into `data/recording_archive/` before deleting them from the working database; failed verification pauses cleanup. New snapshots and transfers also save manifests listing their expected files, allowing a missing chunk to be detected. Open **Stock & OI evidence → Recording source → Saved archive**, then choose a saved session, stock and expiry to replay older recordings. Archive replay uses a separate disposable query cache and never merges into live data. Recovery creates a separate database. See [recording preservation and recovery](docs/DAILY-WORKFLOW.md#preserve-and-recover-recordings). Copy the full data folder to another drive for protection from laptop or disk loss.

The daily replay scores the directional move of each selected underlying from the next open to the next close. It also records the gap, high/low excursions, breadth, peer-relative behaviour, a cash price/volume control and matched option strikes. Intraday decisions and option fills require more granular data. See [development status](docs/DEVELOPMENT.md) for data limitations and next priorities.

## Commands

Run in PowerShell from the project root.

```powershell
.\.venv\Scripts\python.exe -m fo_intelligence bhavcopy --from 2026-09-28 --to 2026-11-08
.\.venv\Scripts\python.exe -m fo_intelligence backtest --from 2026-10-28 --to 2026-11-06 --limit 15 --cost-bps 20 --holdout-start 2026-11-03
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m pip check
node --check src/fo_intelligence/web/app.js
```

For local official ZIP files, add `--folder <directory>` to `bhavcopy`. To recheck the archive for revisions, use `--refresh`. The current calendar covers 2026. The dashboard binds to loopback and uses local origin and CSRF checks. Broker session tokens stay in memory. There is no order-placement interface.

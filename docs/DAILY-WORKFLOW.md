# Daily workflow for F&O Intelligence

For persistent heart favourites, earlier saved watchlists and the new manual paper journal, see [Paper decisions and personal research lists](PAPER-WORKSPACE.md). Valid evening scans appear immediately in the homepage's research panel with their target date; live monitoring keeps its own activation rules.

## Start on your laptop

Double-click `Start.cmd` in the project checkout, then open `http://127.0.0.1:8765` in your browser. Dependencies are installed in this project's `.venv`. If the dashboard is already open and responding, use that instance. Keep its terminal open for the session.

To collect evidence for **OI reversal watch**, select **Connect Kite** before trading and leave the app connected through the derivatives close. Check **Data health**, **Fresh / subscribed** and **Feed updates**. After restarting the server, connect again. You can review saved evidence or run the scan after disconnecting if the close was recorded. The daily **Momentum comparison** can run without a recording.

## After the close

1. Open **Evening shortlist → Add a completed trading session**. Choose the trading date and click **Fetch NSE Bhavcopy**. If final reports are still pending, retry later. You can also import the matching final NSE cash and F&O CSVs.
2. Select the **Imported session**, keep **Same-strike reversal · 1.5×**, choose a maximum of **15** or **20**, then **Run real scan**. The scan checks at least ₹10 crore in average daily cash turnover over the prior 20 sessions and recorded same-expiry CE+PE OI above 10 lakh. It ranks nearby top-three call and put levels separately and checks the opposing OI at the same strike. Missing close evidence can exclude a stock. See [eligibility and ranking](EVENING-OI-RANKING.md).
3. **Strike OI Δ / share** shows the shortest comparable closing interval, the strike’s rank and its share of OI on that side. Expand **Selection evidence & next session** for separate call and put quantities, observed contract counts, 15/30/60-minute changes, actual times, score components and conflicting evidence. **Closing OI chart** compares daily reports by strike. OI alone does not establish seller intent.
4. Check for **Queued for the … watchlist** before shutting down. Only a qualifying real scan published before the target trading date supplies that day's algorithmic watchlist. Retrospective scans stay available under **Saved runs**. Use **Include rejected & reserve names** to inspect exclusions.

For hands-off evenings, enable **Fetch and scan after 18:30 IST while the server is running**. The schedule uses same-strike reversal with a maximum of 15 stocks and retries unavailable reports. It keeps an already published valid list for that source date, including a manual 20-stock list. The laptop must be awake and connected. If it was switched off, run the manual steps after restart. Publishing still requires a future target date. A manual scan can replace a pending list.

Open **Forward record → Evening strategy comparison** to compare [momentum and reversal](EVENING-COMPARISON.md) without republishing. The separate daily Bhavcopy backtest covers momentum alone. **Preview same-strike rules** on an original OI scan also leaves the queued watchlist unchanged.

If you rescan after the target date begins, the **Target trading session** dropdown can show both **Active** and **Research** for today. Active shows the original evening picks. Research shows the newer preview with its own ranks. Switching views does not alter the monitored list. Manual stocks can raise the live count above the evening list size. The live liquidity check can temporarily hide a name with insufficient fresh evidence.

**Today's watchlist** shows the next queued list in a separate **Ready for [date]** panel. These names activate on that date alongside your manual pins; they are not today's active list. A saved scan created on or after its target date stays research until you explicitly start monitoring it. It cannot recover earlier intraday OI.

If you missed the evening scan, connect Kite, open a data-ready real scan targeting today in **Evening shortlist**, and choose **Monitor from now** before the session closes. It adds those names alongside existing evening picks and manual stocks. Only one late scan per date is supported; its first start time is permanent and repeated clicks do not reset it. Old-rule scans need a fresh scan under current rules. Historical, future, synthetic or incomplete scans cannot start this way.

In **Forward record**, the separate **Scans monitored from their activation time** panel shows movements from the first timely cash sample after activation, including best/worst observed moves, 5/15/30-minute outcomes and missing coverage. A pre-open activation starts measuring at the regular open. Prices before the start and full-day highs/lows are excluded. The late list and its results survive restart; it does not become a prior-evening publication.

Verified exchange contract exits appear in the scan's exclusions with their source circular. They no longer look like missing futures data. Unexplained missing contracts or contradictory data still prevent publication. The current explicit exit policy covers IEX and IREDA from 25 November 2026, under NSE/FAOP/76497.

## During the next session

The live stock table now displays only stocks passing the cash-liquidity and observed >10-lakh one-expiry OI screen. Missing evidence is shown in the filter status; saved lists/hearts are not removed. The independent **OI opportunities** panel contains separate call/put nearby-level cards and an all-session **My OI-rejection pattern** history. See [screen definitions and limits](OI-DISCOVERY.md).


Open **Today’s watchlist** and connect Kite. It monitors every mapped name on the published list and your manual pins, with duplicates removed. The loaded-universe count lists stocks the app knows about. The watching and subscription counts describe live coverage. Each watched stock can have a cash quote, its nearest future and up to 11 nearby strikes in the nearest option expiry. A fresh cash quote is needed to choose strikes. Opening one stock’s chart keeps the other watched names under observation.

**What changed?** watches the published stocks and manual pins. The futures rule compares price and OI over 5, 15 and 30 minutes. A second research rule checks consecutive completed minutes for a put OI increase near a possible support strike or a call OI increase near a possible resistance strike. It also requires cash to move away from that level in the matching direction. Each confirmed flag retains its inputs and rule version. These rules still need prospective evaluation against price-only signals.

**Forward record → Does the OI increase help?** collects new level candidates before applying the +2% OI-change filter. It compares future cash moves for candidates above and below that threshold. One candidate per stock/direction/five-minute window is frozen before its outcome is known. The level itself is chosen using starting OI, so both groups already use OI information. It is not a price-only control or an option profit calculation. An empty older date means those prospective candidates were not collected then; the app will not reconstruct them as if they were.

### How to tell whether your Kite session is recording

Start one server with **Start.cmd** and connect Kite before the session. In **Data health**, check **Last usable market tick** and **Last archive write**. During verified regular hours, **Idle sleep protection → Active** lets you lock Windows and let the display turn off while the recorder stays awake. Leave the laptop powered and online, with the lid open. A forced sleep, shutdown or network outage can interrupt capture. Outside those hours the guard is idle.

If the feed stalls across the watched basket, the server checks it even with Chrome closed. It allows Kite's native reconnects and up to two automatic interventions per outage. Check the dated events and last archive write after returning to the PC. If Data health says recovery is exhausted, reconnect Kite. After a backend update, stop the previous Start.cmd server with Ctrl+C and start it once again on port 8765.

For a completed day open **Forward record**, select the target date and compare **Official end-of-day outcomes** with the **Intraday flag scorecard**. Expand the cash-coverage disclosure for missing minute ranges. Each scorecard fraction counts favourable and measured uninterrupted observations in that order. The difference between the flag count and its denominator shows how many outcomes were unavailable at that horizon.

1. Open **Data health**. Check that authentication is **Verified**, the stream is **Connected** and observation storage says **recording**.
2. In **Today's watchlist**, look at **Feed updates** twice. A rising count confirms incoming quotes. **Watching** counts stocks. **Fresh / subscribed** counts cash, futures and individual option contracts. Some contracts can have old quotes while the rest are updating.
3. Open **Stock & OI evidence → Open interest by strike**. Choose the recorded stock, expiry and date. Drag either time handle, select a preset such as **2 min** or **5 min**, or choose **Full recording**. Hover, tap or keyboard-focus a strike for the start OI, end OI, signed change, percentage and actual tick times for both sides. Hatched sections show additions and outlined sections show reductions. The total height of the solid bar is ending OI. A capture that started mid-session begins at its first recorded minute.
4. The live PCR covers the selected strikes for that expiry. Both sides need fresh OI and their source timestamps must fall within a five-second span. Even 22 fresh readings out of 22 may be too far apart for a simultaneous ratio. The dashboard explains the missing value. A dash is distinct from a measured zero. OI and volume are reported in source units.

The slider shows total call OI and total put OI at the ending minute. It also shows each side's net OI change and percentage between the selected minutes. Each change uses contracts observed at both endpoints with the same lot units. Read the strike counts beside each figure. For example, all 11 puts may have an ending OI while only 10 have a comparable starting OI. The percentage divides the combined change by the combined starting OI of those 10. Full recording spans the first through last usable recorded minutes. A gap between genuine endpoints can still support a net change. A note identifies interruptions. The recorded PCR uses strikes with both sides at the ending minute. **Live snapshot since connection** retains its five-second comparison.

### When a quote shows stale

Open **Data health**. Check **Feed updates**, the count of fresh subscriptions, and the time of the last SQLite write. A quote can be stale while other instruments are updating. On the watchlist, inspect cash and futures separately. The receipt age measures time since this app received the quote. The source age uses the exchange timestamp. A quote is stale after more than 30 seconds since receipt or more than 60 seconds since its exchange timestamp. Missing timestamps and clock mismatches have their own statuses. The recorder and live rules require fresh observations.

**Invalid exchange timestamps** counts incoming quotes skipped because the timestamp was unusable or because an undated update would have overwritten a timestamped quote. An increasing count can coexist with a healthy stream. If fresh subscriptions drop to zero during market hours, check whether incoming updates and confirmed SQLite writes are advancing. Stopping and restarting the app requires reconnecting Kite and creates a recording gap until fresh quotes arrive. After upgrading, a numeric timestamp rejection count, including zero, confirms the new server is running. Refreshing Chrome or reconnecting Kite alone keeps the same Python process.

## Forward tracking

Open **Forward record** and choose a target session.

- **Evening picks during the session** compares completed cash-minute samples with the published evening close or the target session's open. It shows the opening gap separately, latest directional change, best move in favour and worst move against with timestamps. Positive directional change means cash moved with the bias. Coverage includes minutes before, inside and after the observed span, through the latest completed regular-session minute. Older captures may need the final file to supply the actual open.
- **After an intraday flag** follows each confirmed flag in its own direction. The reference is the first retained cash-minute endpoint at or after confirmation, within 120 seconds. It records best and worst observed moves and 5-, 15- and 30-minute directional changes. An incomplete horizon is labelled. Older futures flags display **Legacy quote time** where the original event had no separate confirmation timestamp. Keep these separate from newly timestamped prospective flags when evaluating performance.
- **Official end-of-day outcomes** shows **awaiting final** until the target date's final cash Bhavcopy has been imported. Fetch the day through **Evening shortlist**. Its first accepted revision supplies the official gap, high, low and closing result. The file records daily extrema without their times. Paper-option entries, exits, spreads and costs are still needed to measure actual trade profitability.

## Shutdown, storage and backup

You can close the browser tab while the server continues recording. Before switching off the laptop, finish any evening import and check its publication status, then press **Ctrl+C** in the server terminal. On the next start, saved research and watchlists reload. Sleep, power loss or a disconnected Kite session interrupts live capture. Later Bhavcopies recover the daily result. Intraday OI changes during the gap cannot be reconstructed from those files.

SQLite is built in. You do not need a database account or an external connection.

| Project location | What it retains |
|---|---|
| `data/research.sqlite3` | Daily imports, scan inputs and ranks, published lists, separately timed late-monitoring lists, the evening schedule, historical replays and forward shortlist outcomes |
| `data/bhavcopy/` | Original NSE report ZIPs |
| `data/observations.sqlite3` | Working intraday samples for watched instruments, up to one per exchange minute. The target retention is 30 days or 500,000 rows per mode; cleanup requires a verified archive first |
| `data/recording_archive/` | Compressed, checksum-verified copies of sampled observations removed by retention, plus manual snapshots; separated by live/demo and source date |
| `data/events.sqlite3` | Recorded radar events, OI comparison candidates and their evidence, plus stream recovery events |
| `data/forward_paths.sqlite3` | Durable cash-minute endpoints for forward tracking, including recoverable earlier cash recordings |
| `runtime/watchlist.json` | Your manual stock pins |

**Back up research** creates a consistent copy of the research database in `data/backups/`. For a complete local research backup, stop the server and copy the entire `data` folder and `runtime/watchlist.json` to another drive. The recording archive is on the same laptop, so it does not protect against losing that drive.

### Preserve and recover recordings

Double-click **Archive-recordings.cmd** to preserve all currently retained live samples and verify the archive. Kite may stay connected: the snapshot reads one consistent database view while new samples continue arriving. Already removed history cannot be recreated. This is sampled data, not an every-tick feed, and does not include research databases, event evidence or broker credentials.

**Last verified retention transfer** in Data health refers to automatic cleanup batches. It can say **No retention transfer yet** after a successful manual snapshot, because the snapshot does not delete or transfer any working rows.

Retention automatically saves and verifies each batch and its file manifest before removing it from the working database. If a write or checksum check fails, cleanup pauses and samples remain locally, even beyond the normal limit. Check **Data health → Recording retention**. There is no automatic cold-archive expiry; monitor disk space.

To browse preserved history, open **Stock & OI evidence → Open interest by strike** and change **Recording source** from **Working recordings** to **Saved archive**. Choose a **Saved session**, then the stock and expiry. The same sliders, presets, hover values, call/put totals and changes apply. **Refresh archive** reloads the inventory after another snapshot or a file repair; it does not collect new market data. The app verifies the selected session's compressed files and builds a separate disposable query cache. It never imports these rows into the live working database or fills missing minutes.

The notice separates **files listed in manifests are present** from **legacy archive completeness unknown**. Both may contain gaps in market capture. Missing or corrupt expected files block that session's replay rather than showing working data in its place. Older files without manifests remain inspectable, but their presence cannot prove that no files were lost before a manifest existed. File lists and checksums are not an external backup: deleting a manifest together with its files cannot be detected from the remaining folder alone.

To verify or recover manually, run these commands from the project folder. The recovery destination must be a new file; the command refuses to replace operational databases or existing files. Overlapping snapshots are reconciled by source timestamp, with contradictory equal-time evidence treated as an error.

```powershell
.\.venv\Scripts\python.exe -m fo_intelligence archive-recordings --action verify
.\.venv\Scripts\python.exe -m fo_intelligence archive-recordings --action restore --output data/recovered-recordings.sqlite3
```

The manually recovered database is for offline inspection. It is not automatically attached to the dashboard and has no verified EOD baselines; the **Saved archive** view reads the compressed files directly through its disposable cache. Do not swap a recovered database into the live app: forward paths, research, events and settings belong to separate databases. Use `--mode demo` only for fictional recordings. Keep the manifests with their chunks and copy the whole archive folder, not individual files.

## What to improve next

1. **Verify a full market session.** Check fresh cash, futures and both option sides on several stocks. Compare OI units, timestamps and expiry with a trusted reference. Record interruptions and verify that the next evening's forward results appear.
2. **Test the OI flags on future sessions.** Evaluate the current one-minute put-support bounce and call-resistance rejection separately. Compare each with a price/volume-only rule on the same names, times and horizons. Keep breakout hypotheses separate and define their invalidation before testing.
3. **Add paper entries and an adherence journal.** Save intended entry, stop, exit and risk before a decision, then record the observed executable prices, costs and actual exit. Review results for trades that followed the plan separately.
4. **Expand monitoring after measuring coverage.** A separate all-universe morning scanner needs a feed subscription and storage budget. If you eventually need recordings while the laptop is off, move the collector to an always-on host and arrange the daily broker login.

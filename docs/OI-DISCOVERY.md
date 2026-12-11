# OI opportunities

Updated 11 December 2026. The dashboard connects discovery preparation to live research monitoring. The calculation is `oi-discovery-2`; previously saved v1 reports retain their original replay. This is a separate cohort from the evening momentum list and favourites. A real-import strike-format integration failure was corrected on 10 December; prior empty encounter history is not evidence that no market pattern occurred.

## Normal use — no discovery terminal commands

1. Open the application normally and use **Evening shortlist** to fetch/import completed Bhavcopies as usual. The automatic evening schedule can perform its existing daily import/scan work.
2. Open **Today's watchlist → OI opportunities**. The server prepares discovery on startup and after imports/scans; **Refresh after imports** rechecks immediately. The panel shows the source date, target session, qualification, retained levels and missing evidence.
3. Connect Kite before the next session starts and keep the app running. On the target date, the observer subscribes broad cash and frozen option references within one shared 3,000-token budget. Existing watchlist subscriptions are reserved first. Capacity waiting and unmapped contracts are visible.
4. Follow **Recorded encounters** for opening relation, approach/touch, overshoot, confirmed rejection, accepted break, retest, continuation and interruption. Crosses retain the original parent level. OI bursts are separate observations; OI additions do not prove selling. Browse sessions and history pages to inspect earlier events.
5. Read 5/15/30-minute outcomes as sampled **cash-stock movement**, with missing-data and continuity states. These are not option fills or net option profits. Reported open and first captured cash price are shown separately in the selected-stock details.

Use **My OI-rejection pattern** in Recorded encounters to show the user's specific research context: observed contact, a confirmed downward rejection at a call reference (or upward bounce at a put reference), and positive comparable five-minute same-contract OI. The `oi-reaction-context-1` evidence is frozen at confirmation. Other reactions, flat/falling OI, missing evidence and later outcomes remain in the full history. This filter does not require the separate large-OI-burst threshold and does not claim continuous OI growth or identify option writers. Existing events without this classification are not silently relabelled.

Check **Monitoring status**, not only the qualification count. A prepared list can exist while activation has failed. A visible failure persists until a successful retry; ordinary minute-processing status cannot clear it. After market close, the app does not backdate activation to fabricate earlier encounters. Unknown source qualification remains provisional even when recording is active.

No terminal command or hand-authored assessment JSON is needed for this workflow. Source certification is still incomplete: the dashboard's **provisional** pool is research capture, not a verified >10-lakh liquid-option selection. High OI does not establish executable option liquidity. A laptop that is shut down cannot record; saved evidence survives restart, but missing opening minutes are not reconstructed.

## Liquid-stock screen and nearby levels

The current watchlist and OI opportunities use a separate live stock screen: average cash turnover over 20 completed sessions at least **INR 10 crore**, and observed combined CE+PE OI **strictly above 10 lakh underlying quantity in the selected expiry**. Futures and other expiries never contribute. Missing/stale option quotes cannot fill the threshold. Saved lists, hearts and broader research capture are retained; a hidden row has not been deleted.

Kite reports OI in underlying quantity ([Kite clarification](https://kite.trade/forum/discussion/16346/wrong-volume-and-oi-showing-for-options)). The app can prove the observed floor from a partial basket already above it. It labels this **partial lower bound** and never calls it a full-expiry total. Quotes must be fresh, from the same date and at most 60 seconds old. This live screen does not retroactively certify Bhavcopy units/inventory. A pass checks stock liquidity and OI size, not ATM-option spread, depth or executable fills. Pre-open, disconnected or missing evidence may leave no passing rows.

**Near top call OI** and **Near top put OI** show fresh screened stocks within 1% of a prior-close top-three concentration, separately ranked for each side. Calls and puts are never combined to choose the reaction level. The 1% distance is a research display rule, not an entry trigger; the original confirmed-reaction detector remains unchanged.

**My OI-rejection pattern** searches the entire selected session before pagination. It shows confirmed call-level downward rejections / put-level bounces with positive comparable five-minute OI. The current update enables this filter by default. Other states remain available by unticking it. An older running server explicitly says when only the current batch can be filtered. New events also freeze their live candidate-screen evidence; older records are not silently reassessed using later prices.

## Storage and scope

Prepared reports, actual preparation receipts and target bindings live in `data/research.sqlite3`. Opening evidence is in `data/opening_context.sqlite3`; persistent references, events and cash outcomes are in `data/oi_encounters.sqlite3`. Existing raw observations, paper journal and older research remain separate. Include the whole `data` folder in backups. Sampled observations are archived under `data/recording_archive` before hot-storage retention removes them; failed archival blocks pruning. Capture preserves collected observations, not every exchange tick or every unsubscribed contract. No new deletion or shorter retention was introduced. A session selector changes the view, not retention.

## What it does

- Reads saved daily imports using an explicit information cutoff. Later revisions cannot enter an earlier report.
- Finds stock-option underlyings independently of the existing momentum and relative-volume ranking.
- Chooses one nearest available expiry for the target session; excludes futures and other expiries from its OI calculation.
- Applies the strict combined CE+PE OI threshold of **greater than 1,000,000 underlying units**, when source-unit and inventory assessments are available. Exactly 1,000,000 fails.
- Checks 20 completed prior cash sessions against the provisional average INR 10-crore turnover floor, when turnover units are assessed.
- Preserves every positive-OI level, even far from cash. Highlights the largest concentrations and, when quantity units are known, nearby qualifying levels on either side of cash.
- Saves optional immutable reports to `oi_discovery_runs` in `data/research.sqlite3`. Replay uses original import IDs, cutoff, source assessment and settings.

The preparation engine is now used by the automatic dashboard service. Full-expiry unit/inventory certification, exact option quote paths and independent strategy validation remain pending. The new live observer preserves the existing v1 detector as a comparison.

## Optional developer export and replay

The following commands are for developers auditing saved inputs. They are **not required** for normal app operation.

Open PowerShell in the project folder. The target must be a supported trading session whose preceding daily imports are available. For example, after importing the final 3 December files, prepare 4 December:

```powershell
.\.venv\Scripts\python.exe -m fo_intelligence oi-discovery --target 2026-12-04
```

This prints a compact summary without saving or contacting Kite. To save the derived report and export its levels to a **new** JSON file:

```powershell
.\.venv\Scripts\python.exe -m fo_intelligence oi-discovery --target 2026-12-04 --save --output data/oi-discovery-2026-12-04.json
```

Existing export files are not overwritten. To reproduce a saved run, replace `RUN_ID` with the printed identity:

```powershell
.\.venv\Scripts\python.exe -m fo_intelligence oi-discovery --replay RUN_ID
```

`--as-of 2026-12-03T08:50:00+05:30` is an optional cutoff. It uses actual stored import receipt times; importing old files today does not make them available to yesterday's prospective calculation. A report built after the target session opened is explicitly labelled late/retrospective.

## Eligible, provisional and excluded

**Eligible** means all configured checks pass under an explicit source assessment. **Provisional** means units, complete expiry inventory, cash history or another required item is not established. **Excluded** means a supported check fails, such as a complete normalized total at/below 10 lakh or assessed cash turnover below the floor. Executable option liquidity is still unevaluated for all three states.

Default existing imports produce provisional reports. Their current stored metadata says schema-validated, file-native units and uncertified whole-exchange coverage. The engine deliberately does not replace that statement with a stronger claim. It still preserves source OI, distances and the full observed level inventory for inspection. A partial sum is never displayed as a certified total expiry OI; absent values are not zeros.

`--assessment path/to/review.json` is a developer/researcher evidence input, not a switch to bypass validation. Do not generate a review merely by copying the observed rows into the expected inventory. An assessment needs independent evidence of the source units and expected contract identities, tied to the exact report dataset:

```json
{
  "version": "oi-source-assessment-1",
  "dataset_hash": "hash printed by the preview",
  "known_at": "2026-12-03T08:00:00+05:30",
  "reference": "Reference to the actual independent unit and contract-inventory review",
  "oi_unit": "underlying_units",
  "cash_turnover_unit": "INR",
  "expiry_inventory": {
    "EXAMPLE:2026-12-29": [
      "NFO:EXAMPLE:2026-12-29:CE:500",
      "NFO:EXAMPLE:2026-12-29:PE:500"
    ]
  }
}
```

The example is a schema illustration, not real assessment evidence. `oi_unit` also accepts `contracts` with explicit multiplication by the dated lot size; `unknown` does not qualify. Kite quantity must not be multiplied twice. Every expected and observed contract must match for complete-expiry status. Assessment availability must precede the report cutoff. A later assessment cannot silently upgrade an old saved report; it creates a new report identity.

## Session-phase foundation and remaining audit

`session_phases.py` provides a versioned policy for new research. It distinguishes CAS-eligible cash continuous trading from its closing process and from stock derivatives, including the effective 3 August and 7 December 2026 changes. Indicative pre-open is separate; options are not assigned a pre-open phase. Unknown cash eligibility, special sessions and unsupported calendar years fail closed. References are stored with the policy.

The new phase module now drives live transport recovery, sleep protection, source/receipt metadata, opening context and the new encounter observer. From 7 December it distinguishes stock cash continuous trading through 15:30 from stock derivatives through 15:45. The legacy forward paths, original option/level alerts, late-monitoring and saved paper-evidence clocks retain their original semantics. See the [Zerodha timing notice](https://zerodha.com/z-connect/general/changes-to-closing-auction-session-cas).

## Next implementation

1. Finish independent Bhavcopy OI/turnover-unit reconciliation and expected contract-inventory evidence; persist a proper assessment rather than promoting provisional imports by assumption.
2. Verify the new capture and encounter paths in a clean live session, including load and reconnect recovery.
3. Extend the implemented streaming budget with periodic complete-expiry snapshots and additional outcome horizons.
4. Add exact-contract option liquidity/bid-ask paper paths (P5), independent controls and held-out evaluation (P6).

No external database account is needed. Back up local data separately; source control does not back up research recordings.

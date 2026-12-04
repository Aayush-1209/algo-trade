# Offline OI discovery

Implemented 3 December 2026: the first offline portion of the [opening OI plan](OI-DISCOVERY-IMPLEMENTATION-PLAN.md). Version `oi-discovery-1`. This command does not alter the evening shortlist, favourites, live subscriptions or broker connection.

## What it does

- Reads saved daily imports using an explicit information cutoff. Later revisions cannot enter an earlier report.
- Finds stock-option underlyings independently of the existing momentum and relative-volume ranking.
- Chooses one nearest available expiry for the target session; excludes futures and other expiries from its OI calculation.
- Applies the strict combined CE+PE OI threshold of **greater than 1,000,000 underlying units**, when source-unit and inventory assessments are available. Exactly 1,000,000 fails.
- Checks 20 completed prior cash sessions against the provisional average INR 10-crore turnover floor, when turnover units are assessed.
- Preserves every positive-OI level, even far from cash. Highlights the largest concentrations and, when quantity units are known, nearby qualifying levels on either side of cash.
- Saves optional immutable reports to `oi_discovery_runs` in `data/research.sqlite3`. Replay uses original import IDs, cutoff, source assessment and settings.

This is the offline preparation engine. Morning streaming, opening-path capture, crossing/retest continuation, burst alerts and the new dashboard panels remain later milestones. Existing application behaviour is unchanged until those integrations are implemented.

## Run it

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

This module is currently attached to offline discovery reports. It is **not yet substituted into the legacy live recorder or historical outcomes**. The audit found shared 15:30 assumptions in `forward_paths.py`, with consumers in `runtime.py`, `option_radar.py`, `level_research.py`, `paper_evidence.py` and `late_monitoring.py`, plus a frontend closing label. Migration needs a versioned live/outcome policy and regression tests; changing the shared function in place would silently change old v1 research semantics.

## Next implementation

1. Finish independent Bhavcopy OI/turnover-unit reconciliation and expected contract-inventory evidence; persist a proper assessment rather than promoting provisional imports by assumption.
2. Wire the new phase policy into a separately versioned capture/evaluation path, keeping legacy replay unchanged.
3. Add the shared subscription/snapshot budget and opening context (P2), then persistent encounters and OI bursts (P3).
4. Expose daily history and all-event outcomes (P4), followed by exact option paper paths (P5) and held-out evaluation (P6).

No external database account is needed. Back up local data separately; source control does not back up research recordings.

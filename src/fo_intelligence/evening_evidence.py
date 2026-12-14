"""Freeze late-session Kite evidence for an evening scan; no feed/network calls.

Daily-file OI units are not silently certified. The absolute quantity gate uses
only sampled Kite quantities near the derivatives close. Side rankings/shares
from the daily file are unit-invariant within a same-lot expiry.
"""
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from .oi_discovery import aware, digest, numeric
from .session_phases import session_policy


def summarize(rows, contracts, session, cutoff):
    policy = session_policy(session)
    if policy["status"] != "verified_regular":
        return {"status": "session_hours_unavailable", "contracts": {}, "expiries": {}}
    end = aware(policy["continuous_end"])-timedelta(microseconds=1)
    cutoff = aware(cutoff)
    grouped = defaultdict(list)
    expected = {r["identity"]: r for r in contracts if r["kind"] in {"CE", "PE"}}
    for row in rows:
        contract = expected.get(row.get("identity"))
        if not contract or row.get("mode") != "live" or row.get("session") != session:
            continue
        try:
            source, receipt = aware(row["exchange_time"]), aware(row["received_at"])
            if (row.get("quality") != "fresh" or source.date().isoformat() != session
                    or receipt > cutoff or source > end or source < end-timedelta(minutes=63)
                    or not -5 <= (receipt-source).total_seconds() <= 60
                    or row.get("lot_size") != contract["lot_size"]
                    or numeric(row.get("oi")) is None):
                continue
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
        grouped[row["identity"]].append(row)
    result, baskets = {}, defaultdict(list)
    for identity, history in grouped.items():
        history.sort(key=lambda r: (r["exchange_time"], r["received_at"]))
        last = history[-1]
        if (end-aware(last["exchange_time"])).total_seconds() > 180:
            continue
        contract = expected[identity]
        windows = {}
        for minutes in (15, 30, 60):
            boundary = aware(last["exchange_time"])-timedelta(minutes=minutes)
            starts = [r for r in history if aware(r["exchange_time"]) <= boundary]
            item = {"status": "unavailable", "minutes": minutes, "reason": "Missing comparable recorded interval"}
            if starts:
                first = starts[-1]
                path = [r for r in history if first["exchange_time"] <= r["exchange_time"] <= last["exchange_time"]]
                gap = max(((aware(b["exchange_time"])-aware(a["exchange_time"])).total_seconds()
                           for a,b in zip(path,path[1:])), default=999)
                if ((boundary-aware(first["exchange_time"])).total_seconds() <= 120
                        and gap <= 120 and first.get("continuity_id")
                        and all(r.get("continuity_id") == first["continuity_id"]
                                and r.get("scope_id") == first.get("scope_id") for r in path)):
                    delta = last["oi"]-first["oi"]
                    item = dict(status="available", minutes=minutes, start_oi=first["oi"], end_oi=last["oi"],
                                change=delta, change_pct=100*delta/first["oi"] if first["oi"] > 0 else None,
                                start_at=first["exchange_time"], end_at=last["exchange_time"],
                                samples=len(path), max_gap_seconds=gap, continuity_id=first["continuity_id"],
                                evidence_hash=digest(path))
            windows[str(minutes)] = item
        result[identity] = dict(oi=last["oi"], source_at=last["exchange_time"], received_at=last["received_at"],
                                lot_size=last["lot_size"], windows=windows)
        baskets[(contract["symbol"],contract["expiry"])].append((contract,last))
    expiry_results = {}
    for (symbol,expiry), items in baskets.items():
        sides = {side: sum(r["oi"] for c,r in items if c["kind"] == side) for side in ("CE","PE")}
        both = {c["kind"] for c,r in items} == {"CE","PE"}
        expiry_results[symbol+":"+expiry] = dict(observed_call_oi=sides["CE"], observed_put_oi=sides["PE"],
            observed_combined_oi=sum(sides.values()), threshold_pass=both and sum(sides.values()) > 1_000_000,
            observed_contracts=len(items), expected_file_contracts=sum(c["symbol"] == symbol and c["expiry"] == expiry for c in expected.values()),
            scope="sampled_Kite_quantity_lower_bound_not_full_expiry_total", unit="underlying_quantity",
            oldest_source_at=min(r["exchange_time"] for c,r in items), newest_source_at=max(r["exchange_time"] for c,r in items))
    return dict(status="available" if result else "no_close_recording", session=session,
                endpoint=end.isoformat(), phase_policy=policy, contracts=result, expiries=expiry_results)


def load_evidence(root, session, contracts, cutoff):
    """Use a single hot snapshot; cold replay only if the late window is absent."""
    # ColdArchive resolves relative chunk paths inside its own archive directory.
    root = Path(root).resolve()
    policy = session_policy(session)
    if policy["status"] != "verified_regular":
        return summarize([],contracts,session,cutoff)
    end = aware(policy["continuous_end"])
    def read(db):
        return [json.loads(r[0]) for r in db.execute(
            "SELECT payload FROM observations WHERE mode='live' AND session=? AND source_epoch>=? AND source_epoch<? AND received_epoch<=?",
            (session,(end-timedelta(minutes=64)).timestamp(),end.timestamp(),aware(cutoff).timestamp()))]
    rows = []
    path = root/"data"/"observations.sqlite3"
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=15)) as db:
            rows = read(db)
    evidence = summarize(rows,contracts,session,cutoff)
    evidence["recording_source"] = "working_recording"
    if not evidence["contracts"]:
        from .cold_archive import ArchiveError, ColdArchive
        # Read only this date's content-addressed chunks. This proves integrity
        # of available observations, NOT completeness of the archive inventory.
        # A full multi-session manifest audit is a separate user-facing tool.
        directory=root/"data"/"recording_archive"
        archive=ColdArchive(directory)
        files=sorted((directory/"live"/session).glob("*.jsonl.gz"))
        samples,versions={},{}
        try:
            for file in files:
                for row in archive.iter_rows(file):
                    if not (row[0]=="live" and row[2]==session and
                            (end-timedelta(minutes=64)).timestamp()<=row[4]<end.timestamp()
                            and row[5]<=aware(cutoff).timestamp()):
                        continue
                    key=(row[1],row[3])
                    version=(*key,row[4])
                    if version in versions and versions[version] != (row[5],row[6]):
                        raise ArchiveError("Conflicting archived source observations")
                    versions[version]=(row[5],row[6])
                    if key not in samples or row[4]>samples[key][4]:samples[key]=row
            evidence = summarize([json.loads(r[6]) for r in samples.values()],contracts,session,cutoff)
            evidence["recording_source"] = "checksum_verified_available_archive_chunks"
            evidence["archive_chunk_set_hash"] = digest([p.name for p in files])
            evidence["archive_inventory_completeness"] = "not_assessed; missing samples remain unavailable"
        except ArchiveError:
            evidence=summarize([],contracts,session,cutoff)
            evidence["recording_source"] = "archive_integrity_failure"
    return evidence

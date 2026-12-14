"""Local research records, immutable uploaded inputs and session publications.

Synthetic runs remain separate. No credentials, broker calls or order execution.
"""
import hashlib
import json
import sqlite3
import uuid
import zlib
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .feed import IST
from .screening import canonical
from .eod import VERSION, COVERAGE_VERSION, LEGACY_VERSION, EodConfig, parse_pair, scan_imports
from .sessions import calendar_info, next_session as calendar_next, previous_sessions


def _pack(text):
    return zlib.compress(text.encode("utf-8"), level=3)


def _unpack(value):
    # Early v0.4 builds retained TEXT. SQLite also accepts compressed BLOB
    # storage in those same columns; the old rows remain directly readable.
    return zlib.decompress(value).decode("utf-8") if isinstance(value, bytes) else value


class ResearchStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise ValueError("Research database schema is newer than this application")
            db.execute("CREATE TABLE IF NOT EXISTS scan_runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind='synthetic'), session TEXT NOT NULL, strategy_version TEXT NOT NULL, input_hash TEXT NOT NULL, payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS scan_runs_recent ON scan_runs(created_at)")
            db.execute("CREATE TABLE IF NOT EXISTS eod_imports (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE, imported_at TEXT NOT NULL, payload TEXT NOT NULL, cash_json TEXT NOT NULL, fo_json TEXT NOT NULL, cash_csv TEXT NOT NULL, fo_csv TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS eod_imports_session ON eod_imports(session,id)")
            db.execute("CREATE TABLE IF NOT EXISTS eod_runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind='real_eod'), session TEXT NOT NULL, strategy_version TEXT NOT NULL, input_hash TEXT NOT NULL, payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS eod_runs_recent ON eod_runs(created_at)")
            db.execute("CREATE TABLE IF NOT EXISTS eod_publications (id TEXT PRIMARY KEY, target_session TEXT NOT NULL, run_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL CHECK(state IN ('pending','active','superseded')), published_at TEXT NOT NULL, activated_at TEXT, payload TEXT NOT NULL)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS eod_publication_pending ON eod_publications(target_session) WHERE state='pending'")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS eod_publication_active ON eod_publications(target_session) WHERE state='active'")
            db.execute("""CREATE TABLE IF NOT EXISTS forward_results(
                run_id TEXT PRIMARY KEY REFERENCES eod_runs(id), target_import_id INTEGER NOT NULL REFERENCES eod_imports(id),
                payload TEXT NOT NULL)""")
            from .evening_pairs import create_tables
            create_tables(db)
            db.execute("PRAGMA user_version=3")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _save(self, result, table):
        if table == "eod_runs":
            fingerprint = [result["strategy_version"], result["input_hash"], result["config"]]
            identity = hashlib.sha256(canonical(fingerprint).encode()).hexdigest()
        else:
            identity = uuid.uuid4().hex
        saved = dict(result, id=identity, created_at=datetime.now(IST).isoformat())
        with self.connection() as db:
            if table == "eod_runs":
                db.execute("BEGIN IMMEDIATE")
                prior = db.execute("SELECT payload FROM eod_runs WHERE id=?", (identity,)).fetchone()
                if prior:
                    return json.loads(prior[0])
            # table is an internal constant, never a request parameter.
            db.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?)", (identity, saved["created_at"],
                saved["kind"], saved["session"], saved["strategy_version"], saved["input_hash"], canonical(saved)))
        return saved

    def save(self, result):
        if result.get("kind") != "synthetic":
            raise ValueError("Use the validated EOD import/scan workflow for real research.")
        return self._save(result, "scan_runs")

    def get(self, identity):
        with self.connection() as db:
            row = db.execute("SELECT payload FROM scan_runs WHERE id=? UNION ALL SELECT payload FROM eod_runs WHERE id=?", (identity, identity)).fetchone()
        return json.loads(row[0]) if row else None

    def recent(self, limit=20):
        with self.connection() as db:
            rows = db.execute("SELECT id,created_at,kind,session,strategy_version FROM scan_runs UNION ALL SELECT id,created_at,kind,session,strategy_version FROM eod_runs ORDER BY created_at DESC,id DESC LIMIT ?", (max(1,min(int(limit),50)),)).fetchall()
        return [dict(zip(("id","created_at","kind","session","strategy_version"), row)) for row in rows]

    def import_eod(self, cash_csv, fo_csv, session, source_label=None):
        session_date = date.fromisoformat(session)
        if session_date > datetime.now(IST).date():
            raise ValueError("Future-session observations cannot be imported as completed EOD data.")
        parsed = parse_pair(cash_csv, fo_csv, session)
        digest = hashlib.sha256((session+parsed["cash_sha256"]+parsed["fo_sha256"]).encode()).hexdigest()
        summary = {k:v for k,v in parsed.items() if k not in {"cash","derivatives"}}
        summary["content_hash"] = digest
        # Labels never confer verified provenance. Avoid saving local filesystem paths.
        if source_label:
            summary["source_note"] = str(source_label)[:200]
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT id,imported_at,payload FROM eod_imports WHERE content_hash=?", (digest,)).fetchone()
            if old:
                return {**json.loads(old[2]),"import_id":old[0],"imported_at":old[1],"already_imported":True}
            imported_at = datetime.now(IST).isoformat()
            cursor = db.execute("INSERT INTO eod_imports(session,content_hash,imported_at,payload,cash_json,fo_json,cash_csv,fo_csv) VALUES(?,?,?,?,?,?,?,?)",
                (session,digest,imported_at,canonical(summary),_pack(canonical(parsed["cash"])),
                 _pack(canonical(parsed["derivatives"])),_pack(cash_csv),_pack(fo_csv)))
            first_id = db.execute("SELECT MIN(id) FROM eod_imports WHERE session=?", (session,)).fetchone()[0]
            if first_id == cursor.lastrowid:
                from .forward import settle_import
                from .evening_pairs import settle_pairs
                settle_import(db, session, first_id, parsed["cash"])
                settle_pairs(db, session, first_id, parsed["cash"])
            return {**summary,"import_id":cursor.lastrowid,"imported_at":imported_at,"already_imported":False}

    def imported_pair(self, session, cash_sha256, fo_sha256):
        """Return the receipt for these exact CSV versions if previously validated."""
        digest = hashlib.sha256((session + cash_sha256 + fo_sha256).encode()).hexdigest()
        with self.connection() as db:
            row = db.execute(
                "SELECT id,imported_at,payload FROM eod_imports WHERE session=? AND content_hash=?",
                (session, digest),
            ).fetchone()
        if row is None:
            return None
        return {**json.loads(row[2]), "import_id": row[0], "imported_at": row[1], "already_imported": True}

    def import_for(self, session, import_id=None, include_derivatives=False):
        """Retrieve one immutable daily revision. Omitting its ID selects the latest."""
        date.fromisoformat(session)
        columns = "id,imported_at,payload,cash_json" + (",fo_json" if include_derivatives else "")
        with self.connection() as db:
            if import_id is None:
                row = db.execute(f"SELECT {columns} FROM eod_imports WHERE session=? ORDER BY id DESC LIMIT 1", (session,)).fetchone()
            else:
                row = db.execute(f"SELECT {columns} FROM eod_imports WHERE session=? AND id=?", (session, import_id)).fetchone()
        if row is None:
            return None
        return {**json.loads(row[2]), "session": session, "import_id": row[0], "imported_at": row[1],
                "cash": json.loads(_unpack(row[3])), "derivatives": json.loads(_unpack(row[4])) if include_derivatives else []}

    def eod_status(self):
        with self.connection() as db:
            rows = db.execute("SELECT id,session,imported_at,payload FROM eod_imports WHERE id IN (SELECT MAX(id) FROM eod_imports GROUP BY session) ORDER BY session DESC").fetchall()
        imports = [{**json.loads(row[3]),"import_id":row[0],"imported_at":row[2]} for row in rows]
        sessions = [row[1] for row in rows]
        latest = sessions[0] if sessions else None
        following, calendar_error = None, None
        if latest:
            try:
                following = calendar_next(latest)
            except ValueError as exc:
                calendar_error = str(exc)
        return {"sessions":sessions,"imports":imports,"latest_session":latest,"next_session":following,
                "required_prior_sessions":20,"calendar":calendar_info(),"calendar_error":calendar_error,
                "notice":"Upload paired final CM/FO CSVs for 20 prior sessions plus the scan session. Upload provenance is not independently certified."}

    def _inputs(self, session, calendar_sessions=None, import_refs=None):
        required = previous_sessions(session,20,calendar_sessions)
        immediate_previous = required[-1] if required else None
        with self.connection() as db:
            if import_refs is None:
                dates = required+[session]
                marks = ",".join("?" for _ in dates)
                rows = db.execute(f"SELECT id,session,imported_at,payload,cash_json FROM eod_imports WHERE id IN (SELECT MAX(id) FROM eod_imports WHERE session IN ({marks}) GROUP BY session) ORDER BY session", dates).fetchall()
            else:
                ids = [ref["import_id"] for ref in import_refs]
                if not ids or any(not isinstance(i,int) for i in ids):
                    raise ValueError("Replay requires immutable stored import IDs.")
                marks = ",".join("?" for _ in ids)
                rows = db.execute(f"SELECT id,session,imported_at,payload,cash_json FROM eod_imports WHERE id IN ({marks}) ORDER BY session", ids).fetchall()
                if len(rows) != len(ids):
                    raise ValueError("A replay source import is missing.")
            result = []
            for identity,day,imported_at,summary,cash in rows:
                # Older derivatives are retained on disk but not required for
                # 20-day cash volume/ATR. Only today's chain and prior FUT matter.
                fo = []
                if day in {session,immediate_previous}:
                    fo = json.loads(_unpack(db.execute("SELECT fo_json FROM eod_imports WHERE id=?", (identity,)).fetchone()[0]))
                    if day == immediate_previous:
                        fo = [row for row in fo if row["kind"] == "FUT"]
                result.append({**json.loads(summary),"session":day,"import_id":identity,"imported_at":imported_at,
                               "cash":json.loads(_unpack(cash)),"derivatives":fo})
        return result

    def scan_eod(self, session, limit=15, next_session=None, calendar_sessions=None, *, strategy="momentum", evening_context=None):
        if date.fromisoformat(session) > datetime.now(IST).date():
            raise ValueError("Cannot scan a future market session.")
        inputs = self._inputs(session,calendar_sessions)
        result = self.rank_eod(inputs, session, limit, strategy, next_session, calendar_sessions, evening_context)
        return self._save(result,"eod_runs")

    def rank_eod(self, inputs, session, limit, strategy, next_session=None, calendar_sessions=None,
                 evening_context=None, *, recording_cutoff=None):
        """Rank a fixed input set without making a new watchlist preview."""
        if strategy in ("oi_reversal", "oi_dominance"):
            from .evening_oi import rank_evening, ReversalConfig
            from .evening_evidence import load_evidence
            from .discovery_service import DiscoveryService
            from .session_phases import session_policy
            cutoff = datetime.now(IST)
            policy = session_policy(session)
            if policy["status"] != "verified_regular" or datetime.fromisoformat(policy["continuous_end"]) > cutoff:
                raise ValueError("OI evening ranking requires a completed regular derivatives session")
            if evening_context is None:
                root = self.path.parent.parent
                assessment = DiscoveryService(root)._cash_assessment([p for p in inputs if p["session"] < session],cutoff)
                current = next((p for p in inputs if p["session"] == session),None)
                if current is None:
                    raise ValueError("Import the completed session before ranking OI candidates")
                evening_context = dict(session=session,cash_unit="INR" if assessment else "unknown",
                    cash_assessment=assessment,recording=load_evidence(root,session,current["derivatives"],
                                                                      min(cutoff, recording_cutoff or cutoff)))
            result = rank_evening(inputs,session,evening_context,config=ReversalConfig(limit=limit),
                                  calendar_sessions=calendar_sessions, dominant=strategy=="oi_dominance")
        elif strategy == "momentum":
            result = scan_imports(inputs,session,next_session_value=next_session,
                calendar_sessions=calendar_sessions,config=EodConfig(limit=limit))
        else:
            raise ValueError("Unknown evening ranking mode")
        return result

    def replay_eod(self, identity):
        saved = self.get(identity)
        if not saved or saved.get("kind") != "real_eod":
            raise ValueError("Choose a saved real EOD run to replay.")
        dataset = saved["input_dataset"]
        from .evening_oi import VERSION as OI_VERSION, DOMINANT_VERSION, rank_evening, ReversalConfig
        if saved["strategy_version"] in (OI_VERSION, DOMINANT_VERSION):
            calendar = dataset["calendar"].get("sessions")
            replayed = rank_evening(self._inputs(saved["session"],calendar,dataset["imports"]),saved["session"],
                dataset["evening_context"],config=ReversalConfig(**saved["config"]),
                calendar_sessions=calendar,calendar_snapshot=dataset["calendar"],
                dominant=saved["strategy_version"] == DOMINANT_VERSION)
            replayed["cutoff"] = saved["cutoff"]
            return replayed
        if saved["strategy_version"] not in (VERSION, COVERAGE_VERSION, LEGACY_VERSION):
            raise ValueError("Replaying this run requires its recorded ranking version.")
        calendar = dataset["calendar"].get("sessions")
        inputs = self._inputs(saved["session"],calendar,dataset["imports"])
        replayed = scan_imports(inputs,saved["session"],next_session_value=saved["next_session"],
                               calendar_sessions=calendar,config=EodConfig(**saved["config"]),
                               calendar_snapshot=dataset["calendar"],strategy_version=saved["strategy_version"])
        replayed["cutoff"] = saved["cutoff"]
        return replayed

    def publish(self, run_id, today=None):
        today = today or datetime.now(IST).date().isoformat()
        if isinstance(today,date):
            today = today.isoformat()
        date.fromisoformat(today)
        saved = self.get(run_id)
        if not saved or saved.get("kind") != "real_eod" or not saved.get("publication_eligible"):
            raise ValueError("Only a data-ready real EOD run can publish a research watchlist.")
        target = saved["next_session"]
        symbols = [row["symbol"] for row in sorted(saved["results"],key=lambda r:r["rank"] or 999) if row["status"] == "selected"]
        if target < today:
            raise ValueError("Historical runs cannot replace a current or future watchlist.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT payload,state,activated_at FROM eod_publications WHERE run_id=?",(run_id,)).fetchone()
            if old:
                return {**json.loads(old[0]),"state":old[1],"activated_at":old[2]}
            from .evening_oi import VERSION as OI_VERSION, DOMINANT_VERSION
            if saved["strategy_version"] not in (VERSION, OI_VERSION, DOMINANT_VERSION):
                raise ValueError("Rescan with the current EOD coverage policy before creating a publication.")
            active = db.execute("SELECT 1 FROM eod_publications WHERE target_session=? AND state='active'",(target,)).fetchone()
            if active:
                raise ValueError("This session's list is already active; background reruns cannot replace it.")
            # Publishing a newly generated run for today after the day began is
            # a retrospective action; only previously queued lists may activate.
            if target == today:
                raise ValueError("Publish before the target trading date; same-day replacement requires a future manual workflow.")
            db.execute("UPDATE eod_publications SET state='superseded' WHERE target_session=? AND state='pending'",(target,))
            stamp = datetime.now(IST).isoformat()
            publication = {"id":uuid.uuid4().hex,"run_id":run_id,"target_session":target,
                "source_session":saved["session"],"symbols":symbols,"published_at":stamp,
                "state":"pending","activated_at":None,"research_only":True}
            db.execute("INSERT INTO eod_publications VALUES(?,?,?,?,?,?,?)",(publication["id"],target,run_id,"pending",stamp,None,canonical(publication)))
        return publication

    def publication_from_run(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT state FROM eod_publications WHERE run_id=?", (run_id,)).fetchone()
        return row[0] if row else None

    def publication_for(self, session):
        date.fromisoformat(session)
        with self.connection() as db:
            row = db.execute("SELECT payload,state,activated_at FROM eod_publications WHERE target_session=? AND state IN ('active','pending') ORDER BY CASE state WHEN 'active' THEN 0 ELSE 1 END LIMIT 1",(session,)).fetchone()
        return {**json.loads(row[0]),"state":row[1],"activated_at":row[2]} if row else None

    def next_publication(self, after_session):
        """Preview a future pending list without activating it or altering manual pins."""
        date.fromisoformat(after_session)
        with self.connection() as db:
            row = db.execute("SELECT payload,state FROM eod_publications WHERE target_session>? AND state='pending' ORDER BY target_session LIMIT 1", (after_session,)).fetchone()
        return {**json.loads(row[0]), "state": row[1]} if row else None

    def activate_publication(self, session, today=None):
        today = today or datetime.now(IST).date().isoformat()
        if isinstance(today,date):
            today = today.isoformat()
        if session != today:
            raise ValueError("A publication can activate only for the current trading date.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id,payload,state,activated_at FROM eod_publications WHERE target_session=? AND state IN ('active','pending') ORDER BY CASE state WHEN 'active' THEN 0 ELSE 1 END LIMIT 1",(session,)).fetchone()
            if not row:
                return None
            stamp = row[3] or datetime.now(IST).isoformat()
            if row[2] != "active":
                db.execute("UPDATE eod_publications SET state='active',activated_at=? WHERE id=?",(stamp,row[0]))
            return {**json.loads(row[1]),"state":"active","activated_at":stamp}

    def backup(self):
        folder = self.path.parent / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / f"research-{uuid.uuid4().hex}.sqlite3"
        with self.connection() as source:
            destination = sqlite3.connect(target)
            try:
                source.backup(destination)
            finally:
                destination.close()
        return target

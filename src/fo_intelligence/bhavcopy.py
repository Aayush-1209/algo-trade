"""Fetch or import paired NSE final Bhavcopy archives for a trading session."""

import hashlib
import io
import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from .feed import IST
from .sessions import is_session


HOST = "https://nsearchives.nseindia.com/content"
MAX_DOWNLOAD = 12 * 1024 * 1024
MAX_CSV = 24 * 1024 * 1024


def archive_name(segment, session):
    if segment not in ("CM", "FO"):
        raise ValueError("Choose CM or FO.")
    day = date.fromisoformat(session)
    return f"BhavCopy_NSE_{segment}_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def csv_from_zip(raw, name):
    if len(raw) > MAX_DOWNLOAD:
        raise ValueError("Archive exceeds the compressed size limit.")
    try:
        with ZipFile(io.BytesIO(raw)) as zipped:
            entries = zipped.infolist()
            if len(entries) != 1 or entries[0].filename != name[:-4]:
                raise ValueError("Archive must contain the requested session's final CSV.")
            entry = entries[0]
            if entry.file_size > MAX_CSV or entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError("Unsupported archive size, compression or encryption.")
            with zipped.open(entry) as handle:
                content = handle.read(MAX_CSV + 1)
            if len(content) != entry.file_size or len(content) > MAX_CSV:
                raise ValueError("Uncompressed archive content length is invalid.")
            return content.decode("utf-8-sig")
    except (BadZipFile, UnicodeDecodeError, NotImplementedError) as exc:
        raise ValueError("Expected an NSE final ZIP containing a UTF-8 CSV.") from exc


def _atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _download(url):
    for attempt in range(3):
        try:
            request = Request(url, headers={"User-Agent": "FO-Intelligence personal research/0.4"})
            with urlopen(request, timeout=20) as response:
                raw = response.read(MAX_DOWNLOAD + 1)
            if len(raw) > MAX_DOWNLOAD:
                raise ValueError("NSE archive exceeds the size limit.")
            return raw
        except HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            raise ValueError(f"NSE archive request returned HTTP {exc.code}. Check the session and report availability.") from None
        except (URLError, TimeoutError, ConnectionError, OSError):
            if attempt == 2:
                raise ValueError("Could not reach the NSE archive. Retry or import the downloaded files.") from None
            time.sleep(2 ** (attempt + 1))


def _manifest(path):
    try:
        if path.stat().st_size > 8192:
            raise ValueError("Manifest is too large.")
        return json.loads(path.read_text("utf-8"))
    except (ValueError, OSError) as exc:
        raise ValueError("Invalid archive cache manifest. Refresh the session.") from exc


def _read_zip(path):
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_DOWNLOAD + 1)
    except FileNotFoundError as exc:
        raise ValueError(f"Missing archive {path.name}. Refresh the session or import both files.") from exc
    if len(raw) > MAX_DOWNLOAD:
        raise ValueError("Archive exceeds the compressed size limit.")
    return raw


def _cached_zip(base, metadata, name):
    if not isinstance(metadata, dict):
        raise ValueError("Invalid archive cache entry. Refresh the session.")
    digest = metadata.get("sha256")
    if (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or metadata.get("filename") != name or not isinstance(metadata.get("source"), str)):
        raise ValueError("Invalid archive cache entry. Refresh the session.")
    raw = _read_zip(base / (digest + ".zip"))
    if hashlib.sha256(raw).hexdigest() != digest or len(raw) != metadata.get("size"):
        raise ValueError("Cached archive checksum or size mismatch. Refresh the session.")
    return raw


def import_session(store, cache_root, session, folder=None, refresh=False):
    day = date.fromisoformat(session)
    if day > datetime.now(IST).date() or not is_session(day):
        raise ValueError("Choose a completed trading date covered by the configured exchange calendar.")
    day_folder = Path(cache_root) / session
    pointer = day_folder / "latest.json"
    cached, legacy = None, False
    if folder is None and not refresh:
        if pointer.exists():
            cached = _manifest(pointer)
            if not isinstance(cached, dict) or set(cached) != {"CM", "FO"}:
                raise ValueError("Expected a paired CM and FO archive manifest. Refresh the session.")
        elif any((day_folder / seg / "latest.json").exists() for seg in ("CM", "FO")):
            cached = {seg: _manifest(day_folder / seg / "latest.json") for seg in ("CM", "FO")}
            legacy = True
    csvs, archives = {}, {}
    for segment in ("CM", "FO"):
        name = archive_name(segment, session)
        url = f"{HOST}/{segment.lower()}/{name}"
        base = day_folder / segment
        if folder is not None:
            raw = _read_zip(Path(folder) / name)
            source = "local ZIP"
        elif cached is not None:
            raw = _cached_zip(base, cached[segment], name)
            source = cached[segment]["source"]
        else:
            raw = _download(url)
            source = url
        csvs[segment] = csv_from_zip(raw, name)
        digest = hashlib.sha256(raw).hexdigest()
        archive = base / (digest + ".zip")
        # A newly supplied good copy can repair a damaged content-addressed blob.
        if cached is None and (not archive.is_file() or archive.stat().st_size != len(raw)
                               or _read_zip(archive) != raw):
            _atomic(archive, raw)
        archives[segment] = {"sha256": digest, "filename": name, "source": source, "size": len(raw)}
    note = "ZIP SHA256 CM " + archives["CM"]["sha256"] + " FO " + archives["FO"]["sha256"]
    cash_sha = hashlib.sha256(csvs["CM"].encode()).hexdigest()
    fo_sha = hashlib.sha256(csvs["FO"].encode()).hexdigest()
    result = store.imported_pair(session, cash_sha, fo_sha)
    if result is None:
        # Earlier versions advanced one segment pointer at a time. A failed refresh
        # could leave a mixed pair that was never accepted into the database.
        if legacy:
            raise ValueError("Legacy cache does not match a previously imported pair. Refresh or import both files.")
        result = store.import_eod(csvs["CM"], csvs["FO"], session, source_label=note)
    if cached != archives or legacy:
        _atomic(pointer, json.dumps(archives, indent=2).encode())
    return dict(result, archives=archives)


def trading_dates(start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last or (last - first).days > 366:
        raise ValueError("Choose a chronological range of at most one year.")
    if last > datetime.now(IST).date():
        raise ValueError("The end of the range must be today or earlier.")
    return [(first + timedelta(days=offset)).isoformat() for offset in range((last - first).days + 1)
            if is_session(first + timedelta(days=offset))]

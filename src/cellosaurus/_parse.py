"""Parse Cellosaurus TXT file into a pandas DataFrame.

This module handles downloading, caching, and parsing the Cellosaurus
flat-file database from ExPASy into a structured DataFrame.

Notes
-----
- https://www.cellosaurus.org/
- https://api.cellosaurus.org/
- https://ftp.expasy.org/databases/cellosaurus/

Line codes in cellosaurus.txt:

=========  ===========================  ======================
Line code  Content                      Occurrence in an entry
=========  ===========================  ======================
ID         Identifier (cell line name)  Once; starts an entry
AC         Accession (CVCL_xxxx)        Once
AS         Secondary accession          Optional; once
SY         Synonyms                     Optional; once
DR         Cross-references             Optional; once or more
RX         References identifiers       Optional; once or more
WW         Web pages                    Optional; once or more
CC         Comments                     Optional; once or more
ST         STR profile data             Optional; twice or more
DI         Diseases                     Optional; once or more
OX         Species of origin            Once or more
HI         Hierarchy                    Optional; once or more
OI         Same individual              Optional; once or more
SX         Sex of cell                  Optional; once
AG         Age at sampling              Optional; once
CA         Category                     Once
DT         Date (entry history)         Once
//         Terminator                   Once; ends an entry
=========  ===========================  ======================
"""

from __future__ import annotations

import http.client
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import IO

import pandas as pd

from cellosaurus._globals import (
    CELLOSAURUS_API_SEARCH_URL,
    CELLOSAURUS_TXT_URL,
    COLUMN_RENAME_MAP,
    NESTED_KEYS,
)
from cellosaurus.current_version import current_cellosaurus_version

_API_TXT_FIELDS = "id,acas,sy,dr,rx,ww,cc,str,di,ox,hi,oi,sx,ag,ca,dt"
_API_PAGE_SIZE = 5000
_API_MAX_RETRIES = 3
_NUM_FOUND_RE = re.compile(r"^##\s+response\.numFound:\s*(\d+)\s*$")


def _extract_version_from_file(path: Path) -> str | None:
    """Read the Cellosaurus release version from a cached TXT header."""
    with path.open(encoding="utf-8") as fh:
        header_lines = [line for _, line in zip(range(20), fh, strict=False)]
    try:
        return _extract_version(header_lines)
    except RuntimeError:
        return None


def _extract_api_txt_entries(text: str) -> tuple[list[str], int, int | None]:
    """Extract cell-line TXT blocks from a Cellosaurus API search page.

    The API ``format=txt`` search response includes leading ``##`` metadata
    lines and appends ``RX ... //`` publication blocks after the cell-line
    records. Only ``ID ... //`` cell-line blocks are retained.
    """
    entry_lines: list[str] = []
    n_entries = 0
    num_found: int | None = None
    in_entry = False
    for line in text.splitlines():
        if num_found is None and line.startswith("##"):
            m = _NUM_FOUND_RE.match(line)
            if m:
                num_found = int(m.group(1))
            continue
        if line.startswith("ID   "):
            if in_entry:
                msg = "Malformed Cellosaurus API response: nested ID line without '//'."
                raise RuntimeError(msg)
            in_entry = True
            entry_lines.append(line)
        elif in_entry:
            entry_lines.append(line)
            if line == "//":
                in_entry = False
                n_entries += 1
        if in_entry:
            msg = "Truncated Cellosaurus API response: entry missing '//' terminator."
            raise RuntimeError(msg)
        return entry_lines, n_entries, num_found


def _fetch_api_page(
    start: int,
    *,
    page_size: int = _API_PAGE_SIZE,
    timeout: float = 30.0,
) -> str:
    """Fetch a single paginated ``format=txt`` search page with retries."""
    params = urllib.parse.urlencode(
        {
            "q": "*",
            "format": "txt",
            "fields": _API_TXT_FIELDS,
            "start": start,
            "rows": page_size,
            "sort": "ac asc",
        }
    )
    url = f"{CELLOSAURUS_API_SEARCH_URL}?{params}"
    last_exc: Exception | None = None
    for attempt in range(1, _API_MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.read().decode("utf-8")
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < _API_MAX_RETRIES:
                time.sleep(float(attempt))
    msg = f"Failed to fetch Cellosaurus API page at start={start}: {last_exc}"
    raise RuntimeError(msg) from last_exc


def _download_txt_via_api(
    out_fh: IO[bytes],
    *,
    release_version: str | None = None,
    page_size: int = _API_PAGE_SIZE,
    timeout: float = 30.0,
) -> None:
    """Download the full Cellosaurus database in TXT format via the REST API."""
    ver = release_version or current_cellosaurus_version(timeout=timeout)
    header = (
        "----------------------------------------------------------------------------\n"
        "        CALIPHO group at the SIB - Swiss Institute of Bioinformatics\n"
        "        Geneva, Switzerland\n"
        "----------------------------------------------------------------------------\n\n"
        " Description: Cellosaurus: a knowledge resource on cell lines\n"
        f" Version: {ver}\n\n"
        "----------------------------------------------------------------------------\n"
    )
    out_fh.write(header.encode("utf-8"))
    start = 0
    total = 0
    expected_total: int | None = None
    while True:
        page_text = _fetch_api_page(start, page_size=page_size, timeout=timeout)
        entry_lines, n_entries, num_found = _extract_api_txt_entries(page_text)
        if expected_total is None and num_found is not None:
            expected_total = num_found
        if n_entries == 0:
            break
        out_fh.write(("\n".join(entry_lines) + "\n").encode("utf-8"))
        total += n_entries
        start += n_entries
        if expected_total is not None and total >= expected_total:
            break
        if n_entries < page_size:
            break
    if total == 0 or (expected_total is not None and total != expected_total):
        msg = (
            f"Incomplete Cellosaurus API download: retrieved {total} entries "
            f"(expected {expected_total})."
        )
        raise RuntimeError(msg)


def download_cellosaurus_txt(
    cache_dir: str | Path | None = None,
    *,
    update: bool = False,
    check_version: bool = True,
    timeout: float = 30.0,
) -> Path:
    """Download the Cellosaurus TXT file, with optional caching.

    Uses the Cellosaurus REST API (``api.cellosaurus.org``) as the primary
    source and falls back to the flat-file mirror at ``ftp.expasy.org`` if
    the API is unavailable.

    Parameters
    ----------
    cache_dir : str or Path or None
        Directory to cache the downloaded file. If ``None``, downloads
        to a temporary location each time.
    update : bool
        Force re-download even if cached file exists.
    check_version : bool
        Verify that a cached file matches the latest Cellosaurus release
        reported by :fun:`current_cellosaurus_version`, refreshing the
        cache when outdated. Set to ``False`` for offline reuse.
    timeout : float
        Network timeout in seconds.

    Returns
    -------
    Path
        Path to the downloaded file.
    """
    latest_version: str | None = None
    if cache_dir is not None:
        cache_dir = Path(cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest = cache_dir / "cellosaurus.txt"
        if dest.exists() and not update:
            if not check_version:
                return dest
            cached_version = _extract_version_from_file(dest)
            latest_version = current_cellosaurus_version(timeout=timeout)
            if cached_version == latest_version:
                return dest
            print(
                f"Cached Cellosaurus release {cached_version or 'unknown'} is outdated "
                f"(current: {latest_version}); updating..."
            )
    else:
        dest = Path(tempfile.mkdtemp()) / "cellosaurus.txt"
    print(f"Downloading Cellosaurus TXT from {CELLOSAURUS_API_SEARCH_URL}...")
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".cellosaurus-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out_fh:
            try:
                _download_txt_via_api(
                    out_fh,
                    release_version=latest_version,
                    timeout=timeout,
                )
            except (
                RuntimeError,
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                OSError,
            ) as exc:
                print(
                    f"Download from {CELLOSAURUS_API_SEARCH_URL} failed ({exc}); "
                    f"falling back to {CELLOSAURUS_TXT_URL}..."
                )
                out_fh.seek(0)
                out_fh.truncate()
                with urllib.request.urlopen(CELLOSAURUS_TXT_URL, timeout=timeout) as response:
                    shutil.copyfileobj(response, out_fh)
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def _process_entry(
    lines: list[str],
) -> dict[str, str | list[str] | None]:
    """Process lines for a single Cellosaurus entry.

    Parameters
    ----------
    lines : list[str]
        Raw text lines for one entry (ID through line before //).

    Returns
    -------
    dict
        Parsed entry with line-code keys.
    """
    parsed: dict[str, list[str]] = {}
    for line in lines:
        if len(line) < 5:
            continue
        key = line[:2].strip()
        value = line[5:]
        if key not in parsed:
            parsed[key] = []
        parsed[key].append(value)
    entry: dict[str, str | list[str] | None] = {}
    for key in ["AC", "CA", "ID", "SX", "AG"]:
        vals = parsed.get(key)
        if vals is not None and len(vals) > 0:
            entry[key] = vals[0]
        else:
            entry[key] = None
    # Multi-value optional keys (AS: secondary accessions, SY: synonyms).
    # Store as lists so no values are truncated.
    for key in ("AS", "SY"):
        vals = parsed.get(key)
        entry[key] = list(vals) if vals else []
    for key in NESTED_KEYS:
        vals = parsed.get(key)
        if vals is not None:
            seen: set[str] = set()
            unique: list[str] = []
            for v in vals:
                if v not in seen:
                    seen.add(v)
                    unique.append(v)
            entry[key] = unique
        else:
            entry[key] = []
    entry["DT"] = parsed.get("DT", [])
    cc_vals = entry.get("CC", [])
    if isinstance(cc_vals, list):
        discontinued = [c for c in cc_vals if isinstance(c, str) and c.startswith("Discontinued:")]
        if discontinued:
            disc_refs = set()
            for d in discontinued:
                m = re.match(r"^Discontinued: (.+);.+$", d)
                if m:
                    disc_refs.add(m.group(1))
            dr_vals = entry.get("DR", [])
            if isinstance(dr_vals, list):
                entry["DR"] = [dr for dr in dr_vals if dr not in disc_refs]
    return entry


def _extract_version(lines: list[str]) -> str:
    """Extract Cellosaurus release version from file header.

    Parameters
    ----------
    lines : list[str]
        First ~20 lines of the file.

    Returns
    -------
    str
        Version string.
    """
    for line in lines[:20]:
        if line.strip().startswith("Version:"):
            parts = line.strip().split(": ", maxsplit=1)
            return parts[1].strip()
    msg = "Failed to extract version from cellosaurus.txt header."
    raise RuntimeError(msg)


def _split_nested(
    values: list[str],
    sep: str,
) -> dict[str, list[str]]:
    """Split a list of 'key<sep>value' strings into a dict of lists.

    Parameters
    ----------
    values : list[str]
        Strings with embedded key-value pairs.
    sep : str
        Separator between key and value.

    Returns
    -------
    dict[str, list[str]]
        Grouped values by key.
    """
    result: dict[str, list[str]] = {}
    for v in values:
        parts = v.split(sep, maxsplit=1)
        if len(parts) == 2:
            k, val = parts
            k = k.strip()
            if k not in result:
                result[k] = []
            result[k].append(val.strip())
    return result


def parse_cellosaurus_txt(path: str | Path) -> pd.DataFrame:
    """Parse a Cellosaurus TXT file into a DataFrame.

    This performs only the initial parsing step: splitting entries,
    extracting line codes, and renaming columns. The resulting DataFrame
    contains nested list columns (``comments``, ``cross_references``,
    etc.) that are further processed by annotation functions.

    Parameters
    ----------
    path : str or Path
        Path to the ``cellosaurus.txt`` file.

    Returns
    -------
    pd.DataFrame
        Parsed DataFrame indexed by accession identifier, with columns
        renamed from line codes to descriptive snake_case names.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    version = _extract_version(lines)
    print(f"Detected Cellosaurus release {version}.")
    id_indices = [i for i, line in enumerate(lines) if line.startswith("ID   ")]
    term_indices = [i for i, line in enumerate(lines) if line == "//"]
    if len(id_indices) != len(term_indices):
        raise RuntimeError(
            f"Malformed Cellosaurus file: {len(id_indices)} ID lines but "
            f"{len(term_indices)} terminator ('//') lines."
        )
    print(f"Processing {len(id_indices)} entries...")
    entries = []
    for start, end in zip(id_indices, term_indices, strict=True):
        entry = _process_entry(lines[start:end])
        entries.append(entry)
    df = pd.DataFrame(entries)
    df = df.rename(columns=COLUMN_RENAME_MAP)
    if bool(df["accession"].isna().any()):
        raise RuntimeError("Parsed Cellosaurus data contains entries with missing accessions.")
    if not bool(df["accession"].str.startswith("CVCL_").all()):
        raise RuntimeError("Parsed Cellosaurus data contains accessions not starting with 'CVCL_'.")
    if bool(df["cell_line_name"].isna().any()):
        raise RuntimeError("Parsed Cellosaurus data contains entries with missing cell line names.")
    df = df.set_index("accession")
    df = df.sort_index()
    df.attrs["data_version"] = version
    df.attrs["package_version"] = _get_package_version()
    return df


def _get_package_version() -> str:
    """Get package version string."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("acidgenomics-cellosaurus")
    except PackageNotFoundError:
        return "unknown"

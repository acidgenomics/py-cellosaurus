"""Tests for cellosaurus._parse."""

import io
import textwrap
import urllib.error
import urllib.request
from importlib.metadata import version as dist_version
from pathlib import Path

import pandas as pd
import pytest

from cellosaurus import Cellosaurus
from cellosaurus._annotate import annotate
from cellosaurus._parse import (
    _extract_version,
    _get_package_version,
    _process_entry,
    _split_nested,
    download_cellosaurus_txt,
    parse_cellosaurus_txt,
)


def test_split_nested() -> None:
    """Test splitting nested delimited values."""
    values = ["ATCC; CRL-1234", "ATCC; CRL-5678", "DepMap; ACH-000001"]
    result = _split_nested(values, "; ")
    assert result == {
        "ATCC": ["CRL-1234", "CRL-5678"],
        "DepMap": ["ACH-000001"],
    }


def test_split_nested_empty() -> None:
    """Test splitting empty list returns empty dict."""
    assert _split_nested([], "; ") == {}


def test_extract_version() -> None:
    """Test extracting version from header lines."""
    lines = [
        "________",
        " Cellosaurus",
        " Version: 49.0",
        "________",
    ]
    assert _extract_version(lines) == "49.0"


def test_extract_version_missing() -> None:
    """Test extracting version raises when missing."""
    with pytest.raises(RuntimeError):
        _extract_version(["no version here"])


def test_process_entry_basic() -> None:
    """Test processing a basic cell line entry."""
    lines = [
        "ID   Test Cell",
        "AC   CVCL_0001",
        "SY   TestSyn1; TestSyn2",
        "CA   Cancer cell line",
        "SX   Female",
        "AG   30Y",
        "DT   Created: 04-04-12; Last updated: 05-10-23; Version: 30",
        "OX   NCBI_TaxID=9606; ! Homo sapiens",
    ]
    entry = _process_entry(lines)
    assert entry["ID"] == "Test Cell"
    assert entry["AC"] == "CVCL_0001"
    assert entry["SY"] == ["TestSyn1; TestSyn2"]  # SY stored as list (multi-value)
    assert entry["CA"] == "Cancer cell line"
    assert entry["SX"] == "Female"
    assert entry["AG"] == "30Y"
    assert isinstance(entry["OX"], list)
    assert len(entry["OX"]) == 1


def test_process_entry_nested_keys_default_empty() -> None:
    """Test that nested keys default to empty lists."""
    lines = [
        "ID   Minimal",
        "AC   CVCL_0002",
        "CA   Hybridoma",
        "DT   Created: 04-04-12; Last updated: 05-10-23; Version: 1",
    ]
    entry = _process_entry(lines)
    assert entry["CC"] == []
    assert entry["DR"] == []
    assert entry["HI"] == []


def test_parse_cellosaurus_txt(tmp_path: Path) -> None:
    """Test full parsing with a minimal fake cellosaurus.txt."""
    content = textwrap.dedent("""\
        _____
         Cellosaurus
         Version: 99.0
        _____
        ID   Alpha
        AC   CVCL_0001
        SY   AlphaSyn
        CA   Cancer cell line
        SX   Male
        AG   45Y
        DT   Created: 01-01-20; Last updated: 01-01-23; Version: 5
        OX   NCBI_TaxID=9606; ! Homo sapiens
        //
        ID   Beta
        AC   CVCL_0002
        CA   Hybridoma
        SX   Female
        AG   Age unspecified
        DT   Created: 02-02-20; Last updated: 02-02-23; Version: 3
        OX   NCBI_TaxID=10090; ! Mus musculus
        //
    """)
    txt_file = tmp_path / "cellosaurus.txt"
    txt_file.write_text(content)
    df = parse_cellosaurus_txt(txt_file)
    assert isinstance(df, pd.DataFrame)
    assert len(df) == 2
    assert df.index.name == "accession"
    assert "CVCL_0001" in df.index
    assert "CVCL_0002" in df.index
    assert df.loc["CVCL_0001", "cell_line_name"] == "Alpha"
    assert df.attrs["data_version"] == "99.0"


def test_parse_then_format_splits_synonyms(tmp_path: Path) -> None:
    """Map whole synonyms and secondary accessions, never partial names."""
    content = textwrap.dedent("""\
        _____
         Cellosaurus
         Version: 99.0
        _____
        ID   Alpha
        AC   CVCL_0001
        AS   CVCL_A001; CVCL_A002
        SY   AlphaSyn; Alpha-1; Alpha 1
        CA   Cancer cell line
        DT   Created: 01-01-20; Last updated: 01-01-23; Version: 5
        OX   NCBI_TaxID=9606; ! Homo sapiens
        //
        ID   1390G3 AGVT (XX)
        AC   CVCL_YE15
        SY   1390G3 AGVT(TFAP2C-EGFP;DDX4/hVH-DDX4)
        CA   Induced pluripotent stem cell
        DT   Created: 01-01-20; Last updated: 01-01-23; Version: 5
        OX   NCBI_TaxID=9606; ! Homo sapiens
        //
    """)
    txt_file = tmp_path / "cellosaurus.txt"
    txt_file.write_text(content)
    df = annotate(parse_cellosaurus_txt(txt_file))
    assert df.loc["CVCL_0001", "synonyms"] == ["AlphaSyn", "Alpha-1", "Alpha 1"]
    assert df.loc["CVCL_0001", "secondary_accession"] == ["CVCL_A001", "CVCL_A002"]
    synonym = "1390G3 AGVT(TFAP2C-EGFP;DDX4/hVH-DDX4)"
    expected = {
        "Alpha": "CVCL_0001",
        "AlphaSyn": "CVCL_0001",
        "CVCL_A002": "CVCL_0001",
        "1390G3 AGVT (XX)": "CVCL_YE15",
        synonym: "CVCL_YE15",
        "DDX4/hVH-DDX4)": None,
    }
    assert Cellosaurus.from_dataframe(df).map_cells(list(expected)) == expected
    assert df.loc["CVCL_YE15", "synonyms"] == [synonym]


def _header(ver: str) -> str:
    return textwrap.dedent(f"""\
        -----
         Cellosaurus
         Version: {ver}
        -----
    """)


def test_download_reuses_current_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reuse cached file without downloading when its version is current."""
    cached = tmp_path / "cellosaurus.txt"
    cached.write_text(_header("57.0"), encoding="utf-8")

    monkeypatch.setattr(
        "cellosaurus._parse.current_cellosaurus_version",
        lambda **_kw: "57.0",
    )

    def fail_urlopen(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("urlopen should not be called for current cache")

    monkeypatch.setattr(urllib.request, "urlopen", fail_urlopen)
    assert download_cellosaurus_txt(tmp_path) == cached


def test_download_refreshes_stale_cache_via_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-download atomically via the REST API when cached version is outdated."""
    cached = tmp_path / "cellosaurus.txt"
    cached.write_text(_header("56.0"), encoding="utf-8")

    monkeypatch.setattr(
        "cellosaurus._parse.current_cellosaurus_version",
        lambda **_kw: "57.0",
    )
    api_page = textwrap.dedent("""\
        ##   response.numFound: 1

        ID   Alpha
        AC   CVCL_0001
        SY   AlphaSyn; Alpha-1
        CA   Cancer cell line
        DT   Created: 01-01-20; Last updated: 01-01-23; Version: 5
        OX   NCBI_TaxID=9606; ! Homo sapiens
        //
        RX   PubMed=12345;
        //
    """)
    seen_urls: list[str] = []

    def fake_urlopen(url: str, **_kw: object) -> io.BytesIO:
        seen_urls.append(url)
        return io.BytesIO(api_page.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    dest = download_cellosaurus_txt(tmp_path)
    df = parse_cellosaurus_txt(dest)
    assert dest == cached
    assert len(seen_urls) == 1
    assert seen_urls[0].startswith("https://api.cellosaurus.org/search/cell-line")
    assert df.attrs["data_version"] == "57.0"
    assert list(df.index) == ["CVCL_0001"]
    assert df.loc["CVCL_0001", "cell_line_name"] == "Alpha"
    assert list(tmp_path.iterdir()) == [cached]


def test_download_falls_back_to_ftp_when_api_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fall back to ftp.expasy.org mirror when the REST API fails."""
    cached = tmp_path / "cellosaurus.txt"
    cached.write_text(_header("56.0"), encoding="utf-8")

    monkeypatch.setattr(
        "cellosaurus._parse.current_cellosaurus_version",
        lambda **_kw: "57.0",
    )
    monkeypatch.setattr("cellosaurus._parse.time.sleep", lambda _s: None)

    def fake_urlopen(url: str, **_kw: object) -> io.BytesIO:
        if "api.cellosaurus.org" in url:
            raise urllib.error.URLError("api unavailable")
        return io.BytesIO(_header("57.0").encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    dest = download_cellosaurus_txt(tmp_path)
    assert dest == cached
    assert "Version: 57.0" in cached.read_text(encoding="utf-8")
    assert list(tmp_path.iterdir()) == [cached]


def test_download_failure_preserves_cache_and_cleans_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail loudly when both API and FTP fail without corrupting cache or leaving temp files."""
    cached = tmp_path / "cellosaurus.txt"
    original = _header("56.0")
    cached.write_text(original, encoding="utf-8")

    monkeypatch.setattr(
        "cellosaurus._parse.current_cellosaurus_version",
        lambda **_kw: "57.0",
    )
    monkeypatch.setattr("cellosaurus._parse.time.sleep", lambda _s: None)

    def fail_urlopen(_url: str, **_kw: object) -> object:
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", fail_urlopen)
    with pytest.raises(urllib.error.URLError):
        download_cellosaurus_txt(tmp_path)
    assert cached.read_text(encoding="utf-8") == original
    assert list(tmp_path.iterdir()) == [cached]


def test_download_check_version_false_allows_offline_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip version API lookup when check_version=False."""
    cached = tmp_path / "cellosaurus.txt"
    cached.write_text(_header("56.0"), encoding="utf-8")

    def fail_version(**_kw: object) -> str:
        raise AssertionError("version check should be skipped")

    monkeypatch.setattr("cellosaurus._parse.current_cellosaurus_version", fail_version)
    assert download_cellosaurus_txt(tmp_path, check_version=False) == cached


def test_get_package_version_matches_distribution() -> None:
    """Look up the installed acidgenomics-cellosaurus distribution version."""
    assert _get_package_version() == dist_version("acidgenomics-cellosaurus")

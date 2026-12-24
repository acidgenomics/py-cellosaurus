"""Tests for cellosaurus.current_version."""

import io
import json
import urllib.request

import pytest

from cellosaurus.current_version import current_cellosaurus_version


def _mock_response(body: bytes) -> io.BytesIO:
    """Return a context-manager-compatible mock HTTP response."""
    return io.BytesIO(body)


def test_current_version_parses_api_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parse release version from the Cellosaurus release-info JSON response."""
    payload = {"Cellosaurus": {"header": {"release": {"version": "57.0"}}}}
    seen: dict[str, object] = {}

    def fake_urlopen(url: str, *, timeout: float = 0.0) -> io.BytesIO:
        seen["url"] = url
        seen["timeout"] = timeout
        return _mock_response(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert current_cellosaurus_version(timeout=12.0) == "57.0"
    assert seen["timeout"] == 12.0


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"{}",
        json.dumps({"Cellosaurus": {"headaer": {"release": {"version": ""}}}}).encode("utf-8"),
    ],
)
def test_current_version_invalid_response(
    monkeypatch: pytest.MonkeyPatch,
    body: bytes,
) -> None:
    """Raise RuntimeError on malformed JSON or missing version field."""
    monkeypatch.setattr(urllib.request, "urlopen", lambda _url, **_kw: _mock_response(body))
    with pytest.raises(RuntimeError):
        current_cellosaurus_version()


@pytest.mark.network
def test_current_version() -> None:
    """Requires network access."""
    version = current_cellosaurus_version()
    assert isinstance(version, str)
    assert len(version) > 0

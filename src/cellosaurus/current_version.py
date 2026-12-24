"""Get current Cellosaurus release version."""

import json
import urllib.request

from cellosaurus._globals import CELLOSAURUS_RELEASE_INFO_URL


def current_cellosaurus_version(*, timeout: float = 30.0) -> str:
    """Get the current Cellosaurus release version.

    Queries the Cellosaurus REST API at ``api.cellosaurus.org``.

    Parameters
    ----------
    timeout : float
        Network timeout in seconds.

    Returns
    -------
    str
        Release version string (for example ``"57.0"``).

    Raises
    ------
    RuntimeError
        If the API response cannot be parsed or does not contain a version.

    Examples
    --------
    >>> ver = current_cellosaurus_version()  # doctest: +SKIP
    >>> isinstance(ver, str)  # doctest: +SKIP
    True
    """
    with urllib.request.urlopen(CELLOSAURUS_RELEASE_INFO_URL, timeout=timeout) as response:
        try:
            payload = json.load(response)
        except json.JSONDecodeError as exc:
            msg = "Failed to parse Cellosaurus release-info API response as JSON."
            raise RuntimeError(msg) from exc
    value: object = payload
    for key in ("Cellosaurus", "header", "release", "version"):
        if not isinstance(value, dict):
            value = None
            break
        value = value.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    msg = "Failed to parse Cellosaurus version from release-info API response."
    raise RuntimeError(msg)

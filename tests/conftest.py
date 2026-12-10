"""Fixtures shared by every test module.

pytest loads this file by itself, before any test in this folder runs.
"""

from collections.abc import Iterator

import pytest

# Every environment variable that api/settings.py reads (Phase 7, items 1, 2c, 3c).
SETTINGS_VARIABLES = (
    "API_KEY_URL",
    "API_AUTH_REQUIRED",
    "API_URL",
    "DISABLED_SERVICES",
    "TUNNEL_LIFESPAN",
    "MAX_FFMPEG_PROCESSES",
    "FFMPEG_BINARY",
    "TUNNEL_HMAC_KEY",
    "RATELIMIT_WINDOW",
    "RATELIMIT_MAX",
    "TUNNEL_RATELIMIT_WINDOW",
    "TUNNEL_RATELIMIT_MAX",
)


@pytest.fixture(autouse=True)
def _clean_settings_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Start every test with none of our settings variables set.

    Without this, a variable exported in the developer's shell (or in CI) would
    change what Settings() returns, and a test could pass on one machine and
    fail on another. monkeypatch puts the original values back after the test.
    """
    for name in SETTINGS_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    yield

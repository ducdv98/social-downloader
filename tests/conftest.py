"""Fixtures shared by every test module.

pytest loads this file by itself, before any test in this folder runs.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

# Every environment variable that api/settings.py reads (Phase 7, items 1, 2c, 3c, 4b,
# 5a, and CORS) and Phase 8 (items 2a, 3b and 3c).
SETTINGS_VARIABLES = (
    "CORS_WILDCARD",
    "CORS_URL",
    "API_PORT",
    "API_LISTEN_ADDRESS",
    "API_INSTANCE_COUNT",
    "API_KEY_URL",
    "API_AUTH_REQUIRED",
    "API_URL",
    "DISABLED_SERVICES",
    "COOKIE_PATH",
    "DURATION_LIMIT",
    "FORCE_LOCAL_PROCESSING",
    "ENABLE_DEPRECATED_YOUTUBE_HLS",
    "YOUTUBE_ALLOW_BETTER_AUDIO",
    "PROCESSING_PRIORITY",
    "FREEBIND_CIDR",
    "TUNNEL_LIFESPAN",
    "ALLOW_LOOPBACK_MEDIA",
    "MAX_FFMPEG_PROCESSES",
    "FFMPEG_BINARY",
    "TUNNEL_HMAC_KEY",
    "METRICS_TOKEN",
    "RATE_SALT",
    "API_REDIS_URL",
    "RATELIMIT_WINDOW",
    "RATELIMIT_MAX",
    "TUNNEL_RATELIMIT_WINDOW",
    "TUNNEL_RATELIMIT_MAX",
    "TURNSTILE_SITEKEY",
    "TURNSTILE_SECRET",
    "JWT_SECRET",
    "JWT_EXPIRY",
    "SESSION_RATELIMIT_WINDOW",
    "SESSION_RATELIMIT_MAX",
    "SESSION_RATELIMIT",  # cobalt's old name; we ignore it, and a test checks that
)


@pytest.fixture(autouse=True)
def _clean_settings_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Reset settings before each test and allow loopback for local media fixtures.

    Without this, a variable exported in the developer's shell (or in CI) would
    change what Settings() returns, and a test could pass on one machine and
    fail on another. monkeypatch puts the original values back after the test.
    """
    for name in SETTINGS_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALLOW_LOOPBACK_MEDIA", "true")
    yield


@pytest.fixture(autouse=True)
def _clean_proxy_environment(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    if Path(__file__).parent / "live" in request.path.parents:
        return
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

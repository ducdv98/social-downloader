"""GET /health (Phase 7, item 5b).

cobalt has no health route: its Dockerfile has no HEALTHCHECK, and people probe
GET / (core/api.js lines 319-322), which works on cobalt partly by accident
because every unknown GET redirects to / (lines 328-330). We add our own fixed,
tiny contract: 200 {"status": "ok"} (ADR 0023).

It is a liveness check only: a request reaches a route only after the lifespan
has finished, so a 200 already proves the app is ready. A probe must never be
rate-limited and must never need a key or a session token, otherwise Docker
would think a healthy server is broken. Those rows are the point of this file.
"""

import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from structlog.testing import capture_logs

from social_downloader.api.app import app
from social_downloader.api.ratelimit import rule_for
from social_downloader.api.schemas import HealthResponse
from social_downloader.api.settings import Settings

KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SESSION_VARIABLES = {
    "TURNSTILE_SITEKEY": "1x00000000000000000000AA",
    "TURNSTILE_SECRET": "1x0000000000000000000000000000000AA",
    "JWT_SECRET": "0123456789abcdef-test-secret",
}
POST_HEADERS = {"accept": "application/json", "content-type": "application/json"}
# Not a supported service: POST / answers error.api.link.invalid without any
# network call, but the rate limit has counted it by then.
UNSUPPORTED_URL = "https://example.com/video"

type Start = Callable[..., TestClient]


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Start]:
    """Set variables (and a key file), then start the real app with its lifespan."""
    with ExitStack() as stack:

        def run(
            *, keys: dict[str, object] | None = None, **variables: str
        ) -> TestClient:
            if keys is not None:
                path = tmp_path / "keys.json"
                path.write_text(json.dumps(keys), encoding="utf-8")
                monkeypatch.setenv("API_KEY_URL", path.as_uri())
            for name, value in variables.items():
                monkeypatch.setenv(name, value)
            return stack.enter_context(TestClient(app))

        yield run


# --- the model --------------------------------------------------------------------


def test_the_body_is_status_ok() -> None:
    assert HealthResponse().model_dump(mode="json") == {"status": "ok"}


def test_status_can_only_be_ok() -> None:
    with pytest.raises(ValidationError):
        HealthResponse(status="bad")  # type: ignore[arg-type]


# --- the route --------------------------------------------------------------------


def test_answers_200_with_status_ok(start: Start) -> None:
    response = start().get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_the_answer_is_json(start: Start) -> None:
    response = start().get("/health")
    assert response.headers["content-type"] == "application/json"


def test_only_get_is_allowed(start: Start) -> None:
    assert start().post("/health").status_code == 405


def test_logs_nothing(start: Start) -> None:
    # A probe every 30 seconds must not fill the logs (ADR 0022: no request logs).
    client = start()
    with capture_logs() as logs:
        client.get("/health")
    assert logs == []


# --- nothing in front of it gets in the way ----------------------------------------


def test_is_not_a_rate_limited_path() -> None:
    assert rule_for("GET", "/health", Settings(), api_key=None) is None


def test_sends_no_rate_limit_headers(start: Start) -> None:
    response = start().get("/health")
    assert not [name for name in response.headers if name.startswith("ratelimit-")]


def test_many_probes_are_never_limited(start: Start) -> None:
    client = start(
        RATELIMIT_MAX="1", TUNNEL_RATELIMIT_MAX="1", SESSION_RATELIMIT_MAX="1"
    )
    statuses = {client.get("/health").status_code for _ in range(30)}
    assert statuses == {200}


def test_answers_while_post_is_blocked_for_the_same_client(start: Start) -> None:
    client = start(RATELIMIT_MAX="1")
    body = {"url": UNSUPPORTED_URL}
    assert client.post("/", json=body, headers=POST_HEADERS).status_code == 400
    assert client.post("/", json=body, headers=POST_HEADERS).status_code == 429
    assert client.get("/health").status_code == 200


def test_needs_no_key_when_auth_is_required(start: Start) -> None:
    client = start(keys={KEY: {}}, API_AUTH_REQUIRED="1")
    assert client.get("/health").status_code == 200


def test_needs_no_session_token_when_sessions_are_on(start: Start) -> None:
    client = start(**SESSION_VARIABLES)
    assert client.get("/health").status_code == 200


def test_ignores_the_headers_post_requires(start: Start) -> None:
    # _check_headers only looks at POST /: a probe may send any Accept.
    response = start().get("/health", headers={"accept": "text/plain"})
    assert response.status_code == 200


def test_ignores_a_bad_authorization_header(start: Start) -> None:
    # The key and session checks only look at POST /, so even a broken header
    # doesn't turn a probe into a 400.
    client = start(keys={KEY: {}}, API_AUTH_REQUIRED="1", **SESSION_VARIABLES)
    response = client.get("/health", headers={"authorization": "Bearer garbage"})
    assert response.status_code == 200

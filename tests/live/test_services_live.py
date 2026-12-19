# ruff: noqa: E501
"""One real link per service, asked through the whole app (`POST /`).

Off by default (marker `live`). Run them with `uv run pytest -m live`; a scheduled
GitHub Actions job does it every day (`.github/workflows/live.yml`). A failure here
means a service changed or blocked us, not that the code is wrong, so these tests
never run with the normal suite and never block a pull request.

To add a service: add one row to `LIVE_LINKS`. The id of the row is the service key,
so the report shows which service broke.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from live_links import LIVE_LINKS

from social_downloader.api.app import app

pytestmark = pytest.mark.live

HEADERS = {"accept": "application/json", "content-type": "application/json"}
OK_STATUSES = {"redirect", "tunnel", "picker", "local-processing"}

# Answers that mean "this machine is blocked or has no login", not "the code broke".
# They are reported as skipped, with the code, so they stay visible.
# Checked live on 2026-12-19 from a datacenter IP (see docs/PROGRESS.md, question 100).
BLOCKED = {
    "youtube": {"error.api.youtube.login"},  # "confirm you're not a bot": needs cookies
    "reddit": {"error.api.fetch.fail"},  # needs an OAuth entry in the cookie file
    "newgrounds": {"error.api.fetch.empty"},  # "NG Guard" challenge for datacenter IPs
    "instagram": {"error.api.content.post.private", "error.api.fetch.empty"},
    "snapchat": {"error.api.fetch.fail"},  # 403 for datacenter IPs
    "loom": {"error.api.fetch.empty"},  # answers 204 to datacenter IPs
    "twitter": {"error.api.fetch.empty"},  # GraphQL and syndication refuse us (stale?)
}


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    # One request per service from one address is more than the default limit allows.
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RATELIMIT_MAX", "1000")
        with TestClient(app) as c:  # runs the lifespan: the real extractors
            yield c


@pytest.mark.parametrize(
    ("service", "url", "fields"),
    [pytest.param(*row, id=row[0]) for row in LIVE_LINKS],
)
def test_service_answers(
    client: TestClient, service: str, url: str, fields: dict[str, Any]
) -> None:
    response = client.post("/", json={"url": url, **fields}, headers=HEADERS)
    body = response.json()
    status = body.get("status")
    if status == "error":
        code = body.get("error", {}).get("code")
        if code in BLOCKED.get(service, set()):
            pytest.skip(f"{service}: blocked from this machine ({code})")
        pytest.fail(f"{service}: {code} {body.get('error', {}).get('context', {})}")
    assert response.status_code == 200, body
    assert status in OK_STATUSES, body

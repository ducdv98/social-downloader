"""POST / with a service that sets filename attributes (Newgrounds audio)."""

import json
from collections.abc import Iterator

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from social_downloader.api.app import app
from social_downloader.extractors.newgrounds import AUDIO_URL

PAGE = (
    '<script>{"a":1,"params":{"name":"Song","artist":"Band",'
    '"filename":"https://a.example/s.mp3","icon":"i.png?1","images":[]}</script>'
)
LINK = "https://www.newgrounds.com/audio/listen/9"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _filename(client: TestClient, style: str | None) -> str:
    body: dict[str, str] = {"url": LINK}
    if style is not None:
        body["filenameStyle"] = style
    with respx.mock() as router:
        router.get(AUDIO_URL.format(id="9")).mock(
            return_value=httpx.Response(200, text=PAGE)
        )
        response = client.post(
            "/",
            content=json.dumps(body).encode(),
            headers={"accept": "application/json", "content-type": "application/json"},
        )
    assert response.status_code == 200, response.text
    name: str = response.json()["filename"]
    return name


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        pytest.param(None, "Song - Band.mp3", id="default is basic"),
        pytest.param("classic", "newgrounds_9_audio.mp3", id="classic"),
        pytest.param("pretty", "Song - Band (newgrounds).mp3", id="pretty"),
        pytest.param("nerdy", "Song - Band (newgrounds, 9).mp3", id="nerdy"),
    ],
)
def test_audio_post_is_named_by_the_style(
    client: TestClient, style: str | None, expected: str
) -> None:
    assert _filename(client, style) == expected

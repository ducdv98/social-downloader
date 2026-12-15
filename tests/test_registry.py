import asyncio
from collections.abc import Iterator, Mapping
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from social_downloader.api.app import app, get_extractors, lifespan
from social_downloader.domain.extractor import Extractor
from social_downloader.domain.url import SERVICES
from social_downloader.extractors.facebook import FacebookExtractor
from social_downloader.extractors.registry import build_registry
from social_downloader.extractors.streamable import StreamableExtractor
from social_downloader.extractors.tiktok import TikTokExtractor
from social_downloader.extractors.twitter import TwitterExtractor


@pytest.fixture
def client() -> Iterator[httpx.AsyncClient]:
    c = httpx.AsyncClient()
    yield c
    asyncio.run(c.aclose())


# --- build_registry ----------------------------------------------------------------


def test_every_registry_key_is_a_known_service(client: httpx.AsyncClient) -> None:
    # A typo such as "streamabel" would never fail on its own: `extract` only
    # returns keys from SERVICES, so that extractor could never be reached.
    unknown = set(build_registry(client)) - set(SERVICES)
    assert unknown == set()


def test_streamable_entry_uses_the_given_client(client: httpx.AsyncClient) -> None:
    extractor = build_registry(client)["streamable"]
    assert isinstance(extractor, StreamableExtractor)
    assert extractor.client is client


def test_tiktok_entry_uses_the_given_client(client: httpx.AsyncClient) -> None:
    extractor = build_registry(client)["tiktok"]
    assert isinstance(extractor, TikTokExtractor)
    assert extractor.client is client


def test_twitter_entry_uses_the_given_client(client: httpx.AsyncClient) -> None:
    extractor = build_registry(client)["twitter"]
    assert isinstance(extractor, TwitterExtractor)
    assert extractor.client is client


def test_facebook_entry_uses_the_given_client(client: httpx.AsyncClient) -> None:
    extractor = build_registry(client)["facebook"]
    assert isinstance(extractor, FacebookExtractor)
    assert extractor.client is client


def test_each_call_builds_new_extractors(client: httpx.AsyncClient) -> None:
    # A factory, not a module global: each app startup gets extractors bound
    # to that startup's client.
    first = build_registry(client)
    second = build_registry(client)
    assert first is not second
    assert first["streamable"] is not second["streamable"]


# --- lifespan on the real app ------------------------------------------------------


def test_lifespan_builds_registry_on_the_shared_client() -> None:
    with TestClient(app):
        extractors = app.state.extractors
        assert isinstance(extractors, Mapping)
        streamable = extractors["streamable"]
        assert isinstance(streamable, StreamableExtractor)
        assert streamable.client is app.state.http_client


# --- get_extractors on a probe app -------------------------------------------------

probe_app = FastAPI(lifespan=lifespan)


@probe_app.get("/probe")
def _probe(
    extractors: Annotated[Mapping[str, Extractor], Depends(get_extractors)],
) -> dict[str, int]:
    return {"id": id(extractors)}


def test_dependency_returns_registry_from_lifespan() -> None:
    with TestClient(probe_app) as c:
        assert c.get("/probe").json()["id"] == id(probe_app.state.extractors)


def test_requests_share_one_registry() -> None:
    # Built once in the lifespan, not once per request.
    with TestClient(probe_app) as c:
        first = c.get("/probe").json()["id"]
        second = c.get("/probe").json()["id"]
    assert first == second


def _bare_probe_app(state_value: object | None) -> FastAPI:
    """A probe app with NO lifespan. Optionally puts a value in the state slot."""
    bare = FastAPI()
    if state_value is not None:
        bare.state.extractors = state_value
    bare.get("/probe")(_probe)
    return bare


# (value in app.state.extractors, or None for "never set")
MISCONFIGURED_CASES = [
    pytest.param(None, id="lifespan never ran"),
    pytest.param("not a mapping", id="wrong type in state"),
    pytest.param(["streamable"], id="list instead of mapping"),
]


@pytest.mark.parametrize("state_value", MISCONFIGURED_CASES)
def test_dependency_without_lifespan_fails_loudly(state_value: object | None) -> None:
    with pytest.raises(RuntimeError, match="lifespan"):
        TestClient(_bare_probe_app(state_value)).get("/probe")

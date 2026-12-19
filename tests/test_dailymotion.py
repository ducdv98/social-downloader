import asyncio
import base64
import json
import time
from typing import Any

import httpx
import pytest
import respx
from support import options, run_extractor

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.filename import FilenameAttributes
from social_downloader.extractors.dailymotion import (
    GRAPHQL_URL,
    TOKEN_URL,
    DailymotionExtractor,
)

HLS = "https://cdn.dm.example/video/abc/master.m3u8"
MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",URI="subs/en.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="French",LANGUAGE="fr",URI="subs/fr.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360,CODECS="avc1.4d401e,mp4a.40.2",SUBTITLES="subs"
360.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=1920x1080,CODECS="avc1.640028,mp4a.40.2",SUBTITLES="subs"
1080.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=3840x2160,CODECS="av01.0.12M.08,mp4a.40.2",SUBTITLES="subs"
2160-av1.m3u8
"""


def _jwt(exp_seconds: float) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp_seconds}).encode())
    return f"h.{payload.decode().rstrip('=')}.s"


def _media(**overrides: object) -> dict[str, object]:
    media: dict[str, object] = {
        "__typename": "Video",
        "xid": "x8abcde",
        "hlsURL": HLS,
        "duration": 120,
        "title": "A video",
        "channel": {"displayName": "A channel"},
    }
    media.update(overrides)
    return {"data": {"media": media}}


def _run(
    graphql: httpx.Response,
    *,
    manifest: httpx.Response | None = None,
    token: httpx.Response | None = None,
    **option_overrides: Any,
) -> tuple[ExtractResult | ExtractError, list[httpx.Request]]:
    with respx.mock(assert_all_called=False) as router:
        router.post(TOKEN_URL).mock(
            return_value=token
            or httpx.Response(200, json={"access_token": _jwt(time.time() + 3600)})
        )
        router.post(GRAPHQL_URL).mock(return_value=graphql)
        router.get(HLS).mock(return_value=manifest or httpx.Response(200, text=MASTER))
        result = run_extractor(
            DailymotionExtractor, {"id": "x8abcde"}, options(**option_overrides)
        )
        requests = [call.request for call in router.calls]
    return result, requests


def test_the_best_avc1_variant_is_chosen() -> None:
    result, _ = _run(httpx.Response(200, json=_media()))
    assert isinstance(result, ExtractResult)
    # The 2160p variant is AV1, which cobalt skips: only `avc1` codecs are taken.
    assert result.url == "https://cdn.dm.example/video/abc/1080.m3u8"
    assert result.is_hls is True
    assert result.filename == "dailymotion_x8abcde_1920x1080.mp4"
    assert result.filename_attributes == FilenameAttributes(
        service="dailymotion",
        id="x8abcde",
        title="A video",
        author="A channel",
        resolution="1920x1080",
        quality_label="1080p",
    )


def test_the_request_carries_the_app_headers_and_the_token() -> None:
    token = _jwt(time.time() + 3600)
    _, requests = _run(
        httpx.Response(200, json=_media()),
        token=httpx.Response(200, json={"access_token": token}),
    )
    request = requests[1]
    assert request.headers["authorization"] == f"Bearer {token}"
    assert request.headers["x-dm-appinfo-type"] == "iosapp"
    body = json.loads(request.content)
    assert body["variables"] == {"xid": "x8abcde"}


def test_the_token_is_reused_until_it_expires() -> None:
    async def scenario(exp: float) -> int:
        calls = 0

        def token_answer(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"access_token": _jwt(exp)})

        with respx.mock() as router:
            router.post(TOKEN_URL).mock(side_effect=token_answer)
            router.post(GRAPHQL_URL).mock(
                return_value=httpx.Response(200, json=_media())
            )
            router.get(HLS).mock(return_value=httpx.Response(200, text=MASTER))
            async with httpx.AsyncClient() as client:
                extractor = DailymotionExtractor(client)
                for _ in range(2):
                    await extractor.extract({"id": "x8abcde"}, options())
        return calls

    assert asyncio.run(scenario(time.time() + 3600)) == 1
    assert asyncio.run(scenario(time.time() - 10)) == 2  # already expired


def test_subtitles_by_language() -> None:
    result, _ = _run(httpx.Response(200, json=_media()), subtitle_lang="fr")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url == "https://cdn.dm.example/video/abc/subs/fr.m3u8"
    assert result.metadata.sublanguage == "fr"


def test_no_subtitles_when_none_match_or_none_are_asked_for() -> None:
    result, _ = _run(httpx.Response(200, json=_media()), subtitle_lang="de")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None
    assert result.metadata.sublanguage is None
    result, _ = _run(httpx.Response(200, json=_media()))
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"token": httpx.Response(200, json={})}, ErrorCode.FETCH_FAIL),
        ({"token": httpx.Response(500)}, ErrorCode.FETCH_FAIL),
        (
            {"graphql": httpx.Response(200, json=_media(__typename="Live"))},
            ErrorCode.FETCH_EMPTY,
        ),
        (
            {"graphql": httpx.Response(200, json=_media(hlsURL=None))},
            ErrorCode.FETCH_EMPTY,
        ),
        (
            {"graphql": httpx.Response(200, json={"data": {"media": None}})},
            ErrorCode.FETCH_EMPTY,
        ),
        ({"graphql": httpx.Response(500)}, ErrorCode.FETCH_EMPTY),
        (
            {"graphql": httpx.Response(200, json=_media(duration=10801))},
            ErrorCode.CONTENT_TOO_LONG,
        ),
        (
            {
                "graphql": httpx.Response(200, json=_media()),
                "manifest": httpx.Response(200, text=""),
            },
            ErrorCode.FETCH_FAIL,
        ),
        (
            {
                "graphql": httpx.Response(200, json=_media()),
                "manifest": httpx.Response(
                    200,
                    text='#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=2x2,CODECS="vp9"\nv.m3u8\n',
                ),
            },
            ErrorCode.FETCH_EMPTY,
        ),
    ],
    ids=[
        "no token", "token http error", "not a video", "no hls url", "no media",
        "graphql error", "too long", "empty manifest", "no avc1 variant",
    ],
)  # fmt: skip
def test_errors(kwargs: dict[str, httpx.Response], code: ErrorCode) -> None:
    graphql = kwargs.pop("graphql", httpx.Response(200, json=_media()))
    result, _ = _run(graphql, **kwargs)
    assert isinstance(result, ExtractError)
    assert result.code == code

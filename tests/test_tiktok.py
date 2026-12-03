"""extractors/tiktok.py with hand-made pages (step 3b: the video result).

cobalt: api/src/processing/services/tiktok.js, lines 33-73 and 88-123.
The recorded pages are in test_tiktok_recorded.py.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, Extractor, ExtractResult
from social_downloader.extractors.tiktok import PAGE_URL, TikTokExtractor
from social_downloader.infra.http import GENERIC_USER_AGENT

type Handler = Callable[[httpx.Request], httpx.Response]

POST_ID = "7195741644585454894"
PAGE = f"https://www.tiktok.com/@i/video/{POST_ID}"
PLAY = "https://v16-webapp-prime.tiktok.com/video/tos/example/?mime_type=video_mp4"

_START = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'

# --- Fake pages ------------------------------------------------------------------
#
# Shapes copied from real pages fetched on 2026-12-02, cut down to what matters.


def _page_with(script_body: str) -> str:
    # A real page has ~75 <script> tags. One before and one after the data tag
    # prove the extractor cuts out the right one.
    return (
        "<!DOCTYPE html><html><head>"
        "<script>window.x = 1;</script>"
        f"{_START}{script_body}</script>"
        '<script src="https://example.com/app.js"></script>'
        "</head><body></body></html>"
    )


def _page(detail: object, escape_slashes: bool = False) -> str:
    data = {
        # a real sibling key we don't model: it must be ignored
        "__DEFAULT_SCOPE__": {
            "webapp.app-context": {"language": "en"},
            "webapp.video-detail": detail,
        }
    }
    body = json.dumps(data)
    if escape_slashes:
        # what the real page does: every "/" inside the JSON is written as \u002F
        body = body.replace("/", "\\u002F")
    return _page_with(body)


def _item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": POST_ID,
        "desc": "YIPPEEEEE",
        "author": {"uniqueId": "fatfatmillycat", "nickname": "Milly"},
        "video": {"playAddr": PLAY, "width": 576, "height": 1024},
        "music": {"playUrl": ""},
    }
    item.update(overrides)
    return item


def _found(item: dict[str, Any], escape_slashes: bool = False) -> str:
    detail = {"statusCode": 0, "statusMsg": "", "itemInfo": {"itemStruct": item}}
    return _page(detail, escape_slashes)


def _text(body: str, status: int = 200) -> Handler:
    return lambda request: httpx.Response(status, text=body)


def _raise(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("simulated", request=request)

    return handler


def _run(
    handler: Handler,
    params: dict[str, str] | None = None,
    audio: bool = False,
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            options = ExtractOptions(quality="1080", is_audio_only=audio)
            return await TikTokExtractor(client).extract(
                {"postId": POST_ID} if params is None else params, options
            )

    return asyncio.run(scenario())


RESULT = ExtractResult(
    url=PLAY,
    filename=f"tiktok_fatfatmillycat_{POST_ID}.mp4",
    audio_filename=f"tiktok_fatfatmillycat_{POST_ID}_audio",
    # the CDN refuses requests without the page's cookie and referer (3c), so a
    # redirect can never work: the decider must tunnel it
    needs_proxy=True,
)

_FAIL = ExtractError(ErrorCode.FETCH_FAIL)
_EMPTY = ExtractError(ErrorCode.FETCH_EMPTY)
_UNAVAILABLE = ExtractError(ErrorCode.CONTENT_POST_UNAVAILABLE)
_AGE = ExtractError(ErrorCode.CONTENT_POST_AGE)


# --- Request ---------------------------------------------------------------------


def _spy(seen: list[httpx.Request]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=_found(_item()))

    return handler


def test_requests_the_video_page_once() -> None:
    seen: list[httpx.Request] = []
    _run(_spy(seen))
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == PAGE


def test_page_url_constant() -> None:
    assert PAGE_URL.format(post_id=POST_ID) == PAGE


def test_sends_a_browser_user_agent() -> None:
    # Without it TikTok serves a page with no data. cobalt: config.js:9.
    seen: list[httpx.Request] = []
    _run(_spy(seen))
    assert seen[0].headers["user-agent"] == GENERIC_USER_AGENT


def test_generic_user_agent_matches_cobalt() -> None:
    assert GENERIC_USER_AGENT == (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
    )


def test_photo_link_still_requests_the_video_page() -> None:
    # cobalt line 35: "should always be /video/, even for photos". The user from
    # the link is ignored: "@i" works for every post.
    seen: list[httpx.Request] = []
    _run(_spy(seen), params={"user": "@someone", "postId": POST_ID})
    assert str(seen[0].url) == PAGE


def test_satisfies_extractor_protocol() -> None:
    # Checked by mypy: assigning to an `Extractor` variable fails if the shape is wrong.
    extractor: Extractor = TikTokExtractor(httpx.AsyncClient())
    assert extractor is not None


# --- No postId (step 1) ----------------------------------------------------------
#
# cobalt line 33: `if (!postId) return { error: "fetch.short_link" }`.
# Step 3d puts the short-link hop in front of this check; the check itself stays.

NO_POST_ID_CASES = [
    pytest.param({"shortLink": "ZSabc123"}, id="short link (until 3d)"),
    pytest.param({}, id="no params"),
    pytest.param({"postId": ""}, id="empty postId is falsy, like JS"),
]


@pytest.mark.parametrize("params", NO_POST_ID_CASES)
def test_no_post_id_is_short_link_error_without_a_request(
    params: dict[str, str],
) -> None:
    seen: list[httpx.Request] = []
    assert _run(_spy(seen), params=params) == ExtractError(ErrorCode.FETCH_SHORT_LINK)
    assert seen == []


# --- Success ---------------------------------------------------------------------

SUCCESS_CASES = [
    pytest.param(_text(_found(_item())), id="video"),
    pytest.param(
        _text(_found(_item(isContentClassified=False))),
        id="isContentClassified false",
    ),
    pytest.param(
        _text(_found(_item(imagePost=None))),
        id="imagePost null is not a photo post",
    ),
    pytest.param(
        # cobalt never checks the status: a deleted post also answers 200, and
        # the answer is in the JSON
        _text(_found(_item()), status=404),
        id="status code is not checked",
    ),
    pytest.param(
        # Searching the raw HTML for "https://" would miss the URL; parsing the
        # JSON decodes \u002F back to "/".
        _text(_found(_item(), escape_slashes=True)),
        id="escaped slashes like the real page",
    ),
]


@pytest.mark.parametrize("handler", SUCCESS_CASES)
def test_video_result(handler: Handler) -> None:
    assert _run(handler) == RESULT


def test_audio_only_returns_the_same_result() -> None:
    # cobalt line 92 uses the same playAddr for audio. Our decider already turns
    # download_mode "audio" into the audio action, which reads result.url.
    # Step 3e adds tiktokFullAudio and the music fallback.
    assert _run(_text(_found(_item())), audio=True) == RESULT


def test_filename_uses_author_and_post_id() -> None:
    page = _found(_item(author={"uniqueId": "someone.else"}))
    result = _run(_text(page))
    assert isinstance(result, ExtractResult)
    assert result.filename == f"tiktok_someone.else_{POST_ID}.mp4"
    assert result.audio_filename == f"tiktok_someone.else_{POST_ID}_audio"


# --- Failures (steps 2 to 11, in order) ------------------------------------------

FAILURE_CASES = [
    # step 2: network. cobalt would crash into fetch.critical (match.js:335); we
    # have no such net yet, so fetch.fail, like cobalt's short-link fetch (line 23).
    pytest.param(_raise(httpx.ConnectError), _FAIL, id="2 connect error"),
    pytest.param(_raise(httpx.ReadTimeout), _FAIL, id="2 timeout"),
    # step 3: cut out the <script> text
    pytest.param(_text(""), _FAIL, id="3 empty body"),
    pytest.param(_text("<html>captcha</html>"), _FAIL, id="3 no data script"),
    pytest.param(
        _text(f'<html>{_START}{{"__DEFAULT_SCOPE__": {{}}}}'),
        _FAIL,
        id="3 data script never closed",
    ),
    pytest.param(
        # same as cobalt: the opening tag must match character for character
        _text(
            '<script type="application/json" id="__UNIVERSAL_DATA_FOR_REHYDRATION__">'
            + json.dumps({"__DEFAULT_SCOPE__": {}})
            + "</script>"
        ),
        _FAIL,
        id="3 attributes in another order",
    ),
    # step 4: parse and validate
    pytest.param(_text(_page_with("{not json")), _FAIL, id="4 invalid JSON"),
    pytest.param(_text(_page_with("")), _FAIL, id="4 empty data script"),
    pytest.param(_text(_page_with("[1, 2]")), _FAIL, id="4 JSON list"),
    pytest.param(_text(_page_with("{}")), _FAIL, id="4 no __DEFAULT_SCOPE__"),
    pytest.param(
        _text(_page({"statusCode": 0, "statusMsg": "", "itemInfo": {}})),
        _FAIL,
        id="4 itemInfo without itemStruct",
    ),
    pytest.param(
        _text(_found(_item(author={"nickname": "Milly"}))),
        _FAIL,
        id="4 author without uniqueId",
    ),
    # step 5: no video detail
    pytest.param(
        _text(_page_with(json.dumps({"__DEFAULT_SCOPE__": {}}))),
        _FAIL,
        id="5 no webapp.video-detail",
    ),
    pytest.param(_text(_page(None)), _FAIL, id="5 webapp.video-detail null"),
    # step 6: statusMsg. Real deleted and age-restricted posts both look like this.
    pytest.param(
        _text(_page({"statusCode": 10204, "statusMsg": "item doesn't exist"})),
        _UNAVAILABLE,
        id="6 item doesn't exist",
    ),
    pytest.param(
        _text(
            _page(
                {
                    "statusCode": 10216,
                    "statusMsg": "status_deleted",
                    "itemInfo": {"itemStruct": _item()},
                }
            )
        ),
        _UNAVAILABLE,
        id="6 statusMsg wins over a full item",
    ),
    # step 7: no itemInfo (cobalt would crash into fetch.critical)
    pytest.param(
        _text(_page({"statusCode": 0, "statusMsg": ""})),
        _FAIL,
        id="7 no itemInfo",
    ),
    pytest.param(
        _text(_page({"statusCode": 0})),
        _FAIL,
        id="7 no itemInfo, no statusMsg",
    ),
    # step 8: age restricted
    pytest.param(
        _text(_found(_item(isContentClassified=True))),
        _AGE,
        id="8 isContentClassified",
    ),
    pytest.param(
        _text(_found(_item(isContentClassified=True, author=None))),
        _AGE,
        id="8 age is checked before author",
    ),
    # step 9: no author
    pytest.param(
        _text(_found({k: v for k, v in _item().items() if k != "author"})),
        _EMPTY,
        id="9 no author",
    ),
    pytest.param(_text(_found(_item(author=None))), _EMPTY, id="9 author null"),
    # step 10: photo post. Temporary until the picker (Phase 4, item 5). playAddr
    # is set here, so only the imagePost check can produce this error.
    pytest.param(
        _text(_found(_item(imagePost={"images": [{"imageURL": {"urlList": []}}]}))),
        _EMPTY,
        id="10 photo post (temporary)",
    ),
    pytest.param(
        _text(_found(_item(imagePost={}))),
        _EMPTY,
        id="10 empty imagePost still means photo post",
    ),
    # step 11: no playAddr (cobalt's last line, 172)
    pytest.param(
        _text(_found(_item(video={"playAddr": ""}))),
        _EMPTY,
        id="11 empty playAddr",
    ),
    pytest.param(
        _text(_found(_item(video={"width": 576}))),
        _EMPTY,
        id="11 video without playAddr",
    ),
    pytest.param(
        _text(_found({k: v for k, v in _item().items() if k != "video"})),
        _EMPTY,
        id="11 no video",
    ),
]


@pytest.mark.parametrize(("handler", "expected"), FAILURE_CASES)
def test_failures(handler: Handler, expected: ExtractError) -> None:
    assert _run(handler) == expected

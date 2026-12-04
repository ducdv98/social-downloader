"""extractors/tiktok.py with hand-made pages.

3b: the video result, 3c: cookies, 3d: short links, 3e-1: audio, 3e-2: h265,
3e-3: subtitles, 5c: photo posts become a picker.

cobalt: api/src/processing/services/tiktok.js, lines 9-172;
api/src/processing/cookie/manager.js, lines 145-156 (updateCookie).
The recorded pages are in test_tiktok_recorded.py.
"""

import asyncio
import dataclasses
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
    FileMetadata,
    MediaItem,
)
from social_downloader.domain.options import OutputAudioFormat
from social_downloader.extractors.tiktok import PAGE_URL, SHORT_URL, TikTokExtractor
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
    follow_redirects: bool = False,
    full_audio: bool = False,
    h265: bool = False,
    subtitle_lang: str | None = None,
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(
            transport=transport, follow_redirects=follow_redirects
        ) as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=audio,
                full_audio=full_audio,
                allow_h265=h265,
                subtitle_lang=subtitle_lang,
            )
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
# With neither a postId nor a shortLink there is nothing to look up, so no
# request at all (cobalt would fetch vt.tiktok.com/undefined). Short links that
# do make a request are in the "Short links (3d)" section.

NO_POST_ID_CASES = [
    pytest.param({}, id="no params"),
    pytest.param({"postId": ""}, id="empty postId is falsy, like JS"),
    pytest.param({"shortLink": ""}, id="empty shortLink is falsy too"),
    pytest.param({"postId": "", "shortLink": ""}, id="both empty"),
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
    # step 10: a photo post with no usable image (5c, _photo_items). playAddr is
    # set here, so only the image check can produce this error. Deviation:
    # cobalt sends {"type": "photo"} without a url, or an empty picker.
    pytest.param(
        _text(_found(_item(imagePost={"images": [{"imageURL": {"urlList": []}}]}))),
        _EMPTY,
        id="10 photo without a .jpeg? url",
    ),
    pytest.param(
        _text(_found(_item(imagePost={}))),
        _EMPTY,
        id="10 empty imagePost still means photo post (no images)",
    ),
    pytest.param(
        _text(_found(_item(imagePost={"images": []}))),
        _EMPTY,
        id="10 photo post with an empty images list",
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


# --- Audio (3e-1) ----------------------------------------------------------------
#
# cobalt lines 88-100 and 162-170: in audio mode (or for a photo post) the audio
# is playAddr; tiktokFullAudio, or no playAddr, switches to music.playUrl (the
# "original sound") and adds "_original" to the name; "mime_type=audio_mpeg" in
# the chosen URL gives best_audio "mp3". Row ids start with the spec's step.

MUSIC = (
    "https://v16-webapp-prime.tiktok.com/video/tos/music/"
    "?a=1988&mime_type=audio_mpeg&qs=6"
)
# A music URL that ends in .mp3 but has no marker: cobalt only reads the marker.
MUSIC_NO_MARKER = "https://sf16-ies-music.tiktokcdn.com/obj/7070284727403481899.mp3"
AUDIO_MP4 = "https://v16-webapp-prime.tiktok.com/video/tos/m4a/?mime_type=audio_mp4"
PLAY_MP3 = "https://v16-webapp-prime.tiktok.com/video/tos/x/?mime_type=audio_mpeg"
# Two CDN mirrors of one slideshow image, the shape of the real photo page.
IMG_A = (
    "https://p16-common-sign.tiktokcdn.com/tos-maliva-i-photomode-us/"
    "aaa~tplv-photomode-image.jpeg?dr=1455"
)
IMG_A_MIRROR = IMG_A.replace("p16-", "p19-")
IMG_B = IMG_A.replace("aaa", "bbb")
IMG_WEBP = IMG_A.replace(".jpeg?", ".webp?")
_PHOTO: dict[str, Any] = {"images": [{"imageURL": {"urlList": [IMG_A]}}]}


def _audio(
    url: str, *, original: bool = False, best: OutputAudioFormat | None = None
) -> ExtractResult:
    suffix = "_audio_original" if original else "_audio"
    return ExtractResult(
        url=url,
        # required field; the audio plan never reads it
        filename=f"tiktok_fatfatmillycat_{POST_ID}.mp4",
        audio_filename=f"tiktok_fatfatmillycat_{POST_ID}{suffix}",
        # cobalt's isAudioOnly: true. choose_action then always picks "audio".
        is_audio_only=True,
        best_audio=best,
        # needs_proxy stays False: the audio plan never reads it
    )


def _without(key: str, **overrides: Any) -> dict[str, Any]:
    return {k: v for k, v in _item(**overrides).items() if k != key}


# (page, audio, full_audio, expected)
AUDIO_CASES = [
    # step 2: a photo post outside audio mode is a picker (5c), and full_audio
    # still chooses its background track
    pytest.param(
        _found(
            _item(imagePost=_PHOTO, video={"playAddr": ""}, music={"playUrl": MUSIC})
        ),
        False,
        True,
        ExtractResult(
            url=MUSIC,
            filename="",
            audio_filename=f"tiktok_fatfatmillycat_{POST_ID}_audio_original",
            is_audio_only=True,
            best_audio="mp3",
            items=(MediaItem(type="photo", url=IMG_A),),
        ),
        id="2 photo post, full_audio but not audio mode -> picker with music",
    ),
    # step 3: not audio mode means the video, whatever full_audio says
    pytest.param(
        _found(_item(music={"playUrl": MUSIC})),
        False,
        True,
        RESULT,
        id="3 full_audio without audio mode is ignored",
    ),
    # step 4: audio from the video's own file
    pytest.param(
        _found(_item()),
        True,
        False,
        _audio(PLAY),
        id="4 audio mode uses playAddr (mime_type=video_mp4: no hint)",
    ),
    pytest.param(
        _found(_item(music={"playUrl": MUSIC})),
        True,
        False,
        _audio(PLAY),
        id="4 music is ignored without full_audio",
    ),
    pytest.param(
        _found(_item(imagePost=_PHOTO, video={"playAddr": PLAY})),
        True,
        False,
        _audio(PLAY),
        id="4 photo post with a playAddr uses it too",
    ),
    # step 5: the original sound
    pytest.param(
        _found(_item(music={"playUrl": MUSIC})),
        True,
        True,
        _audio(MUSIC, original=True, best="mp3"),
        id="5 full_audio uses music.playUrl",
    ),
    pytest.param(
        _found(_item(video={"playAddr": ""}, music={"playUrl": MUSIC})),
        True,
        False,
        _audio(MUSIC, original=True, best="mp3"),
        id="5 empty playAddr falls back to music",
    ),
    pytest.param(
        _found(_item(video={"width": 576}, music={"playUrl": MUSIC})),
        True,
        False,
        _audio(MUSIC, original=True, best="mp3"),
        id="5 video without playAddr falls back to music",
    ),
    pytest.param(
        _found(
            _item(imagePost=_PHOTO, video={"playAddr": ""}, music={"playUrl": MUSIC})
        ),
        True,
        False,
        _audio(MUSIC, original=True, best="mp3"),
        id="5 photo post in audio mode uses music (no picker needed)",
    ),
    pytest.param(
        _found(_item(music={"playUrl": MUSIC}), escape_slashes=True),
        True,
        True,
        _audio(MUSIC, original=True, best="mp3"),
        id="5 escaped slashes in music.playUrl",
    ),
    # step 6: nothing to download (deviation: cobalt returns urls "" or crashes
    # into fetch.critical when music is missing)
    pytest.param(
        _found(_item()),
        True,
        True,
        _EMPTY,
        id="6 full_audio with empty music.playUrl (the real anonymous page)",
    ),
    pytest.param(
        _found(_without("music")),
        True,
        True,
        _EMPTY,
        id="6 full_audio with no music object",
    ),
    pytest.param(
        _found(_item(music={"id": "7070284727403481899"})),
        True,
        True,
        _EMPTY,
        id="6 music without playUrl",
    ),
    pytest.param(
        _found(_item(video={"playAddr": ""})),
        True,
        False,
        _EMPTY,
        id="6 no playAddr and empty music",
    ),
    pytest.param(
        _found(_item(imagePost=_PHOTO, video={"playAddr": ""})),
        True,
        False,
        _EMPTY,
        id="6 photo post in audio mode with empty music (the real photo page)",
    ),
    # step 7: the mp3 hint comes only from the marker in the chosen URL
    pytest.param(
        _found(_item(music={"playUrl": MUSIC_NO_MARKER})),
        True,
        True,
        _audio(MUSIC_NO_MARKER, original=True),
        id="7 .mp3 path without the marker gives no hint",
    ),
    pytest.param(
        _found(_item(music={"playUrl": AUDIO_MP4})),
        True,
        True,
        _audio(AUDIO_MP4, original=True),
        id="7 mime_type=audio_mp4 gives no hint",
    ),
    pytest.param(
        _found(_item(video={"playAddr": PLAY_MP3})),
        True,
        False,
        _audio(PLAY_MP3, best="mp3"),
        id="7 the marker in playAddr counts too",
    ),
    # earlier checks still come first in audio mode
    pytest.param(
        _found(_item(isContentClassified=True, music={"playUrl": MUSIC})),
        True,
        True,
        _AGE,
        id="age check still wins in audio mode",
    ),
    pytest.param(
        _found(_item(author=None, music={"playUrl": MUSIC})),
        True,
        True,
        _EMPTY,
        id="author check still wins in audio mode",
    ),
]


@pytest.mark.parametrize(("page", "audio", "full_audio", "expected"), AUDIO_CASES)
def test_audio(
    page: str, audio: bool, full_audio: bool, expected: ExtractResult | ExtractError
) -> None:
    assert _run(_text(page), audio=audio, full_audio=full_audio) == expected


def test_audio_result_keeps_the_cookie_header() -> None:
    # cobalt returns headers: { cookie } with the audio too (line 166).
    def answer(request: httpx.Request) -> httpx.Response:
        page = _found(_item(music={"playUrl": MUSIC}))
        return httpx.Response(
            200, headers=[("set-cookie", "tt_chain_token=abc; Path=/")], text=page
        )

    assert _run(answer, audio=True, full_audio=True) == dataclasses.replace(
        _audio(MUSIC, original=True, best="mp3"),
        headers={"cookie": "tt_chain_token=abc"},
    )


# --- h265 (3e-2) ----------------------------------------------------------------
#
# cobalt lines 81-86: with allowH265, playAddr becomes the first video.bitrateInfo
# entry whose CodecType contains "h265", using its PlayAddr.UrlList[0]; when there
# is none (or the URL is empty), playAddr stays (`h265PlayAddr || playAddr`). This
# happens before the video / audio split, so both branches use it. Row ids start
# with the spec's step in _h265_url (1 to 3) or in extract (e1 to e3).

H265 = "https://v16-webapp-prime.tiktok.com/video/tos/h265_1080/?mime_type=video_mp4"
H265_BACKUP = "https://v19-webapp-prime.tiktok.com/video/tos/h265_1080/?backup=1"
H265_LOWER = (
    "https://v16-webapp-prime.tiktok.com/video/tos/h265_720/?mime_type=video_mp4"
)
H264_1080 = (
    "https://v16-webapp-prime.tiktok.com/video/tos/h264_1080/?mime_type=video_mp4"
)


def _rate(codec: str, *urls: str) -> dict[str, Any]:
    """One bitrateInfo entry, shaped like the real page (other keys trimmed)."""
    return {"CodecType": codec, "GearName": "gear", "PlayAddr": {"UrlList": list(urls)}}


def _video(*entries: dict[str, Any], play: str = PLAY) -> dict[str, Any]:
    return {"playAddr": play, "bitrateInfo": list(entries)}


# The real page's order: an h264 entry first, then h265 ones (video.html).
_REAL_ORDER = _video(
    _rate("h264", H264_1080),
    _rate("h265_hvc1", H265, H265_BACKUP),
    _rate("h265_hvc1", H265_LOWER),
)


def _video_result(url: str) -> ExtractResult:
    return dataclasses.replace(RESULT, url=url)


# (video, allow_h265, expected)
H265_VIDEO_CASES = [
    pytest.param(
        _REAL_ORDER, False, RESULT, id="e2 option off: playAddr, h265 entry ignored"
    ),
    pytest.param(
        _REAL_ORDER,
        True,
        _video_result(H265),
        id="1 first h265 entry, h264 before it skipped, first URL of its list",
    ),
    pytest.param(
        _video(_rate("h265_hvc1", H265_LOWER), _rate("h265_hvc1", H265)),
        True,
        _video_result(H265_LOWER),
        id="1 first h265 wins: list order, not quality",
    ),
    pytest.param(
        _video(_rate("h265", H265)),
        True,
        _video_result(H265),
        id="1 plain 'h265' matches too (contains, not equals)",
    ),
    pytest.param(
        _video(_rate("H265_HVC1", H265)),
        True,
        RESULT,
        id="1 'contains' is case-sensitive, like JS includes",
    ),
    pytest.param(
        _video(_rate("bytevc1", H265)),
        True,
        RESULT,
        id="1 TikTok's internal HEVC name 'bytevc1' doesn't count",
    ),
    pytest.param(
        _video(_rate("h264", H264_1080)),
        True,
        RESULT,
        id="2 only h264 entries: playAddr",
    ),
    pytest.param(_video(), True, RESULT, id="2 empty bitrateInfo: playAddr"),
    pytest.param(
        {"playAddr": PLAY}, True, RESULT, id="2 bitrateInfo missing: playAddr"
    ),
    pytest.param(
        _video(_rate("h265_hvc1"), _rate("h265_hvc1", H265)),
        True,
        RESULT,
        id="3 first h265 has an empty UrlList: playAddr, the next one isn't tried",
    ),
    pytest.param(
        _video({"CodecType": "h265_hvc1"}, _rate("h265_hvc1", H265)),
        True,
        RESULT,
        id="3 first h265 has no PlayAddr: playAddr (deviation: cobalt crashes)",
    ),
    pytest.param(
        _video(_rate("h265_hvc1", "")),
        True,
        RESULT,
        id="e2 empty h265 URL falls back (the `or` is cobalt's ||)",
    ),
    pytest.param(
        _video({"PlayAddr": {"UrlList": [H264_1080]}}, _rate("h265_hvc1", H265)),
        True,
        _video_result(H265),
        id="1 entry without CodecType is skipped (deviation: cobalt crashes)",
    ),
    pytest.param(
        _video(_rate("h265_hvc1", H265), play=""),
        True,
        _video_result(H265),
        id="e3 empty playAddr but an h265 URL: the video still works",
    ),
    pytest.param(
        _video(_rate("h264", H264_1080), play=""),
        True,
        _EMPTY,
        id="e3 empty playAddr and no h265 URL: still fetch.empty",
    ),
]


@pytest.mark.parametrize(("video", "h265", "expected"), H265_VIDEO_CASES)
def test_h265_video(
    video: dict[str, Any], h265: bool, expected: ExtractResult | ExtractError
) -> None:
    assert _run(_text(_found(_item(video=video))), h265=h265) == expected


def test_h265_url_with_escaped_slashes() -> None:
    # The real page writes every "/" in the JSON as \u002F; the parser decodes it.
    page = _found(_item(video=_REAL_ORDER), escape_slashes=True)
    assert _run(_text(page), h265=True) == _video_result(H265)


# (item, full_audio, expected); always audio mode with allow_h265
H265_AUDIO_CASES = [
    pytest.param(
        _item(video=_REAL_ORDER),
        False,
        _audio(H265),
        id="e3 audio mode starts from the h265 file too",
    ),
    pytest.param(
        _item(video=_video(_rate("h265_hvc1", H265), play="")),
        False,
        _audio(H265),
        id="e3 empty playAddr but an h265 URL: no switch to music",
    ),
    pytest.param(
        _item(video=_REAL_ORDER, music={"playUrl": MUSIC}),
        True,
        _audio(MUSIC, original=True, best="mp3"),
        id="e3 full_audio still picks music.playUrl",
    ),
    pytest.param(
        _item(video=_video(_rate("h265_hvc1", PLAY_MP3))),
        False,
        _audio(PLAY_MP3, best="mp3"),
        id="e3 the mp3 marker is read from the chosen (h265) URL",
    ),
]


@pytest.mark.parametrize(("item", "full_audio", "expected"), H265_AUDIO_CASES)
def test_h265_audio(
    item: dict[str, Any], full_audio: bool, expected: ExtractResult | ExtractError
) -> None:
    result = _run(_text(_found(item)), audio=True, full_audio=full_audio, h265=True)
    assert result == expected


# --- Subtitles (3e-3) -----------------------------------------------------------
#
# cobalt lines 102-115: only for a video, convertLanguageCode(subtitleLang), then
# the first video.subtitleInfos entry whose LanguageCodeName starts with that
# code and whose Format is "webvtt"; its Url becomes the subtitles and the
# converted code becomes fileMetadata.sublanguage. Row ids start with the spec's
# step in extract (s1 to s5) or "find" for _subtitle_url.

SUB_EN = "https://v16-webapp.tiktok.com/subtitle/eng-US/?mime_type=text_vtt"
SUB_EN_GB = "https://v16-webapp.tiktok.com/subtitle/eng-GB/?mime_type=text_vtt"
SUB_EN_OTHER = "https://v16-webapp.tiktok.com/subtitle/eng-US/other.vtt"
SUB_VI = "https://v16-webapp.tiktok.com/subtitle/vie-VN/?mime_type=text_vtt"


def _sub(code_name: str, url: str, fmt: str = "webvtt") -> dict[str, Any]:
    """One subtitleInfos entry (other real keys such as Source trimmed)."""
    return {"LanguageCodeName": code_name, "Format": fmt, "Url": url, "Source": "ASR"}


def _with_subs(*entries: dict[str, Any], **video: Any) -> dict[str, Any]:
    return _item(video={"playAddr": PLAY, "subtitleInfos": list(entries), **video})


_SUBS = _with_subs(_sub("vie-VN", SUB_VI), _sub("eng-US", SUB_EN))


def _subs_result(
    url: str, sublanguage: str, base: ExtractResult = RESULT
) -> ExtractResult:
    return dataclasses.replace(
        base, subtitles_url=url, metadata=FileMetadata(sublanguage=sublanguage)
    )


# (item, subtitle_lang, expected)
SUBTITLE_CASES = [
    pytest.param(_SUBS, None, RESULT, id="s2 no subtitleLang: no subtitles"),
    pytest.param(
        _SUBS, "en", _subs_result(SUB_EN, "eng"), id="s3 en -> eng matches eng-US"
    ),
    pytest.param(
        _SUBS, "vi", _subs_result(SUB_VI, "vie"), id="s3 vi -> vie matches vie-VN"
    ),
    pytest.param(
        _SUBS, "en-US", _subs_result(SUB_EN, "eng"), id="s3 region is dropped first"
    ),
    pytest.param(_SUBS, "EN", _subs_result(SUB_EN, "eng"), id="s3 upper case"),
    pytest.param(
        _SUBS,
        "eng",
        _subs_result(SUB_EN, "en"),
        id="s4 eng -> en still matches eng-US; sublanguage is 'en' for now",
    ),
    pytest.param(_SUBS, "xx", RESULT, id="s2 code can't be converted: no subtitles"),
    pytest.param(_SUBS, "none", RESULT, id="s2 'none' converts to nothing as well"),
    pytest.param(_SUBS, "de", RESULT, id="find no track in that language"),
    pytest.param(
        _with_subs(_sub("eng-US", SUB_EN), _sub("eng-GB", SUB_EN_GB)),
        "en",
        _subs_result(SUB_EN, "eng"),
        id="find first match wins",
    ),
    pytest.param(
        _with_subs(_sub("eng-GB", SUB_EN_GB)),
        "en",
        _subs_result(SUB_EN_GB, "eng"),
        id="find prefix match, any region",
    ),
    pytest.param(
        _with_subs(
            _sub("vie-VN", SUB_VI),
            _sub("eng-US", SUB_EN_OTHER, fmt="srt"),
            _sub("eng-US", SUB_EN),
        ),
        "en",
        _subs_result(SUB_EN, "eng"),
        id="find needs both the language and webvtt in the same entry",
    ),
    pytest.param(
        _with_subs(_sub("eng-US", SUB_EN, fmt="WEBVTT")),
        "en",
        RESULT,
        id="find Format comparison is exact",
    ),
    pytest.param(
        _with_subs(_sub("ENG-US", SUB_EN)),
        "en",
        RESULT,
        id="find startswith is case-sensitive, like JS startsWith",
    ),
    pytest.param(
        _with_subs({"LanguageCodeName": "eng-US", "Url": SUB_EN}),
        "en",
        RESULT,
        id="find entry without Format doesn't match",
    ),
    pytest.param(
        _with_subs({"Format": "webvtt", "Url": SUB_EN}),
        "en",
        RESULT,
        id="find entry without LanguageCodeName doesn't match",
    ),
    pytest.param(
        _with_subs(_sub("eng-US", ""), _sub("eng-GB", SUB_EN_GB)),
        "en",
        RESULT,
        id="find first match has an empty Url: none, next isn't tried (deviation)",
    ),
    pytest.param(_with_subs(), "en", RESULT, id="find empty subtitleInfos"),
    pytest.param(_item(), "en", RESULT, id="find subtitleInfos missing"),
]


@pytest.mark.parametrize(("item", "subtitle_lang", "expected"), SUBTITLE_CASES)
def test_subtitles(
    item: dict[str, Any], subtitle_lang: str | None, expected: ExtractResult
) -> None:
    assert _run(_text(_found(item)), subtitle_lang=subtitle_lang) == expected


def test_subtitles_and_h265_together() -> None:
    item = _with_subs(
        _sub("eng-US", SUB_EN),
        bitrateInfo=[{"CodecType": "h265_hvc1", "PlayAddr": {"UrlList": [H265]}}],
    )
    result = _run(_text(_found(item)), h265=True, subtitle_lang="en")
    assert result == _subs_result(SUB_EN, "eng", base=_video_result(H265))


def test_subtitle_url_with_escaped_slashes() -> None:
    page = _found(_SUBS, escape_slashes=True)
    assert _run(_text(page), subtitle_lang="en") == _subs_result(SUB_EN, "eng")


def test_audio_mode_never_has_subtitles() -> None:
    # cobalt only looks for subtitles inside `if (video)` (line 102).
    result = _run(_text(_found(_SUBS)), audio=True, subtitle_lang="en")
    assert result == _audio(PLAY)


def test_subtitles_keep_the_cookie_header() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers=[("set-cookie", "tt_chain_token=abc; Path=/")],
            text=_found(_SUBS),
        )

    assert _run(answer, subtitle_lang="en") == dataclasses.replace(
        _subs_result(SUB_EN, "eng"), headers={"cookie": "tt_chain_token=abc"}
    )


# --- Cookies (3c) ----------------------------------------------------------------
#
# cobalt reads the page's Set-Cookie headers (updateCookie) and returns them as
# headers: { cookie }, because the CDN URL's tk=tt_chain_token refers to one of
# them. Every cookie here uses Path=/ and no Domain, so the jar keeps them in
# header order and the exact strings below stay stable.

_EXPIRED = "Expires=Thu, 01 Jan 1970 00:00:00 GMT"


def _with_cookies(*set_cookies: str) -> Handler:
    headers = [("set-cookie", value) for value in set_cookies]
    return lambda request: httpx.Response(200, headers=headers, text=_found(_item()))


# (Set-Cookie header values, expected result.headers)
COOKIE_CASES = [
    pytest.param(
        ("tt_chain_token=abc; Path=/", "ttwid=1%7Cq; Path=/"),
        {"cookie": "tt_chain_token=abc; ttwid=1%7Cq"},
        id="two cookies joined like Cookie.toString",
    ),
    pytest.param(
        ("ttwid=1%7Cq; Path=/",),
        {"cookie": "ttwid=1%7Cq"},
        id="value is not decoded (decodeValues: false)",
    ),
    pytest.param(
        (f"old=x; Path=/; {_EXPIRED}", "tt_chain_token=abc; Path=/"),
        {"cookie": "tt_chain_token=abc"},
        id="expired cookie is dropped",
    ),
    pytest.param(
        (f"old=x; Path=/; {_EXPIRED}",),
        {},
        id="only expired cookies gives no header",
    ),
    pytest.param(
        (),
        {},
        id="no Set-Cookie gives no header (deviation: cobalt sends cookie: '')",
    ),
]


@pytest.mark.parametrize(("set_cookies", "expected"), COOKIE_CASES)
def test_cookie_headers(set_cookies: tuple[str, ...], expected: dict[str, str]) -> None:
    # The whole result, not only .headers: the cookies must change nothing else.
    assert _run(_with_cookies(*set_cookies)) == dataclasses.replace(
        RESULT, headers=expected
    )


# --- Short links (3d) ------------------------------------------------------------
#
# cobalt lines 9-33: without a postId, GET vt.tiktok.com/<shortLink> without
# following the redirect, take the URL it points to, run it through the URL
# matcher, and keep its postId. We read the Location header, not the HTML body.
# The redirect target is only parsed, never requested.

SHORT_LINK = "ZSabc123"
SHORT = f"https://vt.tiktok.com/{SHORT_LINK}"
# GENERIC_USER_AGENT cut before " Chrome/1" (cobalt line 18)
TRUNCATED_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
)
# A long link to the same post. Its path differs from PAGE (/@i/video/...), so
# the fake site can tell "followed the redirect" apart from "built PAGE_URL".
LONG = f"https://www.tiktok.com/@fatfatmillycat/video/{POST_ID}"


def _redirect(location: str, status: int = 302) -> Handler:
    # The body mirrors the real answer, but the extractor must use the header.
    return lambda request: httpx.Response(
        status, headers={"location": location}, text=f'<a href="{location}">Found</a>.'
    )


def _short_link_site(short_answer: Handler, seen: list[httpx.Request]) -> Handler:
    """vt.tiktok.com answers with `short_answer`, PAGE with the video page.

    Any other URL (the redirect target, for example) gets a 404, so requesting
    it makes the test fail.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "vt.tiktok.com":
            return short_answer(request)
        if str(request.url) == PAGE:
            return httpx.Response(200, text=_found(_item()))
        return httpx.Response(404)

    return handler


def _run_short(
    short_answer: Handler, follow_redirects: bool = False
) -> tuple[ExtractResult | ExtractError, list[str]]:
    """Extract {"shortLink": SHORT_LINK}; return the result and the requested URLs."""
    seen: list[httpx.Request] = []
    result = _run(
        _short_link_site(short_answer, seen),
        params={"shortLink": SHORT_LINK},
        follow_redirects=follow_redirects,
    )
    return result, [str(request.url) for request in seen]


_SHORT_LINK_ERROR = ExtractError(ErrorCode.FETCH_SHORT_LINK)


def test_short_url_constant() -> None:
    # no trailing slash, like cobalt's `${shortDomain}${obj.shortLink}`
    assert SHORT_URL.format(short_link=SHORT_LINK) == SHORT


def test_short_link_hop_then_page() -> None:
    seen: list[httpx.Request] = []
    result = _run(
        _short_link_site(_redirect(f"{LONG}?_r=1"), seen),
        params={"shortLink": SHORT_LINK},
    )
    assert result == RESULT
    assert [(r.method, str(r.url)) for r in seen] == [("GET", SHORT), ("GET", PAGE)]
    # the short-link hop sends the cut user agent, the page the full one
    assert seen[0].headers["user-agent"] == TRUNCATED_USER_AGENT
    assert seen[1].headers["user-agent"] == GENERIC_USER_AGENT


def test_truncated_user_agent_is_a_prefix_of_the_generic_one() -> None:
    # derived from GENERIC_USER_AGENT, so the two cannot drift apart
    assert GENERIC_USER_AGENT.startswith(TRUNCATED_USER_AGENT + " Chrome/1")


def test_post_id_skips_the_short_link_hop() -> None:
    seen: list[httpx.Request] = []
    params = {"postId": POST_ID, "shortLink": SHORT_LINK}
    assert _run(_short_link_site(_redirect(LONG), seen), params=params) == RESULT
    assert [str(r.url) for r in seen] == [PAGE]


def test_redirect_is_not_followed_even_if_the_client_would() -> None:
    # follow_redirects=False must be passed per request: a client built with
    # follow_redirects=True would otherwise request LONG and get the fake 404.
    result, urls = _run_short(_redirect(LONG), follow_redirects=True)
    assert result == RESULT
    assert urls == [SHORT, PAGE]


def test_short_link_cookies_are_not_kept() -> None:
    # cobalt only updates the cookie from the page response (line 43)
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302, headers=[("location", LONG), ("set-cookie", "short=1; Path=/")]
        )

    result, _ = _run_short(answer)
    assert result == RESULT  # RESULT has headers == {}


# (status, Location) that lead to POST_ID, so the page is fetched
FOUND_CASES = [
    pytest.param(302, f"{LONG}?_r=1&_t=abc", id="video link, query stripped"),
    pytest.param(
        302, f"https://www.tiktok.com/@u/photo/{POST_ID}?_r=1", id="photo link"
    ),
    pytest.param(302, f"https://m.tiktok.com/v/{POST_ID}.html", id="v/:postId.html"),
    pytest.param(
        302, f"http://www.tiktok.com/@u/video/{POST_ID}", id="http (deviation)"
    ),
    pytest.param(301, LONG, id="301"),
    pytest.param(307, LONG, id="307"),
    pytest.param(200, LONG, id="200 with Location: the status is not checked"),
]


@pytest.mark.parametrize(("status", "location"), FOUND_CASES)
def test_location_with_post_id(status: int, location: str) -> None:
    result, urls = _run_short(_redirect(location, status))
    assert result == RESULT
    assert urls == [SHORT, PAGE]


# Location values that give no TikTok postId: fetch.short_link, one request
NOT_FOUND_CASES = [
    pytest.param("https://www.tiktok.com/?_r=1", id="home page (real dead link)"),
    pytest.param("https://vt.tiktok.com/ZSxyz/", id="another short link"),
    pytest.param("https://www.tiktok.com/@fatfatmillycat", id="profile page"),
    pytest.param("https://www.youtube.com/watch?v=dQw4w9WgXcQ", id="other service"),
    pytest.param(f"/@u/video/{POST_ID}", id="relative URL"),
    pytest.param("not a url", id="garbage"),
    pytest.param("", id="empty Location"),
    pytest.param(
        f"https://www.tiktok.com/@u/video/{'1' * 22}", id="postId over 21 (tester)"
    ),
]


@pytest.mark.parametrize("location", NOT_FOUND_CASES)
def test_location_without_post_id(location: str) -> None:
    result, urls = _run_short(_redirect(location))
    assert result == _SHORT_LINK_ERROR
    assert urls == [SHORT]


# answers without a Location header: fetch.short_link, one request
NO_LOCATION_CASES = [
    pytest.param(_text("<html>hi</html>"), id="200 page"),
    pytest.param(_text(""), id="200 empty body (cobalt: fetch.fail)"),
    pytest.param(_text("not found", status=404), id="404"),
    pytest.param(
        _text('<a href="https://www.tiktok.com/@u/video/1">Found</a>.', status=302),
        id="body has a link but no header: the body is ignored",
    ),
]


@pytest.mark.parametrize("answer", NO_LOCATION_CASES)
def test_no_location_header(answer: Handler) -> None:
    result, urls = _run_short(answer)
    assert result == _SHORT_LINK_ERROR
    assert urls == [SHORT]


@pytest.mark.parametrize(
    "error", [httpx.ConnectError, httpx.ReadTimeout], ids=["connect", "timeout"]
)
def test_short_link_network_error_is_fetch_fail(
    error: type[httpx.TransportError],
) -> None:
    result, urls = _run_short(_raise(error))
    assert result == _FAIL
    assert urls == [SHORT]


# --- Photo posts (5c) -------------------------------------------------------------
#
# cobalt lines 88-100 and 124-158. A photo post takes the audio branch even
# outside audio mode: the background track is playAddr, or music.playUrl with
# tiktokFullAudio or when playAddr is empty (then "_original"). Outside audio
# mode the result is a picker: one photo per image, the first URL in urlList
# that contains ".jpeg?". The port's differences:
#   - an empty audio URL is not an error here: the photos still go out, with
#     is_audio_only=False so the decider plans no audio (the real photo page has
#     no audio for an anonymous visitor, open question 21);
#   - filename is "" (open question 30).

BASE = f"tiktok_fatfatmillycat_{POST_ID}"


def _photo_page(*url_lists: list[str], play: str = "", music: str = "") -> str:
    images = [{"imageURL": {"urlList": urls}} for urls in url_lists]
    return _found(
        _item(
            imagePost={"images": images},
            video={"playAddr": play},
            music={"playUrl": music},
        )
    )


def _picker(
    *urls: str,
    audio: str = "",
    original: bool = True,
    best: OutputAudioFormat | None = None,
) -> ExtractResult:
    return ExtractResult(
        url=audio,
        filename="",
        audio_filename=f"{BASE}_audio_original" if original else f"{BASE}_audio",
        is_audio_only=audio != "",
        best_audio=best,
        items=tuple(MediaItem(type="photo", url=url) for url in urls),
    )


# (page, full_audio, expected)
PHOTO_CASES = [
    # --- the photos
    pytest.param(
        _photo_page([IMG_A, IMG_A_MIRROR], [IMG_B]),
        False,
        _picker(IMG_A, IMG_B),
        id="one photo per image, in order",
    ),
    pytest.param(
        _photo_page([IMG_WEBP, IMG_A_MIRROR, IMG_A]),
        False,
        _picker(IMG_A_MIRROR),
        id="the first .jpeg? url wins, not the first url",
    ),
    pytest.param(
        _photo_page([IMG_A]),
        False,
        _picker(IMG_A),
        id="a single image is still a picker",
    ),
    pytest.param(
        _photo_page([IMG_A], [IMG_WEBP]),
        False,
        _EMPTY,
        id="one image without a .jpeg? url -> fetch.empty (deviation)",
    ),
    pytest.param(
        _photo_page([IMG_A], []),
        False,
        _EMPTY,
        id="one image with an empty urlList -> fetch.empty",
    ),
    # --- the background track (the same choice as in audio mode)
    pytest.param(
        _photo_page([IMG_A]),
        False,
        _picker(IMG_A),
        id="no playAddr, no music -> no audio, still a picker",
    ),
    pytest.param(
        _photo_page([IMG_A], play=PLAY),
        False,
        _picker(IMG_A, audio=PLAY, original=False),
        id="playAddr is the track",
    ),
    pytest.param(
        _photo_page([IMG_A], play=PLAY_MP3),
        False,
        _picker(IMG_A, audio=PLAY_MP3, original=False, best="mp3"),
        id="mp3 marker in playAddr -> best_audio mp3",
    ),
    pytest.param(
        _photo_page([IMG_A], music=MUSIC),
        False,
        _picker(IMG_A, audio=MUSIC, best="mp3"),
        id="no playAddr -> music, _original",
    ),
    pytest.param(
        _photo_page([IMG_A], play=PLAY, music=MUSIC),
        True,
        _picker(IMG_A, audio=MUSIC, best="mp3"),
        id="full_audio -> music over playAddr",
    ),
    pytest.param(
        _photo_page([IMG_A], play=PLAY_MP3, music=""),
        True,
        _picker(IMG_A),
        id="full_audio with empty music -> no audio, still a picker",
    ),
    pytest.param(
        _photo_page([IMG_A], music=MUSIC_NO_MARKER),
        False,
        _picker(IMG_A, audio=MUSIC_NO_MARKER),
        id="music without the marker -> no hint",
    ),
]


@pytest.mark.parametrize(("page", "full_audio", "expected"), PHOTO_CASES)
def test_photo_post(
    page: str, full_audio: bool, expected: ExtractResult | ExtractError
) -> None:
    assert _run(_text(page), full_audio=full_audio) == expected


def test_photo_post_url_with_escaped_slashes() -> None:
    page = _found(_item(imagePost=_PHOTO, video={"playAddr": ""}), escape_slashes=True)
    assert _run(_text(page)) == _picker(IMG_A)


def test_photo_post_in_audio_mode_is_still_the_audio_result() -> None:
    # cobalt line 124 comes before the picker: audio mode wins, no items (3e-1).
    page = _photo_page([IMG_A], music=MUSIC)
    assert _run(_text(page), audio=True) == _audio(MUSIC, original=True, best="mp3")


def test_photo_post_never_has_subtitles() -> None:
    page = _photo_page([IMG_A], play=PLAY)
    result = _run(_text(page), subtitle_lang="en")
    assert isinstance(result, ExtractResult)
    assert result.subtitles_url is None
    assert result.metadata == FileMetadata()


def test_photo_post_sets_no_video_hints() -> None:
    result = _run(_text(_photo_page([IMG_A], play=PLAY)))
    assert isinstance(result, ExtractResult)
    assert not result.needs_proxy
    assert not result.is_photo  # is_photo would beat the picker in choose_action


def test_photo_post_keeps_the_cookie_header() -> None:
    # cobalt returns headers: { cookie } with the picker too (line 156): the
    # audio tunnel will need it in Phase 5.
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers=[("set-cookie", "tt_chain_token=abc; Path=/")],
            text=_photo_page([IMG_A], play=PLAY),
        )

    assert _run(answer) == dataclasses.replace(
        _picker(IMG_A, audio=PLAY, original=False),
        headers={"cookie": "tt_chain_token=abc"},
    )


def test_video_post_has_no_items() -> None:
    result = _run(_text(_found(_item())))
    assert isinstance(result, ExtractResult)
    assert result.items == ()

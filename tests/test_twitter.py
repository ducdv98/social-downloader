"""extractors/twitter.py with a fake API.

4a: the guest token. 4b-1: the syndication token. 4b-2: the syndication
request and the media list. 4c: one media item to an ExtractResult.
5b: several media items to a picker result.

cobalt: api/src/processing/services/twitter.js, lines 13-19 (commonHeaders),
39-53 (bestQuality, stripVideoURL), 55-70 (getGuestToken), 72-89
(requestSyndication), 213-214 (no token gives fetch.fail), 232-248 (the fallback
and its fetch.empty), 250-255 (the index, getFileExt), 293-325 (one item) and
326-368 (several items, the picker);
api/src/processing/match.js:83 (`index: patternMatch.index - 1`).
The recorded syndication answers are in test_twitter_recorded.py.
"""

import asyncio
import math
from collections.abc import Callable

import httpx
import pytest

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import (
    ExtractOptions,
    Extractor,
    ExtractResult,
    MediaItem,
)
from social_downloader.extractors.twitter import (
    SYNDICATION_URL,
    TOKEN_URL,
    TwitterExtractor,
    _best_mp4,
    _file_extension,
    _js_to_base36,
    _Media,
    _media_item,
    _media_result,
    _picker_result,
    _select,
    _strip_tag,
    _syndication_token,
    _Variant,
    _VideoInfo,
)
from social_downloader.infra.http import GENERIC_USER_AGENT

# Written out again on purpose instead of importing _BEARER: a typo in the
# module would then fail here instead of being copied into the expectation.
BEARER = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
    "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)

TWEET_ID = "1234567890123456789"

# What the fake server does for one request: answer, or fail at the network level.
type Answer = httpx.Response | type[httpx.TransportError]


class FakeApi:
    """Answers requests in order and records every request it receives.

    One more request than there are answers fails the test, so the number of
    answers is also the exact number of requests a test allows.
    """

    def __init__(self, *answers: Answer) -> None:
        self._answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert self._answers, f"unexpected request: {request.method} {request.url}"
        answer = self._answers.pop(0)
        if isinstance(answer, httpx.Response):
            return answer
        raise answer("simulated", request=request)


def _token(value: str) -> httpx.Response:
    return httpx.Response(200, json={"guest_token": value})


def _get_tokens(api: FakeApi, *force_reloads: bool) -> list[str | None]:
    """Calls _get_guest_token once per argument, all on ONE extractor.

    Each argument is that call's force_reload. One extractor matters: the
    cache lives on the instance, so a new extractor would start empty.
    """

    async def scenario() -> list[str | None]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
            extractor = TwitterExtractor(client)
            return [
                await extractor._get_guest_token(force_reload=force)
                for force in force_reloads
            ]

    return asyncio.run(scenario())


def _extract(api: FakeApi, index: str | None = None) -> ExtractResult | ExtractError:
    params = {"id": TWEET_ID} if index is None else {"id": TWEET_ID, "index": index}

    async def scenario() -> ExtractResult | ExtractError:
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await TwitterExtractor(client).extract(params, options)

    return asyncio.run(scenario())


# --- The protocol ---------------------------------------------------------------


def test_twitter_extractor_satisfies_the_protocol() -> None:
    # Checked by mypy, not at runtime: the annotation fails type-checking if
    # extract's signature drifts from the Extractor Protocol.
    extractor: Extractor = TwitterExtractor(httpx.AsyncClient())
    assert extractor is not None


def test_new_extractor_starts_without_a_token() -> None:
    extractor = TwitterExtractor(httpx.AsyncClient())
    assert extractor._guest_token is None


# --- Guest token: success and the cache (4a) ------------------------------------


def test_fetches_a_token() -> None:
    api = FakeApi(_token("123"))
    assert _get_tokens(api, False) == ["123"]
    assert len(api.requests) == 1


def test_token_request_is_a_post_to_activate_json() -> None:
    api = FakeApi(_token("123"))
    _get_tokens(api, False)
    request = api.requests[0]
    assert request.method == "POST"
    assert str(request.url) == TOKEN_URL
    assert TOKEN_URL == "https://api.x.com/1.1/guest/activate.json"


# (header name, expected value): cobalt's commonHeaders, twitter.js:13-19
COMMON_HEADER_CASES = [
    pytest.param("user-agent", GENERIC_USER_AGENT, id="user-agent"),
    pytest.param("authorization", BEARER, id="authorization"),
    pytest.param("x-twitter-client-language", "en", id="client language"),
    pytest.param("x-twitter-active-user", "yes", id="active user"),
    pytest.param("accept-language", "en", id="accept-language"),
]


@pytest.mark.parametrize(("name", "value"), COMMON_HEADER_CASES)
def test_token_request_sends_common_header(name: str, value: str) -> None:
    api = FakeApi(_token("123"))
    _get_tokens(api, False)
    assert api.requests[0].headers[name] == value


def test_second_call_uses_the_cache() -> None:
    # One answer only: a second request would fail the test.
    api = FakeApi(_token("123"))
    assert _get_tokens(api, False, False) == ["123", "123"]
    assert len(api.requests) == 1


def test_force_reload_fetches_and_replaces_the_cached_token() -> None:
    api = FakeApi(_token("123"), _token("456"))
    # the third call proves "456" replaced "123" in the cache
    assert _get_tokens(api, False, True, False) == ["123", "456", "456"]
    assert len(api.requests) == 2


def test_force_reload_on_an_empty_cache_fetches() -> None:
    api = FakeApi(_token("123"))
    assert _get_tokens(api, True) == ["123"]


def test_each_extractor_has_its_own_cache() -> None:
    # The cache is an instance attribute, not a module global: a second
    # extractor (another app startup, or another test) starts empty.
    api = FakeApi(_token("123"), _token("456"))

    async def scenario() -> list[str | None]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
            first = await TwitterExtractor(client)._get_guest_token()
            second = await TwitterExtractor(client)._get_guest_token()
            return [first, second]

    assert asyncio.run(scenario()) == ["123", "456"]
    assert len(api.requests) == 2


# --- Guest token: failures (4a) -------------------------------------------------
#
# Each case is a function, so every test gets a fresh httpx.Response: a response
# object is consumed when the client reads it and must not be shared.

FAILURE_CASES = [
    # cobalt: `r.status === 200 && r.json()`, so any other status is a failure,
    # even with a valid body
    pytest.param(lambda: httpx.Response(403, json={"guest_token": "1"}), id="403"),
    pytest.param(lambda: httpx.Response(429, json={"guest_token": "1"}), id="429"),
    pytest.param(lambda: httpx.Response(500), id="500 no body"),
    pytest.param(lambda: httpx.Response(201, json={"guest_token": "1"}), id="201"),
    # cobalt: `.catch(() => {})` swallows network errors and bad JSON
    pytest.param(lambda: httpx.ConnectError, id="connect error"),
    pytest.param(lambda: httpx.ReadTimeout, id="read timeout"),
    pytest.param(lambda: httpx.Response(200, text="not json"), id="invalid json"),
    pytest.param(lambda: httpx.Response(200, text=""), id="empty body"),
    pytest.param(lambda: httpx.Response(200, json=[]), id="json list"),
    # cobalt: `if (tokenResponse?.guest_token)`, so missing or empty is a failure
    pytest.param(lambda: httpx.Response(200, json={}), id="missing field"),
    pytest.param(lambda: _token(""), id="empty token"),
    pytest.param(
        lambda: httpx.Response(200, json={"guest_token": None}), id="null token"
    ),
]


@pytest.mark.parametrize("failure", FAILURE_CASES)
def test_failure_gives_none(failure: Callable[[], Answer]) -> None:
    assert _get_tokens(FakeApi(failure()), False) == [None]


@pytest.mark.parametrize("failure", FAILURE_CASES)
def test_failure_is_not_cached(failure: Callable[[], Answer]) -> None:
    # The second call must send a new request instead of remembering the failure.
    api = FakeApi(failure(), _token("123"))
    assert _get_tokens(api, False, False) == [None, "123"]
    assert len(api.requests) == 2


@pytest.mark.parametrize("failure", FAILURE_CASES)
def test_failed_reload_keeps_the_old_token(failure: Callable[[], Answer]) -> None:
    # cobalt only assigns _cachedToken on success, so a failed forced reload
    # leaves the old token in place, and the next normal call uses it.
    api = FakeApi(_token("123"), failure())
    assert _get_tokens(api, False, True, False) == ["123", None, "123"]
    assert len(api.requests) == 2


# --- extract (4a) ---------------------------------------------------------------


@pytest.mark.parametrize("failure", FAILURE_CASES)
def test_extract_without_a_token_gives_fetch_fail(
    failure: Callable[[], Answer],
) -> None:
    # cobalt twitter.js:213-214: `if (!guestToken) return { error: "fetch.fail" }`
    assert _extract(FakeApi(failure())) == ExtractError(ErrorCode.FETCH_FAIL)


# The "no token" test above has one answer only, so it also proves that no
# syndication request is sent without a guest token (cobalt line 214 returns
# first). The extract tests with a token are in the 4b-2 section below.


# --- Syndication token (4b-1) ---------------------------------------------------
#
# Every expected value below was produced by node (V8), the engine cobalt runs on:
#   node -e 'console.log((x).toString(36))'
#   node -e 'console.log(((Number(id) / 1e15) * Math.PI).toString(36))'

# (value, what JavaScript's value.toString(36) gives)
BASE36_CASES = [
    pytest.param(0.0, "0", id="zero still has one digit"),
    pytest.param(35.0, "z", id="largest single digit"),
    pytest.param(36.0, "10", id="two digits"),
    pytest.param(1295.0, "zz", id="36**2 - 1"),
    pytest.param(0.5, "0.i", id="half: one fraction digit, then stop"),
    pytest.param(1.5, "1.i", id="integer and fraction"),
    pytest.param(0.25, "0.9", id="quarter"),
]


@pytest.mark.parametrize(("value", "expected"), BASE36_CASES)
def test_js_to_base36(value: float, expected: str) -> None:
    assert _js_to_base36(value) == expected


# (tweet id, JavaScript's toString(36) of the computed value, the final token)
TOKEN_CASES = [
    pytest.param(
        "1697304622749086011", "444.8mp0m2au", "4448mpm2au", id="recorded video"
    ),
    pytest.param(
        "1869017025055793405", "4j3.oufvytyd", "4j3oufvytyd", id="recorded retweet"
    ),
    pytest.param(
        "20", "0.000000006dq1a2xwd93", "6dq1a2xwd93", id="leading zeros removed"
    ),
    pytest.param(
        "1980241222855773942", "4st.407seq0k", "4st47seqk", id="inner zeros removed"
    ),
    # without the rounding step the digits would end "...a8ev"
    pytest.param("8742514861359412281", "l6x.f4x3a8f", "l6xf4x3a8f", id="round up"),
    # without the rounding step: "...56loz". After "o" the rest is 0.99, so "o"
    # rounds up to "p" and the loop stops: the noise digit "z" is never written.
    pytest.param(
        "570576685538020778", "1ds.ipaw56lp", "1dsipaw56lp", id="round up, stop early"
    ),
    # without the rounding step the last digit would be "m"
    pytest.param(
        "1", "0.000000000bhi2ay3f28n", "bhi2ay3f28n", id="round up the last digit"
    ),
    pytest.param("0", "0", "", id="everything removed"),
]


@pytest.mark.parametrize(("tweet_id", "base36", "token"), TOKEN_CASES)
def test_js_to_base36_on_token_values(tweet_id: str, base36: str, token: str) -> None:
    # The same value cobalt computes: (Number(id) / 1e15) * Math.PI
    assert _js_to_base36(int(tweet_id) / 1e15 * math.pi) == base36


@pytest.mark.parametrize(("tweet_id", "base36", "token"), TOKEN_CASES)
def test_syndication_token(tweet_id: str, base36: str, token: str) -> None:
    assert _syndication_token(tweet_id) == token


def test_syndication_token_has_no_zero_or_dot() -> None:
    # JS /(0+|\.)/g removes every zero and every dot, wherever they are.
    for tweet_id in ("1980241222855773942", "20", "9487653"):
        token = _syndication_token(tweet_id)
        assert "0" not in token
        assert "." not in token


# --- Syndication request and media list (4b-2) ----------------------------------

VIDEO_MEDIA = {
    "type": "video",
    "media_url_https": "https://pbs.twimg.com/amplify_video_thumb/1/img/a.jpg",
    "video_info": {
        "variants": [
            {"content_type": "application/x-mpegURL", "url": "https://v/pl.m3u8"},
            {"bitrate": 832000, "content_type": "video/mp4", "url": "https://v/a.mp4"},
        ]
    },
}


def _media_details(*media: object) -> httpx.Response:
    return httpx.Response(200, json={"mediaDetails": list(media)})


def _syndication(api: FakeApi) -> list[_Media] | None:
    async def scenario() -> list[_Media] | None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as client:
            return await TwitterExtractor(client)._syndication_media(TWEET_ID)

    return asyncio.run(scenario())


def test_syndication_request_is_a_get_to_tweet_result() -> None:
    api = FakeApi(_media_details())
    _syndication(api)
    request = api.requests[0]
    assert request.method == "GET"
    assert request.url.copy_with(query=None) == httpx.URL(SYNDICATION_URL)
    assert SYNDICATION_URL == "https://cdn.syndication.twimg.com/tweet-result"


def test_syndication_request_sends_id_and_token() -> None:
    api = FakeApi(_media_details())
    _syndication(api)
    params = api.requests[0].url.params
    assert params["id"] == TWEET_ID
    assert params["token"] == _syndication_token(TWEET_ID)
    assert set(params) == {"id", "token"}


def test_syndication_request_sends_only_the_user_agent() -> None:
    # cobalt twitter.js:82-84. The bearer and guest tokens are for api.x.com
    # and must not be sent to the CDN.
    api = FakeApi(_media_details())
    _syndication(api)
    headers = api.requests[0].headers
    assert headers["user-agent"] == GENERIC_USER_AGENT
    assert "authorization" not in headers
    assert "x-guest-token" not in headers
    assert "cookie" not in headers


def test_syndication_returns_the_media() -> None:
    media = _syndication(FakeApi(_media_details(VIDEO_MEDIA, {"type": "photo"})))
    assert media is not None
    assert [m.type for m in media] == ["video", "photo"]

    video = media[0]
    assert video.media_url_https == VIDEO_MEDIA["media_url_https"]
    assert video.video_info is not None
    assert [v.content_type for v in video.video_info.variants] == [
        "application/x-mpegURL",
        "video/mp4",
    ]
    assert [v.url for v in video.video_info.variants] == [
        "https://v/pl.m3u8",
        "https://v/a.mp4",
    ]
    # the HLS variant has no "bitrate" key
    assert [v.bitrate for v in video.video_info.variants] == [None, 832000]


def test_syndication_photo_defaults() -> None:
    # A photo has no video_info; a missing media_url_https becomes "".
    media = _syndication(FakeApi(_media_details({"type": "photo"})))
    assert media is not None
    assert media[0].video_info is None
    assert media[0].media_url_https == ""


def test_syndication_variant_defaults() -> None:
    media = _syndication(
        FakeApi(_media_details({"type": "video", "video_info": {"variants": [{}]}}))
    )
    assert media is not None
    assert media[0].video_info is not None
    variant = media[0].video_info.variants[0]
    assert (variant.content_type, variant.url, variant.bitrate) == ("", "", None)


def test_syndication_video_info_without_variants() -> None:
    media = _syndication(FakeApi(_media_details({"type": "video", "video_info": {}})))
    assert media is not None
    assert media[0].video_info is not None
    assert media[0].video_info.variants == []


@pytest.mark.parametrize("media_type", ["photo", "video", "animated_gif"])
def test_syndication_accepts_each_media_type(media_type: str) -> None:
    media = _syndication(FakeApi(_media_details({"type": media_type})))
    assert media is not None
    assert media[0].type == media_type


def test_syndication_empty_list_is_kept() -> None:
    # [] is "present but empty", not None: GraphQL's `mediaDetails ?? media`
    # (cobalt line 243) will need the difference later. extract treats both
    # as fetch.empty.
    assert _syndication(FakeApi(_media_details())) == []


def test_syndication_status_is_not_checked() -> None:
    # cobalt calls .json() whatever the status is.
    api = FakeApi(httpx.Response(500, json={"mediaDetails": [{"type": "photo"}]}))
    media = _syndication(api)
    assert media is not None
    assert [m.type for m in media] == ["photo"]


SYNDICATION_NONE_CASES = [
    pytest.param(lambda: httpx.ConnectError, id="connect error"),
    pytest.param(lambda: httpx.ReadTimeout, id="read timeout"),
    pytest.param(
        lambda: httpx.Response(404, text="<!DOCTYPE html><html></html>"),
        id="404 html page",
    ),
    pytest.param(lambda: httpx.Response(200, text=""), id="empty body"),
    pytest.param(lambda: httpx.Response(200, json={}), id="no mediaDetails"),
    pytest.param(
        lambda: httpx.Response(200, json={"mediaDetails": None}), id="null mediaDetails"
    ),
    pytest.param(
        lambda: httpx.Response(200, json={"card": {"name": "poll2choice_text_only"}}),
        id="card only (cards come later)",
    ),
    # deviation: cobalt treats any other type as a video and crashes later
    pytest.param(lambda: _media_details({"type": "audio"}), id="unknown type"),
    pytest.param(lambda: _media_details({"url": "https://x"}), id="missing type"),
    pytest.param(lambda: httpx.Response(200, json=[]), id="json list"),
]


@pytest.mark.parametrize("answer", SYNDICATION_NONE_CASES)
def test_syndication_failure_gives_none(answer: Callable[[], Answer]) -> None:
    assert _syndication(FakeApi(answer())) is None


# --- extract with syndication (4b-2) --------------------------------------------


def test_extract_asks_syndication_after_the_guest_token() -> None:
    api = FakeApi(_token("123"), _media_details())
    _extract(api)
    assert [r.url.host for r in api.requests] == [
        "api.x.com",
        "cdn.syndication.twimg.com",
    ]
    assert api.requests[1].url.params["id"] == TWEET_ID


EMPTY_EXTRACT_CASES = [
    pytest.param(lambda: _media_details(), id="empty list"),
    pytest.param(lambda: httpx.Response(200, json={}), id="no mediaDetails"),
    pytest.param(lambda: httpx.Response(404, text="<html></html>"), id="404 html"),
    pytest.param(lambda: httpx.ConnectError, id="network error"),
]


@pytest.mark.parametrize("answer", EMPTY_EXTRACT_CASES)
def test_extract_without_media_gives_fetch_empty(answer: Callable[[], Answer]) -> None:
    # cobalt line 246-247: `return { error: media?.error || "fetch.empty" }`
    api = FakeApi(_token("123"), answer())
    assert _extract(api) == ExtractError(ErrorCode.FETCH_EMPTY)
    assert len(api.requests) == 2


# The extract tests with media found are in the 4c section below.


# --- 4c: _select (the /video/<n> or /photo/<n> index) ---------------------------
#
# cobalt: `index: patternMatch.index - 1` (match.js:83), then
# `if (index >= 0 && index < media?.length) media = [media[index]]`.
# JS coerces the string: undefined - 1 and "abc" - 1 are NaN, and NaN >= 0 is
# false, so every item is kept (open question 3).


def _four() -> list[_Media]:
    # Four items told apart by their thumbnail URL.
    return [
        _Media(type="video", media_url_https="https://m/1.jpg"),
        _Media(type="photo", media_url_https="https://m/2.jpg"),
        _Media(type="animated_gif", media_url_https="https://m/3.jpg"),
        _Media(type="photo", media_url_https="https://m/4.jpg"),
    ]


ALL = [1, 2, 3, 4]

# (params, which items are kept, numbered from 1)
SELECT_CASES = [
    pytest.param({"id": "1"}, ALL, id="no index keeps all"),
    pytest.param({"id": "1", "index": "1"}, [1], id="1 is the first item"),
    pytest.param({"id": "1", "index": "3"}, [3], id="3 is the third item"),
    pytest.param({"id": "1", "index": "4"}, [4], id="the last item"),
    pytest.param({"id": "1", "index": "01"}, [1], id="leading zero, as JS"),
    pytest.param({"id": "1", "index": "0"}, ALL, id="0 keeps all (JS: -1)"),
    pytest.param({"id": "1", "index": "5"}, ALL, id="out of range keeps all"),
    pytest.param({"id": "1", "index": "abc"}, ALL, id="not a number (JS: NaN)"),
    pytest.param({"id": "1", "index": ""}, ALL, id="empty"),
    pytest.param({"id": "1", "index": "-1"}, ALL, id="negative"),
    # Python's int("١") is 1, JS's "١" - 1 is NaN: only ASCII digits count
    pytest.param({"id": "1", "index": "١"}, ALL, id="arabic-indic digit"),
    # deviation: JS turns "2.0" into 2 and picks the second item
    pytest.param({"id": "1", "index": "2.0"}, ALL, id="decimal (deviation)"),
]


@pytest.mark.parametrize(("params", "kept"), SELECT_CASES)
def test_select(params: dict[str, str], kept: list[int]) -> None:
    media = _four()
    assert _select(media, params) == [media[n - 1] for n in kept]


def test_select_on_one_item() -> None:
    media = [_Media(type="video")]
    assert _select(media, {"id": "1", "index": "1"}) == media
    assert _select(media, {"id": "1", "index": "2"}) == media


def test_select_on_an_empty_list() -> None:
    assert _select([], {"id": "1", "index": "1"}) == []


def test_select_does_not_change_its_input() -> None:
    media = _four()
    _select(media, {"id": "1", "index": "2"})
    assert len(media) == 4


# --- 4c: _strip_tag (cobalt stripVideoURL, twitter.js:47-53) ---------------------

STRIP_TAG_CASES = [
    pytest.param("https://v/a.mp4?tag=14", "https://v/a.mp4", id="only tag: no ?"),
    pytest.param(
        "https://v/pl.m3u8?tag=14&v=ae7", "https://v/pl.m3u8?v=ae7", id="keeps others"
    ),
    pytest.param(
        "https://v/a.mp4?v=1&tag=12&x=2", "https://v/a.mp4?v=1&x=2", id="tag between"
    ),
    pytest.param("https://v/a.mp4?tag=1&tag=2", "https://v/a.mp4", id="every tag"),
    pytest.param("https://v/a.mp4", "https://v/a.mp4", id="no query"),
    pytest.param("https://v/a.mp4?x=", "https://v/a.mp4?x=", id="blank value kept"),
    pytest.param(
        "https://video.twimg.com/amplify_video/1697304568550330368/vid/720x720/"
        "KyQlZA9zaf0kqY9Z.mp4?tag=14",
        "https://video.twimg.com/amplify_video/1697304568550330368/vid/720x720/"
        "KyQlZA9zaf0kqY9Z.mp4",
        id="real url",
    ),
]


@pytest.mark.parametrize(("url", "expected"), STRIP_TAG_CASES)
def test_strip_tag(url: str, expected: str) -> None:
    assert _strip_tag(url) == expected


# --- 4c: _best_mp4 (cobalt bestQuality, twitter.js:39-45) -----------------------


def _mp4(bitrate: int | None, url: str) -> _Variant:
    return _Variant(content_type="video/mp4", bitrate=bitrate, url=url)


HLS = _Variant(content_type="application/x-mpegURL", url="https://v/pl.m3u8")

# (variants, the URL that wins, or None)
BEST_MP4_CASES = [
    pytest.param(
        [
            _mp4(432000, "https://v/a"),
            _mp4(1280000, "https://v/c"),
            _mp4(832000, "https://v/b"),
        ],
        "https://v/c",
        id="highest bitrate, wherever it is",
    ),
    pytest.param([HLS, _mp4(100, "https://v/a")], "https://v/a", id="hls ignored"),
    pytest.param(
        [
            _Variant(content_type="video/webm", bitrate=9999, url="https://v/w"),
            _mp4(1, "https://v/a"),
        ],
        "https://v/a",
        id="only video/mp4 counts",
    ),
    # cobalt: `a > b ? a : b` keeps b on a tie; Python's max() keeps the first
    pytest.param(
        [_mp4(500, "https://v/first"), _mp4(500, "https://v/second")],
        "https://v/second",
        id="a tie goes to the later one",
    ),
    pytest.param([_mp4(0, "https://v/gif")], "https://v/gif", id="gif bitrate 0"),
    pytest.param(
        [_mp4(None, "https://v/a"), _mp4(1, "https://v/b")],
        "https://v/b",
        id="missing bitrate counts as 0",
    ),
    pytest.param([_mp4(1, "https://v/a?tag=14")], "https://v/a", id="tag stripped"),
    pytest.param([], None, id="no variants"),
    pytest.param([HLS], None, id="hls only"),
    pytest.param([_mp4(1, "")], None, id="empty url"),
]


@pytest.mark.parametrize(("variants", "expected"), BEST_MP4_CASES)
def test_best_mp4(variants: list[_Variant], expected: str | None) -> None:
    assert _best_mp4(variants) == expected


# --- 4c: _file_extension (cobalt getFileExt, twitter.js:255) --------------------
#
# JS: new URL(url).pathname.split(".", 2)[1]. JS's limit keeps the first 2
# pieces; Python's maxsplit counts splits, but index [1] is the same for both.

FILE_EXTENSION_CASES = [
    pytest.param("https://pbs.twimg.com/media/GTOWEiZX0AAdHTf.jpg", "jpg", id="jpg"),
    pytest.param("https://pbs.twimg.com/media/a.png", "png", id="png"),
    pytest.param("https://pbs.twimg.com/media/a.jpg?name=small", "jpg", id="query"),
    pytest.param("https://x/a.tar.gz", "tar", id="first dot wins, as JS"),
    # the same quirk as cobalt: the first dot in the whole path, not the file
    pytest.param("https://x/v1.2/a.jpg", "2/a", id="dot in a directory, as JS"),
    pytest.param("https://pbs.twimg.com/media/abc", None, id="no dot"),
    pytest.param("https://x/a.", None, id="nothing after the dot"),
    pytest.param("", None, id="empty url"),
]


@pytest.mark.parametrize(("url", "expected"), FILE_EXTENSION_CASES)
def test_file_extension(url: str, expected: str | None) -> None:
    assert _file_extension(url) == expected


# --- 4c: _media_result (cobalt twitter.js:293-325) ------------------------------

PHOTO_URL = "https://pbs.twimg.com/media/GTOWEiZX0AAdHTf.jpg"


def _video(media_type: str = "video") -> _Media:
    return _Media.model_validate(
        {
            "type": media_type,
            "media_url_https": "https://pbs.twimg.com/thumb.jpg",
            "video_info": {
                "variants": [
                    {"content_type": "application/x-mpegURL", "url": "https://v/pl"},
                    {"content_type": "video/mp4", "bitrate": 1, "url": "https://v/lo"},
                    {
                        "content_type": "video/mp4",
                        "bitrate": 2,
                        "url": "https://v/hi?tag=1",
                    },
                ]
            },
        }
    )


def test_media_result_photo() -> None:
    item = _Media(type="photo", media_url_https=PHOTO_URL)
    assert _media_result(TWEET_ID, item) == ExtractResult(
        url=f"{PHOTO_URL}?name=4096x4096",
        filename=f"twitter_{TWEET_ID}.jpg",
        audio_filename=f"twitter_{TWEET_ID}_audio",
        is_photo=True,
    )


def test_media_result_photo_keeps_its_extension() -> None:
    item = _Media(type="photo", media_url_https="https://pbs.twimg.com/media/a.png")
    result = _media_result(TWEET_ID, item)
    assert isinstance(result, ExtractResult)
    assert result.filename == f"twitter_{TWEET_ID}.png"


def test_media_result_video() -> None:
    # No needs_proxy: cobalt's decider redirects a twitter video unless it
    # needs a remux (match-action.js:158-163).
    assert _media_result(TWEET_ID, _video()) == ExtractResult(
        url="https://v/hi",
        filename=f"twitter_{TWEET_ID}.mp4",
        audio_filename=f"twitter_{TWEET_ID}_audio",
    )


def test_media_result_gif() -> None:
    # Still .mp4: renaming to .gif belongs to the decider and the filename
    # builder (match-action.js:59-61), not to the extractor.
    assert _media_result(TWEET_ID, _video("animated_gif")) == ExtractResult(
        url="https://v/hi",
        filename=f"twitter_{TWEET_ID}.mp4",
        audio_filename=f"twitter_{TWEET_ID}_audio",
        is_gif=True,
    )


def test_media_result_sets_no_delivery_hints() -> None:
    for item in (_video(), _video("animated_gif")):
        result = _media_result(TWEET_ID, item)
        assert isinstance(result, ExtractResult)
        assert not result.needs_proxy
        assert not result.needs_remux
        assert result.headers == {}


# deviations: cobalt crashes into fetch.critical on each of these
MEDIA_RESULT_EMPTY_CASES = [
    pytest.param(_Media(type="photo"), id="photo without url"),
    pytest.param(
        _Media(type="photo", media_url_https="https://pbs.twimg.com/media/abc"),
        id="photo without extension",
    ),
    pytest.param(_Media(type="video"), id="video without video_info"),
    pytest.param(
        _Media(type="video", video_info=_VideoInfo(variants=[HLS])),
        id="video with hls only",
    ),
    pytest.param(_Media(type="animated_gif"), id="gif without video_info"),
]


@pytest.mark.parametrize("item", MEDIA_RESULT_EMPTY_CASES)
def test_media_result_without_usable_url_gives_fetch_empty(item: _Media) -> None:
    assert _media_result(TWEET_ID, item) == ExtractError(ErrorCode.FETCH_EMPTY)


# --- 4c: extract ----------------------------------------------------------------


def test_extract_one_video() -> None:
    api = FakeApi(_token("123"), _media_details(VIDEO_MEDIA))
    assert _extract(api) == ExtractResult(
        url="https://v/a.mp4",
        filename=f"twitter_{TWEET_ID}.mp4",
        audio_filename=f"twitter_{TWEET_ID}_audio",
    )


def test_extract_one_photo() -> None:
    api = FakeApi(
        _token("123"), _media_details({"type": "photo", "media_url_https": PHOTO_URL})
    )
    result = _extract(api)
    assert isinstance(result, ExtractResult)
    assert result.is_photo
    assert result.url == f"{PHOTO_URL}?name=4096x4096"


def test_extract_several_items_gives_a_picker() -> None:
    api = FakeApi(
        _token("123"),
        _media_details(VIDEO_MEDIA, {"type": "photo", "media_url_https": PHOTO_URL}),
    )
    assert _extract(api) == ExtractResult(
        url="",
        filename=f"twitter_{TWEET_ID}",
        audio_filename=f"twitter_{TWEET_ID}_audio",
        items=(
            MediaItem(
                type="video",
                url="https://v/a.mp4",
                thumb="https://pbs.twimg.com/amplify_video_thumb/1/img/a.jpg",
            ),
            MediaItem(type="photo", url=f"{PHOTO_URL}?name=4096x4096"),
        ),
    )


def test_extract_index_picks_one_of_several() -> None:
    api = FakeApi(
        _token("123"),
        _media_details(VIDEO_MEDIA, {"type": "photo", "media_url_https": PHOTO_URL}),
    )
    result = _extract(api, index="2")
    assert isinstance(result, ExtractResult)
    assert result.is_photo
    assert result.filename == f"twitter_{TWEET_ID}.jpg"


def test_extract_out_of_range_index_on_several_gives_a_picker() -> None:
    # twitter.js:250-252: an index out of range keeps every item.
    api = FakeApi(_token("123"), _media_details(VIDEO_MEDIA, VIDEO_MEDIA))
    result = _extract(api, index="9")
    assert isinstance(result, ExtractResult)
    assert len(result.items) == 2


def test_extract_index_on_one_item_is_ignored() -> None:
    api = FakeApi(_token("123"), _media_details(VIDEO_MEDIA))
    result = _extract(api, index="5")
    assert isinstance(result, ExtractResult)
    assert result.url == "https://v/a.mp4"


def test_extract_unusable_item_gives_fetch_empty() -> None:
    api = FakeApi(_token("123"), _media_details({"type": "video"}))
    assert _extract(api) == ExtractError(ErrorCode.FETCH_EMPTY)


# --- 5b: _media_item (one entry of cobalt's picker, twitter.js:330-366) ----------
#
# The extractor reports what the post holds; the decider applies convertGif
# (5a, _picker_entry). Two differences from the single-item path (_media_result):
#   - a photo needs no file extension: cobalt only uses it for the thumbnail's
#     tunnel filename (twitter.js:328); ours is made in the decider (domain/action.py);
#   - nothing is marked is_photo or is_gif: the item's type says it.

# (source item, expected MediaItem)
MEDIA_ITEM_CASES = [
    pytest.param(
        _Media(type="photo", media_url_https=PHOTO_URL),
        MediaItem(type="photo", url=f"{PHOTO_URL}?name=4096x4096"),
        id="photo -> the 4096x4096 size",
    ),
    pytest.param(
        _Media(type="photo", media_url_https="https://pbs.twimg.com/media/abc"),
        MediaItem(type="photo", url="https://pbs.twimg.com/media/abc?name=4096x4096"),
        id="photo without extension still works",
    ),
    pytest.param(
        _video(),
        MediaItem(
            type="video", url="https://v/hi", thumb="https://pbs.twimg.com/thumb.jpg"
        ),
        id="video -> best mp4, tag stripped",
    ),
    pytest.param(
        _video("animated_gif"),
        MediaItem(
            type="gif", url="https://v/hi", thumb="https://pbs.twimg.com/thumb.jpg"
        ),
        id="animated_gif -> gif, best mp4",
    ),
]


@pytest.mark.parametrize(("item", "expected"), MEDIA_ITEM_CASES)
def test_media_item(item: _Media, expected: MediaItem) -> None:
    assert _media_item(item) == expected


# cobalt's bestQuality runs `reduce` on an empty array and crashes the whole
# request into fetch.critical (open question 27); we return None and the
# caller answers fetch.empty.
MEDIA_ITEM_NONE_CASES = [
    pytest.param(_Media(type="video"), id="video without video_info"),
    pytest.param(
        _Media(type="video", video_info=_VideoInfo(variants=[HLS])),
        id="video with hls only",
    ),
    pytest.param(_Media(type="animated_gif"), id="gif without video_info"),
    pytest.param(
        _Media(type="video", video_info=_VideoInfo(variants=[_mp4(1, "")])),
        id="video with an empty mp4 url",
    ),
]


@pytest.mark.parametrize("item", MEDIA_ITEM_NONE_CASES)
def test_media_item_without_mp4_gives_none(item: _Media) -> None:
    assert _media_item(item) is None


# --- 5b: _picker_result ---------------------------------------------------------
#
# A picker has no single file, so url, filename and audio_filename are "" for
# now (open question 30): the decider returns "picker" before it reads url, and
# the resolver never reads filename for a picker.


def test_picker_result_keeps_the_order() -> None:
    media = [
        _video(),
        _Media(type="photo", media_url_https=PHOTO_URL),
        _video("animated_gif"),
    ]
    assert _picker_result("123", media) == ExtractResult(
        url="",
        filename="twitter_123",
        audio_filename="twitter_123_audio",
        items=(
            MediaItem(
                type="video",
                url="https://v/hi",
                thumb="https://pbs.twimg.com/thumb.jpg",
            ),
            MediaItem(type="photo", url=f"{PHOTO_URL}?name=4096x4096"),
            MediaItem(
                type="gif", url="https://v/hi", thumb="https://pbs.twimg.com/thumb.jpg"
            ),
        ),
    )


def test_picker_result_sets_no_single_item_flags() -> None:
    # The decider must reach "picker" from items alone; is_photo would win over it.
    result = _picker_result(
        "123", [_Media(type="photo", media_url_https=PHOTO_URL)] * 2
    )
    assert isinstance(result, ExtractResult)
    assert not result.is_photo
    assert not result.is_gif
    assert not result.needs_proxy
    assert result.headers == {}


@pytest.mark.parametrize(
    "position", [pytest.param(0, id="first"), pytest.param(2, id="last")]
)
def test_picker_result_one_unusable_item_gives_fetch_empty(position: int) -> None:
    media = [_video(), _Media(type="photo", media_url_https=PHOTO_URL), _video()]
    media[position] = _Media(type="video")  # no video_info, so no mp4
    assert _picker_result("123", media) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_picker_result_does_not_change_its_input() -> None:
    media = [_video(), _Media(type="photo", media_url_https=PHOTO_URL)]
    before = list(media)
    _picker_result("123", media)
    assert media == before


def test_extract_picker_with_an_unusable_item_gives_fetch_empty() -> None:
    api = FakeApi(_token("123"), _media_details(VIDEO_MEDIA, {"type": "video"}))
    assert _extract(api) == ExtractError(ErrorCode.FETCH_EMPTY)


def test_extract_picker_with_photos_without_extension() -> None:
    # One photo without an extension fails (4c); two of them are a picker.
    bare = {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/abc"}
    api = FakeApi(_token("123"), _media_details(bare, bare))
    result = _extract(api)
    assert isinstance(result, ExtractResult)
    assert [item.type for item in result.items] == ["photo", "photo"]

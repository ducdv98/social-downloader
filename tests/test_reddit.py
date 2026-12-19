import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from support import options

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.reddit import (
    COMMENTS_URL,
    OAUTH_COMMENTS_URL,
    SHARE_URL,
    SHORT_URL,
    TOKEN_URL,
    RedditExtractor,
)
from social_downloader.infra.cookies import CookieStore
from social_downloader.infra.http import create_http_client

FALLBACK = "https://v.redd.it/abc123/DASH_720.mp4?source=fallback"
VIDEO = "https://v.redd.it/abc123/DASH_720.mp4"
AUDIO = "https://v.redd.it/abc123/DASH_audio.mp4"
AUDIO_128 = "https://v.redd.it/abc123/DASH_AUDIO_128.mp4"
CREDENTIALS = "client_id=cid; client_secret=sec; refresh_token=rt"


def _post(**overrides: Any) -> list[Any]:
    data: dict[str, Any] = {
        "url": "https://reddit.com/r/x/comments/p1/t/",
        "secure_media": {"reddit_video": {"fallback_url": FALLBACK, "duration": 30}},
    }
    data.update(overrides)
    return [{"data": {"children": [{"data": data}]}}, {}]


def _run(
    params: dict[str, str],
    store: CookieStore | None = None,
    **option_overrides: object,
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            extractor = RedditExtractor(client, store or CookieStore())
            result: ExtractResult | ExtractError = await extractor.extract(
                params, options(**option_overrides)
            )
            return result

    return asyncio.run(scenario())


PARAMS = {"sub": "Funny", "id": "p1"}


def test_video_with_audio_is_a_merge_pair() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        result = _run(PARAMS)
    assert result == ExtractResult(
        url=VIDEO,
        audio_url=AUDIO,
        filename="reddit_funny_p1.mp4",
        audio_filename="reddit_funny_p1_audio",
    )


def test_variable_audio_quality_falls_back_to_audio_128() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(403))
        router.head(AUDIO_128).mock(return_value=httpx.Response(200))
        result = _run(PARAMS)
    assert isinstance(result, ExtractResult)
    assert result.audio_url == AUDIO_128


def test_video_without_audio_is_a_plain_video() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(404))
        router.head(AUDIO_128).mock(side_effect=httpx.ConnectError("x"))
        result = _run(PARAMS)
        silent_audio_request = _run(PARAMS, is_audio_only=True)
    assert isinstance(result, ExtractResult)
    assert result.url == VIDEO
    assert result.audio_url is None
    assert silent_audio_request == ExtractError(ErrorCode.AUDIO_NOT_SUPPORTED)


def test_gif_is_a_plain_redirect_result() -> None:
    post = _post(url="https://i.redd.it/x.gif", secure_media=None)
    with respx.mock(assert_all_called=True) as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=post)
        )
        result = _run({"id": "p1"})
    assert result == ExtractResult(
        url="https://i.redd.it/x.gif", filename="reddit_p1.gif", audio_filename=""
    )


def test_user_posts_are_named_after_the_user() -> None:
    with respx.mock() as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        result = _run({"user": "Bob", "id": "p1"})
    assert isinstance(result, ExtractResult)
    assert result.filename == "reddit_bob_p1.mp4"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param({"message": "Forbidden"}, ErrorCode.FETCH_FAIL, id="not a list"),
        pytest.param(
            _post(secure_media=None, url="https://i.redd.it/x.jpg"),
            ErrorCode.FETCH_EMPTY,
            id="image or text post",
        ),
        pytest.param([], ErrorCode.FETCH_EMPTY, id="deleted post"),
        pytest.param(
            _post(
                secure_media={
                    "reddit_video": {"fallback_url": FALLBACK, "duration": 99}
                }
            ),
            ErrorCode.CONTENT_TOO_LONG,
            id="too long",
        ),
    ],
)
def test_errors(body: object, expected: ErrorCode) -> None:
    with respx.mock() as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=body)
        )
        result = _run(PARAMS, duration_limit=60)
    assert result == ExtractError(expected)


def test_network_failure_is_fetch_fail() -> None:
    with respx.mock() as router:
        router.get(COMMENTS_URL.format(id="p1")).mock(
            side_effect=httpx.ConnectError("x")
        )
        assert _run(PARAMS) == ExtractError(ErrorCode.FETCH_FAIL)


def test_short_video_link_is_resolved() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_URL.format(short_id="abc")).mock(
            return_value=httpx.Response(
                301, headers={"location": "https://www.reddit.com/r/x/comments/p9/t/"}
            )
        )
        router.get(COMMENTS_URL.format(id="p9")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        result = _run({"shortId": "abc"})
    assert isinstance(result, ExtractResult)
    assert result.filename == "reddit_x_p9.mp4"


def test_share_link_is_resolved() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHARE_URL.format(sub="x", share_id="s1")).mock(
            return_value=httpx.Response(
                301, headers={"location": "https://www.reddit.com/r/x/comments/p9/t/"}
            )
        )
        router.get(COMMENTS_URL.format(id="p9")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        result = _run({"sub": "x", "shareId": "s1"})
    assert isinstance(result, ExtractResult)


def test_unresolvable_short_link_is_a_short_link_error() -> None:
    with respx.mock() as router:
        router.get(SHORT_URL.format(short_id="abc")).mock(
            return_value=httpx.Response(404)
        )
        assert _run({"shortId": "abc"}) == ExtractError(ErrorCode.FETCH_SHORT_LINK)


# --- OAuth token from the cookie file ---


def _store(tmp_path: Path, cookie: str = CREDENTIALS) -> tuple[CookieStore, Path]:
    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"reddit": [cookie]}))
    return CookieStore.load(path), path


def _token_answer(expires_in: int = 3600, **extra: str) -> httpx.Response:
    return httpx.Response(
        200, json={"access_token": "tok", "expires_in": expires_in, **extra}
    )


def test_token_is_fetched_cached_and_used_on_the_oauth_host(tmp_path: Path) -> None:
    store, path = _store(tmp_path)
    with respx.mock(assert_all_called=True) as router:
        token = router.post(TOKEN_URL).mock(return_value=_token_answer())
        posts = router.get(OAUTH_COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        assert isinstance(_run(PARAMS, store), ExtractResult)
        assert isinstance(_run(PARAMS, store), ExtractResult)  # reuses the token
    assert token.call_count == 1
    request = token.calls[0].request
    assert request.headers["authorization"] == "Basic Y2lkOnNlYw=="  # cid:sec
    assert request.content == b"grant_type=refresh_token&refresh_token=rt"
    assert posts.calls[0].request.headers["authorization"] == "Bearer tok"
    store.flush()
    saved = json.loads(path.read_text())["reddit"][0]
    assert "access_token=tok" in saved
    assert "expiry=" in saved


def test_expired_token_is_refreshed(tmp_path: Path) -> None:
    old = f"{CREDENTIALS}; access_token=old; expiry={int(time.time() * 1000) - 1}"
    store, _ = _store(tmp_path, old)
    with respx.mock(assert_all_called=True) as router:
        token = router.post(TOKEN_URL).mock(
            return_value=_token_answer(refresh_token="rt2")
        )
        router.get(OAUTH_COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        _run(PARAMS, store)
    assert token.call_count == 1
    handle = store.get("reddit")
    assert handle is not None
    assert handle.cookie.values()["access_token"] == "tok"
    assert handle.cookie.values()["refresh_token"] == "rt2"


def test_valid_cached_token_needs_no_request(tmp_path: Path) -> None:
    valid = (
        f"{CREDENTIALS}; access_token=cached; expiry={int(time.time() * 1000) + 60_000}"
    )
    store, _ = _store(tmp_path, valid)
    with respx.mock(assert_all_called=True) as router:
        router.get(OAUTH_COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        _run(PARAMS, store)


def test_failed_token_request_falls_back_to_anonymous(tmp_path: Path) -> None:
    store, _ = _store(tmp_path)
    with respx.mock(assert_all_called=True) as router:
        router.post(TOKEN_URL).mock(return_value=httpx.Response(401, json={}))
        router.get(COMMENTS_URL.format(id="p1")).mock(
            return_value=httpx.Response(200, json=_post())
        )
        router.head(AUDIO).mock(return_value=httpx.Response(200))
        assert isinstance(_run(PARAMS, store), ExtractResult)

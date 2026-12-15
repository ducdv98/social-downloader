"""Unit tests: the real extractor and client, with respx answering hand-made pages."""

import asyncio

import httpx
import pytest
import respx

from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractOptions, ExtractResult
from social_downloader.extractors.facebook import (
    _HEADERS,
    REEL_URL,
    SHARE_URL,
    SHORT_URL,
    FacebookExtractor,
)
from social_downloader.infra.http import create_http_client

REEL_ID = "730293269054758"
PAGE = REEL_URL.format(id=REEL_ID)

# Fields as they appear in the page: a JSON string, with "/" written as "\/".
HD = r'"browser_native_hd_url":"https:\/\/v.example\/hd.mp4"'
SD = r'"browser_native_sd_url":"https:\/\/v.example\/sd.mp4"'
HD_URL = "https://v.example/hd.mp4"
SD_URL = "https://v.example/sd.mp4"


def _page(*fields: str) -> str:
    return '<html><script type="application/json">{' + ",".join(fields) + "}</script>"


def _result(url: str, video_id: str = REEL_ID) -> ExtractResult:
    return ExtractResult(
        url=url,
        filename=f"facebook_{video_id}.mp4",
        audio_filename=f"facebook_{video_id}_audio",
    )


def _extract(params: dict[str, str]) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        async with create_http_client() as client:
            options = ExtractOptions(
                quality="1080",
                is_audio_only=False,
                full_audio=False,
                allow_h265=False,
                subtitle_lang=None,
            )
            return await FacebookExtractor(client).extract(params, options)

    return asyncio.run(scenario())


def _run(
    params: dict[str, str], response: httpx.Response, page: str = PAGE
) -> ExtractResult | ExtractError:
    """Run the extractor with respx answering `response` for `page` only."""
    # assert_all_called: fail if the extractor never asked for this URL.
    # assert_all_mocked (on by default): fail on any request without a route,
    # so a wrong page URL fails the test too.
    with respx.mock(assert_all_called=True) as router:
        route = router.get(page).mock(return_value=response)
        result = _extract(params)
    assert route.call_count == 1
    return result


# (params, page, status, expected)
CASES = [
    pytest.param({"id": REEL_ID}, _page(HD, SD), 200, _result(HD_URL), id="hd first"),
    pytest.param(
        {"id": REEL_ID},
        _page(SD, HD),
        200,
        _result(HD_URL),
        id="hd wins wherever it is",
    ),
    pytest.param({"id": REEL_ID}, _page(SD), 200, _result(SD_URL), id="sd only"),
    pytest.param(
        {"id": REEL_ID},
        _page(r'"browser_native_hd_url":"https:\/\/v.example\/a.mp4?x=1%3D"'),
        200,
        _result("https://v.example/a.mp4?x=1%3D"),
        id="json escapes decoded",
    ),
    pytest.param(
        {"id": REEL_ID},
        _page(
            '"browser_native_hd_url":null',
            r'"browser_native_sd_url":"https:\/\/v.example\/own.mp4"',
            r'"browser_native_hd_url":"https:\/\/v.example\/next.mp4"',
        ),
        200,
        _result("https://v.example/own.mp4"),
        id="hd null takes its own sd, not the next reel's hd (ADR 0030)",
    ),
    pytest.param(
        {"id": REEL_ID},
        _page(r'"browser_native_hd_url":"\x"', SD),
        200,
        _result(SD_URL),
        id="broken hd json falls back to sd",
    ),
    pytest.param(
        {"id": REEL_ID},
        _page('"browser_native_hd_url":""', SD),
        200,
        _result(SD_URL),
        id="empty hd falls back to sd",
    ),
    pytest.param(
        {"id": REEL_ID},
        _page('"browser_native_hd_url":""', '"browser_native_sd_url":""'),
        200,
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="both empty",
    ),
    pytest.param(
        {"id": REEL_ID},
        _page('"browser_native_hd_url":null', '"browser_native_sd_url":null'),
        200,
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="both null",
    ),
    pytest.param(
        {"id": REEL_ID},
        "<html>log in to continue</html>",
        200,
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="no fields",
    ),
    pytest.param(
        {"id": REEL_ID}, "", 200, ExtractError(ErrorCode.FETCH_FAIL), id="empty body"
    ),
    pytest.param(
        {"id": REEL_ID},
        _page(HD),
        404,
        _result(HD_URL),
        id="status ignored, like cobalt",
    ),
    pytest.param(
        {"id": REEL_ID},
        "<html>not found</html>",
        404,
        ExtractError(ErrorCode.FETCH_EMPTY),
        id="404 without fields",
    ),
    pytest.param(
        {"username": "wood57", "caption": "x", "id": REEL_ID},
        _page(HD),
        200,
        _result(HD_URL),
        id="username and caption ignored",
    ),
]


@pytest.mark.parametrize(("params", "page", "status", "expected"), CASES)
def test_extract(
    params: dict[str, str],
    page: str,
    status: int,
    expected: ExtractResult | ExtractError,
) -> None:
    assert _run(params, httpx.Response(status, text=page)) == expected


def test_result_has_no_hints_so_it_redirects() -> None:
    result = _run({"id": REEL_ID}, httpx.Response(200, text=_page(HD)))
    assert isinstance(result, ExtractResult)
    assert result == ExtractResult(
        url=HD_URL,
        filename=f"facebook_{REEL_ID}.mp4",
        audio_filename=f"facebook_{REEL_ID}_audio",
    )
    assert not result.needs_proxy
    assert result.headers == {}


def test_sends_cobalts_headers() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(PAGE).mock(return_value=httpx.Response(200, text=_page(HD)))
        _extract({"id": REEL_ID})
    sent = route.calls.last.request.headers
    for name, value in _HEADERS.items():
        assert sent[name] == value


def test_share_link_uses_the_share_page() -> None:
    params = {"shareType": "r", "id": "JFZfPVgLkiJQmWrr"}
    share = SHARE_URL.format(share_type="r", id="JFZfPVgLkiJQmWrr")
    result = _run(params, httpx.Response(200, text=_page(HD)), page=share)
    assert result == _result(HD_URL, "JFZfPVgLkiJQmWrr")


def test_share_link_follows_a_redirect() -> None:
    # cobalt's fetch follows redirects by default; our client needs it per request.
    # The filename keeps the share id, as in cobalt (`facebook_${id || shortLink}`).
    share = SHARE_URL.format(share_type="r", id="JFZfPVgLkiJQmWrr")
    with respx.mock(assert_all_called=True) as router:
        router.get(share).mock(
            return_value=httpx.Response(302, headers={"location": PAGE})
        )
        router.get(PAGE).mock(return_value=httpx.Response(200, text=_page(HD)))
        result = _extract({"shareType": "r", "id": "JFZfPVgLkiJQmWrr"})
    assert result == _result(HD_URL, "JFZfPVgLkiJQmWrr")


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(httpx.ConnectError("refused"), id="connect error"),
        pytest.param(httpx.ReadTimeout("slow"), id="timeout"),
    ],
)
def test_network_error_is_fetch_fail(error: Exception) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(PAGE).mock(side_effect=error)
        result = _extract({"id": REEL_ID})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)


def test_too_many_redirects_is_fetch_fail() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(PAGE).mock(
            return_value=httpx.Response(302, headers={"location": PAGE})
        )
        result = _extract({"id": REEL_ID})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)


# --- fb.watch short links (9.1d, ADR 0031) ----------------------------------------
#
# cobalt's resolveUrl never sees a Location (its fetch follows redirects), so every
# fb.watch link fails there. We read the first redirect ourselves and run its
# Location through our own URL pipeline.

SHORT = "dKiwp3Km3F"
SHORT_PAGE = SHORT_URL.format(short_link=SHORT)
VIDEO_ID = "437788611187099"
VIDEO_PAGE = REEL_URL.format(id=VIDEO_ID)


def _short_result(url: str = HD_URL) -> ExtractResult:
    # The filename keeps the short code, as cobalt's `facebook_${id || shortLink}`.
    return _result(url, SHORT)


def _redirect(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": location})


# (Location sent by fb.watch, expected); a resolved link then fetches VIDEO_PAGE.
SHORT_CASES = [
    pytest.param(
        f"https://www.facebook.com/watch/?v={VIDEO_ID}&ref=sharing"
        "&share_url=https%3A%2F%2Ffb.watch%2FdKiwp3Km3F%2F",
        _short_result(),
        id="watch ?v= (what fb.watch sends today)",
    ),
    pytest.param(
        f"https://www.facebook.com/someone/videos/{VIDEO_ID}/",
        _short_result(),
        id="videos path",
    ),
    pytest.param(
        f"https://www.facebook.com/reel/{VIDEO_ID}",
        _short_result(),
        id="reel path",
    ),
    pytest.param(
        f"https://web.facebook.com/someone/videos/caption/{VIDEO_ID}",
        _short_result(),
        id="caption path on web subdomain",
    ),
]


@pytest.mark.parametrize(("location", "expected"), SHORT_CASES)
def test_short_link_location(location: str, expected: ExtractResult) -> None:
    with respx.mock(assert_all_called=True) as router:
        short = router.get(SHORT_PAGE).mock(return_value=_redirect(location))
        page = router.get(VIDEO_PAGE).mock(
            return_value=httpx.Response(200, text=_page(HD))
        )
        result = _extract({"shortLink": SHORT})
    assert result == expected
    assert short.call_count == 1
    assert page.call_count == 1


# Locations that resolve to nothing: only the fb.watch request may be sent, and
# respx (assert_all_mocked) fails the test on any other request. The "generic
# watch page" row also proves that redirects are not followed: following them is
# cobalt's bug, and would request https://www.facebook.com/watch/ (no route).
SHORT_FAIL_CASES = [
    pytest.param(_redirect("https://www.facebook.com/watch/"), id="generic watch page"),
    pytest.param(_redirect("https://fb.watch/abc/"), id="loop to another short link"),
    pytest.param(_redirect("https://example.com/reel/1"), id="other site"),
    pytest.param(_redirect("/watch/?v=1"), id="relative location"),
    pytest.param(_redirect("https://www.facebook.com/someone"), id="profile page"),
    pytest.param(httpx.Response(200, text=_page(HD)), id="no location header"),
    pytest.param(httpx.Response(302, headers={"location": ""}), id="empty location"),
]


@pytest.mark.parametrize("response", SHORT_FAIL_CASES)
def test_short_link_that_does_not_resolve(response: httpx.Response) -> None:
    with respx.mock(assert_all_called=True) as router:
        short = router.get(SHORT_PAGE).mock(return_value=response)
        result = _extract({"shortLink": SHORT})
    assert result == ExtractError(ErrorCode.FETCH_SHORT_LINK)
    assert short.call_count == 1


def test_short_link_sends_cobalts_headers() -> None:
    with respx.mock(assert_all_called=True) as router:
        short = router.get(SHORT_PAGE).mock(
            return_value=_redirect(f"https://www.facebook.com/reel/{VIDEO_ID}")
        )
        router.get(VIDEO_PAGE).mock(return_value=httpx.Response(200, text=_page(HD)))
        _extract({"shortLink": SHORT})
    sent = short.calls.last.request.headers
    for name, value in _HEADERS.items():
        assert sent[name] == value


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(httpx.ConnectError("refused"), id="connect error"),
        pytest.param(httpx.ReadTimeout("slow"), id="timeout"),
    ],
)
def test_short_link_network_error_is_fetch_short_link(error: Exception) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_PAGE).mock(side_effect=error)
        result = _extract({"shortLink": SHORT})
    assert result == ExtractError(ErrorCode.FETCH_SHORT_LINK)


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(httpx.ConnectError("refused"), id="page network error"),
        pytest.param(httpx.Response(200, text=""), id="empty page"),
    ],
)
def test_short_link_page_failure_is_fetch_short_link(
    page: Exception | httpx.Response,
) -> None:
    # cobalt: `if (!html && shortLink) return { error: "fetch.short_link" }`.
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_PAGE).mock(
            return_value=_redirect(f"https://www.facebook.com/reel/{VIDEO_ID}")
        )
        route = router.get(VIDEO_PAGE)
        if isinstance(page, httpx.Response):
            route.mock(return_value=page)
        else:
            route.mock(side_effect=page)
        result = _extract({"shortLink": SHORT})
    assert result == ExtractError(ErrorCode.FETCH_SHORT_LINK)


def test_short_link_page_without_fields_is_fetch_empty() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(SHORT_PAGE).mock(
            return_value=_redirect(f"https://www.facebook.com/reel/{VIDEO_ID}")
        )
        router.get(VIDEO_PAGE).mock(
            return_value=httpx.Response(200, text="<html>login</html>")
        )
        result = _extract({"shortLink": SHORT})
    assert result == ExtractError(ErrorCode.FETCH_EMPTY)


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(httpx.ConnectError("refused"), id="page network error"),
        pytest.param(httpx.Response(200, text=""), id="empty page"),
    ],
)
def test_id_link_page_failure_stays_fetch_fail(
    page: Exception | httpx.Response,
) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.get(PAGE)
        if isinstance(page, httpx.Response):
            route.mock(return_value=page)
        else:
            route.mock(side_effect=page)
        result = _extract({"id": REEL_ID})
    assert result == ExtractError(ErrorCode.FETCH_FAIL)

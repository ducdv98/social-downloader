import asyncio
from typing import Any

import httpx
import respx
from support import options

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.errors import ErrorCode, ExtractError
from social_downloader.domain.extractor import ExtractResult
from social_downloader.extractors.soundcloud import (
    HOME_URL,
    RESOLVE_URL,
    SoundCloudExtractor,
)

CLIENT_ID = "a" * 32
HOME = (
    '<html><script>window.__sc_version="1700000000"</script>'
    '<script>window.__sc_hydration = [{"hydratable":"apiClient","data":{"id":"'
    + CLIENT_ID
    + '"}}]</script></html>'
)
TRANSCODE = "https://api-v2.soundcloud.com/media/soundcloud:tracks:1/abc/stream/"
FILE = "https://cf-media.sndcdn.com/file.opus"


def _track(**overrides: Any) -> dict[str, Any]:
    track: dict[str, Any] = {
        "id": 1234,
        "title": " Song ",
        "duration": 200_000,
        "policy": "ALLOW",
        "track_authorization": "auth",
        "media": {
            "transcodings": [
                {
                    "url": TRANSCODE + "hls",
                    "preset": "opus_0_0",
                    "format": {"protocol": "hls"},
                },
                {
                    "url": TRANSCODE + "progressive",
                    "preset": "mp3_0_0",
                    "format": {"protocol": "progressive"},
                },
            ]
        },
    }
    track.update(overrides)
    return track


def _mock(router: respx.MockRouter, track: dict[str, Any], file: str = FILE) -> None:
    router.get(HOME_URL).mock(return_value=httpx.Response(200, text=HOME))
    router.get(RESOLVE_URL).mock(return_value=httpx.Response(200, json=track))
    router.get(url__startswith=TRANSCODE).mock(
        return_value=httpx.Response(200, json={"url": file})
    )


def _extract(
    params: dict[str, str] | None = None, **overrides: Any
) -> ExtractResult | ExtractError:
    async def scenario() -> ExtractResult | ExtractError:
        async with httpx.AsyncClient() as client:
            return await SoundCloudExtractor(client).extract(
                params or {"author": "artist", "song": "song"}, options(**overrides)
            )

    return asyncio.run(scenario())


def test_opus_hls_when_there_is_no_progressive_opus() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track(), file="https://cf.example/pl.m3u8?x=1")
        result = _extract()
    assert isinstance(result, ExtractResult)
    assert result.best_audio == "opus"
    assert result.is_hls is True
    assert result.is_audio_only is True
    assert result.url == "https://cf.example/pl.m3u8?x=1"


def test_the_stream_url_is_asked_with_the_client_id_and_authorization() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track())
        _extract()
        asked = [c.request.url for c in router.calls if "media" in c.request.url.path]
    assert asked[0].params["client_id"] == CLIENT_ID
    assert asked[0].params["track_authorization"] == "auth"


def test_mp3_wins_when_the_user_asks_for_it() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track())
        result = _extract(audio_format="mp3")
    assert isinstance(result, ExtractResult)
    assert result.best_audio == "mp3"
    assert result.is_hls is False


def test_mp3_is_used_when_opus_is_missing() -> None:
    track = _track()
    track["media"]["transcodings"] = [track["media"]["transcodings"][1]]
    with respx.mock(assert_all_called=False) as router:
        _mock(router, track)
        result = _extract()
    assert isinstance(result, ExtractResult)
    assert result.best_audio == "mp3"


def test_encrypted_and_snipped_streams_are_skipped() -> None:
    track = _track()
    track["media"]["transcodings"] = [
        {
            "url": TRANSCODE + "e",
            "preset": "opus_0_0",
            "format": {"protocol": "hls_encrypted"},
        },
        {
            "url": TRANSCODE + "s",
            "preset": "mp3_0_0",
            "snipped": True,
            "format": {"protocol": "progressive"},
        },
    ]
    with respx.mock(assert_all_called=False) as router:
        _mock(router, track)
        result = _extract()
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_EMPTY


def test_the_resolve_link_has_the_access_key_of_a_private_track() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track())
        _extract({"author": "a", "song": "s", "accessKey": "key123"})
        resolve = next(c for c in router.calls if c.request.url.path == "/resolve")
    assert resolve.request.url.params["url"] == "https://soundcloud.com/a/s/s-key123"


def test_a_short_link_is_resolved_first() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track())
        router.get("https://on.soundcloud.com/abc").mock(
            return_value=httpx.Response(
                302, headers={"location": "https://soundcloud.com/artist/long-song"}
            )
        )
        result = _extract({"shortLink": "abc"})
        resolve = next(c for c in router.calls if c.request.url.path == "/resolve")
    assert isinstance(result, ExtractResult)
    assert (
        resolve.request.url.params["url"] == "https://soundcloud.com/artist/long-song"
    )


def test_a_short_link_that_does_not_redirect_gives_fetch_short_link() -> None:
    with respx.mock(assert_all_called=False) as router:
        _mock(router, _track())
        router.get("https://on.soundcloud.com/abc").mock(
            return_value=httpx.Response(404)
        )
        result = _extract({"shortLink": "abc"})
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_SHORT_LINK


def test_a_stale_client_id_is_replaced_once() -> None:
    homes = iter(["a" * 32, "b" * 32])
    ids_seen: list[str] = []

    def resolve(request: httpx.Request) -> httpx.Response:
        ids_seen.append(request.url.params["client_id"])
        if request.url.params["client_id"] == "a" * 32:
            return httpx.Response(401)
        return httpx.Response(200, json=_track())

    def home(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=HOME.replace(CLIENT_ID, next(homes)))

    with respx.mock(assert_all_called=False) as router:
        router.get(HOME_URL).mock(side_effect=home)
        router.get(RESOLVE_URL).mock(side_effect=resolve)
        router.get(url__startswith=TRANSCODE).mock(
            return_value=httpx.Response(200, json={"url": FILE})
        )
        result = _extract()
    assert isinstance(result, ExtractResult)
    assert ids_seen == ["a" * 32, "b" * 32]


def test_the_client_id_is_cached_between_extractions() -> None:
    async def scenario() -> int:
        with respx.mock(assert_all_called=False) as router:
            _mock(router, _track())
            async with httpx.AsyncClient() as client:
                extractor = SoundCloudExtractor(client)
                for _ in range(3):
                    await extractor.extract({"author": "a", "song": "s"}, options())
            return len(
                [c for c in router.calls if c.request.url.host == "soundcloud.com"]
            )

    assert asyncio.run(scenario()) == 1


def test_the_client_id_is_found_in_a_script_when_not_hydrated() -> None:
    home = (
        '<script>window.__sc_version="1700000000"</script>'
        '<script crossorigin src="https://a-v2.sndcdn.com/assets/app.js"></script>'
    )
    with respx.mock(assert_all_called=False) as router:
        router.get(HOME_URL).mock(return_value=httpx.Response(200, text=home))
        router.get("https://a-v2.sndcdn.com/assets/app.js").mock(
            return_value=httpx.Response(200, text=f'x,client_id:"{CLIENT_ID}",y')
        )
        router.get(RESOLVE_URL).mock(return_value=httpx.Response(200, json=_track()))
        router.get(url__startswith=TRANSCODE).mock(
            return_value=httpx.Response(200, json={"url": FILE})
        )
        result = _extract()
    assert isinstance(result, ExtractResult)


def test_no_client_id_is_fetch_fail() -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(HOME_URL).mock(
            return_value=httpx.Response(200, text="<html></html>")
        )
        result = _extract()
    assert isinstance(result, ExtractError)
    assert result.code == ErrorCode.FETCH_FAIL


def test_errors_for_policy_and_duration() -> None:
    cases = [
        (_track(policy="BLOCK"), ErrorCode.CONTENT_REGION),
        (_track(policy="SNIP"), ErrorCode.CONTENT_PAID),
        (_track(duration=10_800_001), ErrorCode.CONTENT_TOO_LONG),
        (_track(media={"transcodings": []}), ErrorCode.FETCH_EMPTY),
    ]
    for track, code in cases:
        with respx.mock(assert_all_called=False) as router:
            _mock(router, track)
            result = _extract()
        assert isinstance(result, ExtractError)
        assert result.code == code


def test_audio_best_is_a_copy_through_ffmpeg() -> None:
    # cobalt: soundcloud's best audio is not proxied; ffmpeg copies it into the
    # container. An HLS stream is re-encoded instead.
    for file, copy in ((FILE, True), ("https://cf.example/p.m3u8", False)):
        with respx.mock(assert_all_called=False) as router:
            _mock(router, _track(), file=file)
            result = _extract(audio_format="mp3")
        assert isinstance(result, ExtractResult)
        plan = decide(
            result,
            DecideOptions(
                convert_gif=True,
                download_mode="audio",
                audio_format="best",
                audio_bitrate="128",
                always_proxy=False,
                local_processing="disabled",
            ),
        )
        assert isinstance(plan, TunnelPlan)
        assert plan.processing == "audio"
        assert plan.audio is not None
        assert plan.audio.copy is copy
        assert plan.filename == "soundcloud_1234_audio.mp3"


def test_a_track_with_only_aac_hls_streams_gives_m4a() -> None:
    # What soundcloud.com answered live on 2026-12-19: no opus, no mp3.
    track = _track()
    track["media"]["transcodings"] = [
        {
            "url": TRANSCODE + "a160",
            "preset": "aac_160k",
            "format": {"protocol": "hls"},
        },
        {"url": TRANSCODE + "a96", "preset": "aac_96k", "format": {"protocol": "hls"}},
    ]
    with respx.mock(assert_all_called=False) as router:
        _mock(router, track, file="https://cf.example/aac/playlist.m3u8?x=1")
        result = _extract()
        asked = [
            c.request.url.path for c in router.calls if "media" in c.request.url.path
        ]
    assert isinstance(result, ExtractResult)
    assert result.best_audio == "m4a"
    assert result.is_hls is True
    assert asked[0].endswith("a160")  # the first, bigger one

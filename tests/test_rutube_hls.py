"""Rutube end to end: play options, master playlist, decide, tunnel, ffmpeg.

The Rutube API is answered by respx; the playlist and its segments come from the
local "CDN" of test_internal_ffmpeg.py, so the real ffmpeg plays an HLS stream
through our internal tunnel.
"""

from pathlib import Path

import httpx
import respx
from support import run_extractor
from test_internal_ffmpeg import (  # noqa: F401  (fixtures are used by name)
    Cdn,
    _run,
    _streams,
    cdn,
    fresh,
    needs_ffmpeg,
)

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.extractors.rutube import PLAY_URL, RutubeExtractor

ID = "c" * 32


@needs_ffmpeg
def test_a_rutube_link_becomes_a_playable_mp4(fresh: Cdn, tmp_path: Path) -> None:  # noqa: F811
    play = {
        "video_balancer": {"m3u8": f"{fresh.base}/master/master.m3u8"},
        "duration": 3000,
        "title": "Test",
        "author": {"name": "Me"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.route(host="127.0.0.1").pass_through()
        router.get(PLAY_URL.format(id=ID)).mock(
            return_value=httpx.Response(200, json=play)
        )
        result = run_extractor(RutubeExtractor, {"id": ID})
    assert isinstance(result, ExtractResult)
    assert result.is_hls is True
    assert result.url == f"{fresh.base}/hls/index.m3u8"

    plan = decide(
        result,
        DecideOptions(
            convert_gif=True,
            download_mode="auto",
            audio_format="mp3",
            audio_bitrate="128",
            always_proxy=False,
            local_processing="preferred",  # HLS is never processed locally
        ),
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "remux"
    assert plan.is_hls is True

    record = TunnelRecord(
        plan=plan, service="rutube", headers={"cookie": "session=abc"}
    )
    response, body, left = _run(record)
    assert response.status_code == 200
    assert _streams(body, tmp_path) == ["audio:aac", "video:mpeg2video"]
    assert left == 0

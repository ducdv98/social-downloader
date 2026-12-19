"""Bilibili end to end: page -> extractor -> decide -> real ffmpeg merge.

The Bilibili page is answered by respx; the two track URLs point at the local
"CDN" of test_tunnel_remux.py (tiny lavfi files), so ffmpeg really merges them.
"""

import json
from pathlib import Path

import httpx
import respx
from support import run_extractor
from test_tunnel_remux import (  # noqa: F401  (fixtures are used by name)
    _Cdn,
    _probe,
    _remux_and_read,
    _stream_types,
    cdn,
    fresh_cdn,
    needs_ffmpeg,
)

from social_downloader.domain.action import DecideOptions, TunnelPlan, decide
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.tunnel import TunnelRecord
from social_downloader.extractors.bilibili import VIDEO_URL, BilibiliExtractor


@needs_ffmpeg
def test_two_tracks_become_one_merged_file(fresh_cdn: _Cdn, tmp_path: Path) -> None:  # noqa: F811
    info = {
        "data": {
            "timelength": 1000,
            "dash": {
                "video": [
                    {
                        "baseUrl": f"{fresh_cdn.base}/v.mp4",
                        "bandwidth": 9,
                        "width": 64,
                        "height": 48,
                    }
                ],
                "audio": [{"baseUrl": f"{fresh_cdn.base}/a.m4a", "bandwidth": 1}],
            },
        }
    }
    page = (
        f"<script>window.__playinfo__={json.dumps(info)}</script>"
        '<script>{"video_codecid":7}</script>'
    )
    with respx.mock(assert_all_called=True) as router:
        router.get(VIDEO_URL.format(id="BV1")).mock(
            return_value=httpx.Response(200, text=page)
        )
        result = run_extractor(BilibiliExtractor, {"comId": "BV1"})
    assert isinstance(result, ExtractResult)

    plan = decide(
        result,
        DecideOptions(
            convert_gif=True,
            download_mode="auto",
            audio_format="mp3",
            audio_bitrate="128",
            always_proxy=False,
            local_processing="disabled",
        ),
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.processing == "merge"
    assert plan.filename == "bilibili_BV1_64x48.mp4"

    record = TunnelRecord(
        plan=plan, service="bilibili", headers={"cookie": "tt_chain_token=abc"}
    )
    response, body = _remux_and_read(record)
    assert response.status_code == 200
    assert _stream_types(_probe(body, tmp_path)) == ["audio", "video"]

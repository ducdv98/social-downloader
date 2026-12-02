from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from social_downloader.domain.action import (
    Action,
    Plan,
    RedirectPlan,
    TunnelPlan,
    choose_action,
    plan_action,
)
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.options import DownloadMode

VIDEO = "https://cdn.example/v.mp4"
AUDIO = "https://cdn.example/a.m4a"
SUBS = "https://cdn.example/s.vtt"


def _result(
    *,
    is_photo: bool = False,
    is_gif: bool = False,
    is_hls: bool = False,
    is_audio_only: bool = False,
    audio_url: str | None = None,
    subtitles_url: str | None = None,
    needs_proxy: bool = False,
    needs_remux: bool = False,
) -> ExtractResult:
    """An ExtractResult with dummy url/filenames and only the given fields set."""
    return ExtractResult(
        url=VIDEO,
        filename="v.mp4",
        audio_filename="v_audio",
        is_photo=is_photo,
        is_gif=is_gif,
        is_hls=is_hls,
        is_audio_only=is_audio_only,
        audio_url=audio_url,
        subtitles_url=subtitles_url,
        needs_proxy=needs_proxy,
        needs_remux=needs_remux,
    )


# --- ExtractResult defaults ---------------------------------------------------------


def test_new_flags_default_to_false() -> None:
    # Existing extractors (streamable) never set them, so they must default off.
    result = _result()
    assert result.is_photo is False
    assert result.is_gif is False
    assert result.is_hls is False
    assert result.is_audio_only is False
    assert result.audio_url is None
    assert result.subtitles_url is None
    assert result.needs_proxy is False
    assert result.needs_remux is False


# --- choose_action: the priority chain ----------------------------------------------
#
# cobalt order (match-action.js lines 42-48, plus match.js lines 275-278):
#   photo > gif (only if convert_gif) > audio > mute > hls > video
# "audio" means download_mode == "audio" OR result.is_audio_only.
# result.is_audio_only also cancels "mute".

# (flags on the result, convert_gif, download_mode, expected action)
ACTION_CASES = [
    # --- nothing special: download_mode decides
    pytest.param({}, True, "auto", "video", id="plain auto -> video"),
    pytest.param({}, True, "audio", "audio", id="plain audio -> audio"),
    pytest.param({}, True, "mute", "mute", id="plain mute -> mute"),
    pytest.param({}, False, "auto", "video", id="plain, convert off -> video"),
    # --- photo beats everything
    pytest.param({"is_photo": True}, True, "auto", "photo", id="photo auto"),
    pytest.param({"is_photo": True}, True, "audio", "photo", id="photo beats audio"),
    pytest.param({"is_photo": True}, True, "mute", "photo", id="photo beats mute"),
    pytest.param(
        {"is_photo": True, "is_gif": True}, True, "auto", "photo", id="photo beats gif"
    ),
    pytest.param(
        {"is_photo": True, "is_hls": True}, True, "auto", "photo", id="photo beats hls"
    ),
    pytest.param(
        {"is_photo": True, "is_audio_only": True},
        True,
        "auto",
        "photo",
        id="photo beats audio-only media",
    ),
    # --- gif, only when convert_gif is on
    pytest.param({"is_gif": True}, True, "auto", "gif", id="gif + convert -> gif"),
    pytest.param({"is_gif": True}, True, "audio", "gif", id="gif beats audio"),
    pytest.param({"is_gif": True}, True, "mute", "gif", id="gif beats mute"),
    pytest.param(
        {"is_gif": True, "is_hls": True}, True, "auto", "gif", id="gif beats hls"
    ),
    # convert off: the gif branch is skipped, so the REST of the chain still runs
    pytest.param(
        {"is_gif": True}, False, "auto", "video", id="gif, convert off -> video"
    ),
    pytest.param(
        {"is_gif": True}, False, "audio", "audio", id="gif, convert off, audio -> audio"
    ),
    pytest.param(
        {"is_gif": True}, False, "mute", "mute", id="gif, convert off, mute -> mute"
    ),
    pytest.param(
        {"is_gif": True, "is_hls": True},
        False,
        "auto",
        "hls",
        id="gif, convert off, hls -> hls",
    ),
    # --- audio and mute beat hls
    pytest.param({"is_hls": True}, True, "auto", "hls", id="hls auto -> hls"),
    pytest.param({"is_hls": True}, True, "audio", "audio", id="audio beats hls"),
    pytest.param({"is_hls": True}, True, "mute", "mute", id="mute beats hls"),
    # --- the extractor's is_audio_only override (match.js lines 275-278)
    pytest.param(
        {"is_audio_only": True}, True, "auto", "audio", id="audio-only media, auto"
    ),
    pytest.param(
        {"is_audio_only": True}, True, "audio", "audio", id="audio-only media, audio"
    ),
    pytest.param(
        {"is_audio_only": True},
        True,
        "mute",
        "audio",
        id="audio-only media cancels mute",
    ),
    pytest.param(
        {"is_audio_only": True, "is_hls": True},
        True,
        "auto",
        "audio",
        id="audio-only media beats hls",
    ),
    pytest.param(
        {"is_audio_only": True, "is_gif": True},
        True,
        "auto",
        "gif",
        id="gif beats audio-only media",
    ),
    pytest.param(
        {"is_audio_only": True, "is_gif": True},
        False,
        "auto",
        "audio",
        id="gif, convert off, audio-only media -> audio",
    ),
]


@pytest.mark.parametrize(
    ("flags", "convert_gif", "download_mode", "expected"), ACTION_CASES
)
def test_choose_action(
    flags: dict[str, Any],
    convert_gif: bool,
    download_mode: DownloadMode,
    expected: Action,
) -> None:
    action = choose_action(
        _result(**flags), convert_gif=convert_gif, download_mode=download_mode
    )
    assert action == expected


def test_options_are_keyword_only() -> None:
    # Two booleans side by side are easy to swap; `*` forces names at the call.
    call: Any = choose_action
    with pytest.raises(TypeError):
        call(_result(), True, "auto")


# --- Plan types ---------------------------------------------------------------------


def test_tunnel_plan_is_not_hls_by_default() -> None:
    assert TunnelPlan(processing="proxy", urls=(VIDEO,)).is_hls is False


@pytest.mark.parametrize(
    ("plan", "field"),
    [
        pytest.param(RedirectPlan(url=VIDEO), "url", id="redirect"),
        pytest.param(
            TunnelPlan(processing="proxy", urls=(VIDEO,)), "urls", id="tunnel"
        ),
    ],
)
def test_plans_are_frozen(plan: Plan, field: str) -> None:
    with pytest.raises(FrozenInstanceError):
        setattr(plan, field, "changed")


# --- plan_action: one plan per action (ADR 0006) ------------------------------------
#
# cobalt: match-action.js lines 69-196. `Array.isArray(r.urls)` becomes
# `audio_url is not None`. The video branch's `switch (host)` becomes the
# extractor's hints: audio -> merge, subtitles/needs_remux -> remux,
# needs_proxy -> proxy, otherwise redirect (in that order).

# (fields on the result, action, expected plan)
PLAN_CASES = [
    # --- photo: always proxied, nothing else matters
    pytest.param(
        {}, "photo", TunnelPlan(processing="proxy", urls=(VIDEO,)), id="photo"
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "photo",
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="photo ignores audio url",
    ),
    # --- gif
    pytest.param({}, "gif", TunnelPlan(processing="gif", urls=(VIDEO,)), id="gif"),
    pytest.param(
        {"audio_url": AUDIO},
        "gif",
        TunnelPlan(processing="gif", urls=(VIDEO,)),
        id="gif ignores audio url",
    ),
    # --- hls: merge with separate audio, otherwise remux; always is_hls
    pytest.param(
        {"is_hls": True, "audio_url": AUDIO},
        "hls",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), is_hls=True),
        id="hls with audio -> merge",
    ),
    pytest.param(
        {"is_hls": True},
        "hls",
        TunnelPlan(processing="remux", urls=(VIDEO,), is_hls=True),
        id="hls without audio -> remux",
    ),
    pytest.param(
        {"is_hls": True, "needs_proxy": True},
        "hls",
        TunnelPlan(processing="remux", urls=(VIDEO,), is_hls=True),
        id="hls ignores needs_proxy",
    ),
    # --- mute: a video-only track needs no stripping, so it is just proxied
    pytest.param(
        {"audio_url": AUDIO},
        "mute",
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="mute with separate audio -> proxy video only",
    ),
    pytest.param(
        {"audio_url": AUDIO, "is_hls": True},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,), is_hls=True),
        id="mute hls with separate audio -> mute",
    ),
    pytest.param(
        {},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,)),
        id="mute single file -> mute",
    ),
    pytest.param(
        {"is_hls": True},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,), is_hls=True),
        id="mute hls single file -> mute, keeps is_hls",
    ),
    # --- video: merge > remux > proxy > redirect
    pytest.param({}, "video", RedirectPlan(url=VIDEO), id="video plain -> redirect"),
    pytest.param(
        {"audio_url": AUDIO},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="video with audio -> merge",
    ),
    pytest.param(
        {"audio_url": AUDIO, "subtitles_url": SUBS},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="merge beats remux (subtitles)",
    ),
    pytest.param(
        {"audio_url": AUDIO, "needs_remux": True},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="merge beats remux (needs_remux)",
    ),
    pytest.param(
        {"audio_url": AUDIO, "needs_proxy": True},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="merge beats proxy",
    ),
    pytest.param(
        {"subtitles_url": SUBS},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,)),
        id="video with subtitles -> remux",
    ),
    pytest.param(
        {"needs_remux": True},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,)),
        id="video needs_remux -> remux",
    ),
    pytest.param(
        {"subtitles_url": SUBS, "needs_proxy": True},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,)),
        id="remux beats proxy (subtitles)",
    ),
    pytest.param(
        {"needs_remux": True, "needs_proxy": True},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,)),
        id="remux beats proxy (needs_remux)",
    ),
    pytest.param(
        {"needs_proxy": True},
        "video",
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="video needs_proxy -> proxy",
    ),
]


@pytest.mark.parametrize(("fields", "action", "expected"), PLAN_CASES)
def test_plan_action(fields: dict[str, Any], action: Action, expected: Plan) -> None:
    assert plan_action(_result(**fields), action) == expected


def test_audio_plan_is_not_implemented_yet() -> None:
    # Temporary: step 2c replaces this test with the audio rows.
    with pytest.raises(NotImplementedError):
        plan_action(_result(), "audio")


# --- choose_action + plan_action together -------------------------------------------

# (fields on the result, convert_gif, download_mode, expected plan)
PIPELINE_CASES = [
    pytest.param(
        {}, True, "auto", RedirectPlan(url=VIDEO), id="streamable-like -> redirect"
    ),
    pytest.param(
        {"needs_proxy": True},
        True,
        "auto",
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="tiktok-like -> proxy",
    ),
    pytest.param(
        {"needs_proxy": True, "subtitles_url": SUBS},
        True,
        "auto",
        TunnelPlan(processing="remux", urls=(VIDEO,)),
        id="tiktok-like with subtitles -> remux",
    ),
    pytest.param(
        {"is_gif": True},
        True,
        "auto",
        TunnelPlan(processing="gif", urls=(VIDEO,)),
        id="twitter gif, convert on -> gif",
    ),
    pytest.param(
        {"is_gif": True},
        False,
        "auto",
        RedirectPlan(url=VIDEO),
        id="twitter gif, convert off -> redirect to the mp4",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        True,
        "mute",
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="separate tracks, mute -> proxy video only",
    ),
]


@pytest.mark.parametrize(
    ("fields", "convert_gif", "download_mode", "expected"), PIPELINE_CASES
)
def test_choose_then_plan(
    fields: dict[str, Any],
    convert_gif: bool,
    download_mode: DownloadMode,
    expected: Plan,
) -> None:
    result = _result(**fields)
    action = choose_action(result, convert_gif=convert_gif, download_mode=download_mode)
    assert plan_action(result, action) == expected

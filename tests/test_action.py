from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from social_downloader.domain.action import (
    Action,
    AudioSettings,
    DecideOptions,
    LocalPlan,
    Plan,
    RedirectPlan,
    TunnelPlan,
    apply_overrides,
    choose_action,
    decide,
    plan_action,
)
from social_downloader.domain.extractor import ExtractResult
from social_downloader.domain.options import (
    AudioBitrate,
    AudioFormat,
    DownloadMode,
    LocalProcessing,
    OutputAudioFormat,
)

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
    best_audio: OutputAudioFormat | None = None,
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
        best_audio=best_audio,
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
    assert result.best_audio is None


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


def test_tunnel_plan_has_no_audio_settings_by_default() -> None:
    assert TunnelPlan(processing="proxy", urls=(VIDEO,)).audio is None


def test_local_plan_has_no_audio_settings_by_default() -> None:
    assert LocalPlan(processing="proxy", urls=(VIDEO,)).audio is None


@pytest.mark.parametrize(
    ("plan", "field"),
    [
        pytest.param(RedirectPlan(url=VIDEO), "url", id="redirect"),
        pytest.param(
            TunnelPlan(processing="proxy", urls=(VIDEO,)), "urls", id="tunnel"
        ),
        pytest.param(
            LocalPlan(processing="merge", urls=(VIDEO, AUDIO)), "urls", id="local"
        ),
        pytest.param(
            AudioSettings(format="mp3", bitrate="128", copy=False),
            "copy",
            id="audio settings",
        ),
        pytest.param(
            DecideOptions(
                convert_gif=True,
                download_mode="auto",
                audio_format="mp3",
                audio_bitrate="128",
                always_proxy=False,
                local_processing="disabled",
            ),
            "always_proxy",
            id="decide options",
        ),
    ],
)
def test_plans_are_frozen(
    plan: Plan | AudioSettings | DecideOptions, field: str
) -> None:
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
    # The audio options only matter for "audio"; any valid value works here.
    plan = plan_action(
        _result(**fields), action, audio_format="mp3", audio_bitrate="128"
    )
    assert plan == expected


def test_plan_action_audio_options_are_keyword_only() -> None:
    call: Any = plan_action
    with pytest.raises(TypeError):
        call(_result(), "audio", "mp3", "128")


# --- plan_action: the audio plan ----------------------------------------------------
#
# cobalt: match-action.js lines 198-240.
#   - The source is the separate audio track if there is one (`r.urls[1]`),
#     otherwise the single file.
#   - "best" + best_audio  -> proxy, no ffmpeg, the format the service serves.
#   - "best", no best_audio -> ffmpeg "audio", copy into m4a (no re-encode).
#   - any other format      -> ffmpeg "audio", re-encode at the bitrate.
#   - HLS                   -> always ffmpeg "audio", never copy.
# The vk/ok/loom "audio_not_supported" check is not here: the extractor
# returns that error itself, once one of those services is ported
# (ADR 0006, Consequences).


def _audio(
    fmt: OutputAudioFormat, *, copy: bool, bitrate: AudioBitrate = "128"
) -> AudioSettings:
    return AudioSettings(format=fmt, bitrate=bitrate, copy=copy)


# (fields on the result, requested audio_format, requested audio_bitrate, expected)
AUDIO_PLAN_CASES = [
    # --- "best": proxy when the service already serves a known format
    pytest.param(
        {"best_audio": "mp3"},
        "best",
        "128",
        TunnelPlan(processing="proxy", urls=(VIDEO,), audio=_audio("mp3", copy=False)),
        id="best + best_audio mp3 -> proxy mp3",
    ),
    pytest.param(
        {"best_audio": "opus"},
        "best",
        "128",
        TunnelPlan(processing="proxy", urls=(VIDEO,), audio=_audio("opus", copy=False)),
        id="best + best_audio opus -> proxy opus",
    ),
    # --- "best" without a hint: copy the audio stream into m4a
    pytest.param(
        {},
        "best",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("m4a", copy=True)),
        id="best, no best_audio -> copy into m4a",
    ),
    # --- a specific format is always re-encoded, even when the service has it
    pytest.param(
        {},
        "mp3",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("mp3", copy=False)),
        id="mp3 -> re-encode mp3",
    ),
    pytest.param(
        {"best_audio": "mp3"},
        "mp3",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("mp3", copy=False)),
        id="mp3 + best_audio mp3 -> still re-encode (only best proxies)",
    ),
    pytest.param(
        {},
        "ogg",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("ogg", copy=False)),
        id="ogg -> re-encode ogg",
    ),
    pytest.param(
        {},
        "wav",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("wav", copy=False)),
        id="wav -> re-encode wav",
    ),
    pytest.param(
        {"best_audio": "mp3"},
        "opus",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("opus", copy=False)),
        id="opus + best_audio mp3 -> re-encode opus",
    ),
    # --- the bitrate is passed through unchanged
    pytest.param(
        {},
        "mp3",
        "320",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            audio=_audio("mp3", copy=False, bitrate="320"),
        ),
        id="bitrate 320 is kept",
    ),
    pytest.param(
        {"best_audio": "mp3"},
        "best",
        "8",
        TunnelPlan(
            processing="proxy",
            urls=(VIDEO,),
            audio=_audio("mp3", copy=False, bitrate="8"),
        ),
        id="bitrate is kept on the proxy path too",
    ),
    # --- HLS: always ffmpeg, never copy
    pytest.param(
        {"is_hls": True, "best_audio": "mp3"},
        "best",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            is_hls=True,
            audio=_audio("mp3", copy=False),
        ),
        id="hls + best + best_audio -> ffmpeg, not proxy",
    ),
    pytest.param(
        {"is_hls": True},
        "best",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            is_hls=True,
            audio=_audio("m4a", copy=False),
        ),
        id="hls + best, no best_audio -> m4a, copy off",
    ),
    pytest.param(
        {"is_hls": True},
        "mp3",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            is_hls=True,
            audio=_audio("mp3", copy=False),
        ),
        id="hls + mp3 -> re-encode, keeps is_hls",
    ),
    # --- a separate audio track is the source (cobalt's r.urls[1])
    pytest.param(
        {"audio_url": AUDIO},
        "best",
        "128",
        TunnelPlan(processing="audio", urls=(AUDIO,), audio=_audio("m4a", copy=True)),
        id="separate audio track is used, copy path",
    ),
    pytest.param(
        {"audio_url": AUDIO, "best_audio": "opus"},
        "best",
        "128",
        TunnelPlan(processing="proxy", urls=(AUDIO,), audio=_audio("opus", copy=False)),
        id="separate audio track is used, proxy path",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "mp3",
        "128",
        TunnelPlan(processing="audio", urls=(AUDIO,), audio=_audio("mp3", copy=False)),
        id="separate audio track is used, re-encode path",
    ),
    pytest.param(
        {"audio_url": AUDIO, "is_hls": True},
        "best",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(AUDIO,),
            is_hls=True,
            audio=_audio("m4a", copy=False),
        ),
        id="separate audio track is used, hls path",
    ),
    # --- other video hints don't change an audio plan
    pytest.param(
        {"needs_proxy": True, "needs_remux": True, "subtitles_url": SUBS},
        "best",
        "128",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("m4a", copy=True)),
        id="video hints are ignored",
    ),
]


@pytest.mark.parametrize(
    ("fields", "audio_format", "audio_bitrate", "expected"), AUDIO_PLAN_CASES
)
def test_plan_audio(
    fields: dict[str, Any],
    audio_format: AudioFormat,
    audio_bitrate: AudioBitrate,
    expected: Plan,
) -> None:
    plan = plan_action(
        _result(**fields),
        "audio",
        audio_format=audio_format,
        audio_bitrate=audio_bitrate,
    )
    assert plan == expected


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
    pytest.param(
        {},
        True,
        "audio",
        TunnelPlan(processing="audio", urls=(VIDEO,), audio=_audio("m4a", copy=True)),
        id="audio mode, no hint -> copy into m4a",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "opus"},
        True,
        "mute",
        TunnelPlan(processing="proxy", urls=(VIDEO,), audio=_audio("opus", copy=False)),
        id="soundcloud-like audio-only media, mute -> proxy opus",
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
    # "best" so the audio rows exercise the hint path.
    plan = plan_action(result, action, audio_format="best", audio_bitrate="128")
    assert plan == expected


# --- apply_overrides: alwaysProxy and localProcessing -------------------------------
#
# cobalt: match.js line 332 (`forced` turns on alwaysProxy) and match-action.js
# lines 247-262:
#   1. alwaysProxy turns a redirect into a proxy tunnel.
#   2. Then, unless the plan is HLS: `forced` makes any tunnel local, and
#      `preferred` makes a tunnel local only when it needs ffmpeg work
#      (merge, remux, mute, audio, gif).
# A redirect is never local under `preferred`: it needs no work.

REDIRECT = RedirectPlan(url=VIDEO)
PROXY = TunnelPlan(processing="proxy", urls=(VIDEO,))
MERGE = TunnelPlan(processing="merge", urls=(VIDEO, AUDIO))
AUDIO_TUNNEL = TunnelPlan(
    processing="audio", urls=(AUDIO,), audio=_audio("mp3", copy=False)
)

# (input plan, always_proxy, local_processing, expected)
OVERRIDE_CASES = [
    # --- no override: nothing changes
    pytest.param(REDIRECT, False, "disabled", REDIRECT, id="redirect, no override"),
    pytest.param(PROXY, False, "disabled", PROXY, id="proxy tunnel, no override"),
    pytest.param(MERGE, False, "disabled", MERGE, id="merge tunnel, no override"),
    # --- alwaysProxy only touches redirects
    pytest.param(REDIRECT, True, "disabled", PROXY, id="redirect + always_proxy"),
    pytest.param(PROXY, True, "disabled", PROXY, id="proxy tunnel + always_proxy"),
    pytest.param(MERGE, True, "disabled", MERGE, id="merge tunnel + always_proxy"),
    # --- preferred: local only when ffmpeg work is needed
    pytest.param(REDIRECT, False, "preferred", REDIRECT, id="redirect + preferred"),
    pytest.param(
        REDIRECT,
        True,
        "preferred",
        PROXY,
        id="redirect + always_proxy + preferred -> proxy stays on the server",
    ),
    pytest.param(PROXY, False, "preferred", PROXY, id="proxy tunnel + preferred"),
    *[
        pytest.param(
            TunnelPlan(processing=processing, urls=(VIDEO,)),
            False,
            "preferred",
            LocalPlan(processing=processing, urls=(VIDEO,)),
            id=f"{processing} tunnel + preferred -> local",
        )
        for processing in ("merge", "remux", "mute", "audio", "gif")
    ],
    pytest.param(
        MERGE,
        False,
        "preferred",
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="merge keeps both urls",
    ),
    pytest.param(
        AUDIO_TUNNEL,
        False,
        "preferred",
        LocalPlan(processing="audio", urls=(AUDIO,), audio=_audio("mp3", copy=False)),
        id="audio keeps its audio settings",
    ),
    # --- forced: always local, and implies always_proxy
    pytest.param(
        REDIRECT,
        False,
        "forced",
        LocalPlan(processing="proxy", urls=(VIDEO,)),
        id="redirect + forced -> proxy, then local",
    ),
    pytest.param(
        PROXY,
        False,
        "forced",
        LocalPlan(processing="proxy", urls=(VIDEO,)),
        id="proxy tunnel + forced -> local",
    ),
    pytest.param(
        MERGE,
        True,
        "forced",
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="merge tunnel + always_proxy + forced -> local",
    ),
    # --- HLS never goes local
    pytest.param(
        TunnelPlan(processing="remux", urls=(VIDEO,), is_hls=True),
        False,
        "forced",
        TunnelPlan(processing="remux", urls=(VIDEO,), is_hls=True),
        id="hls remux + forced -> stays a tunnel",
    ),
    pytest.param(
        TunnelPlan(processing="mute", urls=(VIDEO,), is_hls=True),
        False,
        "preferred",
        TunnelPlan(processing="mute", urls=(VIDEO,), is_hls=True),
        id="hls mute + preferred -> stays a tunnel",
    ),
    pytest.param(
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), is_hls=True),
        True,
        "forced",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), is_hls=True),
        id="hls merge + always_proxy + forced -> stays a tunnel",
    ),
]


@pytest.mark.parametrize(
    ("plan", "always_proxy", "local_processing", "expected"), OVERRIDE_CASES
)
def test_apply_overrides(
    plan: RedirectPlan | TunnelPlan,
    always_proxy: bool,
    local_processing: LocalProcessing,
    expected: Plan,
) -> None:
    result = apply_overrides(
        plan, always_proxy=always_proxy, local_processing=local_processing
    )
    assert result == expected


def test_apply_overrides_options_are_keyword_only() -> None:
    call: Any = apply_overrides
    with pytest.raises(TypeError):
        call(REDIRECT, True, "forced")


# --- decide: the three steps in a row -----------------------------------------------
#
# cobalt: match.js computes the mode flags (lines 50-52) and alwaysProxy (line 332),
# then match-action.js picks the action, builds its params and applies the
# overrides. Each step is tested in detail above; these rows only prove that every
# option reaches the step that reads it.

# The ApiRequest defaults. Each row changes only what it tests, with `replace`.
BASE_OPTIONS = DecideOptions(
    convert_gif=True,
    download_mode="auto",
    audio_format="mp3",
    audio_bitrate="128",
    always_proxy=False,
    local_processing="disabled",
)

# (fields on the result, options that differ from BASE_OPTIONS, expected)
DECIDE_CASES = [
    pytest.param({}, {}, RedirectPlan(url=VIDEO), id="defaults -> redirect"),
    pytest.param(
        {"is_gif": True},
        {"convert_gif": True},
        TunnelPlan(processing="gif", urls=(VIDEO,)),
        id="convert_gif reaches choose_action (on)",
    ),
    pytest.param(
        {"is_gif": True},
        {"convert_gif": False},
        RedirectPlan(url=VIDEO),
        id="convert_gif reaches choose_action (off)",
    ),
    pytest.param(
        {},
        {"download_mode": "mute"},
        TunnelPlan(processing="mute", urls=(VIDEO,)),
        id="download_mode reaches choose_action",
    ),
    pytest.param(
        {},
        {"download_mode": "audio", "audio_format": "opus", "audio_bitrate": "320"},
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            audio=_audio("opus", copy=False, bitrate="320"),
        ),
        id="audio_format and audio_bitrate reach plan_action",
    ),
    pytest.param(
        {},
        {"always_proxy": True},
        TunnelPlan(processing="proxy", urls=(VIDEO,)),
        id="always_proxy reaches apply_overrides",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        {"local_processing": "preferred"},
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO)),
        id="local_processing reaches apply_overrides (preferred)",
    ),
    pytest.param(
        {},
        {"local_processing": "forced"},
        LocalPlan(processing="proxy", urls=(VIDEO,)),
        id="local_processing reaches apply_overrides (forced)",
    ),
]


@pytest.mark.parametrize(("fields", "changes", "expected"), DECIDE_CASES)
def test_decide(
    fields: dict[str, Any], changes: dict[str, Any], expected: Plan
) -> None:
    options = replace(BASE_OPTIONS, **changes)
    assert decide(_result(**fields), options) == expected

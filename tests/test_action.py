from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from social_downloader.domain.action import (
    Action,
    AudioSettings,
    DecideOptions,
    LocalPlan,
    PickerEntry,
    PickerPlan,
    Plan,
    RedirectPlan,
    TunnelPlan,
    _picker_entry,
    apply_overrides,
    choose_action,
    decide,
    plan_action,
)
from social_downloader.domain.extractor import ExtractResult, MediaItem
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
PHOTO = "https://cdn.example/p.jpg"
GIF = "https://cdn.example/g.mp4"

# The names _result() gives, and what each action makes of them (domain/filename.py).
NAME = "v.mp4"
GIF_NAME = "v.gif"
MUTE_NAME = "v_mute.mp4"
AUDIO_NAME = "v_audio"  # the audio actions add ".<format>"

# A post with three media items, in the order the extractor found them.
ITEMS = (
    MediaItem(type="video", url=VIDEO),
    MediaItem(type="photo", url=PHOTO),
    MediaItem(type="gif", url=GIF),
)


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
    items: tuple[MediaItem, ...] = (),
) -> ExtractResult:
    """An ExtractResult with dummy url/filenames and only the given fields set."""
    return ExtractResult(
        url=VIDEO,
        filename=NAME,
        audio_filename=AUDIO_NAME,
        is_photo=is_photo,
        is_gif=is_gif,
        is_hls=is_hls,
        is_audio_only=is_audio_only,
        audio_url=audio_url,
        subtitles_url=subtitles_url,
        needs_proxy=needs_proxy,
        needs_remux=needs_remux,
        best_audio=best_audio,
        items=items,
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


def test_items_default_to_empty() -> None:
    # A plain tuple, so the default is shared safely (no default_factory needed).
    assert _result().items == ()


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
    # --- picker: second place, right after photo (match-action.js lines 42-43)
    pytest.param({"items": ITEMS}, True, "auto", "picker", id="items -> picker"),
    pytest.param(
        {"items": ITEMS, "is_photo": True},
        True,
        "auto",
        "photo",
        id="photo beats picker",
    ),
    pytest.param(
        {"items": ITEMS, "is_gif": True}, True, "auto", "picker", id="picker beats gif"
    ),
    pytest.param(
        {"items": ITEMS, "is_audio_only": True},
        True,
        "auto",
        "picker",
        id="picker beats audio-only media",
    ),
    pytest.param({"items": ITEMS}, True, "audio", "picker", id="picker beats audio"),
    pytest.param({"items": ITEMS}, True, "mute", "picker", id="picker beats mute"),
    pytest.param(
        {"items": ITEMS, "is_hls": True}, True, "auto", "picker", id="picker beats hls"
    ),
    # JS `[]` is truthy, Python `()` is falsy: an empty tuple means "no picker".
    pytest.param({"items": ()}, True, "auto", "video", id="empty items -> no picker"),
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
    assert TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME).is_hls is False


def test_tunnel_plan_has_no_audio_settings_by_default() -> None:
    assert TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME).audio is None


def test_tunnel_plan_has_no_subtitles_by_default() -> None:
    plan = TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME)
    assert plan.subtitles_url is None


def test_local_plan_has_no_audio_settings_by_default() -> None:
    assert LocalPlan(processing="proxy", urls=(VIDEO,), filename=NAME).audio is None


@pytest.mark.parametrize(
    ("cls", "kwargs"),
    [
        pytest.param(RedirectPlan, {"url": VIDEO}, id="redirect"),
        pytest.param(
            TunnelPlan, {"processing": "proxy", "urls": (VIDEO,)}, id="tunnel"
        ),
        pytest.param(LocalPlan, {"processing": "proxy", "urls": (VIDEO,)}, id="local"),
    ],
)
def test_plans_require_a_filename(cls: Any, kwargs: dict[str, Any]) -> None:
    # No default: a default of "" would let a branch forget the name and send "".
    with pytest.raises(TypeError):
        cls(**kwargs)


def test_picker_plan_has_no_filename() -> None:
    # A picker is several files, not one; its audio track is a TunnelPlan with
    # its own filename.
    assert not hasattr(PickerPlan(entries=()), "filename")


@pytest.mark.parametrize(
    ("plan", "field"),
    [
        pytest.param(RedirectPlan(url=VIDEO, filename=NAME), "url", id="redirect"),
        pytest.param(
            TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
            "urls",
            id="tunnel",
        ),
        pytest.param(
            LocalPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
            "urls",
            id="local",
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
        pytest.param(MediaItem(type="photo", url=PHOTO), "url", id="media item"),
        pytest.param(PickerEntry(type="photo", url=PHOTO), "processing", id="entry"),
        pytest.param(PickerPlan(entries=()), "entries", id="picker"),
    ],
)
def test_plans_are_frozen(
    plan: Plan | AudioSettings | DecideOptions | MediaItem | PickerEntry, field: str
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
        {},
        "photo",
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="photo",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "photo",
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="photo ignores audio url",
    ),
    # --- gif
    pytest.param(
        {},
        "gif",
        TunnelPlan(processing="gif", urls=(VIDEO,), filename=GIF_NAME),
        id="gif",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "gif",
        TunnelPlan(processing="gif", urls=(VIDEO,), filename=GIF_NAME),
        id="gif ignores audio url",
    ),
    # --- hls: merge with separate audio, otherwise remux; always is_hls
    pytest.param(
        {"is_hls": True, "audio_url": AUDIO},
        "hls",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME, is_hls=True),
        id="hls with audio -> merge",
    ),
    pytest.param(
        {"is_hls": True},
        "hls",
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME, is_hls=True),
        id="hls without audio -> remux",
    ),
    pytest.param(
        {"is_hls": True, "needs_proxy": True},
        "hls",
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME, is_hls=True),
        id="hls ignores needs_proxy",
    ),
    pytest.param(
        {"is_hls": True, "audio_url": AUDIO, "subtitles_url": SUBS},
        "hls",
        TunnelPlan(
            processing="merge",
            urls=(VIDEO, AUDIO),
            filename=NAME,
            is_hls=True,
            subtitles_url=SUBS,
        ),
        id="hls merge keeps the subtitles",
    ),
    pytest.param(
        {"is_hls": True, "subtitles_url": SUBS},
        "hls",
        TunnelPlan(
            processing="remux",
            urls=(VIDEO,),
            filename=NAME,
            is_hls=True,
            subtitles_url=SUBS,
        ),
        id="hls remux keeps the subtitles",
    ),
    # --- mute: a video-only track needs no stripping, so it is just proxied
    pytest.param(
        {"audio_url": AUDIO},
        "mute",
        # The name follows the action, not the processing: still "_mute".
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=MUTE_NAME),
        id="mute with separate audio -> proxy video only",
    ),
    pytest.param(
        {"audio_url": AUDIO, "is_hls": True},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME, is_hls=True),
        id="mute hls with separate audio -> mute",
    ),
    pytest.param(
        {},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME),
        id="mute single file -> mute",
    ),
    pytest.param(
        {"is_hls": True},
        "mute",
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME, is_hls=True),
        id="mute hls single file -> mute, keeps is_hls",
    ),
    # cobalt: match-action.js line 36 gives `subtitles` to every tunnel, and
    # ffmpeg.js `remux` adds them for mute too (Phase 6, item 3a).
    pytest.param(
        {"subtitles_url": SUBS},
        "mute",
        TunnelPlan(
            processing="mute", urls=(VIDEO,), filename=MUTE_NAME, subtitles_url=SUBS
        ),
        id="mute keeps the subtitles",
    ),
    pytest.param(
        {"is_hls": True, "subtitles_url": SUBS},
        "mute",
        TunnelPlan(
            processing="mute",
            urls=(VIDEO,),
            filename=MUTE_NAME,
            is_hls=True,
            subtitles_url=SUBS,
        ),
        id="mute hls keeps the subtitles",
    ),
    pytest.param(
        {"audio_url": AUDIO, "subtitles_url": SUBS},
        "mute",
        # A proxy never runs ffmpeg, so it can't add subtitles.
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=MUTE_NAME),
        id="mute proxy has no subtitles",
    ),
    # --- video: merge > remux > proxy > redirect
    pytest.param(
        {},
        "video",
        RedirectPlan(url=VIDEO, filename=NAME),
        id="video plain -> redirect",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="video with audio -> merge",
    ),
    pytest.param(
        {"audio_url": AUDIO, "subtitles_url": SUBS},
        "video",
        TunnelPlan(
            processing="merge", urls=(VIDEO, AUDIO), filename=NAME, subtitles_url=SUBS
        ),
        id="merge beats remux (subtitles), keeps the subtitles",
    ),
    pytest.param(
        {"audio_url": AUDIO, "needs_remux": True},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="merge beats remux (needs_remux)",
    ),
    pytest.param(
        {"audio_url": AUDIO, "needs_proxy": True},
        "video",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="merge beats proxy",
    ),
    pytest.param(
        {"subtitles_url": SUBS},
        "video",
        TunnelPlan(
            processing="remux", urls=(VIDEO,), filename=NAME, subtitles_url=SUBS
        ),
        id="video with subtitles -> remux, keeps the subtitles",
    ),
    pytest.param(
        {"needs_remux": True},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME),
        id="video needs_remux -> remux",
    ),
    pytest.param(
        {"subtitles_url": SUBS, "needs_proxy": True},
        "video",
        TunnelPlan(
            processing="remux", urls=(VIDEO,), filename=NAME, subtitles_url=SUBS
        ),
        id="remux beats proxy (subtitles)",
    ),
    pytest.param(
        {"needs_remux": True, "needs_proxy": True},
        "video",
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME),
        id="remux beats proxy (needs_remux)",
    ),
    pytest.param(
        {"needs_proxy": True},
        "video",
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="video needs_proxy -> proxy",
    ),
]


@pytest.mark.parametrize(("fields", "action", "expected"), PLAN_CASES)
def test_plan_action(fields: dict[str, Any], action: Action, expected: Plan) -> None:
    # The audio options only matter for "audio"; any valid value works here.
    plan = plan_action(
        _result(**fields),
        action,
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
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
        TunnelPlan(
            processing="proxy",
            urls=(VIDEO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="best + best_audio mp3 -> proxy mp3",
    ),
    pytest.param(
        {"best_audio": "opus"},
        "best",
        "128",
        TunnelPlan(
            processing="proxy",
            urls=(VIDEO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False),
        ),
        id="best + best_audio opus -> proxy opus",
    ),
    # --- "best" without a hint: copy the audio stream into m4a
    pytest.param(
        {},
        "best",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.m4a",
            audio=_audio("m4a", copy=True),
        ),
        id="best, no best_audio -> copy into m4a",
    ),
    # --- a specific format is always re-encoded, even when the service has it
    pytest.param(
        {},
        "mp3",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="mp3 -> re-encode mp3",
    ),
    pytest.param(
        {"best_audio": "mp3"},
        "mp3",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="mp3 + best_audio mp3 -> still re-encode (only best proxies)",
    ),
    pytest.param(
        {},
        "ogg",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.ogg",
            audio=_audio("ogg", copy=False),
        ),
        id="ogg -> re-encode ogg",
    ),
    pytest.param(
        {},
        "wav",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.wav",
            audio=_audio("wav", copy=False),
        ),
        id="wav -> re-encode wav",
    ),
    pytest.param(
        {"best_audio": "mp3"},
        "opus",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False),
        ),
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
            filename="v_audio.mp3",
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
            filename="v_audio.mp3",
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
            filename="v_audio.mp3",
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
            filename="v_audio.m4a",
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
            filename="v_audio.mp3",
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
        TunnelPlan(
            processing="audio",
            urls=(AUDIO,),
            filename="v_audio.m4a",
            audio=_audio("m4a", copy=True),
        ),
        id="separate audio track is used, copy path",
    ),
    pytest.param(
        {"audio_url": AUDIO, "best_audio": "opus"},
        "best",
        "128",
        TunnelPlan(
            processing="proxy",
            urls=(AUDIO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False),
        ),
        id="separate audio track is used, proxy path",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        "mp3",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(AUDIO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="separate audio track is used, re-encode path",
    ),
    pytest.param(
        {"audio_url": AUDIO, "is_hls": True},
        "best",
        "128",
        TunnelPlan(
            processing="audio",
            urls=(AUDIO,),
            filename="v_audio.m4a",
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
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.m4a",
            audio=_audio("m4a", copy=True),
        ),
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
        convert_gif=True,
    )
    assert plan == expected


# --- choose_action + plan_action together -------------------------------------------

# (fields on the result, convert_gif, download_mode, expected plan)
PIPELINE_CASES = [
    pytest.param(
        {},
        True,
        "auto",
        RedirectPlan(url=VIDEO, filename=NAME),
        id="streamable-like -> redirect",
    ),
    pytest.param(
        {"needs_proxy": True},
        True,
        "auto",
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="tiktok-like -> proxy",
    ),
    pytest.param(
        {"needs_proxy": True, "subtitles_url": SUBS},
        True,
        "auto",
        TunnelPlan(
            processing="remux", urls=(VIDEO,), filename=NAME, subtitles_url=SUBS
        ),
        id="tiktok-like with subtitles -> remux",
    ),
    pytest.param(
        {"is_gif": True},
        True,
        "auto",
        TunnelPlan(processing="gif", urls=(VIDEO,), filename=GIF_NAME),
        id="twitter gif, convert on -> gif",
    ),
    pytest.param(
        {"is_gif": True},
        False,
        "auto",
        RedirectPlan(url=VIDEO, filename=NAME),
        id="twitter gif, convert off -> redirect to the mp4",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        True,
        "mute",
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=MUTE_NAME),
        id="separate tracks, mute -> proxy video only",
    ),
    pytest.param(
        {},
        True,
        "audio",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.m4a",
            audio=_audio("m4a", copy=True),
        ),
        id="audio mode, no hint -> copy into m4a",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "opus"},
        True,
        "mute",
        TunnelPlan(
            processing="proxy",
            urls=(VIDEO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False),
        ),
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
    plan = plan_action(
        result,
        action,
        audio_format="best",
        audio_bitrate="128",
        convert_gif=convert_gif,
    )
    assert plan == expected


# --- _picker_entry: one source item -> one picker entry -----------------------------
#
# cobalt: twitter.js lines 330-366 (the `default:` branch, several items).
#   - A photo stays a photo, a video stays a video, both as direct links.
#   - A GIF is a "gif" entry that needs a gif tunnel when convertGif is on,
#     and a plain "video" entry (its mp4) when it's off.
# The extractor reports what it saw (MediaItem); the decider chooses what to send
# (PickerEntry), because only the decider knows convert_gif.

# (source item, convert_gif, expected entry)
PICKER_ENTRY_CASES = [
    pytest.param(
        MediaItem(type="photo", url=PHOTO),
        True,
        PickerEntry(type="photo", url=PHOTO, thumb=PHOTO, filename="s_1.jpg"),
        id="photo, convert on -> direct photo",
    ),
    pytest.param(
        MediaItem(type="photo", url=PHOTO),
        False,
        PickerEntry(type="photo", url=PHOTO, thumb=PHOTO, filename="s_1.jpg"),
        id="photo, convert off -> direct photo",
    ),
    pytest.param(
        MediaItem(type="video", url=VIDEO),
        True,
        PickerEntry(type="video", url=VIDEO, filename="s_1.mp4"),
        id="video, convert on -> direct video",
    ),
    pytest.param(
        MediaItem(type="video", url=VIDEO),
        False,
        PickerEntry(type="video", url=VIDEO, filename="s_1.mp4"),
        id="video, convert off -> direct video",
    ),
    pytest.param(
        MediaItem(type="gif", url=GIF),
        True,
        PickerEntry(type="gif", url=GIF, processing="gif", filename="s_1.gif"),
        id="gif, convert on -> gif entry that needs a gif tunnel",
    ),
    pytest.param(
        MediaItem(type="gif", url=GIF),
        False,
        PickerEntry(type="video", url=GIF, filename="s_1.mp4"),
        id="gif, convert off -> direct video",
    ),
    pytest.param(
        MediaItem(type="photo", url=PHOTO, thumb="https://cdn.example/t.jpg"),
        True,
        PickerEntry(
            type="photo",
            url=PHOTO,
            thumb="https://cdn.example/t.jpg",
            filename="s_1.jpg",
        ),
        id="photo with its own thumb keeps it",
    ),
    pytest.param(
        MediaItem(type="video", url=VIDEO, thumb="https://cdn.example/t.jpg"),
        True,
        PickerEntry(
            type="video",
            url=VIDEO,
            thumb="https://cdn.example/t.jpg",
            filename="s_1.mp4",
        ),
        id="video thumb is kept",
    ),
    pytest.param(
        MediaItem(type="gif", url=GIF, thumb="https://cdn.example/t.jpg"),
        True,
        PickerEntry(
            type="gif",
            url=GIF,
            processing="gif",
            thumb="https://cdn.example/t.jpg",
            filename="s_1.gif",
        ),
        id="gif thumb is kept",
    ),
]


@pytest.mark.parametrize(("item", "convert_gif", "expected"), PICKER_ENTRY_CASES)
def test_picker_entry(
    item: MediaItem, convert_gif: bool, expected: PickerEntry
) -> None:
    assert _picker_entry(item, convert_gif=convert_gif, stem="s", number=1) == expected


def test_picker_entry_is_direct_by_default() -> None:
    assert PickerEntry(type="photo", url=PHOTO).processing is None


def test_picker_entry_number_and_stem_name_the_file() -> None:
    entry = _picker_entry(
        MediaItem(type="photo", url=PHOTO), convert_gif=True, stem="twitter_9", number=3
    )
    assert entry.filename == "twitter_9_3.jpg"


def test_picker_entry_convert_gif_is_keyword_only() -> None:
    call: Any = _picker_entry
    with pytest.raises(TypeError):
        call(MediaItem(type="gif", url=GIF), True, "s", 1)


# --- plan_action: the picker plan ---------------------------------------------------

# What ITEMS becomes with the default convert_gif=True ...
PICKER = PickerPlan(
    entries=(
        PickerEntry(type="video", url=VIDEO, filename="v_1.mp4"),
        PickerEntry(type="photo", url=PHOTO, thumb=PHOTO, filename="v_2.jpg"),
        PickerEntry(type="gif", url=GIF, processing="gif", filename="v_3.gif"),
    )
)
# ... and with convert_gif=False.
PICKER_NO_CONVERT = PickerPlan(
    entries=(
        PickerEntry(type="video", url=VIDEO, filename="v_1.mp4"),
        PickerEntry(type="photo", url=PHOTO, thumb=PHOTO, filename="v_2.jpg"),
        PickerEntry(type="video", url=GIF, filename="v_3.mp4"),
    )
)


@pytest.mark.parametrize(
    ("convert_gif", "expected"),
    [
        pytest.param(True, PICKER, id="convert on"),
        pytest.param(False, PICKER_NO_CONVERT, id="convert off"),
    ],
)
def test_plan_picker(convert_gif: bool, expected: PickerPlan) -> None:
    # One entry per item, in the extractor's order.
    plan = plan_action(
        _result(items=ITEMS),
        "picker",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=convert_gif,
    )
    assert plan == expected


def test_plan_picker_keeps_a_single_item() -> None:
    # The decider doesn't care how many items there are; the extractor decides
    # when a post is a picker.
    plan = plan_action(
        _result(items=(MediaItem(type="photo", url=PHOTO),)),
        "picker",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
    )
    assert plan == PickerPlan(
        entries=(PickerEntry(type="photo", url=PHOTO, thumb=PHOTO, filename="v_1.jpg"),)
    )


def test_plan_picker_without_a_filename_uses_a_fallback_stem() -> None:
    result = replace(_result(items=ITEMS[:1]), filename="")
    plan = plan_action(
        result,
        "picker",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
    )
    assert isinstance(plan, PickerPlan)
    assert plan.entries[0].filename == "picker_1.mp4"


def test_plan_action_convert_gif_is_keyword_only() -> None:
    call: Any = plan_action
    with pytest.raises(TypeError):
        call(_result(items=ITEMS), "picker", "mp3", "128", True)


# --- apply_overrides: alwaysProxy and localProcessing -------------------------------
#
# cobalt: match.js line 332 (`forced` turns on alwaysProxy) and match-action.js
# lines 247-262:
#   1. alwaysProxy turns a redirect into a proxy tunnel.
#   2. Then, unless the plan is HLS: `forced` makes any tunnel local, and
#      `preferred` makes a tunnel local only when it needs ffmpeg work
#      (merge, remux, mute, audio, gif).
# A redirect is never local under `preferred`: it needs no work.

REDIRECT = RedirectPlan(url=VIDEO, filename=NAME)
PROXY = TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME)
MERGE = TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME)
AUDIO_TUNNEL = TunnelPlan(
    processing="audio",
    urls=(AUDIO,),
    filename="v_audio.mp3",
    audio=_audio("mp3", copy=False),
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
            TunnelPlan(processing=processing, urls=(VIDEO,), filename=NAME),
            False,
            "preferred",
            LocalPlan(processing=processing, urls=(VIDEO,), filename=NAME),
            id=f"{processing} tunnel + preferred -> local",
        )
        for processing in ("merge", "remux", "mute", "audio", "gif")
    ],
    pytest.param(
        MERGE,
        False,
        "preferred",
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="merge keeps both urls",
    ),
    pytest.param(
        AUDIO_TUNNEL,
        False,
        "preferred",
        LocalPlan(
            processing="audio",
            urls=(AUDIO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="audio keeps its audio settings",
    ),
    # --- forced: always local, and implies always_proxy
    pytest.param(
        REDIRECT,
        False,
        "forced",
        LocalPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="redirect + forced -> proxy, then local",
    ),
    pytest.param(
        PROXY,
        False,
        "forced",
        LocalPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="proxy tunnel + forced -> local",
    ),
    pytest.param(
        MERGE,
        True,
        "forced",
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="merge tunnel + always_proxy + forced -> local",
    ),
    # --- HLS never goes local
    pytest.param(
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME, is_hls=True),
        False,
        "forced",
        TunnelPlan(processing="remux", urls=(VIDEO,), filename=NAME, is_hls=True),
        id="hls remux + forced -> stays a tunnel",
    ),
    pytest.param(
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME, is_hls=True),
        False,
        "preferred",
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME, is_hls=True),
        id="hls mute + preferred -> stays a tunnel",
    ),
    pytest.param(
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME, is_hls=True),
        True,
        "forced",
        TunnelPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME, is_hls=True),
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


# --- apply_overrides: pickers ------------------------------------------------------
#
# cobalt:
#   - alwaysProxy makes the extractor proxy every picker URL (twitter.js lines
#     336 and 357, tiktok.js line 139), except a GIF that is already a gif tunnel
#     (twitter.js lines 353-358: the gif branch comes first).
#   - localProcessing never touches a picker: match-action.js line 255 skips
#     pickers, and `forced` turns on alwaysProxy only for matchAction (match.js
#     line 332), not for the extractor that builds the picker URLs.

PICKER_PROXIED = PickerPlan(
    entries=(
        PickerEntry(type="video", url=VIDEO, processing="proxy", filename="v_1.mp4"),
        PickerEntry(
            type="photo", url=PHOTO, processing="proxy", thumb=PHOTO, filename="v_2.jpg"
        ),
        PickerEntry(type="gif", url=GIF, processing="gif", filename="v_3.gif"),
    )
)

# (input plan, always_proxy, local_processing, expected)
PICKER_OVERRIDE_CASES = [
    pytest.param(PICKER, False, "disabled", PICKER, id="no overrides -> unchanged"),
    pytest.param(
        PICKER, True, "disabled", PICKER_PROXIED, id="always_proxy -> proxy, gif kept"
    ),
    pytest.param(
        PICKER_NO_CONVERT,
        True,
        "disabled",
        PickerPlan(
            entries=(
                PickerEntry(
                    type="video", url=VIDEO, processing="proxy", filename="v_1.mp4"
                ),
                PickerEntry(
                    type="photo",
                    url=PHOTO,
                    processing="proxy",
                    thumb=PHOTO,
                    filename="v_2.jpg",
                ),
                PickerEntry(
                    type="video", url=GIF, processing="proxy", filename="v_3.mp4"
                ),
            )
        ),
        id="always_proxy, convert off -> every entry proxied",
    ),
    pytest.param(PICKER, False, "forced", PICKER, id="forced -> unchanged"),
    pytest.param(PICKER, False, "preferred", PICKER, id="preferred -> unchanged"),
    pytest.param(
        PICKER, True, "forced", PICKER_PROXIED, id="always_proxy + forced -> proxied"
    ),
    pytest.param(
        PICKER,
        True,
        "preferred",
        PICKER_PROXIED,
        id="always_proxy + preferred -> proxied",
    ),
    pytest.param(
        PICKER_PROXIED,
        True,
        "disabled",
        PICKER_PROXIED,
        id="already proxied -> unchanged",
    ),
]


@pytest.mark.parametrize(
    ("plan", "always_proxy", "local_processing", "expected"), PICKER_OVERRIDE_CASES
)
def test_apply_overrides_picker(
    plan: PickerPlan,
    always_proxy: bool,
    local_processing: LocalProcessing,
    expected: PickerPlan,
) -> None:
    result = apply_overrides(
        plan, always_proxy=always_proxy, local_processing=local_processing
    )
    assert result == expected


def test_apply_overrides_picker_returns_a_new_plan() -> None:
    # Frozen dataclasses can't change; the override must build a new plan
    # and leave the input as it was.
    apply_overrides(PICKER, always_proxy=True, local_processing="disabled")
    assert PICKER.entries[0].processing is None


# --- plan_action and apply_overrides: the picker's audio (5c) ----------------------
#
# cobalt: match-action.js lines 108-123 (`case "tiktok"`): the picker's `urls`
# becomes an audio tunnel, "proxy" + mp3 when the service serves mp3 and the
# user asked for "best", otherwise "audio" at the requested format. ADR 0006: no
# service name here; the hint is is_audio_only on a result with items, and the
# rules are the single audio action's (_audio_plan).
# Deviation: "best" without the mp3 hint copies into m4a, like the audio action;
# cobalt's picker passes "best" itself to the tunnel.


def test_picker_plan_has_no_audio_by_default() -> None:
    assert PickerPlan(entries=()).audio is None


# (fields on the result besides items, audio_format, expected audio plan)
PICKER_AUDIO_CASES = [
    pytest.param({}, "mp3", None, id="no is_audio_only -> no audio"),
    pytest.param({"best_audio": "mp3"}, "best", None, id="a hint alone is not audio"),
    pytest.param(
        {"is_audio_only": True},
        "mp3",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="mp3 requested -> re-encode",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "mp3"},
        "best",
        TunnelPlan(
            processing="proxy",
            urls=(VIDEO,),
            filename="v_audio.mp3",
            audio=_audio("mp3", copy=False),
        ),
        id="best + mp3 hint -> proxy the mp3",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "mp3"},
        "opus",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False),
        ),
        id="mp3 hint, opus requested -> re-encode",
    ),
    pytest.param(
        {"is_audio_only": True},
        "best",
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.m4a",
            audio=_audio("m4a", copy=True),
        ),
        id="best without hint -> copy into m4a (deviation)",
    ),
]


@pytest.mark.parametrize(("fields", "audio_format", "expected"), PICKER_AUDIO_CASES)
def test_plan_picker_audio(
    fields: dict[str, Any], audio_format: AudioFormat, expected: TunnelPlan | None
) -> None:
    plan = plan_action(
        _result(items=ITEMS, **fields),
        "picker",
        audio_format=audio_format,
        audio_bitrate="128",
        convert_gif=True,
    )
    # the entries don't depend on the audio
    assert plan == replace(PICKER, audio=expected)


@pytest.mark.parametrize("audio_format", ["best", "mp3", "ogg", "wav", "opus"])
@pytest.mark.parametrize("best_audio", [None, "mp3"])
def test_picker_audio_is_the_audio_action(
    audio_format: AudioFormat, best_audio: OutputAudioFormat | None
) -> None:
    # The same rules, not a copy of them: both come from _audio_plan.
    result = _result(items=ITEMS, is_audio_only=True, best_audio=best_audio)
    picker = plan_action(
        result,
        "picker",
        audio_format=audio_format,
        audio_bitrate="320",
        convert_gif=True,
    )
    audio = plan_action(
        result,
        "audio",
        audio_format=audio_format,
        audio_bitrate="320",
        convert_gif=True,
    )
    assert isinstance(picker, PickerPlan)
    assert picker.audio == audio


@pytest.mark.parametrize(
    ("always_proxy", "local_processing"),
    [
        pytest.param(False, "disabled", id="no overrides"),
        pytest.param(True, "disabled", id="always_proxy"),
        pytest.param(False, "forced", id="forced"),
        pytest.param(True, "preferred", id="always_proxy + preferred"),
    ],
)
def test_apply_overrides_keeps_the_picker_audio(
    always_proxy: bool, local_processing: LocalProcessing
) -> None:
    # Rebuilding the plan with PickerPlan(entries=...) would drop audio silently;
    # replace(plan, entries=...) keeps it. The audio is already a tunnel, so
    # alwaysProxy doesn't change it.
    plan = replace(PICKER, audio=AUDIO_TUNNEL)
    result = apply_overrides(
        plan, always_proxy=always_proxy, local_processing=local_processing
    )
    assert isinstance(result, PickerPlan)
    assert result.audio == AUDIO_TUNNEL


def test_apply_overrides_proxies_entries_and_keeps_audio() -> None:
    plan = replace(PICKER, audio=AUDIO_TUNNEL)
    result = apply_overrides(plan, always_proxy=True, local_processing="disabled")
    assert result == replace(PICKER_PROXIED, audio=AUDIO_TUNNEL)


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
    pytest.param(
        {}, {}, RedirectPlan(url=VIDEO, filename=NAME), id="defaults -> redirect"
    ),
    pytest.param(
        {"is_gif": True},
        {"convert_gif": True},
        TunnelPlan(processing="gif", urls=(VIDEO,), filename=GIF_NAME),
        id="convert_gif reaches choose_action (on)",
    ),
    pytest.param(
        {"is_gif": True},
        {"convert_gif": False},
        RedirectPlan(url=VIDEO, filename=NAME),
        id="convert_gif reaches choose_action (off)",
    ),
    pytest.param(
        {},
        {"download_mode": "mute"},
        TunnelPlan(processing="mute", urls=(VIDEO,), filename=MUTE_NAME),
        id="download_mode reaches choose_action",
    ),
    pytest.param(
        {},
        {"download_mode": "audio", "audio_format": "opus", "audio_bitrate": "320"},
        TunnelPlan(
            processing="audio",
            urls=(VIDEO,),
            filename="v_audio.opus",
            audio=_audio("opus", copy=False, bitrate="320"),
        ),
        id="audio_format and audio_bitrate reach plan_action",
    ),
    pytest.param(
        {},
        {"always_proxy": True},
        TunnelPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="always_proxy reaches apply_overrides",
    ),
    pytest.param(
        {"audio_url": AUDIO},
        {"local_processing": "preferred"},
        LocalPlan(processing="merge", urls=(VIDEO, AUDIO), filename=NAME),
        id="local_processing reaches apply_overrides (preferred)",
    ),
    pytest.param(
        {},
        {"local_processing": "forced"},
        LocalPlan(processing="proxy", urls=(VIDEO,), filename=NAME),
        id="local_processing reaches apply_overrides (forced)",
    ),
    # --- pickers
    pytest.param({"items": ITEMS}, {}, PICKER, id="items -> picker"),
    pytest.param(
        {"items": ITEMS},
        {"convert_gif": False},
        PICKER_NO_CONVERT,
        id="convert_gif reaches plan_action (picker)",
    ),
    pytest.param(
        {"items": ITEMS},
        {"always_proxy": True},
        PICKER_PROXIED,
        id="always_proxy reaches apply_overrides (picker)",
    ),
    pytest.param(
        {"items": ITEMS},
        {"local_processing": "forced"},
        PICKER,
        id="forced leaves a picker alone",
    ),
    pytest.param(
        {"items": ITEMS},
        {"download_mode": "audio"},
        PICKER,
        id="picker beats download_mode audio",
    ),
    pytest.param(
        {"items": ITEMS, "is_audio_only": True, "best_audio": "mp3"},
        {"audio_format": "best"},
        replace(
            PICKER,
            audio=TunnelPlan(
                processing="proxy",
                urls=(VIDEO,),
                filename="v_audio.mp3",
                audio=_audio("mp3", copy=False),
            ),
        ),
        id="audio_format reaches the picker audio",
    ),
    pytest.param(
        {"items": ITEMS, "is_audio_only": True},
        {"audio_bitrate": "320"},
        replace(
            PICKER,
            audio=TunnelPlan(
                processing="audio",
                urls=(VIDEO,),
                filename="v_audio.mp3",
                audio=_audio("mp3", copy=False, bitrate="320"),
            ),
        ),
        id="audio_bitrate reaches the picker audio",
    ),
]


@pytest.mark.parametrize(("fields", "changes", "expected"), DECIDE_CASES)
def test_decide(
    fields: dict[str, Any], changes: dict[str, Any], expected: Plan
) -> None:
    options = replace(BASE_OPTIONS, **changes)
    assert decide(_result(**fields), options) == expected


# --- decide: the filename follows the action (item 6, Half A) -----------------------
#
# cobalt: match-action.js lines 31-60 and 174-176 (services without
# filenameAttributes, which is all of ours):
#   - photo, hls, video: the extractor's filename, unchanged.
#   - gif:   the name without its extension, plus ".gif".
#   - mute:  "_mute" before the extension, even when the plan is a plain proxy.
#   - audio: the extractor's audio_filename plus "." and the RESOLVED format
#            ("best" has already become the hint or "m4a").
# The overrides build new plans, and each one must keep the name.

# (fields on the result, options that differ from BASE_OPTIONS, expected filename)
FILENAME_CASES = [
    # --- unchanged
    pytest.param({}, {}, NAME, id="video redirect"),
    pytest.param({"needs_proxy": True}, {}, NAME, id="video proxy"),
    pytest.param({"subtitles_url": SUBS}, {}, NAME, id="video remux"),
    pytest.param({"audio_url": AUDIO}, {}, NAME, id="video merge"),
    pytest.param({"is_photo": True}, {}, NAME, id="photo"),
    pytest.param({"is_hls": True}, {}, NAME, id="hls remux"),
    pytest.param({"is_hls": True, "audio_url": AUDIO}, {}, NAME, id="hls merge"),
    # --- gif
    pytest.param({"is_gif": True}, {}, GIF_NAME, id="gif, convert on -> .gif"),
    pytest.param(
        {"is_gif": True}, {"convert_gif": False}, NAME, id="gif, convert off -> .mp4"
    ),
    # --- mute
    pytest.param({}, {"download_mode": "mute"}, MUTE_NAME, id="mute single file"),
    pytest.param(
        {"audio_url": AUDIO},
        {"download_mode": "mute"},
        MUTE_NAME,
        id="mute proxy branch still gets _mute",
    ),
    pytest.param({"is_hls": True}, {"download_mode": "mute"}, MUTE_NAME, id="mute hls"),
    # --- audio: the resolved format, never "best"
    pytest.param({}, {"download_mode": "audio"}, "v_audio.mp3", id="audio mp3 -> .mp3"),
    pytest.param(
        {"best_audio": "mp3"},
        {"download_mode": "audio", "audio_format": "best"},
        "v_audio.mp3",
        id="audio best + mp3 hint -> .mp3",
    ),
    pytest.param(
        {},
        {"download_mode": "audio", "audio_format": "best"},
        "v_audio.m4a",
        id="audio best, no hint -> .m4a",
    ),
    pytest.param(
        {"is_hls": True, "best_audio": "mp3"},
        {"download_mode": "audio", "audio_format": "opus"},
        "v_audio.opus",
        id="audio hls opus -> .opus",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "opus"},
        {"audio_format": "best"},
        "v_audio.opus",
        id="audio-only media uses the audio name",
    ),
    pytest.param(
        {"is_audio_only": True},
        {"download_mode": "mute"},
        "v_audio.mp3",
        id="audio-only media cancels mute, so no _mute",
    ),
    # --- the overrides keep the name
    pytest.param({}, {"always_proxy": True}, NAME, id="always_proxy redirect -> proxy"),
    pytest.param(
        {}, {"local_processing": "forced"}, NAME, id="forced redirect -> local"
    ),
    pytest.param(
        {"audio_url": AUDIO},
        {"local_processing": "preferred"},
        NAME,
        id="preferred merge -> local",
    ),
    pytest.param(
        {},
        {"download_mode": "mute", "local_processing": "forced"},
        MUTE_NAME,
        id="forced mute -> local keeps _mute",
    ),
    pytest.param(
        {},
        {"download_mode": "audio", "local_processing": "preferred"},
        "v_audio.mp3",
        id="preferred audio -> local keeps the audio name",
    ),
    pytest.param(
        {"is_gif": True},
        {"always_proxy": True, "local_processing": "forced"},
        GIF_NAME,
        id="forced gif -> local keeps .gif",
    ),
]


@pytest.mark.parametrize(("fields", "changes", "expected"), FILENAME_CASES)
def test_decide_filename(
    fields: dict[str, Any], changes: dict[str, Any], expected: str
) -> None:
    plan = decide(_result(**fields), replace(BASE_OPTIONS, **changes))
    assert not isinstance(plan, PickerPlan)
    assert plan.filename == expected


# (fields on the result besides items, options that differ, expected track filename)
PICKER_FILENAME_CASES = [
    pytest.param(
        {"is_audio_only": True},
        {"audio_format": "best"},
        "v_audio.m4a",
        id="best, no hint -> .m4a",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "mp3"},
        {"audio_format": "best"},
        "v_audio.mp3",
        id="best + mp3 hint -> .mp3",
    ),
    pytest.param(
        {"is_audio_only": True, "best_audio": "mp3"},
        {"audio_format": "opus"},
        "v_audio.opus",
        id="opus requested -> .opus",
    ),
    pytest.param(
        {"is_audio_only": True},
        {"always_proxy": True},
        "v_audio.mp3",
        id="always_proxy keeps the track name",
    ),
]


@pytest.mark.parametrize(("fields", "changes", "expected"), PICKER_FILENAME_CASES)
def test_decide_picker_audio_filename(
    fields: dict[str, Any], changes: dict[str, Any], expected: str
) -> None:
    plan = decide(_result(items=ITEMS, **fields), replace(BASE_OPTIONS, **changes))
    assert isinstance(plan, PickerPlan)
    assert plan.audio is not None
    assert plan.audio.filename == expected


# --- filename attributes: the style decides the name (ADR 0009 Half B) ---

from social_downloader.domain.filename import FilenameAttributes  # noqa: E402

_ATTRS = FilenameAttributes(service="tumblr", id="7", title="Hi", author="bob")


def test_attributes_name_a_video_with_the_style() -> None:
    result = replace(_result(), filename_attributes=_ATTRS)
    plan = plan_action(
        result,
        "video",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
        filename_style="pretty",
    )
    assert isinstance(plan, RedirectPlan)
    assert plan.filename == "Hi - bob (tumblr).mp4"


def test_attributes_name_a_muted_video_with_the_mute_tag() -> None:
    result = replace(_result(), filename_attributes=_ATTRS)
    plan = plan_action(
        result,
        "mute",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
        filename_style="classic",
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.filename == "tumblr_7_mute.mp4"


def test_attributes_name_audio_and_the_format_is_added() -> None:
    result = replace(_result(is_audio_only=True), filename_attributes=_ATTRS)
    plan = plan_action(
        result,
        "audio",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
        filename_style="nerdy",
    )
    assert isinstance(plan, TunnelPlan)
    assert plan.filename == "Hi - bob (tumblr, 7).mp3"


def test_decide_passes_the_style_and_keeps_plain_names_without_attributes() -> None:
    options = DecideOptions(
        convert_gif=True,
        download_mode="auto",
        audio_format="mp3",
        audio_bitrate="128",
        always_proxy=False,
        local_processing="disabled",
        filename_style="basic",
    )
    styled = decide(replace(_result(), filename_attributes=_ATTRS), options)
    assert isinstance(styled, RedirectPlan)
    assert styled.filename == "Hi - bob ().mp4"
    plain = decide(_result(), options)
    assert isinstance(plain, RedirectPlan)
    assert plain.filename == NAME


def test_picker_entries_keep_their_thumbnails() -> None:
    items = (
        MediaItem(type="photo", url=PHOTO, thumb="https://cdn.example/t1.jpg"),
        MediaItem(type="video", url=VIDEO),
    )
    plan = plan_action(
        replace(_result(), items=items),
        "picker",
        audio_format="mp3",
        audio_bitrate="128",
        convert_gif=True,
    )
    assert isinstance(plan, PickerPlan)
    assert [e.thumb for e in plan.entries] == ["https://cdn.example/t1.jpg", None]

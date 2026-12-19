import pytest

from social_downloader.domain.filename import (
    gif_filename,
    mute_filename,
    split_extension,
)

# --- split_extension: cobalt's splitFilenameExtension (misc/utils.js lines 57-66) ---
#
# The extension is everything after the LAST dot. With no dot at all, the whole
# string is the name and the extension is empty. Unlike pathlib, a leading dot is
# not a "hidden file": ".mp4" is an empty name with the extension "mp4".

# (filename, expected (name, extension))
SPLIT_CASES = [
    pytest.param("v.mp4", ("v", "mp4"), id="name and extension"),
    pytest.param("a.b.mp4", ("a.b", "mp4"), id="only the last dot splits"),
    pytest.param("abc", ("abc", ""), id="no dot -> whole name, no extension"),
    pytest.param(".mp4", ("", "mp4"), id="leading dot -> empty name"),
    pytest.param("a.", ("a", ""), id="trailing dot -> empty extension"),
    pytest.param("", ("", ""), id="empty string"),
    pytest.param(
        "tiktok_bob.smith_123.mp4",
        ("tiktok_bob.smith_123", "mp4"),
        id="a dot inside the name is kept",
    ),
]


@pytest.mark.parametrize(("filename", "expected"), SPLIT_CASES)
def test_split_extension(filename: str, expected: tuple[str, str]) -> None:
    assert split_extension(filename) == expected


# --- gif_filename: match-action.js lines 58-60 --------------------------------------
#
# The old extension is dropped and ".gif" is added, whatever the extension was.

# (filename, expected)
GIF_CASES = [
    pytest.param("twitter_1.mp4", "twitter_1.gif", id="mp4 -> gif"),
    pytest.param("abc", "abc.gif", id="no extension -> gif added"),
    pytest.param("a.b.mp4", "a.b.gif", id="only the last extension is replaced"),
    pytest.param("clip.gif", "clip.gif", id="already gif -> unchanged"),
]


@pytest.mark.parametrize(("filename", "expected"), GIF_CASES)
def test_gif_filename(filename: str, expected: str) -> None:
    assert gif_filename(filename) == expected


# --- mute_filename: match-action.js lines 55-57 -------------------------------------
#
# "_mute" goes between the name and the extension.
# Deviation: with no extension, cobalt writes "abc_mute." (a trailing dot); we
# write "abc_mute". No extractor of ours gives a video name without an extension.

# (filename, expected)
MUTE_CASES = [
    pytest.param(
        "tiktok_bob_1.mp4", "tiktok_bob_1_mute.mp4", id="suffix before extension"
    ),
    pytest.param("a.b.mp4", "a.b_mute.mp4", id="only the last dot splits"),
    pytest.param("abc", "abc_mute", id="no extension -> no trailing dot (deviation)"),
    pytest.param("a.", "a_mute", id="trailing dot -> no trailing dot (deviation)"),
]


@pytest.mark.parametrize(("filename", "expected"), MUTE_CASES)
def test_mute_filename(filename: str, expected: str) -> None:
    assert mute_filename(filename) == expected


# --- create_filename: cobalt's createFilename (processing/create-filename.js) ---

from social_downloader.domain.filename import (  # noqa: E402
    FilenameAttributes,
    create_filename,
    sanitize_string,
)
from social_downloader.domain.options import FilenameStyle  # noqa: E402

FULL = FilenameAttributes(
    service="newgrounds",
    id="42",
    title="My Movie",
    author="bob",
    resolution="720p",
    quality_label="720p",
)
MINIMAL = FilenameAttributes(service="tumblr", id="7", title="Hi")

# (attributes, style, audio_only, muted, expected)
CREATE_CASES = [
    pytest.param(FULL, "classic", False, False, "newgrounds_42_720p.mp4", id="classic"),
    pytest.param(
        FULL, "classic", False, True, "newgrounds_42_720p_mute.mp4", id="classic mute"
    ),
    pytest.param(
        FULL, "classic", True, False, "newgrounds_42_audio", id="classic audio"
    ),
    pytest.param(FULL, "basic", False, False, "My Movie - bob (720p).mp4", id="basic"),
    pytest.param(
        FULL, "basic", False, True, "My Movie - bob (720p, mute).mp4", id="basic mute"
    ),
    pytest.param(FULL, "basic", True, False, "My Movie - bob", id="basic audio"),
    pytest.param(
        FULL,
        "pretty",
        False,
        False,
        "My Movie - bob (720p, newgrounds).mp4",
        id="pretty",
    ),
    pytest.param(
        FULL, "pretty", True, False, "My Movie - bob (newgrounds)", id="pretty audio"
    ),
    pytest.param(
        FULL,
        "nerdy",
        False,
        False,
        "My Movie - bob (720p, newgrounds, 42).mp4",
        id="nerdy",
    ),
    pytest.param(
        FULL, "nerdy", True, False, "My Movie - bob (newgrounds, 42)", id="nerdy audio"
    ),
    pytest.param(
        MINIMAL, "classic", False, False, "tumblr_7.mp4", id="classic, no optional"
    ),
    pytest.param(MINIMAL, "basic", False, False, "Hi ().mp4", id="basic, no optional"),
    pytest.param(MINIMAL, "basic", False, True, "Hi (mute).mp4", id="basic, only mute"),
    pytest.param(
        MINIMAL, "pretty", False, False, "Hi (tumblr).mp4", id="pretty, no optional"
    ),
    pytest.param(
        MINIMAL, "nerdy", False, False, "Hi (tumblr, 7).mp4", id="nerdy, no optional"
    ),
    pytest.param(
        MINIMAL, "nerdy", True, False, "Hi (tumblr, 7)", id="nerdy audio, no author"
    ),
]


@pytest.mark.parametrize(
    ("attributes", "style", "audio_only", "muted", "expected"), CREATE_CASES
)
def test_create_filename(
    attributes: FilenameAttributes,
    style: FilenameStyle,
    audio_only: bool,
    muted: bool,
    expected: str,
) -> None:
    assert (
        create_filename(
            attributes, style, is_audio_only=audio_only, is_audio_muted=muted
        )
        == expected
    )


def test_sanitize_replaces_windows_characters_and_drops_control_characters() -> None:
    assert sanitize_string('a<b>c:d"e/f\\g|h?i*j') == "a＜b＞c：d＂e／f＼g｜h？i＊j"
    assert sanitize_string("a\x00b\x1fc\x7fd\x9fe") == "abcde"


def test_title_and_author_are_sanitized_in_the_name() -> None:
    attributes = FilenameAttributes(service="tumblr", id="1", title="a/b", author="c:d")
    name = create_filename(
        attributes, "basic", is_audio_only=True, is_audio_muted=False
    )
    assert name == "a／b - c：d"

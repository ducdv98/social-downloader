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

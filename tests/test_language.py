"""domain/language.py: the ISO 639 tables and convert_language_code.

cobalt: api/src/misc/language-codes.js (lines 2-40 the table, 42-44 the
reverse, 51-54 convertLanguageCode). The function swaps the length: 2 letters
become 3, 3 letters become 2.
"""

import pytest

from social_downloader.domain.language import (
    ISO_639_1_TO_2,
    ISO_639_2_TO_1,
    convert_language_code,
)

# --- The tables ------------------------------------------------------------------


def test_table_has_cobalts_183_pairs() -> None:
    assert len(ISO_639_1_TO_2) == 183


def test_table_shape() -> None:
    for short, long in ISO_639_1_TO_2.items():
        assert len(short) == 2 and short.isascii() and short.islower(), short
        assert len(long) == 3 and long.isascii() and long.islower(), long


# (2 letters, 3 letters): a few rows read straight from cobalt's table
TABLE_SPOT_CASES = [
    pytest.param("en", "eng", id="en"),
    pytest.param("vi", "vie", id="vi"),
    pytest.param("zh", "zho", id="zh (the /T code, not chi)"),
    pytest.param("fr", "fra", id="fr (the /T code, not fre)"),
    pytest.param("de", "deu", id="de (the /T code, not ger)"),
    pytest.param("aa", "aar", id="first pair"),
    pytest.param("zu", "zul", id="last pair"),
]


@pytest.mark.parametrize(("short", "long"), TABLE_SPOT_CASES)
def test_table_spot_checks(short: str, long: str) -> None:
    assert ISO_639_1_TO_2[short] == long


def test_reverse_table_is_the_exact_inverse() -> None:
    # No 3-letter code appears twice, so nothing is lost when reversing.
    assert len(ISO_639_2_TO_1) == len(ISO_639_1_TO_2)
    for short, long in ISO_639_1_TO_2.items():
        assert ISO_639_2_TO_1[long] == short


# --- convert_language_code ------------------------------------------------------

# (input, expected); ids start with the spec's step
CONVERT_CASES = [
    # 3: two letters become three
    pytest.param("en", "eng", id="3 two letters -> three"),
    pytest.param("vi", "vie", id="3 vi -> vie"),
    # 3: three letters become two
    pytest.param("eng", "en", id="3 three letters -> two"),
    pytest.param("vie", "vi", id="3 vie -> vi"),
    # 1: the part before the first "-", then before the first "_"
    pytest.param("en-US", "eng", id="1 region after -"),
    pytest.param("pt_BR", "por", id="1 region after _"),
    pytest.param("zh-Hans", "zho", id="1 script after -"),
    pytest.param("es-419", "spa", id="1 numeric region"),
    pytest.param("eng-US", "en", id="1 TikTok's own label shape"),
    pytest.param("en_US-x", "eng", id="1 - is split first, then _"),
    # 2: lower case before the lookup
    pytest.param("EN", "eng", id="2 upper case"),
    pytest.param("Eng-us", "en", id="2 mixed case, three letters"),
    # 3: unknown or wrong length gives None (cobalt: null)
    pytest.param("xx", None, id="3 unknown two letters"),
    pytest.param("xxx", None, id="3 unknown three letters"),
    pytest.param("fre", None, id="3 the /B code isn't in the table"),
    pytest.param("fil", None, id="3 a 639-2 code with no 639-1 twin"),
    pytest.param("e", None, id="3 one letter"),
    pytest.param("engl", None, id="3 four letters"),
    pytest.param("none", None, id="3 'none' converts to nothing as well"),
    pytest.param("419", None, id="3 digits only"),
    pytest.param("", None, id="3 empty"),
    pytest.param("-en", None, id="3 nothing before the -"),
    pytest.param("_en", None, id="3 nothing before the _"),
]


@pytest.mark.parametrize(("code", "expected"), CONVERT_CASES)
def test_convert_language_code(code: str, expected: str | None) -> None:
    assert convert_language_code(code) == expected


def test_round_trip_for_every_pair() -> None:
    for short, long in ISO_639_1_TO_2.items():
        assert convert_language_code(short) == long
        assert convert_language_code(long) == short

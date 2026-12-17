"""Every error code the API sends has an English text in the web client (10.6).

The web client keeps its texts in `web/src/save/errors.ts`, keyed by the full
code (`error.api.` plus the enum value). A code without a text still shows the
generic message with the code in brackets, so a missing entry is not a crash;
this test makes it a failing build instead of a vague message.
"""

from pathlib import Path

import pytest

from social_downloader.api.errors import ApiErrorCode
from social_downloader.domain.apikey import AuthErrorCode
from social_downloader.domain.errors import ErrorCode
from social_downloader.domain.session import SessionErrorCode

MESSAGES = Path(__file__).parents[1] / "web" / "src" / "save" / "errors.ts"

SERVER_CODES = sorted(
    {
        code.value
        for enum in (ErrorCode, ApiErrorCode, AuthErrorCode, SessionErrorCode)
        for code in enum
    }
)


@pytest.mark.parametrize("code", SERVER_CODES)
def test_every_server_code_has_a_web_text(code: str) -> None:
    assert f"'error.api.{code}'" in MESSAGES.read_text(encoding="utf-8")

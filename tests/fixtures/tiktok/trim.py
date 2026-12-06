"""Trim a saved TikTok page down to the one part the extractor reads.

A real page is about 430 KB and carries data about whoever fetched it
(IP-like strings, the visitor's region). The fixture keeps only the
rehydration <script> with {"__DEFAULT_SCOPE__": {"webapp.video-detail": ...}}.

Every "/" inside the JSON is written as \\u002F, the same as on the real page.
JSON only allows "/" inside strings, so this is safe, and it also means no
string in the data can close the <script> tag early.

Re-record from the repo root (APP_USER_AGENT is in infra/http.py; with the
browser user agent, TikTok may answer a "Please wait..." challenge page instead,
see ADR 0015):
    curl -sS -A "<APP_USER_AGENT>" -o page.html \\
        https://www.tiktok.com/@i/video/<post id>
    uv run python tests/fixtures/tiktok/trim.py page.html \\
        tests/fixtures/tiktok/<name>.html
"""

import json
import sys
from pathlib import Path

START = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
END = "</script>"


def trim(html: str) -> str:
    raw = html.split(START, 1)[1].split(END, 1)[0]
    detail = json.loads(raw)["__DEFAULT_SCOPE__"]["webapp.video-detail"]
    data = json.dumps(
        {"__DEFAULT_SCOPE__": {"webapp.video-detail": detail}},
        ensure_ascii=False,
        indent=1,
    ).replace("/", "\\u002F")
    return (
        "<!DOCTYPE html>\n<html><head>\n"
        f"{START}{data}{END}\n"
        "</head><body></body></html>\n"
    )


def main() -> None:
    source, target = sys.argv[1], sys.argv[2]
    page = Path(source).read_text(encoding="utf-8")
    Path(target).write_text(trim(page), encoding="utf-8")


if __name__ == "__main__":
    main()

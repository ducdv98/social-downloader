"""Trim a saved Facebook page down to the fields the extractor reads.

A real page is about 1 MB and carries per-visit data (nonces, tokens). The fixture
keeps only the <title> and every "browser_native_hd_url" / "browser_native_sd_url"
field, in page order and with the page's own escapes (\\/ and \\u0025), inside one
small <script>. Page order matters: a reel page also holds the next reels, and the
extractor reads the first field of each kind (ADR 0030).

Re-record from the repo root, sending every header in _HEADERS
(extractors/facebook.py) with curl -H, and following redirects (-L):
    curl -sS -L -H "user-agent: <GENERIC_USER_AGENT>" -H "accept: ..." \\
        -o page.html https://www.facebook.com/reel/<id>
    uv run python tests/fixtures/facebook/trim_facebook.py page.html \\
        tests/fixtures/facebook/<name>.html
"""

import re
import sys
from pathlib import Path

FIELD = re.compile(r'"browser_native_(?:hd|sd)_url":(?:".*?"|null)')
TITLE = re.compile(r"<title>(.*?)</title>", re.DOTALL)


def trim(html: str) -> str:
    fields = ",\n".join("{" + m.group(0) + "}" for m in FIELD.finditer(html))
    title = TITLE.search(html)
    return (
        "<!DOCTYPE html>\n<html><head>\n"
        f"<title>{title.group(1) if title else ''}</title>\n"
        f'<script type="application/json">[\n{fields}\n]</script>\n'
        "</head><body></body></html>\n"
    )


def main() -> None:
    source, target = sys.argv[1], sys.argv[2]
    page = Path(source).read_text(encoding="utf-8")
    Path(target).write_text(trim(page), encoding="utf-8")


if __name__ == "__main__":
    main()

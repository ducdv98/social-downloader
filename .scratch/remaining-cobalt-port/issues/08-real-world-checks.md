# 08: Live checks for services never seen working

Status: ready-for-human

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** Open questions 93, 100, 102, 103, 104. Run each service with one real link from a machine that is not blocked, replace hand-made test pages with recorded responses where the shape differed, and fix what drifts. Needs the owner's cookies for YouTube, Instagram, Reddit and Twitter, so some parts are `ready-for-human`.

**Blocked by:** Owner-provided credentials for YouTube, Instagram and Reddit. Authenticated Twitter also needs extractor support for the `twitter` cookie entry.

## Acceptance criteria

- [x] A table in PROGRESS: service, date, result (works, blocked with its error code, or fixed)
- [ ] YouTube checked with cookies: the real `formats` shape (`format_note`, `language`) replaces the guess in `domain/youtube.py`
- [x] Dailymotion subtitles verified through live downloads
- [ ] Bilibili chunk reader verified through a live download. The successful sample used a probe-only override.
- [x] Each fix has a test built from a recorded answer
- [x] `BLOCKED` in the live suite only lists services still blocked
- [x] Tests, ruff and mypy are green
- [ ] Instagram, Reddit and Twitter checked with credentials

## Owner follow-up

Set `COOKIE_PATH` to the absolute path of a private JSON file. Each service key
maps to a list of strings, with each string formatted as a Cookie header
(`name=value; name=value`). Run from an owner-controlled network where the
accounts can access the test posts.

| Key | Values |
|---|---|
| `youtube` | The signed-in `.youtube.com` Cookie header, including the session cookies supplied by the browser such as `SAPISID` and the `__Secure-1PSID` and `__Secure-3PSID` families. |
| `instagram` | The signed-in `www.instagram.com` Cookie header, including `sessionid`, `csrftoken` and `ds_user_id`. |
| `reddit` | `client_id=<OAuth app ID>; client_secret=<OAuth app secret>; refresh_token=<account refresh token>`. |
| `twitter` | A signed-in X Cookie header with `auth_token` and `ct0` for cobalt's authenticated GraphQL flow. The Python port currently uses syndication and has no authenticated GraphQL path. Run the Twitter row as a baseline, then rerun it after that path is wired. |

```bash
export COOKIE_PATH=/absolute/path/to/cookies.json
uv run pytest -m live tests/live/test_services_live.py -k 'youtube or instagram or reddit' -rA
uv run pytest -m live tests/live/test_services_live.py -k twitter -rA
```

The report should show `PASSED` for each authenticated check before its box is
ticked. Once YouTube passes, run the same yt-dlp adapter the app uses and record
the format fields with their original values and missing fields preserved.

```bash
uv run python - <<'PY'
import json
import os
from pathlib import Path

from social_downloader.extractors.youtube import ytdlp_fetch
from social_downloader.infra.cookies import CookieStore

handle = CookieStore.load(Path(os.environ["COOKIE_PATH"])).get("youtube")
assert handle is not None, "COOKIE_PATH needs a youtube entry"
info = ytdlp_fetch("vPwaXytZcgI", str(handle.cookie))
fields = ("format_id", "vcodec", "acodec", "format_note", "language")
print(json.dumps([{key: row[key] for key in fields if key in row}
                  for row in info["formats"]], indent=2))
PY
```

Use those recorded fields for a regression test and update the format
normalization if its assumptions differ. Newgrounds and Snapchat still need a
live check from a network that can reach their public test posts.

# 08: Live checks for services never seen working

Status: ready-for-agent

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** Open questions 93, 100, 102, 103, 104. Run each service with one real link from a machine that is not blocked, replace hand-made test pages with recorded responses where the shape differed, and fix what drifts. Needs the owner's cookies for YouTube, Instagram, Reddit and Twitter, so some parts are `ready-for-human`.

**Blocked by:** None

## Acceptance criteria

- [ ] A table in PROGRESS: service, date, result (works, blocked with its error code, or fixed)
- [ ] YouTube checked with cookies: the real `formats` shape (`format_note`, `language`) replaces the guess in `domain/youtube.py`
- [ ] Dailymotion subtitles and the Bilibili chunked path are tried live
- [ ] Each fix has a test built from a recorded answer
- [ ] `BLOCKED` in the live suite only lists services still blocked
- [ ] Tests, ruff and mypy are green

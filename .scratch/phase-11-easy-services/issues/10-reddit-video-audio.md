# 10: Reddit posts: video with audio, gifs and images

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Reddit post link returns the right thing: a merged video with its separate audio track, a gif, or an image. A short link is resolved first and over-limit videos are refused.

**Blocked by:** 09

**Status:** ready-for-agent

- [ ] Config, patterns and short-link resolution for reddit.com and redd.it
- [ ] Authenticated API request with the access token from ticket 09; a missing token returns the same error cobalt gives
- [ ] Video posts return a merge plan, gifs and images a redirect
- [ ] Over-limit returns content.too_long; deleted or empty posts return `fetch.empty`
- [ ] respx tests cover each post type and errors
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made

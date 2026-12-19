# 01: Pinterest pins

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A pinterest.com pin link, or a pin.it short link, returns a working redirect to the pin's video, or to its photo or gif when there is no video. A deleted pin returns a clear 'nothing found' error. Cobalt sets a plain filename here, so this ticket does not use filename attributes.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Service config, aliases, patterns and tester recognise full pin links (including the `name--id` form) and short links
- [ ] A short link is resolved through its redirect before extraction
- [ ] A video pin returns its .mp4 redirect; an image pin returns a .jpg or .gif redirect
- [ ] A "PinNotFound" page returns `fetch.empty`; a network failure returns `fetch.fail`
- [ ] respx tests cover video, photo, gif, short link and not-found
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made

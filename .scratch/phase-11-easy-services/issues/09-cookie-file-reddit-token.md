# 09: Cookies from a file, proven by the Reddit OAuth token

**Mode:** [mentor] new concept: full big picture and exact spec, the owner writes the code (ADR 0036)

**What to build:** The operator can supply a JSON cookie file (COOKIE_PATH) with one list of cookie strings per service. Invalid entries are set aside and written back unchanged, a service picks a cookie, values it adds (like a token and its expiry) are written back, and Set-Cookie answers update the stored cookie. Reddit proves it: it exchanges the stored client id, secret and refresh token for an access token, caches it until it expires and refreshes it afterwards. Without a cookie file nothing breaks.

**Blocked by:** 02, 04

**Status:** ready-for-agent

- [ ] `COOKIE_PATH` setting; the file is read at startup with a clear log line for each ignored entry
- [ ] A cookie class parses `key=value; key=value` strings and can update values
- [ ] `Set-Cookie` parsing updates the stored cookie; changes are flushed on an interval only when something changed, and safely with several workers (decision recorded in an ADR)
- [ ] Reddit access token is fetched with the OAuth refresh-token request and reused until `expiry`
- [ ] Tests cover bad files, unknown services, update and write-back, token reuse and refresh
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made

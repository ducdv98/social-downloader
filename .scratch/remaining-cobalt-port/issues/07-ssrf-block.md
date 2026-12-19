# 07: Block private addresses (our hardening, not cobalt)

Status: ready-for-agent

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** Open question 99. A pure function in `domain` says whether an address is private, loopback or link-local. The proxy path and the internal tunnel check it after DNS resolution and refuse with an error. A setting allows loopback so local CDN fixtures keep working in tests. The ADR says plainly that cobalt does not do this.

**Blocked by:** None

## Acceptance criteria

- [ ] Table tests for IPv4, IPv6, mapped IPv4 in IPv6, link-local, loopback and public addresses
- [ ] A tunnel to a URL that resolves to 10.x, 169.254.x or ::1 is refused; a public one works
- [ ] A redirect from a public URL to a private one is refused too
- [ ] The loopback switch is on in the test suite and off by default
- [ ] ADR (0045) written; open question 99 is resolved
- [ ] Tests, ruff and mypy are green

# 0010: Twitter uses the syndication API only; GraphQL is deferred

- **Status:** Accepted (revisit when `TweetDetail` answers again, or in Phase 9)
- **Date:** 2026-12-04

## Context
cobalt's Twitter extractor has two sources (`twitter.js:210-243`):

1. **GraphQL `TweetDetail`** (`api.x.com/graphql/4Siu98E55GquhG52zHdY5w/TweetDetail`),
   called with a guest token. On `403` or `429` it fetches a new token and retries;
   on `404` it retries with the same token (plus login cookies, if configured).
2. **Syndication** (`cdn.syndication.twimg.com/tweet-result`), the embed API, used
   only when GraphQL gives no media or an error:

   ```js
   // if graphql requests fail, then resort to tweet embed api
   if (!media || 'error' in media) {
       tweet = await requestSyndication(dispatcher, id);
       ...
       media = tweet?.mediaDetails ?? media;
   }
   ```

We ported syndication first (Phase 4, items 4a to 4c and 5b). GraphQL `TweetDetail`
was checked with a fresh guest token and cobalt's exact request (URL hash, headers,
`features`, `fieldToggles`) three times: 2026-12-03, and twice on 2026-12-04. Every
test tweet got `404` with an empty body. cobalt's `twitter.js` has not changed since
2025-12-20, so anonymous cobalt also gets its media from syndication today (at least
from this machine's IP).

## Options considered
1. **Port GraphQL now, without a working endpoint.** The request is easy to copy,
   but the response parser (`extractGraphqlMedia`, `__typename` checks, reposts,
   `TweetWithVisibilityResults`) could only be tested against JSON we write by hand.
   Those tests would check our guesses, not Twitter's real answers.
2. **Defer GraphQL and keep syndication as the only source.** Everything the API
   offers today keeps working, and Phase 5 (tunnels) can start.

## Decision
Option 2.

- `TwitterExtractor.extract` keeps its current order: guest token, then syndication.
- The guest token request stays, although nothing uses the token yet. cobalt also
  returns `fetch.fail` when there is no token, before it tries syndication
  (`twitter.js:213-214`), so the visible behaviour stays the same as cobalt's, and
  GraphQL can be added later without changing the error a user sees.
- No GraphQL code, models or hand-made fixtures are added.

## Consequences
- Lost compared to a working GraphQL: the specific error codes cobalt reads from it
  (`content.post.private` for `Protected`, `content.post.age` for `NsfwLoggedOut`,
  `content.post.unavailable`; `twitter.js:177-193`). We answer `fetch.empty` for
  those tweets instead. Today cobalt does the same, because its GraphQL call fails.
- Also lost: `needsFixing` (it needs media ids, which only GraphQL sends) and login
  cookies (we have no cookie manager). Both are in open question 28.
- Cards (`parseCard`) are not covered by this ADR: cobalt uses them for syndication
  too, so they stay open question 26.
- Revisit: when a check shows `TweetDetail` answering `200` again, record a real
  answer as a fixture and port `requestTweet`, the `403/404/429` retry and
  `extractGraphqlMedia` in front of the syndication call.

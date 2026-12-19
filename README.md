# social-downloader

Paste a social media link, get the media back. A Python port of the [cobalt](https://github.com/imput-net/cobalt) API.

> Learning project: built step by step to learn Python, with industry-standard tooling (typed, tested, deployable). Not usable yet. See `docs/ROADMAP.md` for progress.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```sh
uv sync                       # create .venv and install dependencies
uv run pre-commit install     # enable git hooks (once per clone)
```

### Outbound proxy

Set `HTTP_PROXY` for HTTP destinations and `HTTPS_PROXY` for HTTPS destinations
in the API process environment. Set `NO_PROXY` to a comma-separated list of hosts
that should be reached directly. HTTPX reads these variables when the API starts.
ffmpeg always connects directly to the internal tunnel on `127.0.0.1`.

## Checks

```sh
uv run ruff check             # lint
uv run ruff format --check    # formatting (drop --check to apply)
uv run mypy src tests         # types (strict)
uv run pytest                 # tests
```

The same checks run in CI on every push to `main` and every pull request.

### Live tests

`tests/live/` asks the real services, one link each, through the whole app. They are off
by default (`-m 'not live'` in `pyproject.toml`), because a service changing its site is
not a bug in our code and must not block a pull request.

```sh
uv run pytest -m live -rA     # every service; the id of each row is the service key
uv run pytest -m live -k vimeo
```

A service that answers with a "blocked or not logged in" code on this machine (YouTube's
bot check, Reddit's OAuth, Newgrounds' challenge) is reported as skipped with the code.
`.github/workflows/live.yml` runs them every day and on demand; to add a service, add one
row to `LIVE_LINKS`. The YouTube extractor needs a JavaScript runtime (`deno` or `node`).

## Web client

An Angular 22 client in `web/`: paste a link, get the file, the same way cobalt's web app uses its API. It talks to the API over HTTP only, and imports no Python code. Requires Node 24 and pnpm 10. See ADR 0032.

```sh
cd web
pnpm install                  # install dependencies (once per clone)
pnpm start                    # dev server on http://localhost:4200
pnpm lint                     # ESLint (angular-eslint)
pnpm format:check             # Prettier (pnpm format to apply)
pnpm test --watch=false       # Vitest
pnpm build                    # static files in dist/social-downloader-web/browser
```

The API address is fixed at build time by `WEB_DEFAULT_API` (the `define` option in `web/angular.json`, default `http://localhost:9000`); the client keeps only its origin. To build for another API:

```sh
pnpm build --define "WEB_DEFAULT_API='https://api.example.com'"
```

The `web` job in CI runs the same checks.

## Run the whole stack

`compose.yaml` runs the API, Redis and the web client (nginx with a Content Security Policy, ADR 0035). The API answers only the web client's origin (`CORS_URL`, ADR 0024).

```sh
# .env, once (never commit it)
echo "TUNNEL_HMAC_KEY=$(openssl rand -hex 32)" >> .env
echo "RATE_SALT=$(openssl rand -hex 32)" >> .env

docker compose up --build --wait   # web on http://localhost:8080, API on http://localhost:9000
docker compose down
```

To use the compose API from `pnpm start` instead, allow every origin: `CORS_WILDCARD=1 CORS_URL= docker compose up -d`.

End-to-end smoke tests (Playwright) run against the running stack:

```sh
cd web
pnpm exec playwright install chromium   # once
pnpm e2e                                # offline part: headers, CSP, SPA fallback, an API error through CORS
E2E_ONLINE=1 pnpm e2e                   # also fetches a real Streamable video (redirect and tunnel)
```

`E2E_BASE_URL` and `E2E_API_URL` point the tests at other ports. The `e2e` job in CI builds both images, starts the stack and runs the offline part.

## Load smoke check

A quick check that the deployed stack (two workers and Redis in `compose.yaml`) stays correct under many requests at once. It never calls an outside service. Not part of CI. See ADR 0029.

```sh
docker compose up -d --build                         # needs TUNNEL_HMAC_KEY and RATE_SALT in .env
uv run python -m social_downloader.loadcheck ratelimit   # every worker counts against one limit

RATELIMIT_MAX=100000 docker compose up -d            # raise the limit for the latency run
uv run python -m social_downloader.loadcheck latency      # 1000 requests per path, 50 in flight
uv run python -m social_downloader.loadcheck latency --requests 300 --concurrency 1   # baseline
docker compose up -d                                 # back to the default limit
```

Exit code 0 means OK, 1 means problems (each printed as `FAIL: ...`), 2 means the server can't be reached.

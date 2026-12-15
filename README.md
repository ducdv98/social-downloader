# social-downloader

Paste a social media link, get the media back. A Python port of the [cobalt](https://github.com/imput-net/cobalt) API.

> Learning project: built step by step to learn Python, with industry-standard tooling (typed, tested, deployable). Not usable yet. See `docs/ROADMAP.md` for progress.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```sh
uv sync                       # create .venv and install dependencies
uv run pre-commit install     # enable git hooks (once per clone)
```

## Checks

```sh
uv run ruff check             # lint
uv run ruff format --check    # formatting (drop --check to apply)
uv run mypy src tests         # types (strict)
uv run pytest                 # tests
```

The same checks run in CI on every push to `main` and every pull request.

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

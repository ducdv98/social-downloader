from typing import Final

from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from social_downloader.api.settings import Settings

WILDCARD: Final = "*"
CORS_METHODS: Final = ("GET", "POST")
CORS_EXPOSED_HEADERS: Final = (
    "Ratelimit-Limit",
    "Ratelimit-Policy",
    "Ratelimit-Remaining",
    "Ratelimit-Reset",
    "Estimated-Content-Length",
    "Content-Disposition",
)


def allowed_origins(settings: Settings) -> list[str] | None:
    if settings.cors_wildcard:
        return [WILDCARD]
    elif settings.cors_origin is None:
        return None
    else:
        return [settings.cors_origin]


class SettingsCorsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._built: tuple[Settings, ASGIApp] | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = getattr(scope["app"].state, "settings", None)
        if not isinstance(settings, Settings):
            raise RuntimeError("No settings in app.state: did the lifespan run?")
        await self._cors_for(settings)(scope, receive, send)

    def _cors_for(self, settings: Settings) -> ASGIApp:
        if self._built is not None and self._built[0] is settings:
            return self._built[1]

        origins = allowed_origins(settings)
        if origins is None:
            layer: ASGIApp = self.app
        else:
            layer = CORSMiddleware(
                self.app,
                allow_origins=origins,
                allow_methods=CORS_METHODS,
                allow_headers=[WILDCARD],
                expose_headers=CORS_EXPOSED_HEADERS,
            )
        self._built = (settings, layer)
        return layer

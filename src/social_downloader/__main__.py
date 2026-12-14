from typing import Final

import uvicorn
from fastapi import FastAPI

from social_downloader.api.app import app
from social_downloader.api.settings import Settings
from social_downloader.infra.logs import configure_logging

APP_FACTORY: Final = "social_downloader.__main__:create_worker_app"


def create_worker_app() -> FastAPI:
    configure_logging()
    return app


def main() -> None:
    configure_logging()
    settings = Settings()
    uvicorn.run(
        APP_FACTORY,
        factory=True,
        workers=settings.api_instance_count,
        host=settings.api_listen_address,
        port=settings.api_port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()

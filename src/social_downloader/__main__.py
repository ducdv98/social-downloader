import socket
import sys
from typing import Final

import uvicorn
from fastapi import FastAPI
from uvicorn.config import STARTUP_FAILURE
from uvicorn.supervisors import Multiprocess

from social_downloader.api.app import app
from social_downloader.api.settings import Settings
from social_downloader.infra.logs import configure_logging
from social_downloader.infra.metrics import multiprocess_directory

APP_FACTORY: Final = "social_downloader.__main__:create_worker_app"


def create_worker_app() -> FastAPI:
    configure_logging()
    return app


def build_config(settings: Settings) -> uvicorn.Config:
    return uvicorn.Config(
        APP_FACTORY,
        factory=True,
        workers=settings.api_instance_count,
        host=settings.api_listen_address,
        port=settings.api_port,
        log_config=None,
        access_log=False,
    )


def bind_listener(config: uvicorn.Config) -> socket.socket:
    sock = config.bind_socket()
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return sock


def serve(config: uvicorn.Config) -> None:
    sock = bind_listener(config)
    if config.workers > 1:
        # Each worker counts into its own file; /metrics adds them up (ADR 0043).
        with multiprocess_directory():
            Multiprocess(config, sockets=[sock]).run()
        return
    server = uvicorn.Server(config)
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    if not server.started:
        sys.exit(STARTUP_FAILURE)


def main() -> None:
    configure_logging()
    settings = Settings()
    serve(build_config(settings))


if __name__ == "__main__":
    main()

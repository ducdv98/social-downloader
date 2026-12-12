import uvicorn

from social_downloader.api.app import app
from social_downloader.api.settings import Settings
from social_downloader.infra.logs import configure_logging


def main() -> None:
    configure_logging()
    settings = Settings()
    uvicorn.run(
        app,
        host=settings.api_listen_address,
        port=settings.api_port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()

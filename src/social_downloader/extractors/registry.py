from collections.abc import Mapping

import httpx

from social_downloader.domain.extractor import Extractor
from social_downloader.extractors.streamable import StreamableExtractor


def build_registry(client: httpx.AsyncClient) -> Mapping[str, Extractor]:
    return {
        "streamable": StreamableExtractor(client),
    }

from collections.abc import Mapping

import httpx

from social_downloader.domain.extractor import Extractor
from social_downloader.extractors.streamable import StreamableExtractor
from social_downloader.extractors.tiktok import TikTokExtractor


def build_registry(client: httpx.AsyncClient) -> Mapping[str, Extractor]:
    return {
        "streamable": StreamableExtractor(client),
        "tiktok": TikTokExtractor(client),
    }

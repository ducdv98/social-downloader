from collections.abc import Mapping

import httpx

from social_downloader.domain.extractor import Extractor
from social_downloader.extractors.facebook import FacebookExtractor
from social_downloader.extractors.newgrounds import NewgroundsExtractor
from social_downloader.extractors.pinterest import PinterestExtractor
from social_downloader.extractors.streamable import StreamableExtractor
from social_downloader.extractors.tiktok import TikTokExtractor
from social_downloader.extractors.tumblr import TumblrExtractor
from social_downloader.extractors.twitter import TwitterExtractor


def build_registry(client: httpx.AsyncClient) -> Mapping[str, Extractor]:
    return {
        "streamable": StreamableExtractor(client),
        "tiktok": TikTokExtractor(client),
        "twitter": TwitterExtractor(client),
        "facebook": FacebookExtractor(client),
        "pinterest": PinterestExtractor(client),
        "tumblr": TumblrExtractor(client),
        "newgrounds": NewgroundsExtractor(client),
    }

from collections.abc import Mapping

import httpx

from social_downloader.domain.extractor import Extractor
from social_downloader.extractors.bilibili import BilibiliExtractor
from social_downloader.extractors.bluesky import BlueskyExtractor
from social_downloader.extractors.dailymotion import DailymotionExtractor
from social_downloader.extractors.facebook import FacebookExtractor
from social_downloader.extractors.instagram import InstagramExtractor
from social_downloader.extractors.loom import LoomExtractor
from social_downloader.extractors.newgrounds import NewgroundsExtractor
from social_downloader.extractors.ok import OkExtractor
from social_downloader.extractors.pinterest import PinterestExtractor
from social_downloader.extractors.reddit import RedditExtractor
from social_downloader.extractors.rutube import RutubeExtractor
from social_downloader.extractors.snapchat import SnapchatExtractor
from social_downloader.extractors.soundcloud import SoundCloudExtractor
from social_downloader.extractors.streamable import StreamableExtractor
from social_downloader.extractors.tiktok import TikTokExtractor
from social_downloader.extractors.tumblr import TumblrExtractor
from social_downloader.extractors.twitch import TwitchExtractor
from social_downloader.extractors.twitter import TwitterExtractor
from social_downloader.extractors.vimeo import VimeoExtractor
from social_downloader.extractors.vk import VkExtractor
from social_downloader.extractors.youtube import YoutubeExtractor
from social_downloader.infra.cookies import CookieStore


def build_registry(
    client: httpx.AsyncClient, cookies: CookieStore | None = None
) -> Mapping[str, Extractor]:
    cookie_store = cookies if cookies is not None else CookieStore()
    return {
        "streamable": StreamableExtractor(client),
        "tiktok": TikTokExtractor(client),
        "twitter": TwitterExtractor(client),
        "facebook": FacebookExtractor(client),
        "bilibili": BilibiliExtractor(client),
        "loom": LoomExtractor(client),
        "reddit": RedditExtractor(client, cookie_store),
        "snapchat": SnapchatExtractor(client),
        "twitch": TwitchExtractor(client),
        "ok": OkExtractor(client),
        "pinterest": PinterestExtractor(client),
        "tumblr": TumblrExtractor(client),
        "newgrounds": NewgroundsExtractor(client),
        "rutube": RutubeExtractor(client),
        "dailymotion": DailymotionExtractor(client),
        "soundcloud": SoundCloudExtractor(client),
        "vimeo": VimeoExtractor(client),
        "vk": VkExtractor(client),
        "youtube": YoutubeExtractor(client, cookie_store),
        "bsky": BlueskyExtractor(client),
        "instagram": InstagramExtractor(client, cookie_store),
    }

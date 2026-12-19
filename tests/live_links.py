# ruff: noqa: E501
"""The real link each service is asked with by tests/live (a table to add to)."""

# (service key, link, extra request fields). The links are the ones cobalt tests with.
LIVE_LINKS: list[tuple[str, str, dict[str, str]]] = [
    ("bilibili", "https://www.bilibili.com/video/BV18i4y1m7xV/", {}),
    ("bsky", "https://bsky.app/profile/did:plc:oisofpd7lj26yvgiivf3lxsi/post/3l3giwtwp222m", {}),
    ("dailymotion", "https://www.dailymotion.com/video/x8t1eho", {}),
    ("facebook", "https://web.facebook.com/watch/?v=883839773514682&ref=sharing", {}),
    ("instagram", "https://www.instagram.com/p/DFx6KVduFWy/", {}),
    ("loom", "https://www.loom.com/share/aa3d8b08bee74d05af5b42989e9f33e9", {}),
    ("newgrounds", "https://www.newgrounds.com/portal/view/938050", {}),
    ("ok", "https://ok.ru/video/7204071410346", {}),
    ("pinterest", "https://www.pinterest.com/pin/70437485604616/", {}),
    ("reddit", "https://www.reddit.com/r/TikTokCringe/comments/wup1fg/id_be_escaping_at_the_first_chance_i_got/", {}),
    ("rutube", "https://rutube.ru/video/b2f6c27649907c2fde0af411b03825eb/", {}),
    ("snapchat", "https://www.snapchat.com/spotlight/W7_EDlXWTBiXAEEniNoMPwAAYdWxucG9pZmNqAY46j0a5AY46j0YbAAAAAQ", {}),
    ("soundcloud", "https://soundcloud.com/l2share77/loona-butterfly", {"audioFormat": "best"}),
    ("streamable", "https://streamable.com/p9cln4", {}),
    ("tiktok", "https://www.tiktok.com/@fatfatmillycat/video/7195741644585454894", {}),
    ("tumblr", "https://garfield-69.tumblr.com/post/696499862852780032", {}),
    ("twitch", "https://twitch.tv/rtgame/clip/TubularInventiveSardineCorgiDerp-PM47mJQQ2vsL5B5G", {}),
    ("twitter", "https://twitter.com/X/status/1697304622749086011", {}),
    ("vimeo", "https://vimeo.com/288386543", {"videoQuality": "720"}),
    ("vk", "https://vk.com/clip-57274055_456239788", {}),
    ("youtube", "https://www.youtube.com/watch?v=vPwaXytZcgI", {"videoQuality": "720"}),
]  # fmt: skip

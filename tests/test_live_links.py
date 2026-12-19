"""Every service has a row in the live table, so none can skip the live suite."""

from live_links import LIVE_LINKS

from social_downloader.domain.url import SERVICES, extract, normalize_url


def test_every_service_has_a_live_link() -> None:
    assert {key for key, _, _ in LIVE_LINKS} == set(SERVICES)


def test_every_live_link_is_recognised_as_its_service() -> None:
    for key, url, _ in LIVE_LINKS:
        found = extract(normalize_url(url))
        assert getattr(found, "service", None) == key, (key, url, found)

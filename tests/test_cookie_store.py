import json
from pathlib import Path

import pytest

from social_downloader.infra.cookies import CookieStore

REDDIT = "client_id=1; client_secret=2; refresh_token=3"


def _write(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _read(path: Path) -> dict[str, object]:
    data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return data


def test_no_path_means_an_empty_store() -> None:
    store = CookieStore.load(None)
    assert store.get("reddit") is None
    assert store.flush() is False


def test_missing_or_broken_file_does_not_break_startup(tmp_path: Path) -> None:
    assert CookieStore.load(tmp_path / "nope.json").get("reddit") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert CookieStore.load(broken).get("reddit") is None
    listy = _write(tmp_path / "list.json", [1, 2])
    assert CookieStore.load(listy).get("reddit") is None


def test_get_returns_a_parsed_cookie(tmp_path: Path) -> None:
    store = CookieStore.load(_write(tmp_path / "c.json", {"reddit": [REDDIT]}))
    handle = store.get("reddit")
    assert handle is not None
    assert handle.cookie.values()["refresh_token"] == "3"
    assert store.get("twitter") is None


def test_get_refuses_an_unknown_service(tmp_path: Path) -> None:
    store = CookieStore.load(_write(tmp_path / "c.json", {"reddit": [REDDIT]}))
    assert store.get("myspace") is None


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param({"myspace": ["a=1"]}, id="unknown service"),
        pytest.param({"reddit": "a=1"}, id="not a list"),
        pytest.param({"reddit": ["a=1", 5]}, id="non-string entry"),
    ],
)
def test_invalid_entries_are_set_aside_and_written_back_unchanged(
    tmp_path: Path, bad: dict[str, object]
) -> None:
    path = _write(tmp_path / "c.json", {**bad, "twitter": ["auth=1"]})
    store = CookieStore.load(path)
    assert store.get("reddit") is None
    twitter = store.get("twitter")
    assert twitter is not None
    store.update_values(twitter, {"auth": "2"})
    assert store.flush() is True
    assert _read(path) == {**bad, "twitter": ["auth=2"]}


def test_flush_writes_only_when_something_changed(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"reddit": [REDDIT]})
    store = CookieStore.load(path)
    handle = store.get("reddit")
    assert handle is not None
    assert store.update_values(handle, {"client_id": "1"}) is False  # same value
    assert store.dirty is False
    assert store.flush() is False
    assert store.update_values(handle, {"access_token": "t", "expiry": "9"}) is True
    assert store.dirty is True
    assert store.flush() is True
    assert store.dirty is False
    assert _read(path) == {"reddit": [f"{REDDIT}; access_token=t; expiry=9"]}


def test_set_cookie_headers_update_and_remove(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"twitter": ["auth=1; gone=x"]})
    store = CookieStore.load(path)
    handle = store.get("twitter")
    assert store.update_from_headers(None, ["a=1"]) is False
    assert handle is not None
    changed = store.update_from_headers(
        handle, ["auth=2; Path=/", "gone=; Max-Age=0", "new=3"]
    )
    assert changed is True
    store.flush()
    assert _read(path) == {"twitter": ["auth=2; new=3"]}


def test_a_failed_write_keeps_the_change_for_the_next_flush(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"reddit": [REDDIT]})
    store = CookieStore.load(path)
    handle = store.get("reddit")
    assert handle is not None
    store.update_values(handle, {"access_token": "t"})
    path.with_name("c.json.tmp").mkdir()  # the temporary file can't be created
    assert store.flush() is False
    assert store.dirty is True
    path.with_name("c.json.tmp").rmdir()
    assert store.flush() is True


def test_two_workers_keep_each_others_changes(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"reddit": [REDDIT], "twitter": ["auth=1"]})
    worker_a, worker_b = CookieStore.load(path), CookieStore.load(path)
    reddit, twitter = worker_a.get("reddit"), worker_b.get("twitter")
    assert reddit is not None
    assert twitter is not None
    worker_a.update_values(reddit, {"access_token": "A"})
    worker_b.update_values(twitter, {"auth": "B"})
    worker_a.flush()
    worker_b.flush()  # re-reads the file, so A's change is not overwritten
    assert _read(path) == {
        "reddit": [f"{REDDIT}; access_token=A"],
        "twitter": ["auth=B"],
    }
    # and B now sees A's token too
    seen = worker_b.get("reddit")
    assert seen is not None
    assert seen.cookie.values()["access_token"] == "A"


def test_the_last_writer_wins_on_the_same_cookie(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"reddit": [REDDIT]})
    first, second = CookieStore.load(path), CookieStore.load(path)
    for store, token in ((first, "1"), (second, "2")):
        handle = store.get("reddit")
        assert handle is not None
        store.update_values(handle, {"access_token": token})
        store.flush()
    assert _read(path) == {"reddit": [f"{REDDIT}; access_token=2"]}


def test_a_corrupt_file_is_not_overwritten_by_a_flush(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.json", {"reddit": [REDDIT], "twitter": ["a=1"]})
    store = CookieStore.load(path)
    handle = store.get("reddit")
    assert handle is not None
    store.update_values(handle, {"access_token": "t"})
    path.write_text("{half written")
    assert store.flush() is False
    assert path.read_text() == "{half written"
    assert store.dirty is True

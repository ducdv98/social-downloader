"""The app loads COOKIE_PATH at startup and writes changes when it stops."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from social_downloader.api.app import app
from social_downloader.infra.cookies import CookieStore


def test_changes_are_flushed_at_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cookies.json"
    path.write_text(json.dumps({"reddit": ["client_id=1"], "bogus": 5}))
    monkeypatch.setenv("COOKIE_PATH", str(path))
    with TestClient(app) as client:
        store = client.app.state.cookies  # type: ignore[attr-defined]
        assert isinstance(store, CookieStore)
        handle = store.get("reddit")
        assert handle is not None
        store.update_values(handle, {"access_token": "t"})
    assert json.loads(path.read_text()) == {
        "reddit": ["client_id=1; access_token=t"],
        "bogus": 5,
    }


def test_without_a_path_the_store_is_empty() -> None:
    with TestClient(app) as client:
        assert client.app.state.cookies.get("reddit") is None  # type: ignore[attr-defined]

"""Prometheus metrics: labels stay bounded, /metrics is guarded, workers add up."""

import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from social_downloader.api import observe
from social_downloader.api.app import app
from social_downloader.infra import metrics

TOKEN = "t" * 40
JSON = {"accept": "application/json", "content-type": "application/json"}


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(f"social_downloader_{name}", labels) or 0.0


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    with TestClient(app) as c:
        yield c


# --- the labels --------------------------------------------------------------------


def test_an_unknown_service_and_code_are_folded() -> None:
    before = sample("errors_total", service="unknown", code="other")
    observe.answer("https://evil.example/" + "x" * 100, "error", "error.api.made.up")
    assert sample("errors_total", service="unknown", code="other") == before + 1


def test_a_known_service_and_code_keep_their_names() -> None:
    before = sample("errors_total", service="vimeo", code="fetch.empty")
    observe.answer("vimeo", "error", "error.api.fetch.empty")
    assert sample("errors_total", service="vimeo", code="fetch.empty") == before + 1


def test_a_success_counts_the_request_but_no_error() -> None:
    requests = sample("requests_total", service="rutube", outcome="tunnel")
    observe.answer("rutube", "tunnel")
    assert sample("requests_total", service="rutube", outcome="tunnel") == requests + 1


def test_rules_processing_types_and_stages_are_bounded() -> None:
    observe.rate_limited("made-up")
    observe.tunnel_created("made-up")
    observe.tunnel_answered("made-up", 200)
    assert sample("rate_limit_hits_total", rule="other") >= 1
    assert sample("tunnels_created_total", processing="other") >= 1
    assert sample("tunnel_answers_total", processing="other", status="200") >= 1


# --- the request path --------------------------------------------------------------


def test_post_answers_are_counted(client: TestClient) -> None:
    invalid = sample("errors_total", service="unknown", code="link.invalid")
    unsupported = sample("errors_total", service="youtube", code="link.unsupported")
    client.post("/", json={"url": "https://example.com/video"}, headers=JSON)
    client.post("/", json={"url": "https://www.youtube.com/nothing"}, headers=JSON)
    assert sample("errors_total", service="unknown", code="link.invalid") == invalid + 1
    assert (
        sample("errors_total", service="youtube", code="link.unsupported")
        == unsupported + 1
    )


def test_tunnel_answers_are_counted_by_stage_and_status(client: TestClient) -> None:
    before = sample("tunnel_answers_total", processing="rejected", status="400")
    client.get("/tunnel")
    assert (
        sample("tunnel_answers_total", processing="rejected", status="400")
        == before + 1
    )


def test_a_rate_limit_hit_is_counted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RATELIMIT_MAX", "1")
    before = sample("rate_limit_hits_total", rule="api")
    with TestClient(app) as limited:
        for _ in range(3):
            limited.post("/", json={"url": "https://example.com/v"}, headers=JSON)
    assert sample("rate_limit_hits_total", rule="api") >= before + 1


# --- /metrics ----------------------------------------------------------------------


def test_metrics_is_off_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(app) as c:
        assert c.get("/metrics").status_code == 404
        assert (
            c.get("/metrics", headers={"authorization": "Bearer x"}).status_code == 404
        )


@pytest.mark.parametrize(
    "header",
    [None, "", "Bearer", "Bearer wrong", f"Basic {TOKEN}", TOKEN, f"Bearer {TOKEN}x"],
)
def test_metrics_needs_the_token(client: TestClient, header: str | None) -> None:
    headers = {} if header is None else {"authorization": header}
    response = client.get("/metrics", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "social_downloader" not in response.text


def test_metrics_with_the_token_is_prometheus_text(client: TestClient) -> None:
    client.post("/", json={"url": "https://example.com/video"}, headers=JSON)
    response = client.get("/metrics", headers={"authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE social_downloader_requests_total counter" in response.text
    assert (
        'social_downloader_errors_total{code="link.invalid",service="unknown"}'
        in response.text
    )


def test_the_token_must_be_long_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    from social_downloader.api.settings import Settings

    monkeypatch.setenv("METRICS_TOKEN", "short")
    with pytest.raises(ValidationError):
        Settings()


def test_metrics_is_not_in_the_openapi_schema(client: TestClient) -> None:
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


# --- several workers ---------------------------------------------------------------


def test_the_multiprocess_directory_is_set_and_removed() -> None:
    import os

    assert metrics.MULTIPROC_ENV not in os.environ
    with metrics.multiprocess_directory() as path:
        assert os.environ[metrics.MULTIPROC_ENV] == path
        assert Path(path).is_dir()
    assert metrics.MULTIPROC_ENV not in os.environ
    assert not Path(path).exists()


def test_counts_of_several_processes_add_up(tmp_path: Path) -> None:
    script = textwrap.dedent(
        """
        import multiprocessing
        from social_downloader.api import observe
        from social_downloader.infra import metrics

        def work(times):
            for _ in range(times):
                observe.answer("vimeo", "tunnel")

        if __name__ == "__main__":
            assert metrics.is_multiprocess()
            ctx = multiprocessing.get_context("spawn")
            procs = [ctx.Process(target=work, args=(n,)) for n in (2, 3)]
            for p in procs: p.start()
            for p in procs: p.join()
            body, _ = metrics.render()
            print(body.decode())
        """
    )
    counts = tmp_path / "counts"
    counts.mkdir()
    worker = tmp_path / "worker.py"  # spawned children re-import the main file
    worker.write_text(script)
    result = subprocess.run(
        [sys.executable, str(worker)],
        env={"PATH": "", "PROMETHEUS_MULTIPROC_DIR": str(counts)},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert (
        'social_downloader_requests_total{outcome="tunnel",service="vimeo"} 5.0'
        in result.stdout
    )

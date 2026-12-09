import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from nitpick.diff import MAX_DIFF_BYTES
from nitpick.public_api import PublicError, Window, github_endpoint, request_text
from nitpick.web import create_app

from .helpers import created

PR = "https://github.com/octocat/demo/pull/17"
PLAIN = {"Content-Type": "text/plain; charset=UTF-8"}
PATCH = created("p.py", "def add(x, xs=[]):", "    return xs + [x]")


def offline(_):
    raise AssertionError("Unexpected external HTTP request")


def app_at(path, handler=offline, **opts):
    return create_app(
        database_url="sqlite:///" + str(path),
        github_transport=httpx.MockTransport(handler),
        db_transport=httpx.MockTransport(offline),
        **opts,
    )


def test_dashboard_and_samples_do_not_fetch_or_persist_uploaded_text(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    db = tmp_path / "state.db"
    with TestClient(app_at(db)) as client:
        page = client.get("/")
        assert "Review workspace" in page.text and "AI examples" in page.text
        assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
        for asset in ("app.js", "style.css", "mark.svg"):
            assert client.get("/assets/" + asset).status_code == 200
        assert len(client.get("/api/samples/cart").json()["report"]["inline"]) == 2
        assert client.get("/api/samples/clean").json()["report"]["inline"] == []
        assert client.get("/api/samples/other").status_code == 404
        raw = created("p.py", 'token = "unique-private-test-value"')
        r = client.post("/api/review/diff", headers=PLAIN, content=raw)
        assert r.status_code == 200 and r.json()["inline"][0]["line"] == 1
        assert "unique-private-test-value" not in r.text + caplog.text
        assert not db.exists()
        assert client.get("/metrics").json()["reviews_completed"] == 1
        assert client.get("/health").json() == {"status": "ok", "layer": "A"}
        assert client.get("/ready").json() == {"storage": "ready"}
        assert db.exists()
        assert b"unique-private-test-value" not in db.read_bytes()
        log = next(rec.message for rec in caplog.records if "review_completed" in rec.message)
        assert json.loads(log)["source"] == "diff"


def test_pr_uses_public_api_only_without_browser_or_environment_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "never-send-this")

    def handle(req):
        assert str(req.url) == "https://api.github.com/repos/octocat/demo/pulls/17"
        assert req.headers["accept"] == "application/vnd.github.diff"
        assert not {"authorization", "cookie"}.intersection(req.headers)
        return httpx.Response(200, text=PATCH)

    with TestClient(app_at(tmp_path / "db", handle)) as client:
        response = client.post(
            "/api/review/pr",
            headers={**PLAIN, "Authorization": "Bearer private", "Cookie": "private=x"},
            content=PR,
        )
        assert response.status_code == 200
        assert (
            response.json() == client.post("/api/review/diff", headers=PLAIN, content=PATCH).json()
        )
        assert client.get("/metrics").json()["github_fetches"] == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r/pull/1",
        "https://foo.github.com/o/r/pull/1",
        PR + "?access_token=test",
        PR + "#view",
        "https://github.com/a/../pull/1",
        "https://github.com@other.invalid/o/r/pull/1",
        "https://github.com/o%2Fr/a/pull/1",
        "https://github.com/o/r/pull/0",
        "https://github.com:443/o/r/pull/1",
        "https://127.0.0.1/o/r/pull/1",
        "https://github.com/o/r/issues/1",
    ],
)
def test_url_allowlist(url):
    with pytest.raises(PublicError):
        github_endpoint(url)


@pytest.mark.parametrize(
    ("status", "expected"), [(301, 502), (403, 429), (429, 429), (404, 404), (500, 502)]
)
def test_github_errors_are_safe_and_do_not_follow_redirects(tmp_path, status, expected):
    requests = []

    def handle(req):
        requests.append(str(req.url))
        return httpx.Response(
            status, headers={"Location": "https://other.invalid/"}, text="private detail"
        )

    with TestClient(app_at(tmp_path / "db", handle)) as client:
        res = client.post("/api/review/pr", headers=PLAIN, content=PR)
        assert res.status_code == expected and "private detail" not in res.text
        assert len(requests) == 1
        assert client.post("/api/review/diff", headers=PLAIN, content=PATCH).status_code == 200


@pytest.mark.parametrize(("data", "expected"), [(b"abc" * MAX_DIFF_BYTES, 413), (b"\xff", 502)])
def test_github_streamed_limits(tmp_path, data, expected):
    with TestClient(app_at(tmp_path / "db", lambda _: httpx.Response(200, content=data))) as client:
        assert client.post("/api/review/pr", headers=PLAIN, content=PR).status_code == expected


def test_public_route_cannot_enable_ai_and_errors_do_not_echo_input(tmp_path):
    with TestClient(app_at(tmp_path / "db")) as client:
        assert client.post("/api/review/ai", content="unused", headers=PLAIN).status_code == 404
        assert client.post("/api/review/diff", json={"ai": True}).status_code == 415
        bad = client.post("/api/review/diff", headers=PLAIN, content="private invalid input")
        assert bad.status_code == 422 and "private invalid" not in bad.text
        assert client.post("/api/review/diff", headers=PLAIN, content=b"\xff").status_code == 400
        assert client.post("/api/review/diff", headers=PLAIN, content=" ").status_code == 400
        assert (
            client.post(
                "/api/review/diff", headers=PLAIN, content="x" * (MAX_DIFF_BYTES + 1)
            ).status_code
            == 413
        )


def test_browser_origin_and_forged_forwarding_headers(tmp_path):
    with TestClient(app_at(tmp_path / "db")) as client:
        assert (
            client.post(
                "/api/review/diff",
                headers={**PLAIN, "Origin": "https://other.invalid"},
                content=PATCH,
            ).status_code
            == 403
        )
        for i in range(9):
            r = client.post(
                "/api/review/diff",
                headers={**PLAIN, "X-Forwarded-For": f"10.0.0.{i}"},
                content=PATCH,
            )
            assert r.status_code == (429 if i == 8 else 200)
        assert int(r.headers["retry-after"]) > 0


def test_durable_down_keeps_offline_demo_working(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    with TestClient(app_at(tmp_path / "forbidden.db")) as client:
        assert client.get("/ready").status_code == 503
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200
        assert client.post("/api/review/diff", headers=PLAIN, content=PATCH).status_code == 200
        assert client.get("/metrics").json()["storage_probe_failures"] == 1
        assert not (tmp_path / "forbidden.db").exists()


def test_global_budget_bounds_memory_and_expiry_resets(monkeypatch):
    now = [0]
    monkeypatch.setattr("nitpick.public_api.time.monotonic", lambda: now[0])
    window = Window(60, 1, 2)
    window.take("one")
    window.take("two")
    with pytest.raises(PublicError):
        window.take("three")
    assert len(window.clients) == 2
    now[0] = 60
    window.take("three")
    assert window.clients == {"three": 1}


def test_streaming_body_has_bound_without_content_length():
    chunks = iter([b"123", b"456", b"unused"])

    async def consume():
        async def receive():
            return {"type": "http.request", "body": next(chunks), "more_body": True}

        request = Request({"type": "http", "headers": [(b"content-type", b"text/plain")]}, receive)
        with pytest.raises(PublicError) as exc:
            await request_text(request, 5)
        assert exc.value.status == 413

    asyncio.run(consume())
    assert next(chunks) == b"unused"

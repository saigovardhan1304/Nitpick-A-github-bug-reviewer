import asyncio
import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from nitpick.storage import Job, Ledger, LocalDatabase, StoreUnavailable, database_for

JOB = Job(100, 25, 3, "a" * 40, "b" * 40, "offline")
REMOTE = "libsql://nitpick-example.turso.io?authToken=fixture.only"


def test_local_ledger_concurrent_admission_claim_and_restart(tmp_path):
    path = tmp_path / "db.sqlite"

    async def scenario():
        ledger = Ledger(LocalDatabase(path))
        inserted = await asyncio.gather(*(ledger.record("same", JOB) for _ in range(12)))
        assert inserted.count(True) == 1
        assert await ledger.record("other-delivery", JOB)
        claims = await asyncio.gather(*(ledger.claim(JOB) for _ in range(12)))
        assert len([lease for lease in claims if lease]) == 1
        restarted = Ledger(LocalDatabase(path))
        assert not await restarted.record("same", JOB)
        assert await restarted.claim(JOB) is None
        await ledger.db.execute("UPDATE review_jobs SET lease_until=0")
        assert await restarted.claim(JOB)
        await ledger.db.execute("UPDATE review_jobs SET state='posting', lease_until=0")
        assert await restarted.claim(JOB) is None

    asyncio.run(scenario())
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM review_jobs").fetchone()[0] == 1


def test_atomic_receipt_rolls_back_on_queue_failure(tmp_path):
    path = tmp_path / "db"

    async def scenario():
        ledger = Ledger(LocalDatabase(path))
        await ledger.initialize()
        await ledger.db.execute("""CREATE TRIGGER reject_job BEFORE INSERT ON review_jobs
             BEGIN SELECT RAISE(ABORT, 'unavailable'); END""")
        with pytest.raises(StoreUnavailable):
            await ledger.record("retry-me", JOB)
        await ledger.db.execute("DROP TRIGGER reject_job")
        assert await ledger.record("retry-me", JOB)

    asyncio.run(scenario())


def test_unwritable_local_path_never_grants_a_claim(tmp_path):
    async def scenario():
        ledger = Ledger(LocalDatabase(tmp_path))
        with pytest.raises(StoreUnavailable):
            await ledger.record("unavailable", JOB)
        with pytest.raises(StoreUnavailable):
            await ledger.claim(JOB)

    asyncio.run(scenario())


def test_turso_http_contract_and_bound_params(tmp_path):
    path = tmp_path / "server.db"
    requests = []

    def mock_turso(req):
        assert (
            req.method == "POST" and str(req.url) == "https://nitpick-example.turso.io/v2/pipeline"
        )
        assert req.headers["authorization"] == "Bearer fixture.only"
        execute, close = json.loads(req.content)["requests"]
        assert execute["type"] == "execute" and close == {"type": "close"}
        stmt = execute["stmt"]
        args = [int(v["value"]) if v["type"] == "integer" else v["value"] for v in stmt["args"]]
        requests.append(stmt)
        with closing(sqlite3.connect(path)) as db, db:
            changed = max(0, db.execute(stmt["sql"], args).rowcount)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "ok",
                        "response": {"type": "execute", "result": {"affected_row_count": changed}},
                    },
                    {"type": "ok", "response": {"type": "close"}},
                ]
            },
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_turso)) as client:
            ledger = Ledger(database_for(REMOTE, client, hosted=True))
            await ledger.probe()
            assert await ledger.record("test-delivery", JOB)
            assert not await ledger.record("test-delivery", JOB)
            assert await ledger.claim(JOB)
            assert await ledger.claim(JOB) is None

    asyncio.run(scenario())
    assert any(any(v["value"] == "test-delivery" for v in stmt["args"]) for stmt in requests)


@pytest.mark.parametrize(
    "failure", ["timeout", "http", "redirect", "statement", "bad-json", "bad-shape"]
)
def test_remote_failures_never_grant_work_or_leak_token(failure):
    calls = []

    def handle(req):
        calls.append(str(req.url))
        if failure == "timeout":
            raise httpx.ReadTimeout("network unavailable", request=req)
        if failure == "http":
            return httpx.Response(503)
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://other.invalid"})
        if failure == "bad-json":
            return httpx.Response(200, text="broken")
        if failure == "statement":
            return httpx.Response(
                200,
                json={
                    "results": [{"type": "error", "error": {"message": "invalid"}}, {"type": "ok"}]
                },
            )
        return httpx.Response(200, json={"results": []})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            ledger = Ledger(database_for(REMOTE, client))
            with pytest.raises(StoreUnavailable) as exc:
                await ledger.claim(JOB)
            assert "fixture.only" not in str(exc.value)

    asyncio.run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize(
    "url",
    [
        "",
        "postgres://example",
        "sqlite:///:memory:",
        "libsql://example.turso.io",
        "libsql://other.invalid?authToken=fixture",
        "libsql://example.turso.io?authToken=a&authToken=b",
    ],
)
def test_invalid_database_config_fails_closed(url):
    async def scenario():
        async with httpx.AsyncClient(trust_env=False) as client:
            ledger = Ledger(database_for(url, client))
            with pytest.raises(StoreUnavailable):
                await ledger.claim(JOB)

    asyncio.run(scenario())

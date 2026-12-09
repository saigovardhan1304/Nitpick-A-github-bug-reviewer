"""Durable queue primitives. Each call executes exactly one atomic SQL statement."""

import asyncio
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx


class StoreUnavailable(Exception):
    """Safe to expose as a generic service outage. Never includes URLs or tokens."""


class Database(Protocol):
    async def execute(self, sql: str, args: tuple = ()) -> int: ...


@dataclass(frozen=True)
class LocalDatabase:
    path: Path

    def _execute(self, sql: str, args: tuple) -> int:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=1.5)) as connection, connection:
                return max(connection.execute(sql, args).rowcount, 0)
        except (sqlite3.Error, OSError):
            raise StoreUnavailable from None

    async def execute(self, sql: str, args: tuple = ()) -> int:
        return await asyncio.to_thread(self._execute, sql, args)


class TursoDatabase:
    def __init__(self, url: str, client: httpx.AsyncClient):
        parsed = urlsplit(url)
        values = parse_qs(parsed.query, strict_parsing=True, keep_blank_values=True)
        if (
            parsed.scheme != "libsql"
            or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.turso\.io", parsed.netloc)
            or parsed.path not in {"", "/"}
            or parsed.fragment
            or set(values) != {"authToken"}
            or len(values["authToken"]) != 1
            or not re.fullmatch(r"[A-Za-z0-9._~=-]+", values["authToken"][0])
        ):
            raise ValueError("Invalid hosted DATABASE_URL.")
        self.endpoint = f"https://{parsed.hostname}/v2/pipeline"
        self.token = values["authToken"][0]
        self.client = client

    async def execute(self, sql: str, args: tuple = ()) -> int:
        bound = [
            {"type": "integer" if isinstance(x, int) else "text", "value": str(x)} for x in args
        ]
        payload = {
            "requests": [
                {"type": "execute", "stmt": {"sql": sql, "args": bound}},
                {"type": "close"},
            ]
        }
        try:
            response = await self.client.post(
                self.endpoint,
                json=payload,
                follow_redirects=False,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=2.0,
            )
            response.raise_for_status()
            executed, closed = response.json()["results"]
            if (
                executed["type"] != "ok"
                or executed["response"]["type"] != "execute"
                or closed["type"] != "ok"
                or closed["response"]["type"] != "close"
            ):
                raise StoreUnavailable
            changed = executed["response"]["result"]["affected_row_count"]
            if type(changed) is not int or changed < 0:
                raise StoreUnavailable
            return changed
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise StoreUnavailable from None


class DisabledDatabase:
    async def execute(self, sql: str, args: tuple = ()) -> int:
        raise StoreUnavailable


def database_for(url: str, client: httpx.AsyncClient, *, hosted: bool = False) -> Database:
    prefix = "sqlite:///"
    if not hosted and url.startswith(prefix):
        name = url.removeprefix(prefix)
        if name and name != ":memory:" and "?" not in name and "#" not in name:
            return LocalDatabase(Path(name))
    if url.startswith("libsql://"):
        try:
            return TursoDatabase(url, client)
        except ValueError:
            pass
    return DisabledDatabase()


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS deliveries (
        delivery_id TEXT PRIMARY KEY, job_key TEXT NOT NULL, repo_id INTEGER NOT NULL,
        installation_id INTEGER NOT NULL, pr_number INTEGER NOT NULL,
        base_sha TEXT NOT NULL, head_sha TEXT NOT NULL, mode TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS review_jobs (
        job_key TEXT PRIMARY KEY, first_delivery TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
        lease_id TEXT, lease_until INTEGER NOT NULL DEFAULT 0)""",
    # The trigger is part of the same commit as the receipt, including on Turso's HTTP API.
    """CREATE TRIGGER IF NOT EXISTS enqueue_delivery AFTER INSERT ON deliveries BEGIN
        INSERT INTO review_jobs(job_key, first_delivery) VALUES(NEW.job_key, NEW.delivery_id)
        ON CONFLICT(job_key) DO NOTHING; END""",
)


@dataclass(frozen=True)
class Job:
    repo_id: int
    installation_id: int
    pr_number: int
    base_sha: str
    head_sha: str
    mode: str

    @property
    def key(self) -> str:
        return f"{self.repo_id}/{self.pr_number}/{self.base_sha}/{self.head_sha}/{self.mode}"


class Ledger:
    def __init__(self, db: Database):
        self.db = db
        self.initialized = False
        self.init_lock = asyncio.Lock()

    async def initialize(self):
        async with self.init_lock:
            if not self.initialized:
                for statement in SCHEMA:
                    await self.db.execute(statement)
                self.initialized = True

    async def probe(self):
        await self.initialize()
        await self.db.execute("SELECT 1 FROM review_jobs LIMIT 1")

    async def record(self, delivery_id: str, job: Job) -> bool:
        await self.initialize()
        changed = await self.db.execute(
            """INSERT INTO deliveries (delivery_id, job_key, repo_id, installation_id, pr_number,
               base_sha, head_sha, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(delivery_id) DO NOTHING""",
            (
                delivery_id,
                job.key,
                job.repo_id,
                job.installation_id,
                job.pr_number,
                job.base_sha,
                job.head_sha,
                job.mode,
            ),
        )
        return changed == 1

    async def claim(self, job: Job, *, lease_seconds: int = 60) -> str | None:
        await self.initialize()
        if lease_seconds < 1:
            raise ValueError("Lease duration must be positive.")
        lease = uuid4().hex
        now = int(time.time())
        changed = await self.db.execute(
            """UPDATE review_jobs SET state='analyzing', lease_id=?, lease_until=?
               WHERE job_key=? AND (state='queued' OR (state='analyzing' AND lease_until<=?))""",
            (lease, now + lease_seconds, job.key, now),
        )
        return lease if changed == 1 else None

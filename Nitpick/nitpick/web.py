"""Public, rules-only web application. No owner credentials are used on these routes."""

import asyncio
import json
import logging
import os
import time
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .diff import MAX_DIFF_BYTES, DiffError
from .engine import review
from .public_api import PublicError, Window, fetch_diff, github_endpoint, request_text
from .storage import Ledger, StoreUnavailable, database_for

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger("uvicorn.error.nitpick")
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)


def event(name: str, **values):
    logger.info(json.dumps({"event": name, **values}, separators=(",", ":")))


def create_app(*, database_url: str | None = None, github_transport=None, db_transport=None):
    @asynccontextmanager
    async def lifespan(app):
        async with (
            httpx.AsyncClient(transport=github_transport, trust_env=False) as public,
            httpx.AsyncClient(transport=db_transport, trust_env=False) as durable,
        ):
            hosted = os.getenv("RENDER", "").lower() == "true"
            default = "" if hosted else "sqlite:///data/nitpick.db"
            url = os.getenv("DATABASE_URL", default) if database_url is None else database_url
            app.state.ledger = Ledger(database_for(url, durable, hosted=hosted))
            app.state.public = public
            app.state.windows = {"reviews": Window(60, 8, 40), "github": Window(3600, 8, 20)}
            app.state.active = 0
            app.state.ready_lock = asyncio.Lock()
            app.state.ready_until = 0.0
            app.state.counts = Counter(
                {
                    k: 0
                    for k in (
                        "reviews_completed",
                        "reviews_rejected",
                        "github_fetches",
                        "rate_limited",
                        "inline_findings",
                        "summary_findings",
                        "storage_probe_failures",
                    )
                }
            )
            samples = {}
            for name in ("cart", "clean"):
                raw = (ROOT.parent / "examples" / f"{name}.diff").read_text(encoding="utf-8")
                samples[name] = {"diff": raw, "report": asdict(review(raw))}
            app.state.samples = samples
            yield

    app = FastAPI(
        title="Nitpick", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(
            {
                "Content-Security-Policy": CSP,
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            }
        )
        return response

    @app.exception_handler(PublicError)
    async def public_error(request: Request, exc: PublicError):
        state = request.app.state
        state.counts["reviews_rejected"] += 1
        if exc.status == 429:
            state.counts["rate_limited"] += 1
        event("review_rejected", status=exc.status)
        headers = {"Retry-After": str(exc.retry)} if exc.retry else {}
        return JSONResponse({"detail": exc.message}, exc.status, headers=headers)

    @app.get("/")
    async def index():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/api/samples/{name}")
    async def sample(name: str):
        if name not in app.state.samples:
            return JSONResponse({"detail": "Unknown sample."}, 404)
        return app.state.samples[name]

    @app.post("/api/review/{source}")
    async def review_request(source: str, request: Request):
        if source not in {"diff", "pr"}:
            raise PublicError(404, "Unknown review source.")
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and origin != str(request.base_url).rstrip("/")
        ):
            raise PublicError(403, "Cross-origin reviews are disabled.")
        state = app.state
        client = request.client.host if request.client else "unknown"
        state.windows["reviews"].take(client)
        if state.active >= 4:
            raise PublicError(429, "All review slots are busy. Try again shortly.", 2)
        state.active += 1
        try:
            raw = await request_text(request, MAX_DIFF_BYTES if source == "diff" else 512)
            if source == "pr":
                endpoint = github_endpoint(raw)
                state.windows["github"].take(client)
                state.counts["github_fetches"] += 1
                raw = await fetch_diff(endpoint, state.public)
            elif not raw.strip():
                raise PublicError(400, "Paste a unified diff or load a sample.")
            try:
                report = await asyncio.to_thread(review, raw)
            except DiffError as exc:
                raise PublicError(422, str(exc)) from None
            state.counts["reviews_completed"] += 1
            state.counts["inline_findings"] += len(report.inline)
            state.counts["summary_findings"] += len(report.summary)
            event(
                "review_completed",
                source=source,
                files=report.files_reviewed,
                inline=len(report.inline),
                summary=len(report.summary),
            )
            return asdict(report)
        finally:
            state.active -= 1

    @app.get("/health")
    async def health():
        return {"status": "ok", "layer": "A"}

    @app.get("/ready")
    async def ready():
        state = app.state
        async with state.ready_lock:
            if time.monotonic() >= state.ready_until:
                try:
                    async with asyncio.timeout(4):
                        await state.ledger.probe()
                    state.durable_ok = True
                except (StoreUnavailable, TimeoutError):
                    state.durable_ok = False
                    state.counts["storage_probe_failures"] += 1
                    event("storage_unavailable")
                state.ready_until = time.monotonic() + 15
            ok = state.durable_ok
        return JSONResponse({"storage": "ready" if ok else "unavailable"}, 200 if ok else 503)

    @app.get("/metrics")
    async def metrics():
        return dict(app.state.counts)

    app.mount("/assets", StaticFiles(directory=ROOT / "static"), name="assets")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False, proxy_headers=False)

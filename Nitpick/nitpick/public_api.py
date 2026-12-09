"""Network boundary for the public demo. All GitHub reads are anonymous."""

import asyncio
import re
import time
from dataclasses import dataclass, field

import httpx
from fastapi import Request
from starlette.requests import ClientDisconnect

from .diff import MAX_DIFF_BYTES

PR_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/"
    r"([A-Za-z0-9_.-]{1,100})/pull/([1-9][0-9]{0,9})/?"
)


class PublicError(Exception):
    def __init__(self, status: int, message: str, retry: int | None = None):
        self.status, self.message, self.retry = status, message, retry


@dataclass
class Window:
    seconds: int
    per_client: int
    total: int
    end: float = 0.0
    count: int = 0
    clients: dict[str, int] = field(default_factory=dict)

    def take(self, client: str):
        # All calls are synchronous on the one ASGI event loop. Failed admissions add no keys.
        now = time.monotonic()
        if now >= self.end:
            self.end = now + self.seconds
            self.count = 0
            self.clients.clear()
        if self.count >= self.total or self.clients.get(client, 0) >= self.per_client:
            raise PublicError(
                429, "Review limit reached. Try again later.", int(self.end - now) + 1
            )
        self.clients[client] = self.clients.get(client, 0) + 1
        self.count += 1


async def request_text(request: Request, limit: int) -> str:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower() != "text/plain"
        or request.headers.get("content-encoding", "identity").lower() != "identity"
    ):
        raise PublicError(415, "Send UTF-8 plain text.")
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError:
        raise PublicError(400, "Invalid content length.") from None
    if length < 0:
        raise PublicError(400, "Invalid content length.")
    if length > limit:
        raise PublicError(413, "Input is too large.")
    data = bytearray()
    try:
        async with asyncio.timeout(6):
            async for chunk in request.stream():
                if len(data) + len(chunk) > limit:
                    raise PublicError(413, "Input is too large.")
                data.extend(chunk)
        return data.decode("utf-8-sig")
    except ClientDisconnect:
        raise PublicError(400, "The upload was interrupted.") from None
    except TimeoutError:
        raise PublicError(408, "The upload timed out.") from None
    except UnicodeError:
        raise PublicError(400, "Input must use UTF-8.") from None


def github_endpoint(url: str) -> str:
    match = PR_URL.fullmatch(url.strip())
    if not match or match[2] in {".", ".."}:
        raise PublicError(400, "Use a public https://github.com/owner/repo/pull/123 URL.")
    owner, repo, number = match.groups()
    return f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}"


async def fetch_diff(endpoint: str, public_client: httpx.AsyncClient) -> str:
    headers = {
        "Accept": "application/vnd.github.diff",
        "Accept-Encoding": "identity",
        "User-Agent": "Nitpick-public-demo",
    }
    try:
        async with (
            asyncio.timeout(8),
            public_client.stream(
                "GET", endpoint, headers=headers, follow_redirects=False
            ) as response,
        ):
            if response.status_code == 404:
                raise PublicError(
                    404, "Public pull request unavailable. Check the URL or paste a diff."
                )
            if response.status_code in {403, 429}:
                raise PublicError(429, "GitHub limited this request. You can still paste the diff.")
            if response.status_code != 200:
                raise PublicError(502, "GitHub could not serve this diff. Try pasting it.")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise PublicError(
                    502, "Unsupported GitHub response encoding. Try pasting the diff."
                )
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                if len(data) + len(chunk) > MAX_DIFF_BYTES:
                    raise PublicError(413, "GitHub diff exceeds 256 KiB.")
                data.extend(chunk)
        return data.decode("utf-8-sig")
    except (httpx.HTTPError, TimeoutError, UnicodeError):
        raise PublicError(502, "Could not read the public PR. Try pasting its diff.") from None

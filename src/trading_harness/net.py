"""HTTP with retries inside a time limit. Every failure becomes a `SourceError` that names the source."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

from .config import USER_AGENT


class SourceError(Exception):
    """A source could not supply trustworthy data. `kind` says why, for the user and for the fallback logic."""

    def __init__(self, source: str, kind: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source, self.kind, self.message = source, kind, message


class Limiter:
    """Space calls to one service at least `interval` seconds apart."""

    enabled = True
    """Off when nothing leaves this machine: sample data and tests."""

    def __init__(self, interval: float) -> None:
        self.interval, self._next, self._lock = interval, 0.0, asyncio.Lock()

    async def wait(self) -> None:
        if not self.enabled:
            return
        async with self._lock:
            delay = self._next - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next = time.monotonic() + self.interval


TRANSIENT = {408, 425, 429, 500, 502, 503, 504}


async def fetch(
    client: httpx.AsyncClient,
    source: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    deadline: float = 60,
    timeout: float = 25,
    attempts: int = 3,
    backoff: float = 1.0,
    limiter: Limiter | None = None,
) -> httpx.Response:
    """GET `url`, retrying temporary failures until `deadline` seconds have passed (not counting queueing)."""
    if limiter:
        await limiter.wait()
    end = time.monotonic() + deadline
    problem = SourceError(source, "timeout", f"no answer within {deadline:.0f}s")
    for attempt in range(attempts):
        left = end - time.monotonic()
        if left <= 0:
            break
        wait = backoff * 2**attempt
        try:
            response = await asyncio.wait_for(
                client.get(url, params=params, headers=headers, timeout=min(timeout, left)), left
            )
        except (httpx.TimeoutException, TimeoutError):
            problem = SourceError(source, "timeout", "the request timed out")
        except httpx.HTTPError as exc:
            problem = SourceError(source, "network", f"connection failed ({type(exc).__name__})")
        else:
            if response.status_code < 400:
                return response
            if response.status_code == 404:
                raise SourceError(source, "not_found", "nothing found for this request")
            if response.status_code not in TRANSIENT:
                raise SourceError(source, "http", f"HTTP {response.status_code}")
            problem = SourceError(source, "http", f"HTTP {response.status_code}")
            retry_after = response.headers.get("retry-after", "")
            if retry_after.isdigit():
                wait = float(retry_after)
        if attempt + 1 == attempts or time.monotonic() + wait >= end:
            break
        await asyncio.sleep(wait)
    raise problem


def parse_json(source: str, response: httpx.Response) -> Any:
    try:
        return response.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SourceError(source, "malformed", "the response was not valid JSON") from exc


def new_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True, transport=transport)

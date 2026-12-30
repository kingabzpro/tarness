from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
import pytest

from trading_harness import sample
from trading_harness.evidence import Collector
from trading_harness.net import Limiter

TODAY = date(2026, 12, 30)


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    """Every test gets an empty home folder, no provider keys, and no waiting between requests."""
    monkeypatch.setenv("TRADE_HOME", str(tmp_path / "home"))
    for name in (
        "MARKET_HISTORY_KEY",
        "ALPHAVANTAGE_API_KEY",
        "TRADE_ENABLE_YFINANCE",
        "EDGAR_IDENTITY",
        "TRADE_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Limiter, "enabled", False)
    return tmp_path / "home"


class FakeWeb:
    """The fictional services, with any of them breakable. `broken` maps a host to a response, exception or function."""

    def __init__(self) -> None:
        self.broken: dict[str, object] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        fault = self.broken.get(request.url.host)
        if callable(fault) and not isinstance(fault, type):
            fault = fault(request)
        if isinstance(fault, type) and issubclass(fault, Exception):
            raise fault("simulated")
        if isinstance(fault, httpx.Response):
            return fault
        return sample.respond(request, TODAY)

    def collector(self, **options) -> Collector:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self), headers={"User-Agent": "test"})
        return Collector(client=client, today=lambda: TODAY, **options)


@pytest.fixture
def web(monkeypatch) -> FakeWeb:
    async def instant(_seconds: float) -> None: ...

    monkeypatch.setattr("trading_harness.net.asyncio.sleep", instant)
    return FakeWeb()


def dolt_prices(request: httpx.Request, ticker: str = "XMPLA") -> httpx.Response:
    """DoltHub's price table and split register for a sample ticker."""
    if "FROM split" in request.url.params["q"]:
        return sample.respond(request, TODAY)
    rows = [
        {"date": r["timestamp"][:10], "act_symbol": ticker}
        | {k: str(r[k]) for k in ("open", "high", "low", "close", "volume")}
        for r in sample.bars(ticker, TODAY)
        if f"'{r['timestamp'][:10]}'" in request.url.params["q"]
    ]
    return httpx.Response(200, json={"query_execution_status": "Success", "rows": rows})


def weekdays(count: int, end: date = TODAY - timedelta(1)) -> list[date]:
    return [d for d in sample.sessions(end + timedelta(1), count)]


@pytest.fixture
def run():
    """Run a coroutine to the end from an ordinary test."""
    return asyncio.run

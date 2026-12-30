"""Live checks a user or maintainer can run: does the free data path work, and can this model do the job?"""

from __future__ import annotations

import time

from pydantic import BaseModel

from . import prices
from .config import env
from .evidence import Collector
from .net import SourceError

DEFAULT = ["AAPL", "NFLX", "BRK.B"]
"""NFLX split 10-for-1 in November 2025; BRK.B has a share-class suffix."""


async def check_data(tickers: list[str]) -> int:
    """Run each keyless price source on its own, with the checks and split handling a real run uses."""
    from .mcp_server import normalise

    if env("MARKET_HISTORY_KEY"):
        print("Note: MARKET_HISTORY_KEY is set, so this does not test the keyless service.")
    working: dict[str, int] = {}
    names = [normalise(t) for t in tickers] or DEFAULT
    for source in (prices.market_history, prices.dolthub):
        for ticker in names:
            collector, started = Collector(sources=[source]), time.monotonic()
            try:
                company = await collector.company(ticker)
                history, _ = await collector.history(ticker, 252, company)
            except SourceError as exc:
                print(f"FAIL  {source.__name__:<15} {ticker:<6} {exc}")
            else:
                working[ticker] = working.get(ticker, 0) + 1
                splits = (
                    ", ".join(f"{s.ratio:g}-for-1 on {s.day} ({s.source})" for s in history.splits) or "none"
                )
                print(
                    f"PASS  {source.__name__:<15} {ticker:<6} {len(history.bars)} days, {history.bars[0].day} to "
                    f"{history.bars[-1].day}, splits: {splits} ({time.monotonic() - started:.0f}s)"
                )
            finally:
                await collector.aclose()
    failed = [t for t in names if t not in working]
    print(
        f"\nNo keyless history for: {', '.join(failed)}"
        if failed
        else "\nEvery ticker has a keyless price history."
    )
    single = [t for t, n in working.items() if n == 1]
    if single:
        print(f"No working fallback right now for: {', '.join(single)}")
    return 1 if failed else 0


class Reading(BaseModel):
    ticker: str
    growth_percent: float
    evidence_ids: list[str]


async def check_model(name: str) -> int:
    """Ask for the two things research depends on: calling a tool, then sending back a structured argument."""
    from pydantic_ai import Agent
    from pydantic_ai.exceptions import AgentRunError, UserError
    from pydantic_ai.usage import UsageLimits

    from .cli import load_model

    model = load_model(name)
    if not model.profile.get("supports_tools", True):
        print(f"FAIL  {name} cannot call tools. Choose another model.")
        return 1
    received: list[Reading] = []
    agent = Agent(
        model, instructions="Use the tools. Call look_up, then record, then reply with the word done."
    )

    @agent.tool_plain
    def look_up(ticker: str) -> dict[str, object]:
        """Look up a figure."""
        return {"id": "XMPLA.revenue_growth", "ticker": ticker, "growth": "12.0%"}

    @agent.tool_plain
    def record(reading: Reading) -> str:
        """Record the figure with the ID it came from."""
        received.append(reading)
        return "recorded"

    try:
        await agent.run("Look up XMPLA and record its growth.", usage_limits=UsageLimits(request_limit=6))
    except (AgentRunError, UserError) as exc:
        print(f"FAIL  {name}: {exc}\nChoose another model with `trade model PROVIDER:NAME`.")
        return 1
    good = any(r.growth_percent == 12 and r.evidence_ids == ["XMPLA.revenue_growth"] for r in received)
    print(
        f"PASS  {name} calls tools and returns structured data."
        if good
        else f"FAIL  {name} did not use the tools correctly. Choose another model."
    )
    return 0 if good else 1

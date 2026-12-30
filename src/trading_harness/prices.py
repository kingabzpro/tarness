"""Price history: independent sources, one validator, and splits confirmed before they are applied."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .config import env
from .models import Bar, PriceHistory, Split
from .net import Limiter, SourceError, fetch, parse_json

NEW_YORK = ZoneInfo("America/New_York")
MARKET_HISTORY = "Market History"
DOLTHUB = "DoltHub (post-no-preference/stocks)"
MH_URL = "https://getmarkethistory.com"
DOLT_URL = "https://www.dolthub.com/api/v1alpha1/post-no-preference/stocks/master"

# The keyless service answers one dated request per address every 30 seconds.
_dated_requests = Limiter(31)

PriceSource = Callable[[httpx.AsyncClient, str, date, date], Awaitable[PriceHistory]]


def today() -> date:
    return datetime.now(NEW_YORK).date()


def sessions_needed(horizon_days: int) -> int:
    """How much history a holding period needs: at least as long as the period, and enough for its averages."""
    if horizon_days <= 31:
        return 63
    if horizon_days <= 100:
        return 126
    if horizon_days <= 366:
        return 252
    return 400


def weekdays_between(start: date, end: date) -> int:
    """Weekdays after `start`, up to and including `end`."""
    return sum((start + timedelta(n)).weekday() < 5 for n in range(1, (end - start).days + 1))


# --- Sources -----------------------------------------------------------------------------------------------------


async def market_history(client: httpx.AsyncClient, ticker: str, start: date, end: date) -> PriceHistory:
    """Two years of as-traded daily bars without a key; split-adjusted bars with `MARKET_HISTORY_KEY`."""
    key = env("MARKET_HISTORY_KEY")
    path = f"{'/query/v1' if key else '/api/v1'}/bars/stocks/us/{ticker}/1d"
    params = {"start": start.isoformat(), "end": end.isoformat()} | ({"adjust": "splits"} if key else {})
    response = await fetch(
        client,
        MARKET_HISTORY,
        MH_URL + path,
        params=params,
        headers={"Authorization": f"Bearer {key}"} if key else None,
        limiter=None if key else _dated_requests,
        deadline=75,
    )
    bars = _market_history_bars(ticker, response)
    if response.headers.get("x-next-cursor"):
        raise SourceError(MARKET_HISTORY, "incomplete", "the history was cut off before the end")
    return _history(ticker, MARKET_HISTORY, f"{MH_URL}{path}", bars, split_adjusted=bool(key))


async def market_history_recent(client: httpx.AsyncClient, ticker: str) -> PriceHistory:
    """The newest 100 as-traded bars, which the keyless service serves without the 30-second wait."""
    path = f"/api/v1/bars/stocks/us/{ticker}/1d"
    response = await fetch(client, MARKET_HISTORY, MH_URL + path, deadline=30)
    return _history(ticker, MARKET_HISTORY, MH_URL + path, _market_history_bars(ticker, response), False)


def _market_history_bars(ticker: str, response: httpx.Response) -> list[Bar]:
    try:
        rows = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        if any(row["symbol"] != ticker for row in rows):
            raise SourceError(MARKET_HISTORY, "wrong_ticker", "the response was for another ticker")
        bars = [
            Bar(
                day=datetime.fromisoformat(row["timestamp"]).astimezone(NEW_YORK).date(),
                **{k: row[k] for k in ("open", "high", "low", "close", "volume")},
            )
            for row in rows
            if not row.get("is_gap")
        ]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(MARKET_HISTORY, "malformed", "the response could not be read") from exc
    count = response.headers.get("x-row-count")
    if count and count.isdigit() and int(count) != len(rows):
        raise SourceError(MARKET_HISTORY, "incomplete", f"expected {count} rows, received {len(rows)}")
    return bars


async def dolt_query(client: httpx.AsyncClient, sql: str, *, timeout: float = 45) -> list[dict[str, Any]]:
    response = await fetch(
        client, DOLTHUB, DOLT_URL, params={"q": sql}, deadline=80, timeout=timeout, attempts=2
    )
    body = parse_json(DOLTHUB, response)
    status = body.get("query_execution_status")
    # A failed query can still carry rows. Anything but a clean success is discarded whole.
    if status != "Success":
        raise SourceError(DOLTHUB, "query_failed", f"the query ended with status {status!r}")
    return body.get("rows") or []


async def dolthub(client: httpx.AsyncClient, ticker: str, start: date, end: date) -> PriceHistory:
    """A year of as-traded bars. The table's key starts with the date, so naming each date avoids a full scan."""
    start = max(start, end - timedelta(days=372))
    days = [d for n in range((end - start).days + 1) if (d := start + timedelta(n)).weekday() < 5]
    chunks = [days[i : i + 70] for i in range(0, len(days), 70)]

    async def load(chunk: Sequence[date]) -> list[dict[str, Any]]:
        listed = ",".join(f"'{d}'" for d in chunk)
        return await dolt_query(
            client,
            "SELECT date, act_symbol, open, high, low, close, volume FROM ohlcv "
            f"WHERE act_symbol='{ticker}' AND date IN ({listed}) ORDER BY date",
        )

    rows = [row for part in await asyncio.gather(*map(load, chunks)) for row in part]
    if not rows:
        raise SourceError(DOLTHUB, "not_found", f"no prices for {ticker}")
    try:
        if any(row["act_symbol"] != ticker for row in rows):
            raise SourceError(DOLTHUB, "wrong_ticker", "the response was for another ticker")
        bars = [
            Bar(day=row["date"], **{k: row[k] for k in ("open", "high", "low", "close", "volume")})
            for row in rows
        ]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(DOLTHUB, "malformed", "the response could not be read") from exc
    url = "https://www.dolthub.com/repositories/post-no-preference/stocks"
    return _history(ticker, DOLTHUB, url, bars, split_adjusted=False)


async def alpha_vantage(client: httpx.AsyncClient, ticker: str, start: date, end: date) -> PriceHistory:
    """As-traded bars for users with an Alpha Vantage plan that includes the full history."""
    source = "Alpha Vantage"
    params = {
        "function": "TIME_SERIES_DAILY",
        "symbol": ticker.replace(".", "-"),
        "outputsize": "full",
        "apikey": env("ALPHAVANTAGE_API_KEY") or "",
    }
    body = parse_json(source, await fetch(client, source, "https://www.alphavantage.co/query", params=params))
    series = body.get("Time Series (Daily)")
    if not series:
        # Limits and plan restrictions arrive as HTTP 200 with a message, which can echo the key: don't repeat it.
        raise SourceError(
            source, "refused", "no daily series returned (rate limit, plan limit or unknown ticker)"
        )
    names = {
        "open": "1. open",
        "high": "2. high",
        "low": "3. low",
        "close": "4. close",
        "volume": "5. volume",
    }
    bars = [
        Bar(day=day, **{k: row[v] for k, v in names.items()})
        for day, row in sorted(series.items())
        if start.isoformat() <= day <= end.isoformat()
    ]
    return _history(ticker, source, "https://www.alphavantage.co/documentation/#daily", bars, False)


async def yahoo(client: httpx.AsyncClient, ticker: str, start: date, end: date) -> PriceHistory:
    """The unofficial yfinance client. Off by default: Yahoo's terms restrict automated access."""
    source = "Yahoo Finance (unofficial, via yfinance)"
    try:
        import yfinance
    except ImportError as exc:
        raise SourceError(source, "not_installed", "install the yfinance extra to use it") from exc

    def load() -> list[Bar]:
        frame = yfinance.Ticker(ticker.replace(".", "-")).history(
            start=start.isoformat(),
            end=(end + timedelta(1)).isoformat(),
            auto_adjust=False,
            raise_errors=True,
        )
        return [
            Bar(
                day=stamp.date(),
                open=r["Open"],
                high=r["High"],
                low=r["Low"],
                close=r["Close"],
                volume=r["Volume"],
            )
            for stamp, r in frame.iterrows()
        ]

    try:
        bars = await asyncio.wait_for(asyncio.to_thread(load), 45)
    except Exception as exc:
        raise SourceError(source, "failed", f"request failed ({type(exc).__name__})") from exc
    return _history(
        ticker, source, f"https://finance.yahoo.com/quote/{ticker}/history", bars, split_adjusted=True
    )


def configured_sources() -> list[PriceSource]:
    sources: list[PriceSource] = [market_history]
    if env("ALPHAVANTAGE_API_KEY"):
        sources.append(alpha_vantage)
    sources.append(dolthub)
    if env("TRADE_ENABLE_YFINANCE") == "1":
        sources.append(yahoo)
    return sources


def _history(ticker: str, source: str, url: str, bars: list[Bar], split_adjusted: bool) -> PriceHistory:
    return PriceHistory(
        ticker=ticker,
        source=source,
        url=url,
        retrieved_at=datetime.now(UTC),
        split_adjusted=split_adjusted,
        bars=bars,
    )


# --- Validation --------------------------------------------------------------------------------------------------


def check(history: PriceHistory, *, needed: int, as_of: date) -> None:
    """Reject a history that is empty, out of order, impossible, full of holes, too short or stale."""

    def fail(kind: str, message: str) -> None:
        raise SourceError(history.source, kind, message)

    bars = history.bars
    if not bars:
        fail("not_found", f"no prices for {history.ticker}")
    for bar in bars:
        prices = (bar.open, bar.high, bar.low, bar.close)
        slack = bar.high * 0.002  # Sources round differently.
        if min(prices) <= 0 or bar.volume < 0 or not all(p == p and p != float("inf") for p in prices):
            fail("invalid", f"impossible values on {bar.day}")
        if bar.low - slack > min(bar.open, bar.close) or bar.high + slack < max(bar.open, bar.close):
            fail("invalid", f"open or close outside the day's range on {bar.day}")
    days = [bar.day for bar in bars]
    if any(b <= a for a, b in zip(days, days[1:], strict=False)):
        fail("invalid", "dates repeat or run backwards")
    if days[-1] > as_of:
        fail("invalid", f"a price is dated in the future ({days[-1]})")
    if len(bars) < needed:
        fail("too_short", f"{len(bars)} trading days available, {needed} needed for this holding period")
    if (behind := weekdays_between(days[-1], as_of)) > 3:
        fail("stale", f"the newest price is from {days[-1]}, {behind} weekdays ago")
    # US markets close about 10 weekdays a year.
    if len(bars) < 0.93 * (weekdays_between(days[0], days[-1]) + 1):
        fail("incomplete", "too many trading days are missing")
    if any(weekdays_between(a, b) > 6 for a, b in zip(days, days[1:], strict=False)):
        fail("incomplete", "there is a gap of more than a week")


# --- Splits ------------------------------------------------------------------------------------------------------


async def dolthub_splits(client: httpx.AsyncClient, ticker: str) -> list[Split]:
    rows = await dolt_query(
        client, f"SELECT ex_date, to_factor, for_factor FROM split WHERE act_symbol='{ticker}'"
    )
    try:
        return [
            Split(day=r["ex_date"], ratio=float(r["to_factor"]) / float(r["for_factor"]), source=DOLTHUB)
            for r in rows
        ]
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        raise SourceError(DOLTHUB, "malformed", "the split records could not be read") from exc


def looks_like_split(ratio: float) -> bool:
    """Whether an overnight price ratio (old/new) is close to a common split of 2-for-1 or more, either way."""
    size = max(ratio, 1 / ratio)
    return size >= 1.85 and abs(size - round(size)) / size < 0.12


def apply_splits(history: PriceHistory, splits: list[Split], *, registry_checked: bool) -> PriceHistory:
    """Restate as-traded bars on today's share basis.

    A split is applied only when a register lists it and the prices show it. A split-sized jump nobody can
    confirm, or a listed split the prices contradict, makes the history unusable rather than quietly wrong.
    """
    if history.split_adjusted:
        return history
    bars, first, last = history.bars, history.bars[0].day, history.bars[-1].day
    jumps = {b.day: a.close / b.open for a, b in zip(bars, bars[1:], strict=False)}
    applied: list[Split] = []
    for split in splits:
        if not first < split.day <= last:
            continue
        # The first sessions on or after the listed date; filings give the effective date, often a session early.
        window = [d for d in jumps if split.day <= d <= split.day + timedelta(5)][:2]
        seen = next((d for d in window if abs(jumps[d] / split.ratio - 1) < 0.25), None)
        if seen is None:
            if split.source != DOLTHUB:
                continue  # Filings tag splits loosely, so on their own they can confirm a jump but not contradict one.
            raise SourceError(
                history.source,
                "split_mismatch",
                f"prices do not reflect the {split.ratio:g}-for-1 split on {split.day}",
            )
        if all(seen != s.day for s in applied):
            applied.append(Split(day=seen, ratio=split.ratio, source=split.source))
    for day, jump in jumps.items():
        if looks_like_split(jump) and all(day != s.day for s in applied):
            raise SourceError(
                history.source,
                "unconfirmed_split",
                f"the price changed {max(jump, 1 / jump):.1f}-fold on {day} "
                "and no source confirms whether it was a split",
            )
    adjusted = []
    for bar in bars:
        factor = 1.0
        for split in applied:
            if bar.day < split.day:
                factor *= split.ratio
        adjusted.append(
            bar.model_copy(
                update={k: getattr(bar, k) / factor for k in ("open", "high", "low", "close")}
                | {"volume": bar.volume * factor}
            )
        )
    warnings = list(history.warnings)
    if not registry_checked:
        warnings.append("No split register answered, so small splits (below 2-for-1) could not be ruled out.")
    return history.model_copy(
        update={"bars": adjusted, "splits": applied, "split_adjusted": True, "warnings": warnings}
    )

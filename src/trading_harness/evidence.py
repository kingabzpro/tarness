"""Collect one ticker's evidence: try each source, verify it, calculate, and say plainly what is missing."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from . import metrics, news, prices, sec
from .config import subdir
from .models import Evidence, Fact, Filing, PriceHistory
from .net import SourceError, new_client

CACHE_SECONDS = 3600
FRESH_MINUTES = 60
"""A signal may only rest on evidence collected this recently."""


def money(value: float) -> str:
    sign, size = "-" if value < 0 else "", abs(value)
    for limit, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if size >= limit:
            return f"{sign}${size / limit:.2f}{unit}"
    return f"{sign}${size:,.2f}"


FORMATS: dict[str, Callable[[float], str]] = {
    "USD": money,
    "%": lambda v: f"{v:.1f}%",
    "x": lambda v: f"{v:.2f}x",
    "shares": lambda v: f"{v / 1e9:.2f}B" if v >= 1e9 else f"{v / 1e6:.1f}M",
    "index": lambda v: f"{v:.1f}",
    "sessions": lambda v: f"{v:.0f}",
}


def save(evidence: Evidence) -> None:
    folder = subdir("evidence")
    (folder / f"{evidence.evidence_id}.json").write_text(evidence.model_dump_json(indent=1), encoding="utf-8")
    for old in folder.glob("*.json"):
        if time.time() - old.stat().st_mtime > 30 * 86400:
            old.unlink(missing_ok=True)


def load(evidence_id: str) -> Evidence | None:
    if not evidence_id.replace("-", "").replace(".", "").isalnum():
        return None
    path = subdir("evidence") / f"{evidence_id}.json"
    return Evidence.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else None


class Collector:
    """Gathers evidence from live sources. Holds the short-lived cache a conversation reuses across horizons."""

    sample = False

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        sources: list[prices.PriceSource] | None = None,
        today: Callable[[], date] = prices.today,
    ) -> None:
        self._client, self._sources, self.today = client, sources, today
        self._cache: dict[Any, tuple[float, Any]] = {}
        self._locks: dict[Any, asyncio.Lock] = {}

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = new_client()
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _cached(self, key: Any, load: Callable[[], Any], refresh: bool = False) -> Any:
        """Share one successful result between callers. Failures are never remembered."""
        async with self._locks.setdefault(key, asyncio.Lock()):
            stamp, value = self._cache.get(key, (0.0, None))
            # Even a forced refresh accepts data from the last two minutes: daily bars cannot have changed.
            if stamp and time.monotonic() - stamp < (120 if refresh else CACHE_SECONDS):
                return value
            value = await load()
            self._cache[key] = (time.monotonic(), value)
            return value

    async def history(
        self, ticker: str, needed: int, company: sec.Company | None = None, refresh: bool = False
    ) -> tuple[PriceHistory, list[str]]:
        """The first source whose history passes every check, and what went wrong with the ones before it."""
        as_of, tried = self.today(), []
        registry = asyncio.create_task(self._registry(ticker))
        try:
            for source in self._sources or prices.configured_sources():
                try:

                    async def load(source: prices.PriceSource = source) -> PriceHistory:
                        return await source(self.client, ticker, as_of - timedelta(728), as_of)

                    raw = await self._cached(("prices", source, ticker), load, refresh)
                    prices.check(raw, needed=needed, as_of=as_of)
                    if raw.split_adjusted:
                        return raw, tried
                    listed, checked = await registry
                    splits = [*listed, *(company.splits() if company else [])]
                    return prices.apply_splits(raw, splits, registry_checked=checked), tried
                except SourceError as exc:
                    tried.append(str(exc))
            raise SourceError("Price history", "unavailable", "; ".join(tried) or "no source is configured")
        finally:
            registry.cancel()

    async def _registry(self, ticker: str) -> tuple[list[Any], bool]:
        try:
            return await self._cached(
                ("splits", ticker), lambda: prices.dolthub_splits(self.client, ticker)
            ), True
        except SourceError:
            return [], False

    async def company(self, ticker: str) -> sec.Company:
        table = await self._cached("tickers", lambda: sec.ticker_table(self.client))
        return await self._cached(("company", ticker), lambda: sec.company(self.client, ticker, table))

    async def collect(self, ticker: str, horizon_days: int, refresh: bool = False) -> Evidence:
        """Never raises for bad data: what is missing is part of the answer."""
        result = Evidence(
            evidence_id=f"{ticker.lower()}-{horizon_days}d-{uuid.uuid4().hex[:8]}",
            ticker=ticker,
            horizon_days=horizon_days,
            created_at=datetime.now(UTC),
            sample=self.sample,
            sufficient=False,
        )
        needed, as_of = prices.sessions_needed(horizon_days), self.today()
        company: sec.Company | None = None
        try:
            company = await self.company(ticker)
            result.company = company.name
        except SourceError as exc:
            result.missing_essential.append(f"Company financials: {exc}")

        async def get_filings() -> None:
            if company and not company.filings:
                await sec.add_filings(self.client, company)

        async def get_news() -> list[Any]:
            if company is None:
                return []
            return await self._cached(
                ("news", ticker), lambda: news.headlines(self.client, ticker, company.name, as_of), refresh
            )

        async def get_market() -> PriceHistory:
            return await self._cached("SPY", lambda: prices.market_history_recent(self.client, "SPY"))

        history, filings, items, market = await asyncio.gather(
            self.history(ticker, needed, company, refresh),
            get_filings(),
            get_news(),
            get_market(),
            return_exceptions=True,
        )
        for outcome in (history, filings, items, market):
            if isinstance(outcome, BaseException) and not isinstance(outcome, SourceError):
                raise outcome

        if isinstance(history, SourceError):
            result.missing_essential.append(f"Price history: {history.message}")
            priced = None
        else:
            priced, tried = history
            result.notes += [f"Skipped a price source. {t}" for t in tried] + priced.warnings
            add_price_facts(result, priced, None if isinstance(market, SourceError) else market, company)
        if company:
            if isinstance(filings, SourceError):
                result.missing_other.append(f"Recent filings: {filings.message}")
            result.filings = company.filings
            if window := sec.next_earnings_window(company.earnings_days, as_of):
                result.notes.append(
                    f"Next earnings are likely between {window[0]} and {window[1]}. This is an estimate from the "
                    "same quarter last year, not an announced date."
                )
            result.missing_essential += add_company_facts(result, company, priced, as_of)
        if isinstance(items, SourceError):
            result.missing_other.append(f"News and sentiment: {items}")
        elif not items:
            result.missing_other.append(
                "News and sentiment: no recent headlines found (missing coverage, not neutral)"
            )
        else:
            result.news = items
        result.notes.append("Price returns exclude dividends.")
        if self.sample:
            result.notes.insert(0, "SAMPLE DATA. The company and every figure are fictional.")
            for item in (*result.facts, *result.news, *result.filings):
                item.url = "sample data, no link"
                if not isinstance(item, Filing):
                    item.source = "Sample data (fictional)"
        result.sufficient = not result.missing_essential
        save(result)
        return result


def adder(result: Evidence, source: str, url: str) -> Callable[..., None]:
    def add(name: str, label: str, value: float | None, unit: Any, period: str) -> None:
        if value is not None:
            result.facts.append(
                Fact(
                    id=f"{result.ticker}.{name}",
                    label=label,
                    value=value,
                    unit=unit,
                    display=FORMATS[unit](value),
                    period=period,
                    source=source,
                    url=url,
                )
            )

    return add


def add_price_facts(
    result: Evidence, history: PriceHistory, market: PriceHistory | None, company: sec.Company | None
) -> None:
    bars = history.bars
    closes, day = [b.close for b in bars], bars[-1].day
    add = adder(result, history.source, history.url)
    at = f"as of {day}"
    add("close", "Closing price", closes[-1], "USD", at)
    for name, label, sessions in (
        ("return_1m", "1-month return", 21),
        ("return_3m", "3-month return", 63),
        ("return_6m", "6-month return", 126),
        ("return_1y", "1-year return", 252),
    ):
        if len(bars) > sessions:
            add(
                name,
                label,
                metrics.total_return(closes, sessions),
                "%",
                f"{bars[-1 - sessions].day} to {day}",
            )
    for sessions in (50, 200):
        level = metrics.average(closes, sessions)
        add(f"sma_{sessions}", f"{sessions}-day average price", level, "USD", at)
        if level:
            add(
                f"vs_sma_{sessions}",
                f"Price versus {sessions}-day average",
                (closes[-1] / level - 1) * 100,
                "%",
                at,
            )
    add("rsi_14", "14-day RSI", metrics.rsi(closes), "index", at)
    add("volatility", "Annualised volatility, last 63 sessions", metrics.volatility(closes), "%", at)
    year = bars[-252:]
    span = f"{year[0].day} to {day}"
    high, low = max(b.high for b in year), min(b.low for b in year)
    add("high_52w", "High of the past year", high, "USD", span)
    add("low_52w", "Low of the past year", low, "USD", span)
    add("vs_high_52w", "Price versus the past year's high", (closes[-1] / high - 1) * 100, "%", at)
    add(
        "max_drawdown",
        "Deepest fall from a peak in the past year",
        metrics.max_drawdown([b.close for b in year]),
        "%",
        span,
    )
    recent, usual = (sum(b.volume for b in bars[-n:]) / n for n in (20, 63))
    if usual:
        add("volume_ratio", "20-day volume versus 63-day volume", recent / usual, "x", at)
    if market and market.bars:
        spy = {b.day: b.close for b in market.bars}
        for name, label, sessions in (("1m", "1-month", 21), ("3m", "3-month", 63)):
            start = bars[-1 - sessions].day if len(bars) > sessions else None
            if start in spy and day in spy:
                ahead = metrics.total_return(closes, sessions) - (spy[day] / spy[start] - 1) * 100
                add(f"vs_spy_{name}", f"{label} return minus SPY's", ahead, "%", f"{start} to {day}")
        value = metrics.beta(bars, market.bars)
        add(
            "beta",
            "Beta versus SPY, last 100 sessions",
            value,
            "x",
            f"{market.bars[0].day} to {market.bars[-1].day}",
        )
    if company:
        moves = metrics.earnings_moves(bars, company.earnings_days[:4])
        for n, (released, move) in enumerate(moves, 1):
            add(
                f"earnings_move_{n}",
                f"Price move after the {released} earnings release",
                move,
                "%",
                str(released),
            )
        if moves:
            size = sum(abs(m) for _, m in moves) / len(moves)
            add("earnings_move_avg", f"Average size of the last {len(moves)} earnings moves", size, "%",
                f"{moves[-1][0]} to {moves[0][0]}")  # fmt: skip
    for split in history.splits:
        result.notes.append(
            f"Prices before {split.day} are restated for a {split.ratio:g}-for-1 split, confirmed by {split.source}."
        )


def add_company_facts(
    result: Evidence, company: sec.Company, history: PriceHistory | None, as_of: date
) -> list[str]:
    """Add what the filings support, and return what is essential but absent."""
    add = adder(result, sec.SEC, company.url)
    revenue, income = company.series(*sec.REVENUE), company.series(*sec.NET_INCOME)
    if not revenue or not income:
        return ["Company financials: revenue or net income is not in the company's structured SEC filings"]
    end = income[-1].end
    if (age := (as_of - end).days) > 200:
        return [f"Company financials: the newest reported period ended {end}, {age} days ago"]
    year_ago = next(
        (p.end for p in reversed(income) if 350 <= (end - p.end).days <= 380), end - timedelta(364)
    )
    q, ttm = f"quarter ended {end}", f"12 months to {end}"
    versus = f"quarter ended {end} versus quarter ended {year_ago}"

    sales, sales_before = sec.quarter(revenue, end), sec.quarter(revenue, year_ago)
    profit, profit_before = sec.quarter(income, end), sec.quarter(income, year_ago)
    if sales is None or profit is None:
        return [
            f"Company financials: no verifiable quarterly revenue and net income for the period ended {end}"
        ]
    add("revenue_q", "Quarterly revenue", sales, "USD", q)
    if sales_before:
        add(
            "revenue_q_prior",
            "Quarterly revenue a year earlier",
            sales_before,
            "USD",
            f"quarter ended {year_ago}",
        )
        add(
            "revenue_growth",
            "Revenue growth, year over year",
            metrics.pct_change(sales_before, sales),
            "%",
            versus,
        )
    add("net_income_q", "Quarterly net income", profit, "USD", q)
    if profit_before:
        add(
            "net_income_growth",
            "Net income growth, year over year",
            metrics.pct_change(profit_before, profit),
            "%",
            versus,
        )

    gross, cost = company.series(*sec.GROSS), company.series(*sec.COST)
    operating = company.series(*sec.OPERATING)

    def gross_profit(at: date, total: float) -> float | None:
        direct = sec.quarter(gross, at)
        costs = sec.quarter(cost, at)
        return direct if direct is not None else total - costs if costs is not None else None

    for name, label, now, before in (
        ("gross_margin", "Gross margin", gross_profit(end, sales),
         gross_profit(year_ago, sales_before) if sales_before else None),
        ("operating_margin", "Operating margin", sec.quarter(operating, end), sec.quarter(operating, year_ago)),
        ("net_margin", "Net margin", profit, profit_before),
    ):  # fmt: skip
        if now is not None and sales > 0:
            add(name, label, now / sales * 100, "%", q)
            if before is not None and sales_before and sales_before > 0:
                add(
                    f"{name}_prior",
                    f"{label} a year earlier",
                    before / sales_before * 100,
                    "%",
                    f"quarter ended {year_ago}",
                )

    ttm_sales, ttm_profit = sec.trailing_year(revenue, end), sec.trailing_year(income, end)
    cash_in, capex = (
        sec.trailing_year(company.series(*sec.CASH_FLOW), end),
        sec.trailing_year(company.series(*sec.CAPEX), end),
    )
    free_cash = cash_in - capex if cash_in is not None and capex is not None else None
    add("revenue_ttm", "Revenue, trailing 12 months", ttm_sales, "USD", ttm)
    add("net_income_ttm", "Net income, trailing 12 months", ttm_profit, "USD", ttm)
    add("free_cash_flow_ttm", "Free cash flow, trailing 12 months", free_cash, "USD", ttm)
    levels = {}
    for name, label, tags in (("cash", "Cash and equivalents", sec.CASH), ("debt", "Long-term debt", sec.DEBT),
                              ("equity", "Shareholders' equity", sec.EQUITY)):  # fmt: skip
        found = company.series(*tags)
        if found and (as_of - found[-1].end).days <= 200:
            levels[name] = found[-1].value
            add(name, label, found[-1].value, "USD", f"as of {found[-1].end}")
    if "debt" in levels and levels.get("equity", 0) > 0:
        add(
            "debt_to_equity",
            "Long-term debt to equity",
            levels["debt"] / levels["equity"],
            "x",
            f"as of {end}",
        )

    shares = company.shares(as_of)
    if shares is None:
        result.missing_other.append("Valuation: no reliable share count (common with several share classes)")
    elif history:
        count, basis = shares
        last = history.bars[-1]
        total = count.value
        for split in history.splits:
            if count.end < split.day and count.filed < split.day:
                total *= split.ratio
        cap = total * last.close
        mixed = f"price {last.day}, {basis} {count.end}"
        priced = adder(result, f"Calculated from {history.source} and {sec.SEC}", company.url)
        priced("market_cap", f"Market value, using {basis}", cap, "USD", mixed)
        if ttm_profit and ttm_profit > 0:
            priced(
                "pe_ttm",
                "Price to earnings, trailing 12 months",
                cap / ttm_profit,
                "x",
                f"{mixed}; earnings {ttm}",
            )
        if ttm_sales and ttm_sales > 0:
            priced(
                "ps_ttm", "Price to sales, trailing 12 months", cap / ttm_sales, "x", f"{mixed}; sales {ttm}"
            )
        if free_cash is not None:
            priced(
                "fcf_yield", "Free cash flow yield", free_cash / cap * 100, "%", f"{mixed}; cash flow {ttm}"
            )
    return []

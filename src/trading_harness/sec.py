"""Company financials and filings from the SEC's public JSON, without a key."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from .config import sec_user_agent
from .models import Filing, Split
from .net import Limiter, SourceError, fetch, parse_json

SEC = "SEC EDGAR"
_polite = Limiter(0.15)  # The SEC allows 10 requests a second.


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    return await fetch(client, SEC, url, headers={"User-Agent": sec_user_agent()}, limiter=_polite)


REVENUE = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "RevenuesNetOfInterestExpense",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
)
NET_INCOME = ("NetIncomeLoss", "ProfitLoss")
COST = ("CostOfRevenue", "CostOfGoodsAndServicesSold")
GROSS = ("GrossProfit",)
OPERATING = ("OperatingIncomeLoss",)
CASH_FLOW = ("NetCashProvidedByUsedInOperatingActivities",)
CAPEX = ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets")
DILUTED = ("WeightedAverageNumberOfDilutedSharesOutstanding",)
DEBT = ("LongTermDebt", "LongTermDebtNoncurrent")
CASH = ("CashAndCashEquivalentsAtCarryingValue",)
EQUITY = ("StockholdersEquity",)


@dataclass(frozen=True)
class Period:
    start: date | None
    end: date
    value: float
    filed: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1 if self.start else 0


@dataclass
class Company:
    ticker: str
    cik: int
    name: str
    shares_class_count: int = 1
    facts: dict[str, Any] = field(default_factory=dict)
    filings: list[Filing] = field(default_factory=list)
    earnings_days: list[tuple[date, bool]] = field(default_factory=list)
    """Dates of earnings releases (8-K item 2.02), newest first, and whether each came after the close."""

    @property
    def url(self) -> str:
        return f"https://www.sec.gov/edgar/browse/?CIK={self.cik}"

    def series(self, *tags: str) -> list[Period]:
        """One concept's values, from whichever tag the company used most recently. Latest filing wins."""
        best: list[Period] = []
        for tag in tags:
            units = self.facts.get("us-gaap", {}).get(tag, {}).get("units", {})
            rows = units.get("USD") or units.get("shares") or []
            latest: dict[tuple[date | None, date], Period] = {}
            for row in rows:
                start = date.fromisoformat(row["start"]) if row.get("start") else None
                item = Period(
                    start, date.fromisoformat(row["end"]), row["val"], date.fromisoformat(row["filed"])
                )
                old = latest.get((start, item.end))
                if old is None or item.filed >= old.filed:
                    latest[start, item.end] = item
            found = sorted(latest.values(), key=lambda p: (p.end, p.days))
            if found and (not best or found[-1].end > best[-1].end):
                best = found
        return best

    def shares(self, as_of: date) -> tuple[Period, str] | None:
        """Shares outstanding from a recent filing's cover; diluted average shares when there is one share class."""
        rows = (
            self.facts.get("dei", {})
            .get("EntityCommonStockSharesOutstanding", {})
            .get("units", {})
            .get("shares", [])
        )
        cover = [
            Period(None, date.fromisoformat(r["end"]), r["val"], date.fromisoformat(r["filed"])) for r in rows
        ]
        if cover:
            newest = max(cover, key=lambda p: (p.end, p.filed))
            if (as_of - newest.end).days <= 200:
                return newest, "shares outstanding"
        diluted = [p for p in self.series(*DILUTED) if 80 <= p.days <= 375]
        if self.shares_class_count == 1 and diluted and (as_of - diluted[-1].end).days <= 200:
            newest = min((p for p in diluted if p.end == diluted[-1].end), key=lambda p: p.days)
            return newest, "diluted average shares"
        return None

    def splits(self) -> list[Split]:
        """Split ratios companies tag in their filings, which confirm a jump once the next report is out.

        Some companies tag a 1-for-10 reverse split as 10 rather than 0.1, so both readings are offered.
        """
        units = self.facts.get("us-gaap", {}).get("StockholdersEquityNoteStockSplitConversionRatio1", {})
        rows = [r for group in units.get("units", {}).values() for r in group]
        tagged = {
            (date.fromisoformat(r["end"]), float(r["val"])) for r in rows if r["val"] and float(r["val"]) > 0
        }
        return [
            Split(day=day, ratio=ratio, source=SEC)
            for day, value in sorted(tagged)
            if value != 1
            for ratio in (value, 1 / value)
        ]


def quarter(series: list[Period], end: date) -> float | None:
    """The three months to `end`: reported directly, or the year (or year to date) less the earlier part."""
    close = [p for p in series if abs((p.end - end).days) <= 3 and p.start]
    for p in close:
        if 75 <= p.days <= 105:
            return p.value
    for whole in sorted(close, key=lambda p: p.days):
        for part in series:
            if part.start and whole.start and abs((part.start - whole.start).days) <= 3:
                if 75 <= (whole.end - part.end).days <= 105:
                    return whole.value - part.value
    return None


def trailing_year(series: list[Period], end: date) -> float | None:
    """The twelve months to `end`: the last fiscal year, plus this year to date, less last year to date."""
    flows = [p for p in series if p.start]
    now = [p for p in flows if abs((p.end - end).days) <= 3]
    if annual := next((p for p in now if 350 <= p.days <= 380), None):
        return annual.value
    if not now:
        return None
    ytd = max(now, key=lambda p: p.days)
    year = next((p for p in flows if 350 <= p.days <= 380 and 0 < (ytd.start - p.end).days <= 5), None)
    prior = next(
        (p for p in flows if 350 <= (ytd.end - p.end).days <= 380 and abs(p.days - ytd.days) <= 9), None
    )
    return year.value + ytd.value - prior.value if year and prior else None


async def ticker_table(client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    response = await _get(client, "https://www.sec.gov/files/company_tickers.json")
    return {row["ticker"].replace("-", "."): row for row in parse_json(SEC, response).values()}


async def company(client: httpx.AsyncClient, ticker: str, table: dict[str, dict[str, Any]]) -> Company:
    row = table.get(ticker)
    if row is None:
        raise SourceError(SEC, "not_found", f"{ticker} is not in the SEC's list of US-listed companies")
    cik = int(row["cik_str"])
    classes = [t for t, r in table.items() if r["cik_str"] == row["cik_str"] and ".P" not in t]
    result = Company(ticker, cik, row["title"], shares_class_count=len(classes))
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    try:
        result.facts = parse_json(SEC, await _get(client, url)).get("facts", {})
    except SourceError as exc:
        if exc.kind != "not_found":
            raise
        raise SourceError(SEC, "not_found", f"no structured financials filed for {row['title']}") from exc
    return result


async def add_filings(client: httpx.AsyncClient, target: Company) -> None:
    url = f"https://data.sec.gov/submissions/CIK{target.cik:010d}.json"
    recent = parse_json(SEC, await _get(client, url))["filings"]["recent"]
    for i, form in enumerate(recent["form"]):
        day, items = date.fromisoformat(recent["filingDate"][i]), recent["items"][i]
        if form == "8-K" and "2.02" in items:
            accepted = datetime.fromisoformat(recent["acceptanceDateTime"][i])
            target.earnings_days.append(
                (day, accepted.hour >= 20)
            )  # 20:00 UTC is 15:00 or 16:00 in New York.
        if form in ("8-K", "10-Q", "10-K") and len(target.filings) < 8:
            accession = recent["accessionNumber"][i].replace("-", "")
            target.filings.append(
                Filing(
                    id=f"{target.ticker}.filing{len(target.filings) + 1}",
                    form=form,
                    day=day,
                    items=items,
                    url=f"https://www.sec.gov/Archives/edgar/data/{target.cik}/{accession}/{recent['primaryDocument'][i]}",
                )
            )


def next_earnings_window(days: list[tuple[date, bool]], as_of: date) -> tuple[date, date] | None:
    """An estimate, from the same quarter last year. Companies rarely announce dates in structured filings."""
    expected = [d + timedelta(364) for d, _ in days if as_of <= d + timedelta(364) <= as_of + timedelta(120)]
    return (min(expected) - timedelta(7), min(expected) + timedelta(7)) if expected else None

"""Two fictional companies, served through the same code paths as live data. No network, no keys."""

from __future__ import annotations

import json
import math
import random
from datetime import UTC, date, datetime, time, timedelta

import httpx

from .evidence import Collector
from .net import Limiter

COMPANIES = {
    # ticker: (CIK, name, first price, daily drift, quarterly revenue, yearly growth, net margin now and a year ago)
    "XMPLA": (9000001, "Example Rockets Inc", 400.0, 0.0009, 112e6, 0.12, 0.14, 0.18),
    "XMPLB": (9000002, "Example Bakeries Corp", 60.0, 0.0002, 80e6, 0.04, 0.09, 0.08),
}
SPLIT_SESSIONS_AGO = 150
SHARES = {"XMPLA": 40e6, "XMPLB": 25e6}


def sessions(today: date, count: int = 500) -> list[date]:
    days, day = [], today - timedelta(1)
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(1)
    return days[::-1]


def bars(ticker: str, today: date) -> list[dict[str, object]]:
    """A seeded random walk. XMPLA splits 4-for-1, so its as-traded prices drop overnight."""
    rng = random.Random(ticker)
    seed_price, drift = (400.0, 0.0004) if ticker == "SPY" else COMPANIES[ticker][2:4]
    days, price, rows = sessions(today), seed_price, []
    for n, day in enumerate(days):
        opening = price * math.exp(rng.gauss(0, 0.004))
        price = opening * math.exp(rng.gauss(drift, 0.008 if ticker == "SPY" else 0.017))
        factor = 4 if ticker == "XMPLA" and n >= len(days) - SPLIT_SESSIONS_AGO else 1
        high, low = max(opening, price) * 1.006, min(opening, price) * 0.994
        stamp = datetime.combine(day, time(5), UTC).isoformat().replace("+00:00", "Z")
        rows.append(
            {"symbol": ticker, "timestamp": stamp, "volume": round(rng.uniform(0.8, 1.2) * 1e6 * factor)}
            | {
                k: round(v / factor, 4)
                for k, v in (("open", opening), ("high", high), ("low", low), ("close", price))
            }
        )
    return rows


def quarter_ends(today: date) -> list[date]:
    """The last nine calendar quarter ends that a company would have reported by now, newest first."""
    ends, year, month = [], today.year, 12
    while len(ends) < 9:
        end = date(year + month // 12, month % 12 + 1, 1) - timedelta(1)
        if end <= today - timedelta(45):
            ends.append(end)
        month -= 3
        if month == 0:
            year, month = year - 1, 12
    return ends


def company_facts(ticker: str, today: date) -> dict[str, object]:
    _, name, _, _, revenue, growth, margin, margin_before = COMPANIES[ticker]
    tags: dict[str, list[dict[str, object]]] = {}

    def put(tag: str, end: date, value: float, start: date | None = None) -> None:
        row = {"end": str(end), "val": round(value), "filed": str(end + timedelta(30)), "form": "10-Q"}
        tags.setdefault(tag, []).append(row | ({"start": str(start)} if start else {}))

    ends = quarter_ends(today)
    amounts = {}
    for n, end in enumerate(ends):
        sales = revenue / (1 + growth) ** (n / 4)
        share = margin + (margin_before - margin) * min(n, 4) / 4
        amounts[end] = {
            "Revenues": sales, "NetIncomeLoss": sales * share, "GrossProfit": sales * (share + 0.3),
            "OperatingIncomeLoss": sales * (share + 0.04), "NetCashProvidedByUsedInOperatingActivities": sales * (share + 0.05),
            "PaymentsToAcquirePropertyPlantAndEquipment": sales * 0.03,
        }  # fmt: skip
    for end, values in amounts.items():
        for tag, value in values.items():
            put(tag, end, value, date(end.year, end.month - 2, 1))
            # Companies also report the year to date, which the trailing-year sums rely on.
            parts = [amounts[e][tag] for e in ends if e.year == end.year and e <= end]
            if len(parts) == end.month // 3 > 1:
                put(tag, end, sum(parts), date(end.year, 1, 1))
        put("CashAndCashEquivalentsAtCarryingValue", end, 90e6)
        put("LongTermDebt", end, 60e6)
        put("StockholdersEquity", end, 240e6)
    cover = {
        "end": str(ends[0] + timedelta(20)),
        "val": SHARES[ticker],
        "filed": str(ends[0] + timedelta(30)),
    }
    return {
        "entityName": name,
        "facts": {
            "us-gaap": {tag: {"units": {"USD": rows}} for tag, rows in tags.items()},
            "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [cover]}}},
        },
    }


def submissions(ticker: str, today: date) -> dict[str, object]:
    rows = [(e + timedelta(d), form, items) for e in quarter_ends(today)[:5]
            for d, form, items in ((30, "10-Q", ""), (24, "8-K", "2.02,9.01"))]  # fmt: skip
    return {
        "filings": {
            "recent": {
                "form": [f for _, f, _ in rows],
                "filingDate": [str(d) for d, _, _ in rows],
                "acceptanceDateTime": [f"{d}T21:05:00.000Z" for d, _, _ in rows],
                "items": [i for _, _, i in rows],
                "accessionNumber": [f"0000000000-00-{n:06d}" for n in range(len(rows))],
                "primaryDocument": ["sample.htm"] * len(rows),
            }
        }
    }


def headlines(name: str, today: date) -> dict[str, object]:
    titles = [
        f"{name} revenue climbs while margins narrow",
        f"Analysts split on {name} ahead of next results",
        f"{name} opens second plant to meet demand",
    ]
    return {
        "articles": [
            {"title": t, "seendate": f"{today - timedelta(3 * n + 2):%Y%m%d}T120000Z", "domain": "example.com",
             "url": "https://example.com/sample"}
            for n, t in enumerate(titles)
        ]
    }  # fmt: skip


def respond(request: httpx.Request, today: date) -> httpx.Response:
    """Answer as each live service would."""
    host, path, params = request.url.host, request.url.path, request.url.params
    by_cik = {f"{row[0]:010d}": ticker for ticker, row in COMPANIES.items()}
    if host == "getmarkethistory.com":
        ticker = path.split("/")[-2]
        if ticker not in (*COMPANIES, "SPY"):
            return httpx.Response(404, json={"code": "unknown_ticker"})
        rows = bars(ticker, today)
        rows = rows if "start" in params else rows[-100:]
        return httpx.Response(
            200, text="\n".join(map(json.dumps, rows)), headers={"x-row-count": str(len(rows))}
        )
    if host == "www.dolthub.com":
        split_day = sessions(today)[-SPLIT_SESSIONS_AGO]
        split = {"ex_date": str(split_day), "to_factor": "4", "for_factor": "1"}
        rows = [split] if "FROM split" in params["q"] and "XMPLA" in params["q"] else []
        return httpx.Response(200, json={"query_execution_status": "Success", "rows": rows})
    if path.endswith("company_tickers.json"):
        table = {
            str(n): {"cik_str": c[0], "ticker": t, "title": c[1]}
            for n, (t, c) in enumerate(COMPANIES.items())
        }
        return httpx.Response(200, json=table)
    if host == "data.sec.gov":
        ticker = by_cik.get(path.rpartition("CIK")[2].removesuffix(".json"))
        if ticker:
            return httpx.Response(
                200, json=(company_facts if "companyfacts" in path else submissions)(ticker, today)
            )
    if host == "api.gdeltproject.org":
        name = params["query"].split('"')[1]
        return httpx.Response(200, json=headlines(name, today))
    return httpx.Response(404)


class SampleCollector(Collector):
    sample = True

    def __init__(self) -> None:
        super().__init__()
        Limiter.enabled = False
        self._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: respond(r, self.today())))

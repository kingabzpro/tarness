"""Dated headlines. No headlines means no coverage, never neutral sentiment."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import httpx

from .config import env
from .models import NewsItem
from .net import Limiter, SourceError, fetch, parse_json

GDELT = "GDELT"
_slow = Limiter(6)  # GDELT asks for at most one request every five seconds.
_SUFFIX = re.compile(
    r"[,.]?\s+(inc|corp|corporation|co|company|ltd|plc|holdings?|group|platforms|incorporated|& co|com|n\.?v|s\.?a)\b\.?.*$",
    re.I,
)


def short_name(company: str) -> str:
    """The name headlines use: 'NVIDIA CORP' becomes 'NVIDIA'."""
    name = _SUFFIX.sub("", company).strip(" ,.&/")
    return name if len(name) > 2 else company


def _tidy(title: str) -> str:
    """GDELT puts spaces around punctuation: '24 %' and '$10 , 000'."""
    title = re.sub(r"\s+([,.%:;!?'’])", r"\1", title.strip())
    title = re.sub(r"(\d,)\s+(\d{3})", r"\1\2", title)
    return re.sub(r"\s+", " ", re.sub(r"(\w)\s-\s(?=\w)", r"\1-", title))


async def gdelt(client: httpx.AsyncClient, ticker: str, company: str, as_of: date) -> list[NewsItem]:
    name = short_name(company)
    params = {
        "query": f'"{name}" sourcelang:english sourcecountry:US',
        "mode": "artlist",
        "format": "json",
        "maxrecords": 75,
        "timespan": "3w",
        "sort": "datedesc",
    }
    response = await fetch(
        client,
        GDELT,
        "https://api.gdeltproject.org/api/v2/doc/doc",
        params=params,
        limiter=_slow,
        backoff=6,
        deadline=45,
    )
    rows = parse_json(GDELT, response).get("articles", [])
    words = re.compile(rf"\b({re.escape(name)}|{re.escape(ticker)})\b", re.I)
    items: list[NewsItem] = []
    seen: set[str] = set()
    for row in rows:
        title = _tidy(row.get("title", ""))
        key = re.sub(r"\W+", "", title).lower()[:60]
        day = datetime.strptime(row["seendate"], "%Y%m%dT%H%M%SZ").date()
        if not words.search(title) or key in seen or not as_of - timedelta(22) <= day <= as_of + timedelta(1):
            continue
        seen.add(key)
        items.append(
            NewsItem(
                id=f"{ticker}.news{len(items) + 1}",
                title=title,
                day=day,
                publisher=row["domain"],
                url=row["url"],
                source=GDELT,
            )
        )
        if len(items) == 12:
            break
    return items


async def alpha_vantage(client: httpx.AsyncClient, ticker: str, company: str, as_of: date) -> list[NewsItem]:
    source = "Alpha Vantage"
    params = {
        "function": "NEWS_SENTIMENT",
        "tickers": ticker,
        "limit": 50,
        "apikey": env("ALPHAVANTAGE_API_KEY") or "",
    }
    body = parse_json(source, await fetch(client, source, "https://www.alphavantage.co/query", params=params))
    if "feed" not in body:
        raise SourceError(
            source, "refused", "news is not available on this plan, or the rate limit was reached"
        )
    rows = [(datetime.strptime(r["time_published"][:8], "%Y%m%d").date(), r) for r in body["feed"]]
    rows = [(day, r) for day, r in rows if as_of - timedelta(22) <= day <= as_of + timedelta(1)][:12]
    return [
        NewsItem(
            id=f"{ticker}.news{n}",
            title=r["title"],
            day=day,
            publisher=r["source"],
            url=r["url"],
            source=source,
        )
        for n, (day, r) in enumerate(rows, 1)
    ]


async def headlines(client: httpx.AsyncClient, ticker: str, company: str, as_of: date) -> list[NewsItem]:
    """Try each configured feed until one has headlines. Raises when none could be reached."""
    feeds = [alpha_vantage, gdelt] if env("ALPHAVANTAGE_API_KEY") else [gdelt]
    problem: SourceError | None = None
    for feed in feeds:
        try:
            if found := await feed(client, ticker, company, as_of):
                return found
        except SourceError as exc:
            problem = exc
        except (KeyError, ValueError, TypeError, AttributeError):
            problem = SourceError(feed.__name__, "malformed", "the news response could not be read")
    if problem:
        raise problem
    return []

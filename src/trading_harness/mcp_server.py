"""The market data and filings tools, as an MCP server. The chat uses it in process; `trade mcp` serves it to others."""

from __future__ import annotations

import re
from typing import Annotated, Any

from mcp.server import MCPServer
from pydantic import Field

from . import reports
from .evidence import Collector
from .models import Evidence
from .net import SourceError

TICKER = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
EIGHT_K = {
    "1.01": "material agreement", "1.02": "agreement ended", "1.03": "bankruptcy", "1.05": "cybersecurity incident",
    "2.01": "acquisition or disposal completed", "2.02": "results of operations", "2.03": "new debt obligation",
    "2.05": "restructuring costs", "2.06": "impairment", "3.01": "listing notice", "4.01": "auditor change",
    "4.02": "past financials unreliable", "5.02": "director or officer change", "5.07": "shareholder vote",
    "7.01": "Regulation FD disclosure", "8.01": "other events", "9.01": "exhibits",
}  # fmt: skip


def normalise(ticker: str) -> str:
    clean = ticker.strip().upper().lstrip("$").replace("-", ".")
    if not TICKER.fullmatch(clean):
        raise ValueError(f"{ticker!r} is not a US stock ticker. Use a symbol such as AAPL or BRK.B.")
    return clean


def view(evidence: Evidence) -> dict[str, Any]:
    """What the model reads: compact, with every ID it needs to cite."""
    return {
        "evidence_id": evidence.evidence_id,
        "ticker": evidence.ticker,
        "company": evidence.company,
        "horizon_days": evidence.horizon_days,
        "collected_at": f"{evidence.created_at:%Y-%m-%d %H:%M} UTC",
        "sample": evidence.sample,
        "sufficient_for_signal": evidence.sufficient,
        "missing_essential": evidence.missing_essential,
        "missing_other": evidence.missing_other,
        "notes": evidence.notes,
        "facts": [f.model_dump(include={"id", "label", "display", "period", "source"}) for f in evidence.facts],
        "news_headlines_only": [n.model_dump(mode="json", include={"id", "title", "day", "publisher"}) for n in evidence.news],
        "filings": [
            {"id": f.id, "form": f.form, "day": str(f.day),
             "about": ", ".join(EIGHT_K.get(i, i) for i in f.items.split(",") if i and i != "9.01")}
            for f in evidence.filings
        ],
    }  # fmt: skip


def build_server(collector: Collector, *, save_gaps: bool = False) -> MCPServer:
    server = MCPServer(
        "market-research",
        instructions="Dated, sourced evidence on US-listed stocks. Figures are calculated in Python from the sources named.",
        log_level="WARNING",
    )

    @server.tool()
    async def get_evidence(
        ticker: Annotated[str, Field(description="One US ticker, such as AAPL or BRK.B")],
        horizon_days: Annotated[
            int, Field(ge=1, le=1825, description="Holding period in days: 3 months is 92, 1 year is 365")
        ],
        refresh: Annotated[
            bool, Field(description="Fetch again instead of reusing data from the past hour")
        ] = False,
    ) -> dict[str, Any]:
        """Collect prices, financials, filings and headlines for one stock and calculate its metrics.

        The first call for a ticker can take about a minute. When sufficient_for_signal is false, no signal may be given.
        """
        evidence = await collector.collect(normalise(ticker), horizon_days, refresh)
        if save_gaps and not evidence.sufficient:
            reports.finish(evidence, "insufficient_data", reason="No signal: essential evidence is missing.")
        return view(evidence)

    @server.tool()
    async def get_company_filings(
        ticker: Annotated[str, Field(description="One US ticker")],
    ) -> dict[str, Any]:
        """List a company's latest 8-K, 10-Q and 10-K filings with links to the SEC."""
        from . import sec

        symbol = normalise(ticker)
        try:
            company = await collector.company(symbol)
            if not company.filings:
                await sec.add_filings(collector.client, company)
        except SourceError as exc:
            return {"ticker": symbol, "error": str(exc)}
        return {
            "ticker": symbol,
            "company": company.name,
            "filings": [
                {"form": f.form, "day": str(f.day), "url": f.url,
                 "about": ", ".join(EIGHT_K.get(i, i) for i in f.items.split(",") if i)}
                for f in company.filings
            ],
        }  # fmt: skip

    return server

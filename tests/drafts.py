"""A valid report on the sample companies, for tests to break."""

from __future__ import annotations

import copy
from typing import Any


def draft(evidence: dict[str, Any], signal: str = "Hold") -> dict[str, Any]:
    ticker, shown = evidence["ticker"], {f["id"]: f["display"] for f in evidence["facts"]}

    def claim(text: str, *names: str) -> dict[str, Any]:
        ids = [f"{ticker}.{n}" for n in names]
        return {"text": text.format(*(shown.get(i, "") for i in ids)), "evidence_ids": ids}

    has_news = bool(evidence["news_headlines_only"])
    news = [claim("Headlines point both ways.", "news1", "news2")] if has_news else []
    stance = "mixed" if has_news else "unavailable"
    return copy.deepcopy(
        {
            "evidence_id": evidence["evidence_id"],
            "signal": signal,
            "confidence": "medium",
            "rationale": claim("The 3-month return is {}.", "return_3m"),
            "conflicting_evidence": claim("The P/E is {}.", "pe_ttm"),
            "what_would_change": ["A close below the 200-day average."],
            "technicals": {"stance": "mixed", "claims": [claim("The RSI is {}.", "rsi_14")]},
            "fundamentals": {"stance": "mixed", "claims": [claim("Net margin is {}.", "net_margin")]},
            "news": {"stance": stance, "claims": news},
            "sentiment": {"stance": stance, "claims": news},
            "risks": {"stance": "moderate", "claims": [claim("Volatility is {}.", "volatility")]},
        }
    )

"""The data that moves between sources, calculations, the agent and saved reports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field

Signal = Literal["Buy", "Hold", "Sell"]
Area = Literal["technicals", "fundamentals", "news", "sentiment", "risks"]
AREAS: tuple[Area, ...] = ("technicals", "fundamentals", "news", "sentiment", "risks")


class Bar(BaseModel):
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float


class Split(BaseModel):
    day: date
    ratio: float
    """New shares per old share: 10 for a 10-for-1 split."""
    source: str


class PriceHistory(BaseModel):
    ticker: str
    source: str
    url: str
    retrieved_at: datetime
    split_adjusted: bool
    """Whether the bars already account for every split in the window."""
    bars: list[Bar]
    splits: list[Split] = []
    warnings: list[str] = []


class Fact(BaseModel):
    """One figure the agent may quote."""

    id: str
    label: str
    value: float
    unit: Literal["USD", "%", "x", "shares", "index", "sessions"]
    display: str
    period: str
    """The date or period the figure describes."""
    source: str
    url: str


class NewsItem(BaseModel):
    id: str
    title: str
    day: date
    publisher: str
    url: str
    source: str


class Filing(BaseModel):
    id: str
    form: str
    day: date
    items: str
    url: str


class Evidence(BaseModel):
    """Everything known about one ticker for one holding period."""

    evidence_id: str
    ticker: str
    company: str | None = None
    horizon_days: int
    created_at: datetime
    sample: bool = False
    sufficient: bool
    """False when essential evidence is missing: no signal may be given."""
    missing_essential: list[str] = []
    missing_other: list[str] = []
    notes: list[str] = []
    facts: list[Fact] = []
    news: list[NewsItem] = []
    filings: list[Filing] = []

    def fact(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fact_id), None)


class Claim(BaseModel):
    text: str = Field(description="One finding. Quote figures exactly as shown in the cited facts.")
    evidence_ids: list[str] = Field(
        min_length=1,
        description="IDs of the facts, news items or filings that support every part of the text.",
    )


def _one_claim(value: Any) -> Any:
    """Models often send a list where one claim is asked for. Joining them loses nothing, and all IDs are kept."""
    if isinstance(value, list) and value and all(isinstance(v, dict) and "text" in v for v in value):
        ids = [i for v in value for i in v.get("evidence_ids", [])]
        return {"text": " ".join(str(v["text"]) for v in value), "evidence_ids": list(dict.fromkeys(ids))}
    return value


SingleClaim = Annotated[Claim, BeforeValidator(_one_claim)]


class AreaView(BaseModel):
    stance: Literal["positive", "neutral", "mixed", "negative", "unavailable"]
    claims: list[Claim] = Field(default=[], description="Empty only when the stance is unavailable.")


class RiskView(BaseModel):
    stance: Literal["low", "moderate", "high"] = Field(description="How risky this holding period looks.")
    claims: list[Claim] = Field(min_length=1)


class ReportDraft(BaseModel):
    """What the agent writes. Python checks it before anyone sees it."""

    evidence_id: str
    signal: Signal = Field(
        description="Against SPY over the holding period. Buy: more likely to beat it. Sell: more likely to trail it. "
        "Hold: a real toss-up."
    )
    confidence: Literal["low", "medium", "high"]
    rationale: SingleClaim = Field(
        description="Why this signal fits this holding period, in two to four sentences."
    )
    # Short fields first: smaller models tend to forget what follows the nested sections.
    conflicting_evidence: SingleClaim = Field(description="The strongest evidence against the signal.")
    what_would_change: list[str] = Field(
        min_length=1, max_length=5, description="Observable events or levels that would change the signal."
    )
    technicals: AreaView
    fundamentals: AreaView
    news: AreaView
    sentiment: AreaView
    risks: RiskView


class Report(BaseModel):
    """A checked report, as saved and shown."""

    report_id: str
    ticker: str
    company: str | None = None
    horizon_days: int
    created_at: datetime
    sample: bool = False
    outcome: Literal["signal", "insufficient_data", "withheld"]
    reason: str | None = None
    draft: ReportDraft | None = None
    facts: list[Fact] = []
    news: list[NewsItem] = []
    filings: list[Filing] = []
    missing: list[str] = []
    notes: list[str] = []

    @property
    def signal(self) -> Signal | None:
        return self.draft.signal if self.outcome == "signal" and self.draft else None

    @property
    def verdict(self) -> str:
        if self.signal:
            return self.signal
        return "Insufficient data" if self.outcome == "insufficient_data" else "Withheld"


def horizon_label(days: int) -> str:
    if days % 365 == 0:
        years = days // 365
        return "1 year" if years == 1 else f"{years} years"
    if days < 28:
        return f"{days} days"
    months = round(days / 30.4)
    return "1 month" if months == 1 else f"{months} months"

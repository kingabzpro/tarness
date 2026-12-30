"""Check a drafted report against its evidence, then save and show it."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from . import figures
from .config import subdir
from .evidence import FRESH_MINUTES
from .models import AREAS, Claim, Evidence, Report, ReportDraft, horizon_label

TITLES = {"technicals": "Technicals", "fundamentals": "Fundamentals", "news": "News", "sentiment": "Sentiment",
          "risks": "Risks"}  # fmt: skip


def claims(draft: ReportDraft) -> list[tuple[str, Claim]]:
    named = [("rationale", draft.rationale)]
    for area in AREAS:
        named += [(area, claim) for claim in getattr(draft, area).claims]
    return [*named, ("conflicting_evidence", draft.conflicting_evidence)]


def problems(
    draft: ReportDraft,
    evidence: Evidence,
    now: datetime | None = None,
    calculated: Iterable[tuple[str, set[str]]] = (),
) -> list[str]:
    """Everything that stops this report from being shown, worded so the agent can fix it.

    `calculated` holds results of the calculate tool with the fact IDs behind each. A claim that uses one must cite both.
    """
    found = []
    if not evidence.sufficient:
        return [
            "Essential evidence is missing, so no signal may be given: "
            + "; ".join(evidence.missing_essential)
        ]
    if (now or datetime.now(UTC)) - evidence.created_at > timedelta(minutes=FRESH_MINUTES):
        return ["This evidence is out of date. Call get_evidence again and use the new evidence_id."]
    facts = {f.id: f for f in evidence.facts}
    news = {n.id: n for n in evidence.news}
    filings = {f.id: f for f in evidence.filings}
    for place, claim in claims(draft):
        unknown = [i for i in claim.evidence_ids if i not in facts and i not in news and i not in filings]
        if unknown:
            found.append(
                f"{place}: unknown evidence IDs {', '.join(unknown)}. Use IDs from {evidence.evidence_id}."
            )
            continue
        cited = [facts[i] for i in claim.evidence_ids if i in facts]
        quoted = " ".join(
            [news[i].title for i in claim.evidence_ids if i in news]
            + [f"{filings[i].form} {filings[i].items}" for i in claim.evidence_ids if i in filings]
        )
        loose = figures.find(quoted) + [f for fact in cited for f in figures.find(fact.label)]
        for result, ids in calculated:
            if ids <= set(claim.evidence_ids):
                loose += figures.find(result)
        for figure in figures.find(claim.text):
            if not figures.supported(figure, cited, loose):
                holders = [
                    f"{f.id} ({f.label}, {f.period})"
                    for f in evidence.facts
                    if figures.supported(figure, [f])
                ]
                hint = (
                    f" If you mean {' or '.join(holders[:3])}, cite it too."
                    if holders
                    else " No fact shows it: remove it."
                )
                found.append(f"{place}: '{figure.text}' does not match the figures you cited for it.{hint}")
        known = " ".join(
            [f"{f.period} {f.label}" for f in cited]
            + [str(news[i].day) for i in claim.evidence_ids if i in news]
            + [str(filings[i].day) for i in claim.evidence_ids if i in filings]
            + evidence.notes  # Such as the estimated earnings window, which has no ID of its own.
        )
        for day in sorted(figures.dates(claim.text) - figures.dates(known)):
            found.append(f"{place}: the date {day} is not in the evidence you cited for it.")
        if place in ("technicals", "fundamentals") and not cited:
            found.append(f"{place}: cite at least one calculated figure.")
        if place == "sentiment" and not any(i in news for i in claim.evidence_ids):
            found.append("sentiment: base it on the headlines, and cite them.")
        if place == "news" and not quoted:
            found.append("news: cite the headline or filing.")
    for area in AREAS:
        view = getattr(draft, area)
        if (view.stance == "unavailable") != (not view.claims):
            found.append(f"{area}: give at least one claim, or mark it unavailable with none.")
        if area in ("news", "sentiment") and not evidence.news and view.stance != "unavailable":
            if area == "sentiment" or not evidence.filings:
                found.append(
                    f"{area}: no headlines were found, so mark it unavailable. Missing coverage is not neutral."
                )
        if area in ("technicals", "fundamentals") and view.stance == "unavailable":
            found.append(f"{area}: the evidence covers this, so assess it.")
    if draft.confidence == "high" and evidence.missing_other:
        found.append("confidence: cannot be high while some evidence is missing.")
    return found


def finish(
    evidence: Evidence, outcome: str, draft: ReportDraft | None = None, reason: str | None = None
) -> Report:
    created = datetime.now(UTC)
    report = Report(
        report_id=f"{evidence.ticker.lower()}-{created:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}",
        ticker=evidence.ticker,
        company=evidence.company,
        horizon_days=evidence.horizon_days,
        created_at=created,
        sample=evidence.sample,
        outcome=outcome,  # type: ignore[arg-type]
        reason=reason,
        draft=draft if outcome == "signal" else None,
        facts=evidence.facts,
        news=evidence.news,
        filings=evidence.filings,
        missing=evidence.missing_essential + evidence.missing_other,
        notes=evidence.notes,
    )
    path = subdir("reports") / f"{report.report_id}.json"
    path.write_text(report.model_dump_json(indent=1), encoding="utf-8")
    return report


# --- Saved reports -----------------------------------------------------------------------------------------------


def saved(ticker: str | None = None, horizon_days: int | None = None) -> list[Report]:
    """Newest first. A file someone edited into something unreadable is skipped."""
    found = []
    for path in subdir("reports").glob("*.json"):
        try:
            report = Report.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValueError, OSError, json.JSONDecodeError):
            continue
        if ticker in (None, report.ticker) and horizon_days in (None, report.horizon_days):
            found.append(report)
    return sorted(found, key=lambda r: r.created_at, reverse=True)


def clear(ticker: str | None = None) -> int:
    """Delete saved reports, and the evidence behind them. Conversations are left alone."""
    count = 0
    for folder in ("reports", "evidence"):
        for path in subdir(folder).glob(f"{ticker.lower()}-*.json" if ticker else "*.json"):
            path.unlink()
            count += folder == "reports"
    return count


# --- Display -----------------------------------------------------------------------------------------------------


def card(report: Report, historical: bool = False) -> str:
    """A report as Markdown, with numbered sources."""
    lines = []
    if report.sample:
        lines.append("**SAMPLE DATA: fictional company, invented figures.**\n")
    if historical:
        lines.append(f"**HISTORICAL: written {report.created_at:%Y-%m-%d}. Not a current view.**\n")
    name = f"{report.ticker} · {report.company}" if report.company else report.ticker
    lines.append(f"## {name} · {report.verdict} · {horizon_label(report.horizon_days)}")
    draft = report.draft
    if draft is None:
        lines.append(report.reason or "No signal: the evidence is incomplete.")
        if report.facts:
            lines.append("\nVerified so far:\n")
            lines += [f"- {f.label}: {f.display} ({f.period}; {f.source})" for f in report.facts[:12]]
    else:
        numbers: dict[str, int] = {}

        def cite(claim: Claim) -> str:
            marks = [str(numbers.setdefault(i, len(numbers) + 1)) for i in dict.fromkeys(claim.evidence_ids)]
            return f"{claim.text} [{', '.join(marks)}]"

        lines.append(f"Confidence: {draft.confidence}\n\n{cite(draft.rationale)}")
        for area in AREAS:
            view = getattr(draft, area)
            lines.append(f"\n**{TITLES[area]}: {view.stance}**\n")
            lines += [f"- {cite(c)}" for c in view.claims] or [
                "- No coverage was found. This is not a neutral reading."
            ]
        lines.append(f"\n**Evidence against this view**\n\n{cite(draft.conflicting_evidence)}")
        lines.append("\n**What would change it** (the agent's judgement; levels here are not sourced)\n")
        lines += [f"- {item}" for item in draft.what_would_change]
        lines.append("\n**Sources**\n")
        by_id = {f.id: f"{f.label} {f.display}, {f.period}. {f.source}" for f in report.facts}
        by_id |= {n.id: f"“{n.title}”, {n.publisher}, {n.day}. {n.url}" for n in report.news}
        by_id |= {f.id: f"{f.form} filed {f.day}. {f.url}" for f in report.filings}
        lines += [f"- [{n}] {by_id[i]}" for i, n in numbers.items()]
    if report.missing:
        lines.append("\n**Missing**\n")
        lines += [f"- {m}" for m in report.missing]
    if report.notes:
        lines.append("\n**Notes**\n")
        lines += [f"- {n}" for n in report.notes]
    lines.append(f"\n*General research from {report.created_at:%Y-%m-%d %H:%M} UTC, not personal advice. "
                 f"Report {report.report_id}*")  # fmt: skip
    return "\n".join(lines)


COLUMNS = (
    ("close", "Price"),
    ("return_3m", "3-month return"),
    ("volatility", "Volatility"),
    ("revenue_growth", "Revenue growth"),
    ("net_margin", "Net margin"),
    ("pe_ttm", "P/E"),
)


def comparison(entries: list[Report | Evidence]) -> list[dict[str, str]]:
    """One row per ticker, built from checked reports. A ticker without a signal stays in the table."""
    rows = []
    for item in entries:
        shown = {f.id[len(item.ticker) + 1 :]: f.display for f in item.facts}
        if isinstance(item, Report):
            verdict, confidence = item.verdict, item.draft.confidence if item.draft else "—"
        else:
            verdict, confidence = ("Not assessed" if item.sufficient else "Insufficient data"), "—"
        rows.append(
            {
                "Ticker": item.ticker,
                "Signal": verdict,
                "Confidence": confidence,
                "Horizon": horizon_label(item.horizon_days),
            }
            | {label: shown.get(key, "—") for key, label in COLUMNS}
        )
    return rows


def table(rows: list[dict[str, str]]) -> str:
    head = list(rows[0])
    return "\n".join(
        ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        + ["| " + " | ".join(row.values()) + " |" for row in rows]
    )

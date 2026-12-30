"""No figure, date or ID reaches a report unless the cited evidence holds it."""

from datetime import timedelta

import pytest

from tests.drafts import draft
from tests.test_evidence import GDELT, MH, collect
from trading_harness import reports
from trading_harness.mcp_server import view
from trading_harness.models import ReportDraft


@pytest.fixture
def evidence(run, web):
    return collect(run, web)


def check(evidence, change=lambda d: None, **options):
    body = draft(view(evidence))
    change(body)
    return reports.problems(ReportDraft.model_validate(body), evidence, **options)


def says(text, *names):
    def change(body):
        body["rationale"] = {"text": text, "evidence_ids": [f"XMPLA.{n}" for n in names]}

    return change


def test_a_supported_report_passes(evidence):
    assert check(evidence) == []


@pytest.mark.parametrize(
    "text, ids",
    [
        ("Gross margin fell from 48.0% to 44.0%.", ["gross_margin", "gross_margin_prior"]),
        ("Net income fell 12.9%.", ["net_income_growth"]),
        ("Revenue was $112 million, up 12%.", ["revenue_q", "revenue_growth"]),
        ("Earnings are likely between 2027-01-16 and 2027-01-30.", ["earnings_move_avg"]),
        ("The 200-day average and 3-month return matter for Q3 2026.", ["return_3m"]),
    ],
)
def test_fair_wording_is_accepted(evidence, text, ids):
    assert check(evidence, says(text, *ids)) == []


@pytest.mark.parametrize(
    "text, ids, problem",
    [
        ("Revenue grew 21.0%.", ["revenue_growth"], "No fact shows it"),
        ("Net income rose 12.9%.", ["net_income_growth"], "'12.9%'"),
        ("Net margin is 14.0%.", ["return_3m"], "XMPLA.net_margin"),
        ("Revenue was $112.00B.", ["revenue_q"], "'$112.00B'"),
        ("The return to 2026-11-05 was strong.", ["return_3m"], "2026-11-05"),
        ("It looks fine.", ["invented"], "unknown evidence IDs XMPLA.invented"),
        (
            "Margins narrowed 4.0 percentage points.",
            ["gross_margin", "gross_margin_prior"],
            "4.0 percentage points",
        ),
    ],
)
def test_unsupported_claims_are_named(evidence, text, ids, problem):
    assert problem in " ".join(check(evidence, says(text, *ids)))


def test_a_calculated_difference_needs_both_facts_cited(evidence):
    sums = [("4.0 percentage points", {"XMPLA.gross_margin", "XMPLA.gross_margin_prior"})]
    text = "Margins narrowed 4.0 percentage points."
    assert check(evidence, says(text, "gross_margin", "gross_margin_prior"), calculated=sums) == []
    assert check(evidence, says(text, "gross_margin"), calculated=sums)


def test_another_companys_figures_do_not_count(run, web, evidence):
    other = collect(run, web, "XMPLB")
    body = draft(view(other)) | {"evidence_id": evidence.evidence_id}
    assert "unknown evidence IDs" in reports.problems(ReportDraft.model_validate(body), evidence)[0]


def test_old_evidence_cannot_support_a_signal(evidence):
    assert "out of date" in check(evidence, now=evidence.created_at + timedelta(minutes=61))[0]


def test_missing_essentials_block_every_signal(run, web):
    web.broken = {MH: __import__("httpx").Response(404)}
    evidence = collect(run, web)
    good = collect(run, type(web)())
    body = ReportDraft.model_validate(draft(view(good)))
    assert "no signal may be given" in reports.problems(body, evidence)[0]


def test_missing_news_is_never_neutral(run, web):
    web.broken = {GDELT: __import__("httpx").ReadTimeout}
    evidence = collect(run, web)
    assert check(evidence) == []

    def neutral(body):
        body["sentiment"] = {"stance": "neutral", "claims": [body["risks"]["claims"][0]]}

    assert any("not neutral" in p for p in check(evidence, neutral))
    assert any("cannot be high" in p for p in check(evidence, lambda b: b.update(confidence="high")))
    shown = reports.card(
        reports.finish(evidence, "signal", ReportDraft.model_validate(draft(view(evidence))))
    )
    assert "**News: unavailable**" in shown and "not a neutral reading" in shown


def test_two_claims_sent_for_one_are_joined(evidence):
    body = draft(view(evidence))
    first = body["rationale"]
    body["rationale"] = [first, body["conflicting_evidence"]]
    joined = ReportDraft.model_validate(body).rationale
    assert joined.evidence_ids == ["XMPLA.return_3m", "XMPLA.pe_ttm"] and first["text"] in joined.text


def test_every_citation_resolves_to_a_dated_source(evidence):
    report = reports.finish(evidence, "signal", ReportDraft.model_validate(draft(view(evidence))))
    shown = reports.card(report)
    assert "· Hold · 3 months" in shown and "Market History" in shown and "2026-12-29" in shown
    assert "HISTORICAL: written" in reports.card(report, historical=True)


def test_saved_reports_can_be_cleared_by_ticker(run, web, evidence):
    for item in (evidence, collect(run, web, "XMPLB")):
        reports.finish(item, "signal", ReportDraft.model_validate(draft(view(item))))
    assert len(reports.saved()) == 2
    assert reports.clear("XMPLA") == 1
    assert [r.ticker for r in reports.saved()] == ["XMPLB"]
    assert reports.clear() == 1 and reports.saved() == []


def test_the_table_keeps_a_ticker_without_a_signal(run, web, evidence):
    signal = reports.finish(evidence, "signal", ReportDraft.model_validate(draft(view(evidence))))
    rows = reports.comparison([signal, collect(run, web, "ZZZZ")])
    assert [(r["Ticker"], r["Signal"]) for r in rows] == [("XMPLA", "Hold"), ("ZZZZ", "Insufficient data")]
    assert reports.table(rows).count("\n") == 3

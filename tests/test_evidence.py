"""Collecting evidence when everything works, and when something does not."""

import httpx
import pytest

from tests.conftest import TODAY, dolt_prices
from trading_harness import evidence as store
from trading_harness import metrics, sample

MH, DOLT, GDELT, SEC = "getmarkethistory.com", "www.dolthub.com", "api.gdeltproject.org", "data.sec.gov"


def collect(run, web, ticker="XMPLA", days=92, **options):
    async def go():
        collector = web.collector(**options)
        try:
            return await collector.collect(ticker, days)
        finally:
            await collector.aclose()

    return run(go())


def facts(evidence):
    return {f.id.split(".", 1)[1]: f for f in evidence.facts}


def test_figures_match_a_separate_calculation(run, web):
    result = collect(run, web)
    assert result.sufficient, result.missing_essential
    raw = sample.bars("XMPLA", TODAY)
    split = len(raw) - sample.SPLIT_SESSIONS_AGO
    closes = [r["close"] / (4 if n < split else 1) for n, r in enumerate(raw)]
    found = facts(result)
    assert found["close"].value == closes[-1]
    assert found["return_1y"].value == pytest.approx((closes[-1] / closes[-253] - 1) * 100)
    assert found["return_1y"].period == f"{raw[-253]['timestamp'][:10]} to 2026-12-29"
    assert found["sma_200"].value == pytest.approx(sum(closes[-200:]) / 200)
    assert found["rsi_14"].value == pytest.approx(metrics.rsi(closes))
    # From the sample's own definition: revenue 112m growing 12%, net margin 14% against 18%.
    assert found["revenue_q"].display == "$112.00M"
    assert found["revenue_growth"].value == pytest.approx(12, abs=0.01)
    assert (found["net_margin"].display, found["net_margin_prior"].display) == ("14.0%", "18.0%")
    assert found["pe_ttm"].value == pytest.approx(40e6 * closes[-1] / found["net_income_ttm"].value)
    assert all(f.source and f.period and f.url for f in result.facts)


def test_returns_are_compared_with_the_market_over_the_same_days(run, web):
    found = facts(collect(run, web))
    start, end = found["vs_spy_3m"].period.split(" to ")
    spy = {r["timestamp"][:10]: r["close"] for r in sample.bars("SPY", TODAY)}
    market = (spy[end] / spy[start] - 1) * 100
    assert found["vs_spy_3m"].period == found["return_3m"].period
    assert found["vs_spy_3m"].value == pytest.approx(found["return_3m"].value - market)


def test_a_timeout_falls_back_to_a_verified_second_source(run, web):
    expected = facts(collect(run, web))["return_3m"].display
    web.broken = {MH: httpx.ReadTimeout, DOLT: dolt_prices}
    result = collect(run, web)
    found = facts(result)
    assert result.sufficient
    assert found["close"].source.startswith("DoltHub") and found["return_3m"].display == expected
    assert any("Market History: the request timed out" in n for n in result.notes)
    assert "beta" not in found


@pytest.mark.parametrize("drop", [8, 30])
def test_a_stale_price_triggers_the_fallback(run, web, drop):
    def stale(request):
        answer = sample.respond(request, TODAY)
        lines = answer.text.splitlines()[:-drop]
        return httpx.Response(200, text="\n".join(lines))

    web.broken = {MH: stale, DOLT: dolt_prices}
    result = collect(run, web)
    assert result.sufficient and facts(result)["close"].source.startswith("DoltHub")
    assert any("weekdays ago" in n for n in result.notes)
    web.broken = {MH: stale}
    result = collect(run, web)
    assert not result.sufficient and "close" not in facts(result)


def test_no_prices_anywhere_prevents_a_signal_but_keeps_financials(run, web):
    web.broken = {MH: httpx.ReadTimeout, DOLT: httpx.Response(500)}
    result = collect(run, web)
    assert not result.sufficient
    assert result.missing_essential[0].startswith("Price history")
    assert "revenue_growth" in facts(result) and "pe_ttm" not in facts(result)


def test_history_must_cover_the_horizon(run, web):
    def short(request):
        return httpx.Response(200, text="\n".join(sample.respond(request, TODAY).text.splitlines()[-130:]))

    web.broken = {MH: short}
    assert collect(run, web, "XMPLB", 92).sufficient
    assert "130 trading days available, 252 needed" in collect(run, web, "XMPLB", 365).missing_essential[0]


def test_an_unconfirmed_split_prevents_a_signal(run, web):
    web.broken = {DOLT: httpx.Response(500)}
    result = collect(run, web)
    assert not result.sufficient and "no source confirms" in result.missing_essential[0]


@pytest.mark.parametrize(
    "fault",
    [httpx.ReadTimeout, httpx.Response(429), httpx.Response(200, text="busy"), httpx.Response(200, json={})],
)
def test_missing_news_is_reported_as_missing_and_not_essential(run, web, fault):
    web.broken = {GDELT: fault}
    result = collect(run, web)
    assert result.sufficient and result.news == []
    assert any(m.startswith("News and sentiment") for m in result.missing_other)


@pytest.mark.parametrize(
    "fault", [httpx.Response(503), httpx.Response(200, json={"facts": {}}), httpx.Response(200, text="oops")]
)
def test_missing_financials_prevent_a_signal(run, web, fault):
    web.broken = {SEC: lambda r: fault if "companyfacts" in r.url.path else None}
    result = collect(run, web)
    assert not result.sufficient and result.missing_essential[0].startswith("Company financials")
    assert "close" in facts(result)


def test_old_financials_prevent_a_signal(run, web):
    from datetime import timedelta

    old = sample.company_facts("XMPLA", TODAY - timedelta(400))
    web.broken = {SEC: lambda r: httpx.Response(200, json=old) if "companyfacts" in r.url.path else None}
    assert "days ago" in collect(run, web).missing_essential[0]


def test_an_unknown_ticker_is_explained(run, web):
    result = collect(run, web, "ZZZZ")
    assert not result.sufficient and "not in the SEC's list" in result.missing_essential[0]


def test_a_failure_is_not_cached_and_refresh_fetches_again(run, web, monkeypatch):
    def price_calls():
        return sum(r.url.host == MH and "XMPLB" in r.url.path for r in web.requests)

    async def go():
        collector = web.collector()
        web.broken = {MH: httpx.Response(404)}
        assert not (await collector.collect("XMPLB", 92)).sufficient
        web.broken = {}
        assert (await collector.collect("XMPLB", 92)).sufficient
        before = price_calls()
        assert (await collector.collect("XMPLB", 365)).sufficient
        assert price_calls() == before
        clock = store.time.monotonic
        monkeypatch.setattr(store.time, "monotonic", lambda: clock() + 300)
        await collector.collect("XMPLB", 92, refresh=True)
        assert price_calls() == before + 1
        await collector.aclose()

    run(go())


def test_the_users_contact_goes_only_to_the_sec(run, web, monkeypatch):
    monkeypatch.setenv("EDGAR_IDENTITY", "Test Person test@example.com")
    collect(run, web)
    told = {r.url.host for r in web.requests if "test@example.com" in str(r.headers) + str(r.url)}
    assert told == {"www.sec.gov", "data.sec.gov"}
    assert {MH, DOLT, GDELT} <= {r.url.host for r in web.requests}


def test_evidence_ids_cannot_reach_other_files(run, web):
    result = collect(run, web)
    assert store.load(result.evidence_id) == result
    assert store.load("../reports/x") is None and store.load("missing-1") is None

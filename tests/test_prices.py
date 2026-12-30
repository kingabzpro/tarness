"""Bad histories are refused, and splits are applied only when confirmed."""

import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from tests.conftest import TODAY, dolt_prices, weekdays
from trading_harness import prices
from trading_harness.models import Bar, PriceHistory, Split
from trading_harness.net import SourceError


def history(closes, days=None, adjusted=False):
    days = days or weekdays(len(closes))
    bars = [
        Bar(day=d, open=c, high=c * 1.01, low=c * 0.99, close=c, volume=100)
        for d, c in zip(days, closes, strict=True)
    ]
    return PriceHistory(
        ticker="T", source="Test", url="", retrieved_at=datetime.now(UTC), split_adjusted=adjusted, bars=bars
    )


def kind(item, needed=60):
    with pytest.raises(SourceError) as caught:
        prices.check(item, needed=needed, as_of=TODAY)
    return caught.value.kind


def test_a_sound_history_passes():
    prices.check(history([100.0] * 130), needed=126, as_of=TODAY)


def test_what_makes_a_history_unusable():
    assert kind(history([])) == "not_found"
    assert kind(history([100.0] * 50)) == "too_short"
    assert kind(history([100.0] * 100, weekdays(100, TODAY - timedelta(8)))) == "stale"
    assert kind(history([100.0] * 100, weekdays(100, TODAY + timedelta(2)))) == "invalid"
    assert kind(history([100.0] * 99 + [-1.0])) == "invalid"
    assert kind(history([100.0] * 99 + [float("nan")])) == "invalid"
    days = weekdays(100)
    assert kind(history([100.0] * 100, [*days[:50], days[49], *days[51:]])) == "invalid"
    days = weekdays(110)
    assert kind(history([100.0] * 100, days[:40] + days[50:])) == "incomplete"
    assert kind(history([100.0] * 100, [d for n, d in enumerate(weekdays(120)) if n % 6])) == "incomplete"


def test_close_outside_the_range_is_refused():
    item = history([100.0] * 100)
    item.bars[10].close = 150
    assert kind(item) == "invalid"


SPLIT = [400.0] * 50 + [100.0] * 50


def test_a_listed_split_is_applied_once():
    day = weekdays(100)[50]
    listed = [
        Split(day=day, ratio=4, source=prices.DOLTHUB),
        Split(day=day - timedelta(1), ratio=4, source="SEC EDGAR"),
    ]
    result = prices.apply_splits(history(SPLIT), listed, registry_checked=True)
    assert {b.close for b in result.bars} == {100.0}
    assert result.bars[0].volume == 400 and result.bars[-1].volume == 100
    assert [(s.day, s.ratio) for s in result.splits] == [(day, 4)]


def test_a_reverse_split_is_applied():
    day = weekdays(100)[50]
    result = prices.apply_splits(
        history([1.0] * 50 + [10.0] * 50),
        [Split(day=day, ratio=0.1, source=prices.DOLTHUB)],
        registry_checked=True,
    )
    assert {round(b.close, 6) for b in result.bars} == {10.0}


def test_a_split_sized_jump_nobody_confirms_is_refused():
    with pytest.raises(SourceError) as caught:
        prices.apply_splits(history(SPLIT), [], registry_checked=False)
    assert caught.value.kind == "unconfirmed_split"


def test_a_listed_split_the_prices_contradict_is_refused():
    listed = [Split(day=weekdays(100)[50], ratio=4, source=prices.DOLTHUB)]
    with pytest.raises(SourceError) as caught:
        prices.apply_splits(history([100.0] * 100), listed, registry_checked=True)
    assert caught.value.kind == "split_mismatch"


def test_adjusted_histories_are_left_alone_and_a_missing_register_is_disclosed():
    adjusted = history(SPLIT, adjusted=True)
    assert prices.apply_splits(adjusted, [], registry_checked=False) is adjusted
    assert (
        "small splits" in prices.apply_splits(history([100.0] * 100), [], registry_checked=False).warnings[0]
    )


@pytest.mark.parametrize("days, needed", [(30, 63), (92, 126), (365, 252), (730, 400)])
def test_longer_horizons_need_more_history(days, needed):
    assert prices.sessions_needed(days) == needed


# --- Each source's own response ----------------------------------------------------------------------------------


async def load(web, source, ticker="XMPLA"):
    collector = web.collector()
    try:
        return await source(collector.client, ticker, TODAY - timedelta(728), TODAY)
    finally:
        await collector.aclose()


def line(**changes):
    row = {
        "symbol": "XMPLA",
        "timestamp": "2026-12-29T05:00:00Z",
        "open": 1,
        "high": 1,
        "low": 1,
        "close": 1,
        "volume": 1,
    }
    return json.dumps(row | changes)


@pytest.mark.parametrize(
    "response, expected",
    [
        (httpx.Response(200, text=line(symbol="OTHER")), "wrong_ticker"),
        (httpx.Response(200, text=line(), headers={"x-row-count": "2"}), "incomplete"),
        (httpx.Response(200, text=line(), headers={"x-next-cursor": "more"}), "incomplete"),
        (httpx.Response(200, text="<html>maintenance</html>"), "malformed"),
        (httpx.Response(200, text='{"symbol": "XMPLA"}'), "malformed"),
        (httpx.Response(404), "not_found"),
        (httpx.Response(503), "http"),
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "network"),
    ],
)
def test_market_history_failures_are_named(run, web, response, expected):
    web.broken["getmarkethistory.com"] = response
    with pytest.raises(SourceError) as caught:
        run(load(web, prices.market_history))
    assert caught.value.kind == expected


def test_a_failed_dolthub_query_is_discarded_even_with_rows(run, web):
    web.broken["www.dolthub.com"] = httpx.Response(
        200, json={"query_execution_status": "RowLimit", "rows": [{"date": "2026-12-29"}]}
    )
    with pytest.raises(SourceError) as caught:
        run(load(web, prices.dolthub))
    assert caught.value.kind == "query_failed"


def test_dolthub_history_matches_the_primary_source(run, web):
    web.broken["www.dolthub.com"] = dolt_prices
    fallback, primary = run(load(web, prices.dolthub)), run(load(web, prices.market_history))
    closes = {b.day: b.close for b in primary.bars}
    assert len(fallback.bars) >= 252
    assert all(b.close == closes[b.day] for b in fallback.bars)


def test_alpha_vantage_limit_messages_do_not_repeat_the_key(run, web, monkeypatch):
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "SECRETKEY")
    web.broken["www.alphavantage.co"] = httpx.Response(
        200, json={"Information": "Your key SECRETKEY is limited"}
    )
    with pytest.raises(SourceError) as caught:
        run(load(web, prices.alpha_vantage))
    assert caught.value.kind == "refused" and "SECRETKEY" not in str(caught.value)


def test_yahoo_is_used_only_when_the_user_opts_in(monkeypatch):
    assert prices.configured_sources() == [prices.market_history, prices.dolthub]
    monkeypatch.setenv("TRADE_ENABLE_YFINANCE", "1")
    assert prices.configured_sources()[-1] is prices.yahoo


def test_weekdays_between():
    assert prices.weekdays_between(date(2026, 12, 25), date(2026, 12, 28)) == 1

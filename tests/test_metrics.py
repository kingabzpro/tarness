"""Metrics recalculated by hand from known inputs."""

from datetime import date, timedelta

import pytest

from trading_harness import metrics
from trading_harness.models import Bar


def bars(closes, start=date(2026, 1, 1)):
    return [
        Bar(day=start + timedelta(n), open=c, high=c, low=c, close=c, volume=1) for n, c in enumerate(closes)
    ]


def test_returns_and_averages():
    assert metrics.total_return([100, 110, 121], 2) == pytest.approx(21)
    assert metrics.total_return([100, 110], 2) is None
    assert metrics.average([1, 2, 3, 4], 2) == 3.5
    assert metrics.average([1], 2) is None


@pytest.mark.parametrize("base", [0, -5])
def test_growth_from_zero_or_a_loss_is_undefined(base):
    assert metrics.pct_change(base, 10) is None


def test_rsi_matches_wilders_published_example():
    # The 14-day worked example from StockCharts' RSI article, which follows Wilder's method.
    closes = [44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433, 46.0826, 45.8931,
              46.0328, 45.6140, 46.2820, 46.2820, 46.0028]  # fmt: skip
    assert metrics.rsi(closes[:15]) == pytest.approx(70.53, abs=0.01)
    assert metrics.rsi(closes) == pytest.approx(66.32, abs=0.01)


def test_rsi_extremes():
    assert metrics.rsi(list(range(1, 30))) == 100
    assert metrics.rsi([5.0] * 30) == 50
    assert metrics.rsi([1, 2]) is None


def test_volatility():
    assert metrics.volatility([100.0 * 1.01**n for n in range(70)]) == pytest.approx(0, abs=1e-6)
    # Daily log returns alternate between +1% and -1%: 32 up and 31 down.
    import math

    closes = [100 * math.exp(0.01 * (n % 2)) for n in range(64)]
    expected = math.sqrt((63 * 1e-4 - 63 * (0.01 / 63) ** 2) / 62) * math.sqrt(252) * 100
    assert metrics.volatility(closes) == pytest.approx(expected)


def test_drawdown_is_measured_from_the_running_peak():
    assert metrics.max_drawdown([100, 120, 90, 130, 117]) == pytest.approx(-25)
    assert metrics.max_drawdown([1, 2, 3]) == 0


def test_beta_of_a_stock_that_moves_twice_as_much():
    market, stock = [100.0], [100.0]
    for n in range(80):
        move = 0.01 if n % 3 else -0.012
        market.append(market[-1] * (1 + move))
        stock.append(stock[-1] * (1 + 2 * move))
    assert metrics.beta(bars(stock), bars(market)) == pytest.approx(2)
    assert metrics.beta(bars(stock[:20]), bars(market)) is None


def test_earnings_move_uses_the_first_session_that_could_react():
    history = bars([100, 110, 99])
    assert metrics.earnings_moves(history, [(date(2026, 1, 2), False)])[0][1] == pytest.approx(10)
    assert metrics.earnings_moves(history, [(date(2026, 1, 2), True)])[0][1] == pytest.approx(-10)
    assert metrics.earnings_moves(history, [(date(2026, 1, 3), True)]) == []

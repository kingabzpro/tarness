"""Every calculation, in plain Python. The model never does arithmetic."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from statistics import mean, stdev

from .models import Bar


def pct_change(old: float, new: float) -> float | None:
    """Percentage change, undefined from a zero or negative base."""
    return (new / old - 1) * 100 if old > 0 else None


def total_return(closes: Sequence[float], sessions: int) -> float | None:
    return pct_change(closes[-1 - sessions], closes[-1]) if len(closes) > sessions else None


def average(closes: Sequence[float], sessions: int) -> float | None:
    return mean(closes[-sessions:]) if len(closes) >= sessions else None


def rsi(closes: Sequence[float], length: int = 14) -> float | None:
    """Wilder's relative strength index."""
    if len(closes) <= length:
        return None
    moves = [b - a for a, b in zip(closes, closes[1:], strict=False)]
    gain = mean(max(m, 0) for m in moves[:length])
    loss = mean(max(-m, 0) for m in moves[:length])
    for move in moves[length:]:
        gain = (gain * (length - 1) + max(move, 0)) / length
        loss = (loss * (length - 1) + max(-move, 0)) / length
    if gain == loss == 0:
        return 50.0
    return 100 - 100 / (1 + gain / loss) if loss else 100.0


def volatility(closes: Sequence[float], sessions: int = 63) -> float | None:
    """Annualised standard deviation of daily log returns, in percent."""
    if len(closes) <= sessions:
        return None
    recent = closes[-sessions - 1 :]
    return stdev(math.log(b / a) for a, b in zip(recent, recent[1:], strict=False)) * math.sqrt(252) * 100


def max_drawdown(closes: Sequence[float]) -> float:
    """The deepest fall from a running peak, as a negative percentage."""
    peak, worst = closes[0], 0.0
    for close in closes:
        peak = max(peak, close)
        worst = min(worst, close / peak - 1)
    return worst * 100


def beta(stock: Sequence[Bar], market: Sequence[Bar], minimum: int = 60) -> float | None:
    """Sensitivity of daily returns to the market's, over the days both traded."""
    other = {b.day: b.close for b in market}
    pairs = [(b.close, other[b.day]) for b in stock if b.day in other]
    if len(pairs) <= minimum:
        return None
    xs = [b[1] / a[1] - 1 for a, b in zip(pairs, pairs[1:], strict=False)]
    ys = [b[0] / a[0] - 1 for a, b in zip(pairs, pairs[1:], strict=False)]
    mx, my = mean(xs), mean(ys)
    spread = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / spread if spread else None


def earnings_moves(bars: Sequence[Bar], releases: Sequence[tuple[date, bool]]) -> list[tuple[date, float]]:
    """Close-to-close move on the first session that could react to each release."""
    moves = []
    for day, after_close in releases:
        index = next((i for i, b in enumerate(bars) if (b.day > day if after_close else b.day >= day)), None)
        if index:
            moves.append((day, (bars[index].close / bars[index - 1].close - 1) * 100))
    return moves

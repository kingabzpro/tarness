"""Real sources. Run with `pytest -m live`; they can be slow or down."""

import pytest

from trading_harness.evidence import Collector
from trading_harness.net import Limiter

pytestmark = pytest.mark.live


def test_a_stock_with_a_split_needs_no_key(run, monkeypatch):
    monkeypatch.setattr(Limiter, "enabled", True)

    async def go():
        collector = Collector()
        try:
            return await collector.collect("NFLX", 365)
        finally:
            await collector.aclose()

    result = run(go())
    assert result.sufficient, result.missing_essential
    assert any("10-for-1 split" in note for note in result.notes)

"""Quarters and trailing years worked out from the way companies really file."""

from datetime import date

import pytest

from trading_harness.sec import Company, Period, next_earnings_window, quarter, trailing_year


def flow(start, end, value):
    return Period(date.fromisoformat(start), date.fromisoformat(end), value, date.fromisoformat(end))


YEAR = [
    flow("2025-01-01", "2025-03-31", 10), flow("2025-01-01", "2025-06-30", 22), flow("2025-01-01", "2025-09-30", 36),
    flow("2025-01-01", "2025-12-31", 52), flow("2026-01-01", "2026-03-31", 13), flow("2026-01-01", "2026-06-30", 28),
]  # fmt: skip


@pytest.mark.parametrize(
    "end, expected",
    [("2025-03-31", 10), ("2025-06-30", 12), ("2025-12-31", 16), ("2026-06-30", 15), ("2024-12-31", None)],
)
def test_quarter_is_reported_or_derived(end, expected):
    assert quarter(YEAR, date.fromisoformat(end)) == expected


def test_trailing_year():
    assert trailing_year(YEAR, date(2025, 12, 31)) == 52
    assert trailing_year(YEAR, date(2026, 6, 30)) == 52 + 28 - 22
    assert trailing_year(YEAR[4:], date(2026, 6, 30)) is None


def facts(*rows, tag="Revenues"):
    return {"us-gaap": {tag: {"units": {"USD": list(rows)}}}}


def test_a_restated_value_replaces_the_original():
    row = {"start": "2026-01-01", "end": "2026-03-31"}
    company = Company(
        "T",
        1,
        "T",
        facts=facts(row | {"val": 5, "filed": "2026-04-20"}, row | {"val": 4, "filed": "2026-08-01"}),
    )
    assert [p.value for p in company.series("Revenues")] == [4]


def test_share_count_is_not_guessed_for_several_share_classes():
    row = {"start": "2026-07-01", "end": "2026-09-30", "val": 100, "filed": "2026-10-20"}
    diluted = {"us-gaap": {"WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [row]}}}}
    assert Company("T", 1, "T", 1, diluted).shares(date(2026, 12, 30))[1] == "diluted average shares"
    assert Company("T", 1, "T", 2, diluted).shares(date(2026, 12, 30)) is None


def test_next_earnings_is_an_estimate_from_last_year():
    window = next_earnings_window([(date(2026, 1, 28), True)], date(2026, 12, 30))
    assert window == (date(2027, 1, 20), date(2027, 2, 3))
    assert next_earnings_window([(date(2025, 1, 28), True)], date(2026, 12, 30)) is None

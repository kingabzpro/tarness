"""A sample plugin: `/export REPORT-ID` saves a report as a Markdown file in your Trading Harness home.

Copy this file into the `pax/plugins` folder of your Trading Harness home (`~/.trading-harness` unless you set
`TRADE_HOME`), then start `trade`. Plugins are ordinary Python code that runs with your permissions, so read them first.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai_pax.plugins import Command, Plugin

from trading_harness.config import home
from trading_harness.plugin import find_report
from trading_harness.reports import card


class ExportReport(Plugin):
    def get_commands(self) -> Sequence[Command]:
        return (
            Command(
                name="export",
                description="Save a report as Markdown: /export REPORT-ID",
                handler=self._export,
            ),
        )

    async def _export(self, args: list[str]) -> str:
        report = find_report(args[0]) if args else None
        if report is None:
            raise ValueError("Name a saved report. /reports lists them.")
        path = home() / f"{report.report_id}.md"
        path.write_text(card(report, historical=True) + "\n", encoding="utf-8")
        return f"Saved {path}"

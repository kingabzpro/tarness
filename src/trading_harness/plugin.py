"""What this app adds to Pax: report cards, comparison tables, and commands for saved research."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from pydantic_ai import AgentStreamEvent
from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart
from pydantic_ai_pax.plugins import (
    Command,
    ModelProvider,
    Plugin,
    PluginLogin,
    SessionStart,
    Spinner,
    StatusLink,
    StatusSegment,
    build_spinner,
)
from rich import box
from rich.console import Group, RenderableType
from rich.markdown import Markdown
from rich.table import Table
from rich.text import Text

from . import brand, chatgpt, memory, reports
from .mcp_server import normalise
from .models import Report, horizon_label

opening_prompt: str | None = None
"""What the user typed after `trade`, sent once the chat opens."""

TICKER = "▁▂▃▂▄▅▄▆▇▆█▆▇▅▃▄▂▃▁▂"


def list_reports(ticker: str | None = None) -> str:
    found = reports.saved(ticker)
    if not found:
        return "No saved reports."
    return "\n".join(
        f"{r.created_at:%Y-%m-%d}  {r.ticker:<6} {r.verdict:<18} {horizon_label(r.horizon_days):<10} {r.report_id}"
        + ("  (sample)" if r.sample else "")
        for r in found
    )


def find_report(report_id: str) -> Report | None:
    return next((r for r in reports.saved() if r.report_id == report_id), None)


async def describe_memory() -> str:
    found = await memory.files()
    if not found:
        return "Nothing is remembered yet."
    return "\n\n".join(f"{name}\n{text.strip()}" for name, text in found.items())


CLEARED = "Saved conversations are separate: open /resume to archive or delete those."


def clear(what: str, ticker: str | None = None) -> str:
    done = []
    if what in ("memory", "all"):
        done.append(
            "Cleared preferences and watchlists."
            if memory.clear()
            else "No preferences or watchlists were saved."
        )
    if what in ("reports", "all"):
        done.append(f"Deleted {reports.clear(ticker)} saved reports{f' for {ticker}' if ticker else ''}.")
    return " ".join([*done, CLEARED])


class Research(Plugin):
    async def on_session_start(self, event: SessionStart) -> None:
        global opening_prompt
        if event.reason == "startup" and opening_prompt:
            text, opening_prompt = opening_prompt, None
            self.host.send_input(text)

    def render(self, event: AgentStreamEvent) -> RenderableType | None:
        if not isinstance(event, FunctionToolResultEvent) or not isinstance(event.part, ToolReturnPart):
            return None
        content: Any = event.part.content
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except ValueError:
                return None
        if not isinstance(content, dict):
            return None
        name = event.part.tool_name
        if name == "research_stock" and "evidence" in content:
            found = evidence_line(content["evidence"])
            report = find_report((content.get("report") or {}).get("report_id", ""))
            return Group(found, "", report_card(report)) if report else found
        if name == "submit_report" and content.get("report_id"):
            report = find_report(content["report_id"])
            return report_card(report) if report else "(This report has been deleted.)"
        if name == "show_comparison" and content.get("rows"):
            return comparison_table(content["rows"])
        if name == "get_evidence" and "evidence_id" in content:
            return evidence_line(content)
        return None

    def get_spinners(self) -> Sequence[Spinner]:
        frames = [(TICKER * 2)[n : n + 6] for n in range(len(TICKER))]
        return (build_spinner("ticker", frames, interval=0.12, description="a moving price chart"),)

    def get_model_providers(self) -> Sequence[ModelProvider]:
        names = (chatgpt.MODEL.partition(":")[2],)
        return (
            ModelProvider(prefix=chatgpt.PREFIX, resolve=chatgpt.model, models=names, settings_from="openai"),
        )

    def get_logins(self) -> Sequence[PluginLogin]:
        say = self.host.console.print
        sign_in = PluginLogin(
            name=chatgpt.PREFIX, handler=lambda: chatgpt.sign_in(say), models=(chatgpt.MODEL,)
        )
        return (sign_in,)

    def get_status_segments(self) -> Sequence[StatusSegment]:
        return (self._plan_in_use,)

    def _plan_in_use(self) -> str | StatusLink:
        """OpenAI asks apps to say when requests use the ChatGPT plan, with a link to manage it."""
        if str(self.host.setting("model") or "").startswith(chatgpt.PREFIX + ":"):
            return StatusLink(text="Using ChatGPT plan", url=chatgpt.USAGE)
        return ""

    def get_commands(self) -> Sequence[Command]:
        return (
            Command(
                name="reports",
                description="List saved reports, or show one: /reports [TICKER | REPORT-ID]",
                handler=self._reports,
                during_turn=True,
            ),
            Command(
                name="memory", description="Show remembered preferences and watchlists", handler=self._memory
            ),
            Command(
                name="watchlist",
                description="Research, save or remove a list: /watchlist [NAME [TICKERS... | remove]]",
                handler=self._watchlist,
            ),
            Command(
                name="forget",
                description="Clear saved research: /forget memory | reports [TICKER] | all",
                handler=self._forget,
                complete=lambda _: ("memory", "reports", "all"),
            ),
        )

    async def _reports(self, args: list[str]) -> str:
        if args and (report := find_report(args[0])):
            self.host.console.print(report_card(report, historical=True))
            return ""
        return list_reports(normalise(args[0]) if args else None)

    async def _memory(self, _args: list[str]) -> str:
        return await describe_memory()

    async def _watchlist(self, args: list[str]) -> str:
        lists = await memory.watchlists()
        if not args:
            return "\n".join(f"{n}: {', '.join(t)}" for n, t in lists.items()) or "No watchlists saved."
        name, rest = args[0].lower(), args[1:]
        if rest == ["remove"]:
            await memory.save_watchlist(name, [])
            return f"Removed {name}."
        if rest:
            tickers = [normalise(t.strip(",")) for t in rest]
            await memory.save_watchlist(name, tickers)
            return f"Saved {name}: {', '.join(tickers)}"
        if name not in lists:
            raise ValueError(f"No watchlist called {name}.")
        self.host.submit_prompt(f"Research and compare {', '.join(lists[name])}.")
        return f"{name}: {', '.join(lists[name])}"

    async def _forget(self, args: list[str]) -> str:
        if not args or args[0] not in ("memory", "reports", "all"):
            raise ValueError("Say what to clear: /forget memory, /forget reports [TICKER] or /forget all")
        return clear(args[0], normalise(args[1]) if len(args) > 1 and args[0] == "reports" else None)


def report_card(report: Report, historical: bool = False) -> RenderableType:
    """The report under a coloured signal label."""
    before, heading, after = reports.card(report, historical=historical).partition("## ")
    title, _, body = after.partition("\n")
    company = title.partition(" · ")[2].partition(f" · {report.verdict}")[0]
    header = Text.assemble(
        brand.badge(report.signal, report.verdict),
        ("  " + report.ticker, "bold"),
        "  " + (f"{company}  " if company else ""),
        (horizon_label(report.horizon_days), brand.CALM),
    )
    return Group(*([Markdown(before), ""] if before.strip() else []), header, "", Markdown(body))


def comparison_table(rows: list[dict[str, str]]) -> Table:
    shown = Table(box=box.SIMPLE_HEAD, pad_edge=False, collapse_padding=True)
    for heading in rows[0]:
        # Two-word headings wrap, so that no word is cut in a normal-sized window.
        shown.add_column(
            heading,
            no_wrap=" " not in heading,
            min_width=max(
                map(len, [*heading.split(), *(row[heading] for row in rows if " " not in heading)])
            ),
        )
    for row in rows:
        mark, colour = brand.SIGNALS.get(row["Signal"], ("○", brand.CALM))
        shown.add_row(
            *(
                Text(f"{mark} {v}", style=f"bold {colour}")
                if k == "Signal"
                else brand.moved(v)
                if k in ("3-month return", "Revenue growth")
                else v
                for k, v in row.items()
            )
        )
    return shown


def evidence_line(content: dict[str, Any]) -> str:
    ticker = content["ticker"]
    if not content["sufficient_for_signal"]:
        return f"{ticker}: insufficient data. " + "; ".join(content["missing_essential"])
    price = next((f for f in content["facts"] if f["id"] == f"{ticker}.close"), None)
    parts = [f"{len(content['facts'])} figures"]
    if price:
        parts.append(f"prices {price['period']} from {price['source']}")
    count = len(content["news_headlines_only"])
    parts.append(f"{count} headlines" if count else "no news coverage")
    return f"{ticker}: " + ", ".join(parts) + (" [sample data]" if content["sample"] else "")

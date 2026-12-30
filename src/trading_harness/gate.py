"""The last check before text reaches the screen: every line's figures and signals must be backed by evidence.

Reports are checked when they are submitted. This covers the conversation around them. It holds each line back until it
is complete, so an unsupported figure or signal is replaced rather than shown and corrected later.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    AgentStreamEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolReturnPart,
    UserPromptPart,
)

from . import evidence as evidence_store
from . import figures
from .models import Evidence, Fact, horizon_label

_WORD = r"(?P<word>Buy|Hold|Sell|BUY|HOLD|SELL)"
_ASSERTED = re.compile(
    rf"(?:\b(?:is|are|as|remains?|stays?|rated?|recommend\w*|reiterate|assign\w*|gives?|get|gets)\b"
    rf"\W*(?:(?:still|now|currently|a|an|at|to|clear|strong)\W+)*{_WORD}\b)"
)
_LABELLED = re.compile(
    rf"(?:\b(?:signal|verdict|rating|view|call|conclusion)\b|[:|→—–=]|\*\*)\W*(?:a\W+)?{_WORD}\b", re.I
)
_LOWER = re.compile(
    r"\b(?:is|remains|rated)\s+(?:still\s+|now\s+)?an?\s+(?:strong\s+)?(?P<word>buy|hold|sell)\b"
)
_POSSIBLE = re.compile(
    r"\b(if|would|could|might|may|unless|until|above|below|threshold|toward|move to|change)\b", re.I
)
_PAST = re.compile(
    r"\b(was|were|previous\w*|earlier|prior|last|historical\w*|then|had|\d{4}-\d{2}-\d{2})\b", re.I
)


def tool_results(messages: Iterable[ModelMessage]) -> Iterable[tuple[str, Any]]:
    """Each successful tool result in the conversation, oldest first."""
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    content = part.content
                    if isinstance(content, str):
                        try:
                            content = json.loads(content)
                        except ValueError:
                            pass
                    if part.tool_name == "research_stock" and isinstance(content, dict):
                        # One call that did the work of two, so readers need to know only those.
                        if evidence := content.get("evidence"):
                            yield "get_evidence", evidence
                        if report := content.get("report"):
                            yield "submit_report", report
                        continue
                    yield part.tool_name, content


def _written(report_id: str) -> datetime:
    """When a report was written, from its ID: `ticker-YYYYMMDD-HHMMSS-xxxx`."""
    return datetime.strptime("-".join(report_id.split("-")[-3:-1]), "%Y%m%d-%H%M%S").replace(tzinfo=UTC)


@dataclass
class Known:
    """What this conversation has established, rebuilt from its messages so `/resume` needs nothing extra."""

    evidence: dict[str, Evidence] = field(default_factory=dict)
    """The latest evidence per ticker."""
    facts: list[tuple[str, Fact]] = field(default_factory=list)
    loose: list[figures.Figure] = field(default_factory=list)
    signals: dict[str, dict[str, str]] = field(default_factory=dict)
    """Checked, current signals: ticker, then holding period, then signal."""
    past_signals: dict[str, dict[str, str]] = field(default_factory=dict)
    """Signals only seen in saved reports: ticker, then signal, then date."""

    @classmethod
    def from_messages(cls, messages: Sequence[ModelMessage]) -> Known:
        known = cls()
        for name, content in tool_results(messages):
            if name == "get_evidence" and isinstance(content, dict) and "evidence_id" in content:
                if item := evidence_store.load(str(content["evidence_id"])):
                    known.evidence[item.ticker] = item
                    known.facts += [(item.ticker, fact) for fact in item.facts]
                    # New evidence retires that holding period's signal until a new report is accepted.
                    known._retire(
                        item.ticker, horizon_label(item.horizon_days), "earlier in this conversation"
                    )
            elif name == "submit_report" and isinstance(content, dict) and content.get("signal"):
                known.signals.setdefault(content["ticker"], {})[content["horizon"]] = content["signal"]
                written = _written(content["report_id"])
                if datetime.now(UTC) - written > timedelta(minutes=evidence_store.FRESH_MINUTES):
                    known._retire(content["ticker"], content["horizon"], f"{written:%Y-%m-%d}")
            elif name in ("past_reports", "compare_with_past") and isinstance(content, dict):
                for row in content.get("reports", []):
                    if row.get("signal"):
                        known.past_signals.setdefault(row["ticker"], {})[row["signal"]] = row["date"]
            known.loose += figures.find(
                content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            )
        for message in messages:
            for part in message.parts if isinstance(message, ModelRequest) else ():
                if isinstance(part, UserPromptPart):
                    texts = [part.content] if isinstance(part.content, str) else part.content
                    known.loose += [f for text in texts if isinstance(text, str) for f in figures.find(text)]
        return known

    def _retire(self, ticker: str, horizon: str, when: str) -> None:
        if signal := self.signals.get(ticker, {}).pop(horizon, None):
            self.past_signals.setdefault(ticker, {})[signal] = when

    def _mentioned(self, line: str) -> list[str]:
        tickers = {*self.evidence, *self.signals, *self.past_signals}
        return [t for t in tickers if re.search(rf"(?<![\w.]){re.escape(t)}(?![\w])", line)]

    def screen(self, line: str) -> tuple[str, str | None]:
        """The line to show, and what was wrong with it."""
        if not line.strip():
            return line, None
        tickers = self._mentioned(line)
        possible = bool(_POSSIBLE.search(line))
        matches = [*_ASSERTED.finditer(line), *_LOWER.finditer(line)]
        if not possible:
            matches += _LABELLED.finditer(line)
        note = ""
        for match in matches:
            word = match["word"].capitalize()
            pool = tickers or list({*self.signals, *self.past_signals})
            if any(word in self.signals.get(t, {}).values() for t in pool):
                continue
            dated = next(
                (self.past_signals[t][word] for t in pool if word in self.past_signals.get(t, {})), None
            )
            if dated is None:
                problem = f"no checked report supports “{word}”" + (
                    f" for {', '.join(sorted(tickers))}" if tickers else ""
                )
                return self._withheld(line, problem), problem
            if not _PAST.search(line):
                note = f" (historical signal, {dated})"
        own = [fact for ticker, fact in self.facts if not tickers or ticker in tickers]
        unsupported = [
            f.text for f in figures.find(line) if not figures.supported(f, own, self._loose_for(tickers))
        ]
        if unsupported:
            if possible:
                return line + " (levels are the agent's judgement, not sourced)" + note, None
            problem = f"{', '.join(unsupported)} not found in the evidence"
            return self._withheld(line, problem), problem
        return line + note, None

    def _loose_for(self, tickers: list[str]) -> list[figures.Figure]:
        # A tool result's JSON names no ticker per figure, so with one ticker in the line only its own facts and
        # headlines count, plus calculations and the user's words, which carry a unit.
        if len(tickers) != 1 or not self.facts:
            return self.loose
        others = [fact for ticker, fact in self.facts if ticker not in tickers]
        return [f for f in self.loose if not figures.supported(f, others)]

    @staticmethod
    def _withheld(line: str, problem: str) -> str:
        lead = re.match(r"\s*(?:[-*+]\s+|\d+[.)]\s+|#+\s+|\|)?", line)
        return f"{lead.group() if lead else ''}[Withheld: {problem}]"


WITHHELD = re.compile(r"\[Withheld: (.*?)\]")


def screen_text(text: str, known: Known) -> tuple[str, list[str]]:
    shown, wrong = [], []
    for line in text.split("\n"):
        clean, problem = known.screen(line)
        shown.append(clean)
        if problem:
            wrong.append(problem)
    return "\n".join(shown), wrong


@dataclass
class EvidenceGate(AbstractCapability[Any]):
    """Stream the agent's text line by line, after each line has been checked, and store only checked text."""

    async def after_model_request(
        self, ctx: RunContext[Any], *, request_context: Any, response: ModelResponse
    ) -> ModelResponse:
        """Screen the text that goes into the conversation, which `/resume` draws again and the model reads back."""
        known, parts, seen = None, [], set()
        for part in response.parts:
            if isinstance(part, TextPart):
                known = known or Known.from_messages(ctx.messages)
                half = len(part.content) // 2
                if part.content in seen:
                    continue  # Some models send the same text twice.
                seen.add(part.content)
                text = part.content[:half] if part.content[:half] == part.content[half:] else part.content
                part = replace(part, content=screen_text(text, known)[0])
            parts.append(part)
        return replace(response, parts=parts)

    async def wrap_run_event_stream(
        self, ctx: RunContext[Any], *, stream: AsyncIterable[AgentStreamEvent]
    ) -> AsyncIterable[AgentStreamEvent]:
        known: Known | None = None
        held: dict[int, str] = {}
        shown: dict[int, str] = {}
        finished: list[str] = []  # Whole text parts of this response, to spot a model repeating itself.

        def release(index: int, everything: bool) -> str:
            nonlocal known
            known = known or Known.from_messages(ctx.messages)
            if not shown[index] and any(text.startswith(held[index]) for text in finished):
                if not everything:
                    return ""  # So far a repeat of an earlier part: wait to see whether it differs.
                if held[index] in finished:
                    held[index] = ""
            head, newline, tail = held[index].rpartition("\n")
            ready = held[index] if everything else head + newline
            held[index] = "" if everything else tail
            text = screen_text(ready, known)[0] if ready else ""
            shown[index] += text
            return text

        async for event in stream:
            if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                known = None  # Tools may have run since the last response.
                if event.index == 0:
                    finished.clear()
                held[event.index], shown[event.index] = event.part.content, ""
                yield replace(event, part=replace(event.part, content=release(event.index, False)))
            elif (
                isinstance(event, PartDeltaEvent)
                and isinstance(event.delta, TextPartDelta)
                and event.index in held
            ):
                held[event.index] += event.delta.content_delta
                if text := release(event.index, False):
                    yield replace(event, delta=replace(event.delta, content_delta=text))
            elif isinstance(event, PartEndEvent) and isinstance(event.part, TextPart) and event.index in held:
                if text := release(event.index, True):
                    yield PartDeltaEvent(index=event.index, delta=TextPartDelta(content_delta=text))
                yield replace(event, part=replace(event.part, content=shown.pop(event.index)))
                held.pop(event.index)
                finished.append(event.part.content)
            else:
                yield event

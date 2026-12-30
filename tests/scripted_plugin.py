"""A stand-in model for the workflow test, copied into the app's plugin folder. It answers by simple rules, so the
real app can be used from start to finish without an account."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_pax.plugins import ModelProvider, Plugin

from tests.drafts import draft
from trading_harness.gate import tool_results

PERIODS = {"three months": 92, "one year": 365}


def prompts(messages: list[ModelMessage]) -> list[tuple[int, str]]:
    return [
        (n, str(part.content))
        for n, message in enumerate(messages)
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and "<pyai:retry_feedback>" not in str(part.content)
    ]


async def answer(messages: list[ModelMessage], info):
    asked = prompts(messages)
    start, latest = asked[-1]
    if info.output_tools:  # An analyst, writing up one of several stocks.
        evidence = json.loads(latest.partition("Evidence:\n")[2])
        body = draft(evidence, "Buy" if evidence["ticker"] == "XMPLA" else "Hold")
        yield {0: DeltaToolCall(name="submit_report", json_args=json.dumps(body), tool_call_id="report")}
        return
    if "take your time" in latest:
        await asyncio.sleep(60)
    if "guess" in latest:
        corrected = start < len(messages) - 1
        yield "" if corrected else "XMPLA will rise 73.4% next week.\n"
        yield "That is only a guess."
        return
    if "change your conclusion" in latest:
        yield "A close below the 200-day average would weaken the case."
        return
    days = next((d for _, t in reversed(asked) for name, d in PERIODS.items() if name in t), None)
    if days is None:
        yield "How long do you expect to hold these stocks?"
        return
    named = next(found for _, t in reversed(asked) if (found := re.findall(r"\b(?:XMPL[AB]|ZZZZ)\b", t)))
    tickers = list(dict.fromkeys(named))
    done = list(tool_results(messages[start:]))
    names = [name for name, _ in done]

    def call(tool: str, bodies: list[dict]):
        return {
            n: DeltaToolCall(
                name=tool, json_args=json.dumps(body), tool_call_id=f"{tool}-{len(messages)}-{n}"
            )
            for n, body in enumerate(bodies)
        }

    if len(tickers) > 1 and "get_evidence" not in names:
        yield call("research_stock", [{"ticker": t, "horizon_days": days} for t in tickers])
    elif "get_evidence" not in names:
        yield call("get_evidence", [{"ticker": t, "horizon_days": days} for t in tickers])
    elif "submit_report" not in names:
        evidence = [c for name, c in done if name == "get_evidence" and c["ticker"] != "ZZZZ"]
        yield call("submit_report", [draft(e, "Buy" if e["ticker"] == "XMPLA" else "Hold") for e in evidence])
    elif len(tickers) > 1 and "show_comparison" not in names:
        yield call("show_comparison", [{"tickers": tickers}])
    else:
        yield "The evidence points both ways, so read the risks first."


class Scripted(Plugin):
    def get_model_providers(self) -> Sequence[ModelProvider]:
        return (
            ModelProvider(
                prefix="scripted",
                resolve=lambda name: FunctionModel(stream_function=answer, model_name=name),
                models=("analyst",),
            ),
        )

"""Whole conversations with a scripted model: no network, no keys."""

import asyncio
import json
import re
from datetime import timedelta

import httpx
import pytest
from pydantic_ai import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta
from pydantic_ai.exceptions import ModelHTTPError, UserError
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from tests.drafts import draft
from trading_harness import evidence as store
from trading_harness import gate, reports
from trading_harness.agent import ANALYSTS, ATTEMPTS, Deps, build_agent
from trading_harness.gate import Known, screen_text, tool_results

REAL_SLEEP = asyncio.sleep  # The `web` fixture replaces it.


class Script:
    """Plays one step per model request. A step is text, or tool calls, or a function of the messages so far."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    def next(self, messages):
        self.seen.append(messages)
        step = self.steps.pop(0)
        step = step(messages) if callable(step) else step
        return step if isinstance(step, (str, list)) else [step]

    def model(self):
        def answer(messages, _info):
            step = self.next(messages)
            return ModelResponse(parts=[TextPart(step)] if isinstance(step, str) else step)

        async def stream(messages, _info):
            step = self.next(messages)
            if not isinstance(step, str) and isinstance(step[0], TextPart):
                step = "".join(p.content for p in step)
            if isinstance(step, str):
                for piece in re.findall(r"(?s).{1,7}", step):
                    yield piece
            else:
                yield {
                    n: DeltaToolCall(
                        name=c.tool_name, json_args=c.args_as_json_str(), tool_call_id=c.tool_call_id
                    )
                    for n, c in enumerate(step)
                }

        return FunctionModel(answer, stream_function=stream)

    def feedback(self):
        """What the app sent back to the model for correction."""
        parts = [p for m in self.seen[-1] if isinstance(m, ModelRequest) for p in m.parts]
        return " ".join(
            t for t in (str(getattr(p, "content", "")) for p in parts) if "<pyai:retry_feedback>" in t
        )


def tools_offered(run, web):
    """The function tools a model is given, by name, with their parameters."""
    found = {}

    async def look(_messages, info):
        found.update({t.name: t.parameters_json_schema.get("properties", {}) for t in info.function_tools})
        yield "ok"

    async def go():
        collector = web.collector()
        await build_agent(collector).run(
            "Go", model=FunctionModel(stream_function=look), deps=Deps(collector)
        )

    run(go())
    return found


def fetch(*tickers, days=92, **more):
    return [ToolCallPart("get_evidence", {"ticker": t, "horizon_days": days} | more) for t in tickers]


def latest(messages, ticker, days=92):
    found = [
        c
        for n, c in tool_results(messages)
        if n == "get_evidence" and c["ticker"] == ticker and c["horizon_days"] == days
    ]
    return found[-1]


def submit(*tickers, signal="Hold", days=92, change=lambda d: None):
    def step(messages):
        calls = []
        for ticker in tickers:
            body = draft(latest(messages, ticker, days), signal)
            change(body)
            calls.append(ToolCallPart("submit_report", body))
        return calls

    return step


def compare(*tickers):
    return ToolCallPart("show_comparison", {"tickers": list(tickers)})


async def ask(web, script, prompt="Go", history=None, headless=False):
    collector = web.collector()
    agent = build_agent(collector)
    try:
        return await agent.run(
            prompt, model=script.model(), deps=Deps(collector, headless), message_history=history
        )
    finally:
        await collector.aclose()


def test_one_unavailable_symbol_leaves_the_others_usable(run, web):
    script = Script(
        fetch("XMPLA", "ZZZZ", "XMPLB"),
        submit("XMPLA", "XMPLB"),
        compare("XMPLA", "ZZZZ", "XMPLB"),
        "Both are finely balanced.",
    )
    result = run(ask(web, script, headless=True))
    rows = next(c["rows"] for n, c in tool_results(result.all_messages()) if n == "show_comparison")
    assert [r["Signal"] for r in rows] == ["Hold", "Insufficient data", "Hold"]
    assert result.output.count("## XMPL") == 2 and "| ZZZZ | Insufficient data |" in result.output
    assert {r.ticker: r.verdict for r in reports.saved()}["ZZZZ"] == "Insufficient data"


class Desk:
    """A chat that hands out several stocks, and analysts that each spoil or finish their own report."""

    def __init__(self, tickers, *rest, spoil=()):
        self.tickers, self.spoil = tickers, spoil
        self.chat = Script(
            [ToolCallPart("research_stock", {"ticker": t, "horizon_days": 92}) for t in tickers], *rest
        )
        self.working = self.most = 0

    def model(self):
        async def stream(messages, info):
            if not info.output_tools:
                step = self.chat.next(messages)
                if isinstance(step, str):
                    yield step
                else:
                    yield {
                        n: DeltaToolCall(
                            name=c.tool_name, json_args=c.args_as_json_str(), tool_call_id=c.tool_call_id
                        )
                        for n, c in enumerate(step)
                    }
                return
            self.working += 1
            self.most = max(self.most, self.working)
            for _ in range(200):  # Give the other analysts every chance to start.
                await REAL_SLEEP(0)
            self.working -= 1
            evidence = json.loads(messages[0].parts[-1].content.partition("Evidence:\n")[2])
            if evidence["ticker"] in self.spoil and self.spoil[evidence["ticker"]] == "crash":
                raise ModelHTTPError(500, "analyst")
            body = draft(evidence)
            if evidence["ticker"] in self.spoil:
                body["rationale"]["text"] = "The 3-month return is 99.9%."
            yield {0: DeltaToolCall(name="submit_report", json_args=json.dumps(body), tool_call_id="r")}

        return FunctionModel(stream_function=stream)


def results(result, name):
    return [c for n, c in tool_results(result.all_messages()) if n == name]


def test_several_stocks_are_written_up_at_the_same_time(run, web):
    desk = Desk(
        ("XMPLA", "ZZZZ", "XMPLB"), compare("XMPLA", "ZZZZ", "XMPLB"), "XMPLA is a Hold. XMPLB is a Hold."
    )
    result = run(ask(web, desk, headless=True))
    assert desk.most == 2, "The reports were written one after the other"
    rows = results(result, "show_comparison")[0]["rows"]
    assert [r["Signal"] for r in rows] == ["Hold", "Insufficient data", "Hold"]
    assert result.output.count("## XMPL") == 2 and "Withheld" not in result.output
    assert result.usage.requests == 3 and result.usage.output_tokens


def test_no_more_than_the_limit_work_at_once(run, web):
    desk = Desk(("XMPLA", "XMPLB") * 4, compare("XMPLA", "XMPLB"), "Done.")
    run(ask(web, desk))
    assert desk.most == ANALYSTS and len(reports.saved()) == 8


def test_an_analyst_cannot_show_an_unsupported_figure(run, web):
    desk = Desk(("XMPLA", "XMPLB"), compare("XMPLA", "XMPLB"), "Done.", spoil={"XMPLA": "figure"})
    result = run(ask(web, desk))
    assert {r["ticker"]: r["outcome"] for r in results(result, "submit_report")} == {
        "XMPLA": "withheld",
        "XMPLB": "signal",
    }


def test_a_failed_analyst_leaves_its_report_to_the_chat(run, web):
    desk = Desk(
        ("XMPLA", "XMPLB"), submit("XMPLA"), compare("XMPLA", "XMPLB"), "Done.", spoil={"XMPLA": "crash"}
    )
    result = run(ask(web, desk))
    assert [r["ticker"] for r in results(result, "submit_report")] == ["XMPLB", "XMPLA"]


def test_a_bad_report_is_returned_then_withheld(run, web):
    def wrong(body):
        body["rationale"]["text"] = "The 3-month return is 99.9%."

    script = Script(
        fetch("XMPLA"), *[submit("XMPLA", signal="Buy", change=wrong)] * ATTEMPTS, "The signal was withheld."
    )
    result = run(ask(web, script))
    outcomes = [
        c for n, c in tool_results(result.all_messages()) if n == "submit_report" and isinstance(c, dict)
    ]
    assert outcomes[-1]["outcome"] == "withheld" and outcomes[-1]["signal"] is None
    assert [r.signal for r in reports.saved()] == [None]


def test_no_signal_is_accepted_without_prices(run, web):
    web.broken = {"getmarkethistory.com": httpx.ReadTimeout}

    def body(messages):
        good = draft(latest(messages, "XMPLB") | {"news_headlines_only": [1]}, "Buy")
        return ToolCallPart("submit_report", good)

    script = Script(fetch("XMPLB"), body, "XMPLB is a Buy.", "XMPLB has insufficient data.")
    result = run(ask(web, script))
    assert result.output == "XMPLB has insufficient data."
    assert all(r.signal is None for r in reports.saved())


def test_figures_from_nowhere_are_sent_back_and_then_withheld(run, web):
    script = Script(
        fetch("XMPLA"), submit("XMPLA"), "XMPLA trades at 31.5x sales.", "XMPLA still trades at 31.5x sales."
    )
    output = run(ask(web, script)).output
    assert "31.5x" in script.feedback()
    assert output.startswith("[Withheld:")


def test_an_assessment_without_a_report_is_sent_back(run, web):
    def chatty(messages):
        shown = {f["id"]: f["display"] for f in latest(messages, "XMPLA")["facts"]}
        return "XMPLA: " + ", ".join(shown[f"XMPLA.{n}"] for n in ("return_3m", "net_margin", "volatility"))

    script = Script(fetch("XMPLA"), chatty, submit("XMPLA"), "Done.")
    assert run(ask(web, script)).output == "Done."


def test_a_comparison_with_an_unknown_ticker_still_gets_a_report_and_table(run, web):
    """Fetching evidence again and repeating an earlier signal is not enough."""
    script = Script(
        fetch("XMPLA", "ZZZZ"), "ZZZZ has no data.", submit("XMPLA"), compare("XMPLA", "ZZZZ"), "Done."
    )
    result = run(ask(web, script))
    assert [r["Signal"] for r in results(result, "show_comparison")[0]["rows"]] == [
        "Hold",
        "Insufficient data",
    ]


def test_a_list_ends_with_the_table(run, web):
    script = Script(
        fetch("XMPLA", "XMPLB"), submit("XMPLA", "XMPLB"), "Done.", compare("XMPLA", "XMPLB"), "Done."
    )
    result = run(ask(web, script))
    assert any(n == "show_comparison" for n, _ in tool_results(result.all_messages()))


def test_two_holding_periods_keep_their_own_signals(run, web):
    script = Script(
        [*fetch("XMPLA"), *fetch("XMPLA", days=365)],
        submit("XMPLA", signal="Hold"), submit("XMPLA", signal="Buy", days=365), compare("XMPLA"),
        "XMPLA is a Hold for three months and a Buy for one year.",
    )  # fmt: skip
    result = run(ask(web, script))
    assert "Withheld" not in result.output
    rows = next(c["rows"] for n, c in tool_results(result.all_messages()) if n == "show_comparison")
    assert [(r["Horizon"], r["Signal"]) for r in rows] == [("3 months", "Hold"), ("1 year", "Buy")]


def test_both_holding_periods_need_a_report(run, web):
    script = Script(
        [*fetch("XMPLA"), *fetch("XMPLA", days=365)],
        submit("XMPLA"),
        "Done.",
        submit("XMPLA", days=365),
        "Done.",
    )
    run(ask(web, script))
    assert "XMPLA over 1 year" in script.feedback()


def test_calculate_feeds_a_report(run, web):
    ids = {"first_id": "XMPLA.gross_margin", "second_id": "XMPLA.gross_margin_prior"}

    def narrowed(body):
        body["rationale"] = {
            "text": "Gross margin changed by -4.0 percentage points.",
            "evidence_ids": list(ids.values()),
        }

    script = Script(
        fetch("XMPLA"),
        ToolCallPart("calculate", ids | {"operation": "difference"}),
        submit("XMPLA", change=narrowed),
        "Done.",
    )
    result = run(ask(web, script))
    assert reports.saved()[0].signal == "Hold", result.all_messages()


def test_what_changed_needs_fresh_evidence_and_dates_the_old_signal(run, web, monkeypatch):
    first = run(ask(web, Script(fetch("XMPLA"), submit("XMPLA", signal="Buy"), "XMPLA is a Buy.")))
    assert first.output == "XMPLA is a Buy."
    # The next day: yesterday's report and conversation, resumed.
    old = reports.saved()[0]
    path = store.subdir("reports") / f"{old.report_id}.json"
    earlier = old.created_at - timedelta(days=1)
    old_id = f"xmpla-{earlier:%Y%m%d-%H%M%S}-aaaa"
    path.write_text(
        old.model_copy(update={"created_at": earlier, "report_id": old_id}).model_dump_json(),
        encoding="utf-8",
    )
    history = first.all_messages()
    for message in history:
        for part in message.parts:
            if isinstance(part, ToolReturnPart) and part.tool_name == "submit_report":
                part.content["report_id"] = old_id
    assert "historical signal" in screen_text("XMPLA is a Buy.", Known.from_messages(history))[0]

    script = Script(
        fetch("XMPLA", days=365, refresh=True), ToolCallPart("compare_with_past", {"ticker": "XMPLA"}),
        submit("XMPLA", signal="Hold", days=365), "XMPLA was a Buy before. It is now a Hold for one year.",
    )  # fmt: skip
    result = run(ask(web, script, "Make it one year. What changed?", history))
    past = next(c for n, c in tool_results(result.all_messages()) if n == "compare_with_past")
    assert past["reports"][0]["signal"] == "Buy" and past["reports"][0]["date"] == f"{earlier:%Y-%m-%d}"
    assert "Withheld" not in result.output


def test_a_model_without_tools_is_refused_clearly(run, web):
    model = FunctionModel(lambda *_: ModelResponse(parts=[TextPart("hi")]), profile={"supports_tools": False})

    async def go():
        collector = web.collector()
        await build_agent(collector).run("Go", model=model, deps=Deps(collector))

    with pytest.raises(UserError, match="cannot call tools"):
        run(go())


def test_the_agent_has_no_shell_or_file_tools(run, web):
    names = tools_offered(run, web)
    assert {"get_evidence", "submit_report", "show_comparison", "calculate"} <= set(names)
    assert not [n for n in names if re.search(r"shell|bash|exec|run_|file|edit|glob|grep", n)], names


# --- What the reader sees while text streams ---------------------------------------------------------------------


def shown(run, web, *steps):
    async def go():
        collector, text = web.collector(), []
        agent, script = build_agent(collector), Script(*steps)

        async def watch(_ctx, stream):
            async for event in stream:
                if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                    text.append(event.part.content)
                elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                    text.append(event.delta.content_delta)

        await agent.run("Go", model=script.model(), deps=Deps(collector), event_stream_handler=watch)
        await collector.aclose()
        return "".join(text)

    return run(go())


def test_unsupported_lines_never_reach_the_screen(run, web):
    text = shown(
        run, web, fetch("XMPLA"), submit("XMPLA"),
        "XMPLA is a Hold.\nXMPLA grew 77.7%.\nThat is all.", "XMPLA is a Hold.",
    )  # fmt: skip
    assert "77.7% not found" in text and "grew 77.7%" not in text
    assert text.startswith("XMPLA is a Hold.\n[Withheld:") and "That is all." in text


def test_withheld_and_repeated_text_is_not_stored_for_resume(run, web):
    """`/resume` redraws the stored messages, so they must hold the checked text, not the model's original."""
    bad = "XMPLA grew 77.7%."
    script = Script(
        fetch("XMPLA"), submit("XMPLA"), bad, [TextPart("XMPLA is a Hold."), TextPart("XMPLA is a Hold.")]
    )
    result = run(ask(web, script))
    stored = [
        p.content
        for m in result.all_messages()
        if isinstance(m, ModelResponse)
        for p in m.parts
        if isinstance(p, TextPart)
    ]
    assert not [t for t in stored if "grew 77.7%" in t]
    assert stored.count("XMPLA is a Hold.") == 1


def test_a_signal_before_its_report_never_reaches_the_screen(run, web):
    text = shown(run, web, "XMPLA is a strong Buy.", "Which holding period?")
    assert "strong Buy" not in text and "Withheld" in text


# --- The line screen itself --------------------------------------------------------------------------------------


@pytest.fixture
def known(run, web):
    script = Script(fetch("XMPLA", "XMPLB"), submit("XMPLA", "XMPLB"), compare("XMPLA", "XMPLB"), "Done.")
    return gate.Known.from_messages(run(ask(web, script)).all_messages())


@pytest.mark.parametrize(
    "line",
    [
        "XMPLA is a Hold.", "**Signal: Hold**", "XMPLA's revenue grew 12.0%.", "I weighed 3 areas over 3 months.",
        "Many people buy and hold stocks.", "What would make XMPLA a Buy?", "XMPLA could become a Buy if margins recover.",
        "XMPLB is a Hold, like XMPLA.",
    ],
)  # fmt: skip
def test_fair_lines_pass_unchanged(known, line):
    assert screen_text(line, known) == (line, [])


@pytest.mark.parametrize(
    "line",
    [
        "XMPLA is a Buy.",
        "Signal: Sell",
        "XMPLB is now a strong Buy",
        "XMPLA grew 13.4%.",
        "XMPLB's net margin is 14.0%.",
        "| XMPLA | Sell |",
    ],
)
def test_unsupported_lines_are_withheld(known, line):
    text, wrong = screen_text(line, known)
    assert wrong and "[Withheld:" in text


def test_conditional_levels_are_marked_as_judgement(known):
    text, wrong = screen_text("I would reconsider XMPLA below $123.45.", known)
    assert not wrong and "judgement, not sourced" in text


def test_new_evidence_retires_the_old_signal(run, web):
    script = Script(fetch("XMPLA"), submit("XMPLA"), fetch("XMPLA"), "Done.", "Done.")
    known = Known.from_messages(run(ask(web, script)).all_messages())
    assert "historical signal, earlier in this conversation" in screen_text("XMPLA is a Hold.", known)[0]

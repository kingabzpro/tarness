"""The command line, chat plugin, memory and MCP server."""

import subprocess
import sys

import pytest
from pydantic_ai.messages import ToolCallPart

from tests.test_agent import Script, ask, fetch, submit, tools_offered
from trading_harness import cli, memory, plugin, reports
from trading_harness.mcp_server import build_server, normalise


@pytest.mark.parametrize(
    "words, expected",
    [
        (["AAPL"], "Research AAPL."),
        (["NVDA", "AMD", "AAPL"], "Research and compare NVDA, AMD, AAPL."),
        (["NVDA,", "BRK.B"], "Research and compare NVDA, BRK.B."),
        (["How", "does", "Ford", "look?"], "How does Ford look?"),
        (["AAPL", "over", "a", "year"], "AAPL over a year"),
        ([], None),
    ],
)
def test_opening_message(words, expected):
    assert cli.opening(words) == expected


def test_tickers_are_normalised():
    assert [normalise(t) for t in ("aapl", "$BRK-B", " f ")] == ["AAPL", "BRK.B", "F"]
    for bad in ("../x", "TOOLONG", "SHOP.TO", ""):
        with pytest.raises(ValueError):
            normalise(bad)


def trade(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["trade", *args])
    code = 0
    try:
        cli.main()
    except SystemExit as exc:
        code = exc.code
    done = capsys.readouterr()
    return code, done.out + done.err


def test_problems_are_explained_without_a_traceback(monkeypatch, capsys):
    code, text = trade(monkeypatch, capsys, "AAPL")
    assert code == 2 and "No model chosen yet" in text
    code, text = trade(monkeypatch, capsys, "model", "nonsense:thing")
    assert code == 2 and "nonsense" in text and "Traceback" not in text
    code, text = trade(monkeypatch, capsys, "clear")
    assert code == 2 and "Say what to clear" in text


def test_reports_and_memory_can_be_inspected_and_cleared(run, web, monkeypatch, capsys):
    run(ask(web, Script(fetch("XMPLA"), submit("XMPLA"), "Done.")))
    run(memory.save_watchlist("Chips", ["NVDA", "AMD"]))
    report = reports.saved()[0]
    assert report.report_id in trade(monkeypatch, capsys, "reports")[1]
    assert "HISTORICAL" in trade(monkeypatch, capsys, "reports", report.report_id)[1]
    assert "chips: NVDA, AMD" in trade(monkeypatch, capsys, "memory")[1]
    conversations = memory.home() / "pax"
    conversations.mkdir()
    (conversations / "config.db").write_text("kept")
    text = trade(monkeypatch, capsys, "clear", "all")[1]
    assert "Deleted 1 saved reports" in text and "Saved conversations are separate" in text
    assert "Nothing is remembered" in trade(monkeypatch, capsys, "memory")[1]
    assert "No saved reports" in trade(monkeypatch, capsys, "reports")[1]
    assert (conversations / "config.db").read_text() == "kept"


def test_watchlists(run):
    run(memory.save_watchlist("chips", ["NVDA", "AMD"]))
    run(memory.save_watchlist("Cars", ["F"]))
    assert run(memory.watchlists()) == {"chips": ["NVDA", "AMD"], "cars": ["F"]}
    run(memory.save_watchlist("chips", []))
    assert run(memory.watchlists()) == {"cars": ["F"]}
    assert memory.clear() and not memory.clear()


def test_the_agents_own_notes_are_visible_and_clearable(run, web):
    """What the agent saves through its memory tool is what `/memory` shows and `/forget` removes."""
    assert {"content", "file"} <= set(tools_offered(run, web)["write_memory"])
    note = ToolCallPart("write_memory", {"content": "Usual holding period: one year.", "file": "MEMORY.md"})
    run(ask(web, Script(note, "Saved."), "I usually hold for a year."))
    assert "one year" in run(plugin.describe_memory())
    plugin.clear("memory")
    assert run(plugin.describe_memory()) == "Nothing is remembered yet."


def test_mcp_server_lists_its_tools(run, web):
    async def go():
        return [t.name for t in await build_server(web.collector()).list_tools()]

    assert run(go()) == ["get_evidence", "get_company_filings"]


def test_every_skill_is_packaged():
    from pathlib import Path

    names = {p.parent.name for p in (Path(cli.__file__).parent / "skills").glob("*/SKILL.md")}
    assert names == {
        "technical-analysis",
        "fundamental-analysis",
        "news-review",
        "sentiment-review",
        "risk-review",
    }


def test_help_runs_as_a_separate_process():
    done = subprocess.run(
        [sys.executable, "-m", "trading_harness.cli", "--help"], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0 and "trade NVDA AMD AAPL" in done.stdout


def test_the_sample_plugin_exports_a_report(run, web):
    import runpy
    from pathlib import Path

    run(ask(web, Script(fetch("XMPLA"), submit("XMPLA"), "Done.")))
    source = Path(__file__).parents[1] / "examples" / "plugins" / "export_report.py"
    (command,) = runpy.run_path(str(source))["ExportReport"](None, {}).get_commands()
    report_id = reports.saved()[0].report_id
    assert report_id in run(command.handler([report_id]))
    assert "HISTORICAL" in (memory.home() / f"{report_id}.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        run(command.handler([]))

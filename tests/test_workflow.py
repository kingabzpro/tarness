"""One person's whole session, from first launch to deleting their data, in the real app and a real terminal.

    uv run pytest -m ui                                                  scripted model, no account
    TRADE_UI_MODEL=claude-agent:claude-sonnet-5-6 uv run pytest -m ui    a real model, which uses your plan

Both use the two fictional sample companies. If a step fails, the message names it and shows the screen.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPTED = "scripted:analyst"
MODEL = os.environ.get("TRADE_UI_MODEL", SCRIPTED)
ENTER, ESC, DOWN, CLEAR = "\r", "\x1b", "\x1b[B", "\x15"
SIGNAL = r"[▲■▼] (BUY|HOLD|SELL)"

pytestmark = pytest.mark.ui


class Terminal:
    """`trade` running in a pseudo-terminal, and what a person would see in it."""

    def __init__(
        self, *args: str, env: dict[str, str], cwd: Path, columns: int = 100, rows: int = 700
    ) -> None:
        import pyte

        command = [sys.executable, "-m", "trading_harness.cli", *args]
        if sys.platform == "win32":
            from winpty import PtyProcess

            self.process = PtyProcess.spawn(command, dimensions=(rows, columns), env=env, cwd=str(cwd))
        else:
            from ptyprocess import PtyProcessUnicode

            self.process = PtyProcessUnicode.spawn(command, dimensions=(rows, columns), env=env, cwd=str(cwd))
        self.screen = pyte.Screen(columns, rows)  # Tall enough to hold a whole session.
        self.stream, self.lock = pyte.Stream(self.screen), threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while True:
            try:
                data = self.process.read(4096)
            except (EOFError, OSError):
                return
            with self.lock:
                self.stream.feed(data)

    def text(self) -> str:
        """Everything shown so far."""
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display).rstrip()

    def press(self, *keys: str) -> None:
        for key in keys:
            self.process.write(key)
            time.sleep(0.25)

    def wait(self, step: str, pattern: str, *, since: str = "", seconds: float = 15) -> str:
        """Wait for `pattern` in what appeared after `since` was entered."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            shown = self.text()
            if not since or f"> {since}" in shown:
                shown = shown.rsplit(f"> {since}", 1)[-1] if since else shown
                if re.search(pattern, shown, re.S):
                    return shown
            time.sleep(0.2)
        pytest.fail(
            f"{step}: {pattern!r} did not appear. The screen ends:\n{self.text()[-3000:]}", pytrace=False
        )

    def ask(self, step: str, text: str, pattern: str = "", seconds: float = 15) -> str:
        """Send a message or command and wait for the answer to finish."""
        self.press(text, ENTER)
        finished = pattern if text.startswith("/") else pattern + r".*Done in"
        return self.wait(step, finished, since=text, seconds=seconds if MODEL == SCRIPTED else 240)

    def close(self) -> None:
        if self.process.isalive():
            self.process.terminate(force=True)


def test_a_whole_session(tmp_path):
    home, elsewhere = tmp_path / "home", tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TRADE_", "PAX_", "PYTEST_"))}
    env |= {"TRADE_HOME": str(home), "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
    env |= {"TERM": "xterm-256color", "COLORTERM": "truecolor", "OPENAI_API_KEY": "not-a-real-key"}
    env.pop("NO_COLOR", None)

    def trade(*args: str) -> str:
        """Run a command that prints and exits."""
        done = subprocess.run(
            [sys.executable, "-m", "trading_harness.cli", *args],
            capture_output=True, encoding="utf-8", env=env, cwd=tmp_path, timeout=60,
        )  # fmt: skip
        assert "Traceback" not in done.stderr, done.stderr
        return done.stdout + done.stderr

    # First launch: no model yet, so the app says how to choose one. Then the choice is remembered.
    first = trade("XMPLA")
    assert "No model chosen yet" in first and "trade login" in first and "claude-sonnet-5-6" in first
    assert "Using openai:gpt-6.2-sol" in trade("model", "openai:gpt-6.2-sol")
    assert trade("model").strip() == "openai:gpt-6.2-sol"
    assert "No saved reports" in trade("reports")

    plugins = home / "pax" / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "tests" / "scripted_plugin.py", plugins / "scripted.py")
    chat = Terminal("--sample", "-m", MODEL, env=env, cwd=tmp_path)
    try:
        chat.wait("The chat opens with our logo", r"████.*▲ Buy   ■ Hold   ▼ Sell", seconds=60)
        shown = chat.wait(
            "It asks one question: how long to hold",
            r"(?i)hold.*\?.*Done in",
            since="Compare XMPLA and XMPLB.",
            seconds=90,
        )
        assert not re.search(SIGNAL, shown), "It gave a signal before knowing the holding period"

        shown = chat.ask("Two reports and a table", "three months", SIGNAL + ".*" + SIGNAL + ".*Horizon")
        assert "Sources" in shown or "[1]" in shown, "The reports don't show their sources"
        table = shown[shown.index("Horizon") - 90 :]
        for word in ("Confidence", "Volatility", "3 months", "XMPLA", "XMPLB", "94.89x"):
            assert word in table, f"The table cuts off {word!r}:\n{table[:1500]}"

        chat.press("/")
        chat.wait(
            "The / menu lists research commands first", r"▌ ≡  /reports .*\n  ▲  /watchlist .*\n  ◊  /memory"
        )
        chat.press(DOWN)
        chat.wait("The arrow keys move the highlight", r"  ≡  /reports .*\n▌ ▲  /watchlist")
        assert "/commit" not in chat.text()
        chat.press("wat")
        chat.wait("Typing narrows the list", r"❯ /wat\n▌ ▲  /watchlist[^\n]*\n─")
        chat.press(CLEAR)

        chat.ask("Save a watchlist", "/watchlist demo XMPLA XMPLB", "Saved demo: XMPLA, XMPLB")
        chat.ask("See what is remembered", "/memory", "demo: XMPLA, XMPLB")

        chat.ask("Change the holding period", "make it one year", SIGNAL + r".*1 year")
        chat.ask("Ask what would change the view", "what would change your conclusion?")
        if MODEL == SCRIPTED:
            shown = chat.ask("An invented figure is held back", "just guess")
            assert "will rise" not in shown and "Withheld: 73.4%" in shown and "only a guess" in shown
            chat.press("take your time", ENTER)
            chat.wait("A long answer starts", r"Working|esc", since="take your time")
            chat.press(ESC)
            chat.wait("Esc stops it", r"(?i)interrupted|cancelled|stopped", since="take your time")

        shown = chat.ask("List saved reports", "/reports", r"xmplb-\d+-\d+-\w+")
        report = re.search(r"xmpla-\d+-\d+-\w+", shown)[0]
        chat.ask("Open an old report", f"/reports {report}", rf"(?i)historical.*{SIGNAL}.*XMPLA.*{report}")
        chat.press("/exit", ENTER)
        chat.wait("Leaving says how to come back", r"Reopen this conversation with: trade --resume")
    finally:
        chat.close()

    # Later, from another folder: the conversation is there, and a ticker that doesn't exist is handled.
    chat = Terminal("-c", "--sample", "-m", MODEL, env=env, cwd=elsewhere)
    try:
        chat.wait("The conversation reopens", r"> three months.*> make it one year.*Resumed", seconds=60)
        shown = chat.ask(
            "One unknown ticker doesn't stop the other",
            "Compare XMPLA and ZZZZ over three months",
            SIGNAL + r".*Horizon.*ZZZZ\s+○ Insufficient",
        )
        chat.ask("Delete saved reports", "/forget reports", r"Deleted \d+ saved reports")
        chat.ask("They are gone", "/reports", "No saved reports")
        chat.press("/exit", ENTER)
        chat.wait("Leave again", r"Reopen this conversation with")
    finally:
        chat.close()
    assert "demo: XMPLA, XMPLB" in trade("memory")
    trade("clear", "all")
    assert "Nothing is remembered yet" in trade("memory")

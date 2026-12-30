"""The `trade` command."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

COMMANDS = ("check-data", "check-model", "clear", "login", "logout", "mcp", "memory", "model", "reports")
EPILOG = """\
commands:
  trade AAPL                       research one stock
  trade NVDA AMD AAPL              research and compare several
  trade "How does Ford look?"      or ask in your own words
  trade --sample                   try it on two fictional companies
  trade login                      use GPT-6.2 Sol on your ChatGPT plan (undo: trade logout)
  trade model PROVIDER:NAME        choose the model once (change it in the chat with /model)
  trade check-model [NAME]         test that a model can do this work
  trade check-data [TICKERS]       test the free data sources right now
  trade reports [TICKER | ID]      list saved reports, or show one
  trade memory                     show saved preferences and watchlists
  trade clear memory|reports|all   delete saved research (conversations are kept)
  trade mcp                        serve the data tools to other MCP apps
"""


def opening(words: list[str], sample: bool = False) -> str | None:
    """Turn what follows `trade` into the first message."""
    if not words:
        return "Compare XMPLA and XMPLB." if sample else None
    tickers = [w.strip(",") for w in words]
    if all(re.fullmatch(r"\$?[A-Z]{1,5}([.-][A-Z])?", t) for t in tickers):
        return (
            f"Research {tickers[0]}." if len(tickers) == 1 else f"Research and compare {', '.join(tickers)}."
        )
    return " ".join(words)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="trade", description="Research US stocks in a chat, with the evidence behind every signal.",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    result.add_argument(
        "words", nargs="*", metavar="TICKERS or question", help="what to research, or a command below"
    )
    result.add_argument("-m", "--model", help="model for this chat, as PROVIDER:NAME")
    result.add_argument("-p", "--print", action="store_true", help="answer once and exit, without the chat")
    result.add_argument(
        "-c", "--continue", dest="last", action="store_true", help="reopen the last conversation"
    )
    result.add_argument("--resume", nargs="?", const="", metavar="ID", help="reopen a saved conversation")
    result.add_argument(
        "--sample", action="store_true", help="use fictional sample data: no network data, clearly labelled"
    )
    result.add_argument(
        "-x", "--plugin", action="append", default=[], metavar="NAME", help="load a plugin for this chat"
    )
    return result


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if hasattr(os, "umask"):
        os.umask(0o077)
    # Its only warning on a normal exit is that it stopped an idle Claude Code process.
    logging.getLogger("claude_agent_sdk").setLevel(logging.ERROR)
    parsed = parser()
    args = parsed.parse_args()
    try:
        if args.words and args.words[0] in COMMANDS:
            command(args.words[0], args.words[1:], args)
        else:
            chat(args)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (ValueError, LookupError, OSError) as exc:
        parsed.exit(2, f"trade: {exc}\n")


def command(name: str, rest: list[str], args: argparse.Namespace) -> None:
    if name == "mcp":
        from .evidence import Collector
        from .mcp_server import build_server

        build_server(Collector()).run("stdio")
    elif name == "check-data":
        from .checks import check_data

        raise SystemExit(asyncio.run(check_data(rest)))
    elif name in ("login", "logout"):
        from pydantic_ai.exceptions import AgentRunError, UserError

        from . import chatgpt

        if rest not in ([], [chatgpt.PREFIX]):
            raise ValueError("Only ChatGPT signs in here: trade login. Claude uses: claude auth login")
        if name == "logout":
            print(chatgpt.sign_out())
            return
        try:
            print(asyncio.run(chatgpt.sign_in()))
        except (AgentRunError, UserError) as exc:
            raise ValueError(str(exc)) from exc
        settings_store().set("model", chatgpt.MODEL)
        print(f"Using {chatgpt.MODEL}. Run `trade check-model` to test it.")
    elif name in ("model", "check-model"):
        store = settings_store()
        model = rest[0] if rest else args.model or saved_model(store)
        if not model:
            raise ValueError("Name a model, for example: trade model chatgpt:gpt-6.2-sol")
        if name == "model" and rest:
            load_model(model)
            store.set("model", model)
            print(f"Using {model}. Run `trade check-model` to test it.")
        elif name == "model":
            print(model)
        else:
            from .checks import check_model

            raise SystemExit(asyncio.run(check_model(model)))
    else:
        from . import plugin
        from .mcp_server import normalise

        if name == "memory":
            print(asyncio.run(plugin.describe_memory()))
        elif name == "clear":
            if not rest or rest[0] not in ("memory", "reports", "all"):
                raise ValueError(
                    "Say what to clear: trade clear memory, trade clear reports [TICKER] or trade clear all"
                )
            print(
                plugin.clear(rest[0], normalise(rest[1]) if len(rest) > 1 and rest[0] == "reports" else None)
            )
        elif rest and (report := plugin.find_report(rest[0])):
            from .reports import card

            print(card(report, historical=True))
        else:
            print(plugin.list_reports(normalise(rest[0]) if rest else None))


def settings_store():
    """Pax settings, models, plugins and conversations for this app only, apart from Pax's own."""
    from pydantic_ai_pax.config.settings_store import SettingsStore

    from .config import subdir

    return SettingsStore(subdir("pax") / "config.db")


def saved_model(store) -> str | None:
    """The model the user chose. Pax has a default of its own, which needs an account they may not have."""
    model = store.overrides().get("model")
    return model if isinstance(model, str) else None


async def last_conversation(store) -> str | None:
    """The newest saved conversation."""
    from pydantic_ai_harness.step_persistence.conversations import SqliteSessionStore

    saved = SqliteSessionStore(database=store.path.with_name("sessions.db"))
    page = await saved.listing(limit=1, offset=0, archived=False)
    return page[0].id if page else None


def load_model(name: str):
    """Build the model now, so a missing package or key is explained before the chat opens."""
    from pydantic_ai.exceptions import UserError
    from pydantic_ai.models import infer_model

    from . import chatgpt

    provider, _, model = name.partition(":")
    try:
        return chatgpt.model(model) if provider == chatgpt.PREFIX else infer_model(name)
    except ImportError as exc:
        extra = provider if provider == "claude-agent" else provider.split("-")[0]
        raise ValueError(
            f"{name} needs a package that isn't installed. Try: uv tool install git+https://github.com/kingabzpro/tarness "
            f"--with 'pydantic-ai-slim[{extra}]', or choose another model.\n  ({exc})"
        ) from exc
    except UserError as exc:
        raise ValueError(f"{name}: {exc}") from exc


def chat(args: argparse.Namespace) -> None:
    from . import brand, menu

    if not args.print:
        brand.install()
        menu.install()

    from pydantic_ai.usage import UsageLimits
    from pydantic_ai_pax import chat as open_chat
    from pydantic_ai_pax.config import PluginSettings
    from pydantic_ai_pax.config.managed import LaunchSettings, load_managed_settings
    from pydantic_ai_pax.config.project_settings import ProjectSettings

    from . import plugin
    from .agent import Deps, build_agent
    from .config import home
    from .evidence import Collector
    from .sample import SampleCollector

    # Run from the app's own folder. Pax ties conversations to a folder and reads a repository's plugin and MCP
    # settings from it: research should reopen from anywhere, and never pick those up by accident.
    os.environ["TRADE_HOME"] = str(home().resolve())
    os.chdir(home())
    store = settings_store()
    model = args.model or os.environ.get("TRADE_MODEL")
    if not (model or saved_model(store)):
        raise ValueError(
            "No model chosen yet. Pick one:\n"
            "  trade login                                   GPT-6.2 Sol on your ChatGPT plan\n"
            "  trade model claude-agent:claude-sonnet-5-6    Sonnet 5.6 on your Claude plan\n"
            "  trade model PROVIDER:NAME                     any provider, after setting its API key\n"
            "Providers: https://pydantic.dev/docs/ai/models/overview/"
        )
    collector = SampleCollector() if args.sample else Collector()
    agent = build_agent(collector)
    prompt = opening(args.words, args.sample and args.resume is None and not args.last)

    if args.print:
        if not prompt:
            raise ValueError("Say what to research, for example: trade -p AAPL over three months")

        async def once() -> str:
            try:
                name = model or saved_model(store)
                deps = Deps(collector, headless=True)
                return (
                    await agent.run(
                        prompt, model=load_model(name), deps=deps, usage_limits=UsageLimits(request_limit=60)
                    )
                ).output
            finally:
                await collector.aclose()

        print(asyncio.run(once()))
        return

    # No coder, shell, file or plugin-writing tools are offered. Users can still add plugins with /plugins add.
    builtin = [
        PluginSettings(id="research", factory="trading_harness.plugin:Research"),
        PluginSettings(id="persistence", factory="pydantic_ai_pax.runtime.sessions"),
        PluginSettings(id="compaction", factory="pydantic_ai_pax.builtin_plugins.compaction"),
        PluginSettings(id="mcp", factory="pydantic_ai_pax.mcp"),
    ]
    settings_for = LaunchSettings(
        store=store,
        flags={"model": model} if model else {},
        # Thinking is not checked against the evidence, so it stays hidden unless the user turns it on.
        implied={
            "display.thinking": False,
            "display.spinner": "ticker",
            "run.code_mode": False,
            "run.speculative_code_mode": False,
            "sessions.naming": False,
        },
        managed=load_managed_settings(),
    )
    plugin.opening_prompt = prompt
    resume = args.resume
    left: list[str] = []

    async def session() -> None:
        nonlocal resume
        if args.last:
            resume = await last_conversation(store)
            if resume is None:
                raise ValueError("There is no saved conversation here yet.")
        try:
            await open_chat(
                agent,
                deps=Deps(collector),
                usage_limits=UsageLimits(request_limit=settings_for(ProjectSettings()).request_limit),
                settings=settings_for(ProjectSettings()),
                settings_for=settings_for,
                store=store,
                builtin_plugins=builtin,
                launch_plugins=args.plugin,
                resume=resume,
                agent_folder=Path(__file__).parent,
                on_resumable_exit=lambda session_id, _folder: left.append(session_id),
            )
        finally:
            await collector.aclose()

    asyncio.run(session())
    if left:
        print(
            f"Reopen this conversation with: trade --resume {left[-1]}" + (" --sample" if args.sample else "")
        )


if __name__ == "__main__":
    main()

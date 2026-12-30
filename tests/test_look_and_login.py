"""The trading look, and signing in to a ChatGPT plan. Nothing here reaches OpenAI or a real keyring."""

from __future__ import annotations

import io

import pytest
from pydantic_ai.exceptions import UserError
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials, OpenAIChatGPTOAuthFlow
from rich.console import Console

from tests.test_app import trade
from trading_harness import brand, chatgpt, cli, menu


def test_the_logo_fits_the_terminal():
    wide = brand.logo(80)
    assert len(wide) == len(brand.WORDMARK) and max(line.cell_len for line in wide) <= 80
    assert [line.plain for line in brand.logo(40)] == ["▲ TARNESS"]


def test_both_commands_open_the_app():
    from importlib.metadata import entry_points

    commands = {e.name: e.value for e in entry_points(group="console_scripts")}
    assert commands["tarness"] == commands["trade"] == "trading_harness.cli:main"


def test_signals_are_readable_without_colour():
    assert brand.badge("Buy", "Buy").plain == " ▲ BUY "
    assert brand.badge(None, "Insufficient data").plain == " ○ INSUFFICIENT DATA "
    assert brand.moved("-3.0%").style == brand.DOWN and brand.moved("4.0%").style == brand.UP


def test_the_welcome_replaces_paxs():
    from pydantic_ai_pax import app
    from pydantic_ai_pax.config.project_settings import ProjectSettings
    from pydantic_ai_pax.ui.rendering import theme

    brand.install()
    brand.install()
    assert theme.ACCENT == f"bold {brand.UP}" and theme.color(theme.ACCENT)
    console = Console(file=io.StringIO(), width=100)
    app.print_welcome(ProjectSettings(), console)
    text = console.file.getvalue()
    assert "Tarness " in text and "▲ Buy" in text and "not advice" in text and "/reports" in text


@pytest.fixture
def store(monkeypatch):
    """Pax's credential store, kept in memory."""
    from pydantic_ai_pax.config import credential_store

    held: dict[str, str] = {}

    def replace(*, value, account):
        if account not in held:
            return False
        held[account] = value
        return True

    monkeypatch.setattr(credential_store, "load_credentials", lambda *, account: held.get(account))
    monkeypatch.setattr(
        credential_store, "save_credentials", lambda *, value, account: held.update({account: value})
    )
    monkeypatch.setattr(credential_store, "replace_credentials", replace)
    monkeypatch.setattr(credential_store, "delete_credentials", lambda *, account: held.pop(account, None))
    monkeypatch.setattr(credential_store, "has_credentials", lambda *, account: account in held)
    monkeypatch.setattr(credential_store, "storage_summary", lambda *, account: "Saved.")
    return held


def approve(monkeypatch, scope="chatgpt.tokens.use.direct"):
    """Stand in for the browser and OpenAI, returning the addresses that were opened."""
    from pydantic_ai_pax.ui import browser

    opened = []

    async def exchange(self):
        return OpenAIChatGPTCredentials(
            client_id="client", access_token="secret-a", refresh_token="secret-r", scope=scope
        )

    monkeypatch.setattr(browser, "open_browser", lambda url: opened.append(url) or True)
    monkeypatch.setattr(OpenAIChatGPTOAuthFlow, "exchange_code_from_callback", exchange)
    return opened


def test_signing_in_chooses_gpt_and_keeps_tokens_out_of_sight(monkeypatch, capsys, store):
    code, text = trade(monkeypatch, capsys, "model", chatgpt.MODEL)
    assert code == 2 and "trade login" in text
    opened = approve(monkeypatch)
    code, text = trade(monkeypatch, capsys, "login")
    assert code == 0 and "using your ChatGPT plan" in text and chatgpt.USAGE in text
    assert "agent_name_hint=Tarness" in opened[0] and "secret" not in text
    assert cli.saved_model(cli.settings_store()) == "chatgpt:gpt-6.2-sol"
    model = cli.load_model(chatgpt.MODEL)
    assert model.model_name == "gpt-6.2-sol" and str(model.base_url).startswith("https://api.openai.com/v1")
    # Signing in again reuses this installation's registration.
    trade(monkeypatch, capsys, "login")
    assert "client_id=client" in opened[1]
    trade(monkeypatch, capsys, "logout")
    assert not store


def test_declining_plan_use_is_explained_and_asked_again(monkeypatch, capsys, store):
    opened = approve(monkeypatch, scope="openid")
    code, text = trade(monkeypatch, capsys, "login")
    assert code == 2 and "didn't allow use of your ChatGPT plan" in text
    trade(monkeypatch, capsys, "login")
    assert "prompt=consent" in opened[1] and "prompt=consent" not in opened[0]


def test_a_late_refresh_does_not_undo_signing_out(run, store):
    late = OpenAIChatGPTCredentials(client_id="c", access_token="a", refresh_token="r")
    with pytest.raises(UserError, match="trade login"):
        run(chatgpt.Store().save(late))
    assert not store


def test_the_chat_offers_the_model_and_sign_in():
    from types import SimpleNamespace

    from trading_harness.plugin import Research

    host = SimpleNamespace(console=Console(file=io.StringIO()), setting=lambda key: chatgpt.MODEL)
    fake = SimpleNamespace(host=host)
    assert Research.get_model_providers(fake)[0].names == (chatgpt.MODEL,)
    assert Research.get_logins(fake)[0].name == "chatgpt"
    assert Research._plan_in_use(fake).url == chatgpt.USAGE
    host.setting = lambda key: "claude-agent:claude-sonnet-5-6"
    assert Research._plan_in_use(fake) == ""


def test_the_menu_puts_research_first_with_an_icon_for_each():
    from pydantic_ai_pax.commands import Commands
    from pydantic_ai_pax.ui.prompt.live_prompt import LivePrompt
    from termflow.tui.completion import Completion

    menu.install()
    menu.install()
    assert (
        LivePrompt._composer_rows.__module__
        == Commands._name_completions.__module__
        == "trading_harness.menu"
    )
    names = ("reports", "watchlist", "new", "resume", "somethingelse", "exit", "help")
    items = [Completion(n, display="/" + n, display_meta=f"About   {n}") for n in names]
    shown = [menu.plain(row) for row in menu.rows(items, 0, 6, 1, 60)]
    assert shown[0].startswith("  ≡  /reports") and shown[1].startswith("▌ ▲  /watchlist")
    assert shown[1].endswith("2/7") and all(len(row) <= 60 for row in shown)
    assert len({row.index("About") for row in shown}) == 1
    assert all(len(menu.plain(row)) <= 20 for row in menu.rows(items, 0, 6, 0, 20))

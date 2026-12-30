"""GPT models on the user's own ChatGPT plan, through OpenAI's Sign in with ChatGPT.

This is the flow OpenAI documents for open-source, locally run apps:
https://developers.openai.com/siwc/token-sharing-open-source
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable

from pydantic import TypeAdapter
from pydantic_ai.exceptions import UserError
from pydantic_ai.providers.openai_chatgpt import (
    OpenAIChatGPTCredentials,
    OpenAIChatGPTCredentialSource,
    OpenAIChatGPTOAuthFlow,
    OpenAIChatGPTProvider,
)

from .config import home

PREFIX = "chatgpt"
MODEL = "chatgpt:gpt-6.2-sol"
USAGE = "https://chatgpt.com/settings/usage"
ACCOUNT = "trade-chatgpt"
SIGNED_OUT = "Sign in to ChatGPT first: run `trade login`, or /login chatgpt in the chat."
TIMEOUT = 300

_credentials = TypeAdapter(OpenAIChatGPTCredentials)


class Store(OpenAIChatGPTCredentialSource):
    """Keeps the sign-in in Pax's encrypted store, whose key is in the operating system's keyring."""

    async def load(self) -> OpenAIChatGPTCredentials:
        found = await asyncio.to_thread(saved)
        if found is None:
            raise UserError(SIGNED_OUT)
        return found

    async def save(self, credentials: OpenAIChatGPTCredentials) -> None:
        from pydantic_ai_pax.config.credential_store import replace_credentials

        value = _credentials.dump_json(credentials).decode()
        # Only over a sign-in that still exists, so a late refresh can't undo signing out.
        if not await asyncio.to_thread(replace_credentials, value=value, account=ACCOUNT):
            raise UserError(SIGNED_OUT)


def saved() -> OpenAIChatGPTCredentials | None:
    from pydantic_ai_pax.config.credential_store import load_credentials

    value = load_credentials(account=ACCOUNT)
    return _credentials.validate_json(value) if value else None


def host_id() -> str:
    """The random ID OpenAI asks each installation to keep. It identifies nobody."""
    path = home() / "host-id"
    if not path.exists():
        path.write_text(uuid.uuid4().urn, encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


async def sign_in(say: Callable[[str], object] = print) -> str:
    from pydantic_ai_pax.config.credential_store import save_credentials, storage_summary
    from pydantic_ai_pax.ui.browser import open_browser

    before = await asyncio.to_thread(saved)
    flow = OpenAIChatGPTOAuthFlow(
        app_name="Pi Trading Harness",
        host_id=host_id(),
        client_id=before.client_id if before else None,
        id_token_hint=before.id_token if before else None,
    )
    declined = before is not None and not before.plan_usage_granted
    url = flow.authorization_url(extra_params={"prompt": "consent"} if declined else None)
    say("Continue with ChatGPT in your browser. Waiting up to five minutes.")
    waiting = asyncio.create_task(flow.exchange_code_from_callback())
    try:
        # The address identifies the account when signing in again, so it is shown only if it is needed.
        if not await asyncio.to_thread(open_browser, url):
            say(f"Open this address on this computer:\n{url}")
        credentials = await asyncio.wait_for(waiting, TIMEOUT)
    except TimeoutError:
        raise UserError("The ChatGPT sign-in timed out. Try again.") from None
    except OSError as exc:
        raise UserError(f"The ChatGPT sign-in needs port 1455 on this computer ({exc}).") from exc
    finally:
        waiting.cancel()
    await asyncio.to_thread(
        save_credentials, value=_credentials.dump_json(credentials).decode(), account=ACCOUNT
    )
    if not credentials.plan_usage_granted:
        raise UserError(
            "You're signed in, but didn't allow use of your ChatGPT plan. Sign in again to allow it."
        )
    stored = await asyncio.to_thread(storage_summary, account=ACCOUNT)
    return f"You're using your ChatGPT plan. Manage usage: {USAGE}\n{stored}"


def sign_out() -> str:
    from pydantic_ai_pax.config.credential_store import delete_credentials

    delete_credentials(account=ACCOUNT)
    return "Signed out here. To disconnect the app completely: ChatGPT Settings > Security and login."


def model(name: str):
    """Build a model by its name without the prefix."""
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai_pax.config.credential_store import has_credentials

    if not has_credentials(account=ACCOUNT):
        raise UserError(SIGNED_OUT)
    return OpenAIResponsesModel(name, provider=OpenAIChatGPTProvider(credential_source=Store()))

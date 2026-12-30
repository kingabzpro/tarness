"""Research preferences and watchlists, kept in Harness memory on this computer."""

from __future__ import annotations

import re

from pydantic_ai_harness import Memory
from pydantic_ai_harness.memory import SqliteMemoryStore

from .config import home

SCOPE = "main"
WATCHLISTS = "watchlists.md"
GUIDANCE = f"""\
You have a small notebook that lasts across conversations.
- Save lasting research preferences the user states (usual holding period, sectors, what to focus on) in MEMORY.md.
- Save a watchlist only when asked, in {WATCHLISTS}, one line each: `- name: AAPL, MSFT`.
- Never save figures, signals, conclusions, portfolio holdings, personal details or credentials. Reports are saved separately.
- Tell the user in a few words when you save something."""


def store() -> SqliteMemoryStore:
    # SQLite rather than the file store, which needs `mv` and so does not work on Windows.
    return SqliteMemoryStore(database=home() / "memory.db")


def capability() -> Memory:
    # A new store for each run, so clearing memory takes effect in an open chat.
    return Memory(store_resolver=lambda _ctx: store(), agent_name=SCOPE, guidance=GUIDANCE, max_tokens=1200)


async def files() -> dict[str, str]:
    notes, found = store(), {}
    for path in await notes.list_paths(f"{SCOPE}/", limit=200):
        if (item := await notes.read(path, max_chars=65_536)) and item.content.strip():
            found[path.removeprefix(f"{SCOPE}/")] = item.content
    return found


def clear() -> bool:
    """Delete the notebook file itself, so nothing lingers in its history."""
    existed = False
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = home() / f"memory.db{suffix}"
        existed |= path.exists()
        path.unlink(missing_ok=True)
    return existed


async def watchlists() -> dict[str, list[str]]:
    text = (await files()).get(WATCHLISTS, "")
    lines = re.findall(r"^[-*]\s*([^:\n]+):\s*(.+)$", text, re.M)
    return {
        name.strip().lower(): re.findall(r"[A-Z]{1,5}(?:\.[A-Z])?", tickers.upper())
        for name, tickers in lines
    }


async def save_watchlist(name: str, tickers: list[str]) -> None:
    """Add or replace one watchlist. An empty list removes it."""
    lists = await watchlists()
    lists.pop(name.lower(), None)
    if tickers:
        lists[name.lower()] = tickers
    notes, path = store(), f"{SCOPE}/{WATCHLISTS}"
    old = await notes.read(path, max_chars=65_536)
    body = "".join(f"- {n}: {', '.join(t)}\n" for n, t in sorted(lists.items()))
    await notes.write(path, body, expected_version=old.version if old else None)

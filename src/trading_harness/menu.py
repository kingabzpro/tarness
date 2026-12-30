"""The list that opens on `/`: research commands first, in columns, each with a one-colour icon."""

from __future__ import annotations

import re
from typing import Any

FIRST = ("reports", "watchlist", "memory", "resume", "new", "model", "login", "forget", "help", "exit")
"""What people researching stocks use most. Pax's other commands follow."""

# Plain symbols, not emoji: they take the row's colour, are one column wide, and are in Consolas and Cascadia Mono.
ICONS = {
    "accounts": "@", "clear": "□", "compact": "↕", "config": "¤", "context": "○", "copy": "»", "cost": "$",
    "diffs": "±", "effort": "∆", "exit": "×", "fast": "►", "forget": "◌", "fork": "÷", "forks": "÷",
    "help": "?", "input": "→", "keys": "†", "login": "●", "mcp": "↔", "memory": "◊", "model": "■", "name": "¶",
    "new": "+", "plugins": "∩", "reload": "∞", "rename": "¶", "reports": "≡", "resume": "◄", "set": "¤",
    "settings": "¤", "skill": "√", "spinner": "~", "status": "○", "system-prompt": "§", "tasks": "√",
    "theme": "◦", "trust": "√", "update": "↑", "usage": "%", "watchlist": "▲",
}  # fmt: skip
OTHER = "·"
HIDDEN = ("commit", "diffs", "model_settings", "monty", "pr", "push", "worktrees")
"""Pax commands for coding, or no longer used. They are left off the list, and still run if typed."""


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def label(item: Any) -> tuple[str, str, str]:
    """An option's icon, name and description. Arguments, such as a ticker, have only a name."""
    name, meta = str(item.display or item.text), str(item.display_meta or "")
    return ICONS.get(name[1:], OTHER) if name.startswith("/") else "›", name, " ".join(meta.split())


def cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"[:width]


def rows(items: list[Any], start: int, limit: int, selected: int, width: int) -> list[str]:
    from pydantic_ai_pax.ui.rendering import theme
    from pydantic_ai_pax.ui.rendering.tool_output import terminal_text

    accent, muted, reset = theme.sgr(theme.ACCENT), theme.sgr(theme.MUTED), "\x1b[0m"
    labels = [tuple(terminal_text(part) for part in label(item)) for item in items]
    column = min(max(len(name) for _, name, _ in labels), 24)
    count = f"{selected + 1}/{len(items)}" if len(items) > limit else ""
    shown = []
    for n in range(start, start + limit):
        icon, name, meta = labels[n]
        picked = n == selected
        head = cut(f"{'▌' if picked else ' '} {icon}  {name:<{column}}", width)
        room = width - len(head) - 2 - (len(count) + 2 if picked and count else 0)
        tail = cut(meta, room) if meta and room > 8 else ""
        line = (
            (accent if picked else reset)
            + head
            + reset
            + (reset if picked else muted)
            + (f"  {tail}" if tail else "")
            + reset
        )
        if picked and count and room > 0:
            line += " " * (room - len(tail) + (2 if tail else 4)) + muted + count + reset
        shown.append(line)
    return shown


def install() -> None:
    """Restyle Pax's menu. If a later Pax draws it differently, its own menu is left as it is."""
    try:
        from pydantic_ai_pax.commands import Commands
        from pydantic_ai_pax.ui.prompt import live_prompt
        from pydantic_ai_pax.ui.rendering.tool_output import terminal_text
        from termflow.tui.layout import truncate
    except ImportError:
        return
    prompt = next((c for c in vars(live_prompt).values() if hasattr(c, "_composer_rows")), None)
    if prompt is None or not hasattr(Commands, "_name_completions") or hasattr(prompt, "_plain_rows"):
        return
    draw, find = prompt._composer_rows, Commands._name_completions

    def styled_rows(self: Any, drawn: list[str], width: int) -> list[str]:
        items, selected = getattr(self, "_completions", []), getattr(self, "_selection", 0)
        for limit in range(min(6, len(items), len(drawn) - 2), 0, -1):
            start = max(0, selected - limit + 1)
            expected = [
                truncate(
                    " ".join(terminal_text(f"{i.display or i.text}  {i.display_meta or ''}").split()), width
                )
                for i in items[start : start + limit]
            ]
            # Replace Pax's rows only where they are exactly the options expected.
            if [plain(row) for row in drawn[-1 - limit : -1]] == [plain(row) for row in expected]:
                drawn[-1 - limit : -1] = rows(items, start, limit, selected, width)
                break
        return drawn

    def safe_rows(self: Any, *, width: int, **rest: Any) -> list[str]:
        drawn = draw(self, width=width, **rest)
        try:
            return styled_rows(self, list(drawn), width)
        except Exception:  # A menu that can't be styled must not end the chat.
            return drawn

    def name_completions(self: Any, prefix: str) -> Any:
        found = [item for item in find(self, prefix) if item.text not in HIDDEN or item.text == prefix]
        if not prefix:
            found.sort(key=lambda item: FIRST.index(item.text) if item.text in FIRST else len(FIRST))
        return iter(found)

    prompt._plain_rows, prompt._composer_rows = draw, safe_rows
    Commands._name_completions = name_completions

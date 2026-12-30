"""The trading look: logo, colours, spinner and signal badges.

Pax has no setting for its logo or default colours, so `install` replaces them when the chat starts. If a later Pax
arranges them differently, that part keeps Pax's own look and the chat still works.
"""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.text import Text

UP, DOWN, FLAT, CALM = "#16C784", "#EA3943", "#F5B301", "#8A9199"
SIGNALS = {"Buy": ("▲", UP), "Hold": ("■", FLAT), "Sell": ("▼", DOWN)}

CANDLES = (
    (3, 4, 5, 5, UP),
    (2, 3, 3, 4, DOWN),
    (1, 2, 3, 4, UP),
    (1, 1, 2, 3, DOWN),
    (0, 0, 2, 2, UP),
)
"""Each candle as rows from the top: high, top of the body, bottom of the body, low, and its colour."""
WORDMARK = (
    "████████╗ █████╗ ██████╗ ███╗   ██╗███████╗███████╗███████╗",
    "╚══██╔══╝██╔══██╗██╔══██╗████╗  ██║██╔════╝██╔════╝██╔════╝",
    "   ██║   ███████║██████╔╝██╔██╗ ██║█████╗  ███████╗███████╗",
    "   ██║   ██╔══██║██╔══██╗██║╚██╗██║██╔══╝  ╚════██║╚════██║",
    "   ██║   ██║  ██║██║  ██║██║ ╚████║███████╗███████║███████║",
    "   ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝╚══════╝╚══════╝╚══════╝",
)
SHADES = ("#7CFFC4", "#4DF0A8", "#2BDD93", "#16C784", "#12A86F", "#0E8A5B")
TAGLINE = "Every signal shows its evidence"
HINTS = "/reports  /watchlist  /memory  /resume  /help  /exit    Esc interrupts"

# Pax's brand colours and ours: accent, thinking and information. Each has a shade for light terminals (with its
# 256-colour number) and a code for 16-colour ones.
COLOURS = {
    "LITHIUM": (UP, ("#005F00", 22), 92),
    "PURPLE": ("#6C9BF5", ("#005FAF", 25), 94),
    "AI_CYAN": ("#4FD1C5", ("#005F5F", 23), 96),
}


def logo(width: int) -> list[Text]:
    """The chart and wordmark, or just the name when the terminal is too narrow."""
    if width < len(CANDLES) * 4 + 1 + len(WORDMARK[0]):
        return [Text("▲ ", style=UP) + Text("TARNESS", style=f"bold {UP}")]
    lines = []
    for row, letters in enumerate(WORDMARK):
        line = Text()
        for high, top, bottom, low, colour in CANDLES:
            shape = "▐█▌ " if top <= row <= bottom else " │  " if high <= row <= low else "    "
            line.append(shape, style=colour)
        lines.append(line.append(" ").append(letters, style=SHADES[row]))
    return lines


def legend() -> Text:
    line = Text()
    for name, (mark, colour) in SIGNALS.items():
        line.append(f"{mark} {name}   ", style=f"bold {colour}")
    return line.append(TAGLINE, style=CALM)


def badge(signal: str | None, verdict: str) -> Text:
    """A signal as a filled label. The symbol and word carry it without the colour."""
    mark, colour = SIGNALS.get(signal or "", ("○", CALM))
    return Text(f" {mark} {verdict.upper()} ", style=f"bold #0B0E11 on {colour}")


def moved(value: str) -> Text:
    """A percentage in green or red, by its sign."""
    return Text(value, style=CALM if value == "—" else DOWN if value.startswith("-") else UP)


def print_welcome(project: Any, console: Console, **_options: Any) -> None:
    """What a new chat and `/clear` show, in place of Pax's banner."""
    from importlib.metadata import version

    from pydantic_ai import _version_check
    from pydantic_ai_pax.ui.rendering import theme, welcome

    console.print()
    with theme.branded():  # Keeps the logo's colours when the user changes the theme.
        for line in logo(console.width):
            console.print(line, no_wrap=True)
        console.print()
        console.print(legend())
    credit = f"Tarness {version('tarness')}, built on Pax {version('pydantic-ai-pax')}. Research, not advice."
    muted = theme.color(theme.MUTED)
    console.print(credit, style=muted, highlight=False)
    if _version_check.announce():  # Pydantic AI's own notice that it will check for new versions.
        console.print(_version_check.ANNOUNCEMENT, style=muted, markup=False, highlight=False)
    console.print(HINTS, style=muted, markup=False, highlight=False)
    welcome._report_project(project, console)
    console.print()


def _recolour() -> None:
    from pydantic_ai_pax.ui.rendering import theme

    tables = (theme._SLOTS, theme._ON_LIGHT, theme._BASIC)
    for name, (new, light, basic) in COLOURS.items():
        old = getattr(theme, name)
        if old == new:
            continue
        for table, value in zip(tables, (theme._SLOTS[old], light, basic), strict=True):
            # Rebuilt in place, because the order decides which role wins a shared colour.
            items = [(new, value) if key == old else (key, held) for key, held in table.items()]
            table.clear()
            table.update(items)
        for key, held in list(vars(theme).items()):
            if isinstance(held, str) and held.removeprefix("bold ") == old:
                setattr(theme, key, held.replace(old, new))


def install() -> None:
    """Put the look in place. Call before the rest of Pax is imported, because it copies some colours."""
    try:
        _recolour()
    except (ImportError, AttributeError, KeyError):
        pass
    try:
        from pydantic_ai_pax import app
        from pydantic_ai_pax.runtime import session_runtime
        from pydantic_ai_pax.ui.rendering import theme, welcome
    except ImportError:
        return
    needed = (
        (app, "print_welcome"),
        (session_runtime, "print_welcome"),
        (welcome, "_report_project"),
        (theme, "branded"),
    )
    if all(hasattr(module, name) for module, name in needed):
        app.print_welcome = session_runtime.print_welcome = print_welcome

"""Where things live on disk, and which optional providers are switched on."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """Everything this app saves. Kept apart from Pax's own folder, so coding plugins never load here."""
    path = Path(os.environ.get("TRADE_HOME") or Path.home() / ".trading-harness")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def subdir(name: str) -> Path:
    path = home() / name
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def env(name: str) -> str | None:
    return (os.environ.get(name) or "").strip() or None


USER_AGENT = "pi-trading-harness/0.1 (open-source research CLI)"


def sec_user_agent() -> str:
    """The SEC asks automated clients to identify themselves. The user's contact goes to the SEC and nobody else."""
    return env("EDGAR_IDENTITY") or USER_AGENT

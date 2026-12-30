"""Find figures in prose and decide whether the evidence supports them."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .models import Fact

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_SHORT = "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"
_UNIT_WORDS = r"(?:trading\s+|calendar\s+|business\s+)?(?:day|week|month|year|quarter|session|minute|hour)s?"
_IGNORED = re.compile(
    r"https?://\S+"
    r"|\b[A-Z][A-Z.]{0,6}\.[a-z]\w*"  # evidence IDs
    r"|\b\d{4}-\d{2}(?:-\d{2})?\b"
    rf"|\b(?:{MONTHS}|{_SHORT})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[-–]\s*\d{{1,2}})?(?:,?\s+\d{{4}})?\b"
    rf"|\b\d{{1,2}}\s+(?:{MONTHS}|{_SHORT})\b"
    r"|\b(?:FY|Q[1-4]|H[12])\s?'?\d{2,4}\b|\bQ[1-4]\b|\b[1-4]Q\d{0,4}\b"
    r"|(?<![\d$.,])(?:19|20)\d{2}(?![\d%.,]\d|%)\b"
    r"|\b\d+-for-\d+\b|\b(?:10-[KQ]|8-K|20-F|6-K|S-\d)\b|\bItems?\s+\d+\.\d+\b|\bS&P\s+500\b"
    rf"|\b\d+(?:\s*(?:-|–|to)\s*\d+)?[\s-]+{_UNIT_WORDS}\b"
    r"|^\s*\d+[.)]\s",
    re.I | re.M,
)
_NUMBER = re.compile(
    r"(?P<sign>(?<![\w)])[-−+])?\s?(?P<usd>\$)?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<unit>%|percent(?:age points?)?\b|pp\b|points?\b|x\b|×|(?:trillion|billion|million|thousand|tn|bn|[TBMK])\b)?",
    re.I,
)
_SCALE = {"t": 1e12, "tn": 1e12, "trillion": 1e12, "b": 1e9, "bn": 1e9, "billion": 1e9, "m": 1e6, "million": 1e6,
          "k": 1e3, "thousand": 1e3}  # fmt: skip
_UP = re.compile(
    r"\b(rose|risen|grew|grown|gained|increased|climbed|jumped|up|higher|expanded)\b[^.;,]{0,25}$", re.I
)
_DOWN = re.compile(
    r"\b(fell|fallen|declined|dropped|lost|decreased|shrank|slid|down|contracted)\b[^.;,]{0,25}$", re.I
)
_LEVEL = re.compile(r"\b(from|to|at|near|of)\s*$", re.I)
"""In "fell from 48% to 44%" both figures are levels. Only "fell 4%" is itself a fall."""


@dataclass(frozen=True)
class Figure:
    text: str
    value: float
    tolerance: float
    kind: str
    """`$`, `%`, `x`, or `any` for a bare number."""
    direction: int = 0
    """1 or -1 when the wording or sign says which way it moved."""

    def matches(self, value: float, kind: str = "any") -> bool:
        if kind != "any" and self.kind != "any" and kind != self.kind:
            return False
        if kind == "%" and self.direction and value and (value > 0) != (self.direction > 0):
            return False
        return abs(abs(self.value) - abs(value)) <= self.tolerance


def find(text: str) -> list[Figure]:
    """Figures that make a factual statement. Dates, durations and small counts are left out."""
    clean = _IGNORED.sub(lambda m: " " * len(m.group()), text)
    found = []
    for match in _NUMBER.finditer(clean):
        raw, unit = match["num"].replace(",", ""), (match["unit"] or "").lower()
        if match.start("num") and clean[match.start("num") - 1].isalnum():
            continue
        scale = _SCALE.get(unit, 1.0)
        value = float(raw) * scale
        kind = (
            "$" if match["usd"] else "%" if unit[:1] in ("%", "p") else "x" if unit in ("x", "×") else "any"
        )
        decimals = len(raw.partition(".")[2])
        if kind == "any" and scale == 1 and not decimals and value <= 20:
            continue
        before = clean[: match.start()]
        direction = -1 if match["sign"] in ("-", "−") else 1 if match["sign"] == "+" else 0
        if not direction and not _LEVEL.search(before):
            direction = 1 if _UP.search(before) else -1 if _DOWN.search(before) else 0
        found.append(Figure(match.group().strip(), value, 0.5005 * 10**-decimals * scale, kind, direction))
    return found


KINDS = {"USD": "$", "%": "%", "x": "x"}


def supported(figure: Figure, facts: Iterable[Fact], loose: Iterable[Figure] = ()) -> bool:
    """Whether a fact, or a figure quoted elsewhere in the evidence such as a headline, backs this one."""
    return any(figure.matches(f.value, KINDS.get(f.unit, "any")) for f in facts) or any(
        # `other.value` has no sign: a quoted figure carries its direction separately.
        figure.matches(other.value * (other.direction or figure.direction or 1), other.kind)
        for other in loose
    )


def dates(text: str) -> set[str]:
    """ISO forms of the full dates in `text`."""
    names = {name.lower()[:3]: n for n, name in enumerate(MONTHS.split("|"), 1)}
    found = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text))
    for month, day, year in re.findall(
        rf"\b({MONTHS}|{_SHORT})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", text, re.I
    ):
        found.add(f"{year}-{names[month.lower()[:3]]:02d}-{int(day):02d}")
    return found

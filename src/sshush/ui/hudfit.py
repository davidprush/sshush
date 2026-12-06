"""1.1.4 (V3): fit the two status-bar rows to any terminal width.

A row is a list of :class:`Pair` (``" LABEL "`` then ``" value "``) and an ordered list of fallback steps:
``("short", LABEL)`` switches a pair to its short value, ``("drop", LABEL)`` removes it. The full row is tried first,
then each step in turn; at every stage an elastic value may be cut to the room that is left (STATE keeps its tail,
the folder; names keep their head) but never below ``ELASTIC_MIN`` cells. A pair no step drops (HELP) always stays.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.cells import cell_len, set_cell_size

ELLIPSIS = "\u2026"
ELASTIC_MIN = 8  # an elastic value is never cut below this many cells (a later step shortens or drops instead)


@dataclass
class Pair:
    label: str
    value: str
    short: str | None = None
    cut: str = ""  # "tail" keeps the end (paths), "head" keeps the start (names), "" is never cut


def row_width(pairs: list[tuple[str, str]]) -> int:
    return sum(cell_len(label) + cell_len(value) + 4 for label, value in pairs)


def cut(value: str, room: int, how: str) -> str:
    """``value`` in at most ``room`` cells with one ellipsis: its end for ``tail``, its start otherwise."""
    if cell_len(value) <= room:
        return value
    if room <= 1:
        return ELLIPSIS if room == 1 else ""
    if how == "tail":
        keep = value
        while cell_len(keep) > room - 1:
            keep = keep[1:]
        return ELLIPSIS + keep
    return set_cell_size(value, room - 1).rstrip() + ELLIPSIS


def _attempt(live: list[Pair], width: int) -> list[tuple[str, str]] | None:
    row = [(p.label, p.value) for p in live]
    if row_width(row) <= width:
        return row
    for i, p in enumerate(live):
        if not p.cut:
            continue
        others = row_width([r for j, r in enumerate(row) if j != i])
        room = width - others - cell_len(p.label) - 4
        if room >= min(ELASTIC_MIN, cell_len(p.value)):
            row[i] = (p.label, cut(p.value, room, p.cut))
            if row_width(row) <= width:
                return row
    return None


def fit(pairs: list[Pair], width: int, steps: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The (label, value) pairs of one status-bar row that fit ``width`` cells, after as few ``steps`` as needed."""
    live = [Pair(p.label, p.value, p.short, p.cut) for p in pairs]
    got = _attempt(live, width)
    for kind, label in steps:
        if got is not None:
            return got
        found = [p for p in live if p.label == label]
        if not found:
            continue
        if kind == "drop":
            live.remove(found[0])
        elif found[0].short is not None:
            found[0].value = found[0].short
        got = _attempt(live, width)
    return got if got is not None else [(p.label, p.value) for p in live]

"""1.0.1: full colour over ssh (App Design Template 1.0 §6.1-6.2).

``kitty_env``, ``truecolor`` and ``force_truecolor`` follow Dirlume 1.7.3 ``remote.py`` (the shared TUI template)
(MIT, Copyright (c) 2026 Dirlume contributors). ssh forwards ``TERM`` but not ``COLORTERM``, and Rich treats
``xterm-ghostty`` without ``COLORTERM`` as 16/256 colours, so HUDdy's ``#03060b`` would be downgraded. Detection reads
the environment only; the terminal is never queried.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping

TRUECOLOR = ("truecolor", "24bit")
KITTY_TERMS = ("xterm-ghostty", "xterm-kitty")
# Terminals that always render 24-bit colour, by TERM_PROGRAM (set locally; ssh does not forward it).
TRUECOLOR_PROGRAMS = ("ghostty", "iterm.app", "wezterm")
WARNING_SHORT = "Colour: 256 only over ssh. Set COLORTERM=truecolor (SetEnv/AcceptEnv)."


def _get(env: MutableMapping[str, str] | None) -> MutableMapping[str, str]:
    return os.environ if env is None else env


def kitty_env(env: MutableMapping[str, str] | None = None) -> bool:
    """TERM xterm-ghostty / xterm-kitty, TERM_PROGRAM ghostty, or KITTY_WINDOW_ID set."""
    e = _get(env)
    return ((e.get("TERM") or "").strip().lower() in KITTY_TERMS
            or (e.get("TERM_PROGRAM") or "").strip().lower() == "ghostty"
            or bool((e.get("KITTY_WINDOW_ID") or "").strip()))


def truecolor(env: MutableMapping[str, str] | None = None) -> bool:
    """24-bit colour from the environment: COLORTERM truecolor/24bit; TERM naming ``direct`` or ``truecolor``
    (xterm-truecolor, xterm-direct); Ghostty or Kitty (``kitty_env``); TERM_PROGRAM iTerm.app or WezTerm; or
    WEZTERM_PANE set."""
    e = _get(env)
    term = (e.get("TERM") or "").strip().lower()
    program = (e.get("TERM_PROGRAM") or "").strip().lower()
    return ((e.get("COLORTERM") or "").strip().lower() in TRUECOLOR or "direct" in term or "truecolor" in term
            or kitty_env(e) or program in TRUECOLOR_PROGRAMS or bool((e.get("WEZTERM_PANE") or "").strip()))


def force_truecolor(env: MutableMapping[str, str] | None = None) -> bool:
    """Call before the Textual App (and its console) exists. When the environment names a 24-bit terminal but
    ``COLORTERM`` does not say so (it was stripped by ssh), set ``COLORTERM=truecolor`` in this process only.
    Never without a signal and never when ``NO_COLOR`` is set. Returns whether truecolor is in force."""
    e = _get(env)
    if (e.get("NO_COLOR") or "") != "" or not truecolor(e):
        return False
    if (e.get("COLORTERM") or "").strip().lower() not in TRUECOLOR:
        e["COLORTERM"] = "truecolor"
    return True

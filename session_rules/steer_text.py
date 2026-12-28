"""Fork (STEER_PRIORITY_NOTE): the delivery-time priority trailer inside a steer marker envelope.

The trailer is meta-guidance, not the user's words. DISPLAY/ANCHOR consumers strip it here;
``session_rules.turns.steer_marker_text`` stays byte-stable because stored display identities
hash its output.

Split out of ``session_rules/turns.py`` to keep that module inside its FILE_LINES cap; the
function is re-exported as ``session_rules.turns.strip_steer_priority_trailer``.
"""

from __future__ import annotations

from typing import Optional


def strip_steer_priority_trailer(inner: Optional[str]) -> Optional[str]:
    """Strip the STEER_PRIORITY_NOTE trailer from the steered user's words, when present."""
    if not isinstance(inner, str):
        return inner
    try:
        from agent.prompt_builder import STEER_PRIORITY_NOTE
    except Exception:
        STEER_PRIORITY_NOTE = ""
    trailer = STEER_PRIORITY_NOTE or ""
    if trailer and inner.endswith(trailer):
        return inner[: -len(trailer)].rstrip() or None
    return inner

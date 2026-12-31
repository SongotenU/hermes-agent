"""Wire-side reasoning toggles for one request (moved out of chat_completion_helpers).

Two small, agent-shaped helpers:

- :func:`consume_ephemeral_reasoning_off` — the one-shot "answer without thinking"
  continuation flag (moved verbatim; it grew chat_completion_helpers past its FILE_LINES cap).
- :func:`apply_cached_rejection` — seed this session's route verdicts from the durable
  7-day effort-rejection cache (ADR-041 delta), so a new session does not pay the same 400.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def consume_ephemeral_reasoning_off(agent: Any) -> bool:
    """Consume the one-shot "answer without thinking" continuation flag.

    Set by the length-continuation path when a request returned reasoning but NO
    visible content (thinking ate the output cap); continuation turns never replay
    prior reasoning, so thinking ON would re-burn the budget. When True the caller
    overrides the wire reasoning_config with ``{"enabled": False, "effort": "none"}``
    for exactly the next call. Prompt-cache cost is bounded to ONE cold prefix write
    on config-sensitive providers (Anthropic, OpenAI) — far cheaper than four futile
    full-budget continuations.
    """
    consumed = bool(getattr(agent, "_ephemeral_reasoning_off", False))
    if consumed:
        agent._ephemeral_reasoning_off = False
    return consumed


def apply_cached_rejection(agent: Any) -> None:
    """Seed this session's route verdicts from the durable 7-day rejection cache.

    A route that already answered 400 to this effort once must not be asked again by a new
    session (ADR-041 delta). A recorded accepted-level list clamps future effort to those
    levels; a bare rejection omits the reasoning fields. Seeded ONCE per agent: within a
    session the live route verdicts own the decision (a route move re-arms it), so a cache
    re-read must never overwrite a recovery the session just performed. Fail-open: an
    absent/corrupt cache leaves today's behaviour exactly as it was."""
    if getattr(agent, "_reasoning_cache_seeded", False):
        return
    agent._reasoning_cache_seeded = True
    if getattr(agent, "_reasoning_effort_rejected", False) or getattr(agent, "_reasoning_effort_levels", ()):
        return
    try:
        from agent.reasoning_rejection_cache import lookup_rejection
        cached = lookup_rejection(getattr(agent, "provider", ""), getattr(agent, "base_url", ""),
                                  getattr(agent, "model", ""))
    except Exception:
        logger.debug("reasoning rejection cache lookup failed", exc_info=True)
        return
    if not cached:
        return
    levels = tuple(str(level) for level in (cached.get("levels") or ()))
    if levels:
        agent._reasoning_effort_levels = levels
    else:
        agent._reasoning_effort_rejected = True

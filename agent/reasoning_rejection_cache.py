"""Durable 7-day memory of a route rejecting a reasoning effort (ADR-041 delta).

A 400 "unsupported reasoning_effort" is a fact about the route, but Hermes keeps it only for
the session (``agent._reasoning_effort_rejected`` resets on route change). A later session
then pays the same 400 once. This cache persists the rejection per (provider, endpoint,
model) for seven days, fail-open, and the wire builder consults it before sending a level —
a later catalog or discovery answer cannot overrule a recorded rejection inside the window,
matching Mercury's "rejected ⇒ takes none for 7 days" rule.

Fail-open everywhere: a missing/corrupt cache behaves exactly like today (session-only).
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)

#: How long a recorded rejection suppresses the effort. Mercury: 7 days.
CACHE_TTL_SECONDS = 7 * 24 * 3600
#: Bound on entries; oldest are dropped first (a route list churns, memory must not grow).
MAX_ENTRIES = 500

# (signature, entries) memo so the request hot path costs a stat, not a read+parse.
_MEM: Optional[tuple[tuple[int, int], dict[str, dict[str, Any]]]] = None


def _cache_path() -> Path:
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "cache" / "reasoning_rejections.json"


def _key(provider: Any, base_url: Any, model: Any) -> str:
    """Stable identity for a route: provider + normalized endpoint + model."""
    try:
        from hermes_cli.route_identity import normalize_route_base_url
        endpoint = normalize_route_base_url(str(base_url or ""))
    except Exception:
        logger.debug("route base URL normalization failed", exc_info=True)
        endpoint = str(base_url or "").rstrip("/")
    return f"{provider or ''!s}|{endpoint}|{model or ''!s}"


def _fresh(entry: Any, now: Optional[float] = None) -> bool:
    if not isinstance(entry, dict):
        return False
    at = entry.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return False
    age = (now if now is not None else time.time()) - float(at)
    return 0 <= age < CACHE_TTL_SECONDS


def _load() -> dict[str, dict[str, Any]]:
    global _MEM
    path = _cache_path()
    try:
        st = path.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _MEM is not None and _MEM[0] == sig:
        return _MEM[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        entries = {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    except Exception:
        logger.debug("reasoning rejection cache unreadable; treating as empty", exc_info=True)
        entries = {}
    _MEM = (sig, entries)
    return entries


def _save(entries: dict[str, dict[str, Any]]) -> None:
    global _MEM
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    _MEM = None


def _pruned(entries: dict[str, dict[str, Any]], now: float) -> dict[str, dict[str, Any]]:
    fresh = {k: v for k, v in entries.items() if _fresh(v, now)}
    if len(fresh) > MAX_ENTRIES:
        newest = sorted(fresh.items(), key=lambda kv: float(kv[1].get("at") or 0), reverse=True)
        fresh = dict(newest[:MAX_ENTRIES])
    return fresh


def record_rejection(provider: Any, base_url: Any, model: Any,
                     levels: Sequence[str] = ()) -> None:
    """Remember that this route refused the configured effort.

    ``levels`` is the accepted list a rejection named (empty = the route takes no effort at
    all, so the wire builder must omit the reasoning fields). Never raises."""
    try:
        now = time.time()
        entries = _load()
        entries[_key(provider, base_url, model)] = {
            "at": now, "levels": [str(level) for level in levels]}
        entries = _pruned(entries, now)
        _save(entries)
    except Exception:
        logger.debug("could not persist reasoning rejection", exc_info=True)


def lookup_rejection(provider: Any, base_url: Any, model: Any) -> Optional[dict[str, Any]]:
    """Fresh rejection for this route, or None. Never raises."""
    try:
        entry = _load().get(_key(provider, base_url, model))
        return entry if _fresh(entry) else None
    except Exception:
        logger.debug("reasoning rejection lookup failed", exc_info=True)
        return None


def clear_rejection(provider: Any, base_url: Any, model: Any) -> None:
    """Forget one route's rejection (used by tests and explicit operator resets)."""
    try:
        entries = _load()
        if entries.pop(_key(provider, base_url, model), None) is not None:
            _save(entries)
    except Exception:
        logger.debug("could not clear reasoning rejection", exc_info=True)


def remember_rejection(agent: Any, levels: tuple[str, ...]) -> None:
    """Persist this route's effort rejection for later sessions (7-day TTL, fail-open).

    Moved here from ``agent.turn_recovery`` to keep that module under the FILE_LINES cap.
    """
    try:
        record_rejection(
            getattr(agent, "provider", ""), getattr(agent, "base_url", ""),
            getattr(agent, "model", ""), levels,
        )
    except Exception:
        logger.debug("reasoning rejection cache write failed", exc_info=True)

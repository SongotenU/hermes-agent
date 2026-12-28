"""Approval audit + yolo lifecycle extras moved out of :mod:`approval.gate` (file-size ratchet).

These helpers were added by the fork (durable approval audit, /forget-approvals revocation,
delegation subagent approval policy, audited session-yolo toggles). They live in their own
module so ``approval/gate.py`` stays inside its health line cap; every helper reaches back
into ``approval.gate`` lazily INSIDE the call (never at module scope) so the import direction
stays one-way: gate imports this module at load.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from approval import context as approval_context

logger = logging.getLogger("approval.gate")


def _set_session_yolo(session_key: str, enabled: bool, *, audit: bool = True) -> None:
    if not session_key:
        return
    from approval import gate as _gate

    with _gate._lock:
        was_enabled = session_key in _gate._session_yolo
        (_gate._session_yolo.add if enabled else _gate._session_yolo.discard)(session_key)
    _gate._release_permission_mode_dependents(session_key)
    if audit and was_enabled != bool(enabled):
        from hermes_state_approvals import record_mode_event
        record_mode_event(mode="yolo_on" if enabled else "yolo_off", surface="session")


def enable_session_yolo(session_key: str, *, audit: bool = True) -> None:
    """Enable YOLO bypass for a single session key (refused under a managed approvals.max_mode cap).

    ``audit=False`` is for a key MOVE (compression rotation / branch), where the policy does
    not change: the old key's off + the new key's on would read as a spurious revoke."""
    if approval_context.session_yolo_allowed():
        _set_session_yolo(session_key, True, audit=audit)


def disable_session_yolo(session_key: str, *, audit: bool = True) -> None:
    """Disable YOLO bypass for a single session key."""
    _set_session_yolo(session_key, False, audit=audit)


# --- Forget standing approvals (oh-my-pi ``/forget-approvals`` parity) ----------------

def forget_all_approval_grants(session_key: str | None = None) -> dict[str, int]:
    """Revoke BOTH standing-approval tiers for ``session_key`` (default: current).

    Clears this session's grants and every persisted ``always`` pattern — the
    in-memory governing set AND ``command_allowlist`` in config.yaml, which
    ``save_permanent_allowlist`` deliberately only ever ADDS to. An explicit
    user command is the one sanctioned removal path (operator parity: hand-editing
    the list). Returns the number revoked per tier. YOLO is untouched.
    """
    from approval import gate as _gate
    from approval.context import get_current_session_key

    key = session_key or get_current_session_key("default")
    with _gate._lock:
        session_removed = len(_gate._session_approved.pop(key, set()) or set())
        permanent = _gate._permanent_set()
        permanent_removed = len(permanent)
        permanent.clear()
        _gate._permanent_baseline_by_home[_gate._baseline_key()] = set()
    if permanent_removed:
        try:
            from hermes_cli.config import load_config, save_config
            config = load_config()
            if config.get("command_allowlist"):
                config["command_allowlist"] = []
                save_config(config)
        except Exception:  # config layer must not make the revoke fail; traceback for the log
            logger.exception("forget-approvals: could not rewrite command_allowlist")
    return {"session": session_removed, "permanent": permanent_removed}


class _ApprovalAudit:
    """Durable asked/decided pair for one human approval gate (state.db ``approval_events``).

    One fresh ``request_id`` pairs the events; turn/tool-call/session ids come from the
    approval observability context at write time. Best-effort — a failed append never
    blocks or alters the decision (audit is observability; the gate is safety-critical).
    Pending-queue asks (deferred /approve review) are not audited: their decision arrives
    on a later turn with no frame here to pair with. See ``hermes_state_approvals``.
    """

    def __init__(self, *, description: str, pattern_key: str) -> None:
        self.request_id = uuid.uuid4().hex
        self.description = description
        self.pattern_key = pattern_key
        self._asked = False
        self._decided = False

    def asked(self, surface: str) -> None:
        """Record the ask once, at the point a human-facing prompt is about to happen."""
        if self._asked:
            return
        self._asked = True
        self._write(event="asked", surface=surface)

    def decided(self, outcome: str, choice: str = "") -> None:
        """Record the decision once (grants and denials both flow through here)."""
        if self._decided:
            return
        self._decided = True
        self._write(event="decided", outcome=outcome, choice=choice)

    def _write(self, *, event: str, surface: str = "", outcome: str = "", choice: str = "") -> None:
        try:
            from hermes_state_approvals import record_approval_event

            obs = approval_context.get_observability_context()
            record_approval_event(
                session_id=obs["session_id"], request_id=self.request_id, event=event,
                outcome=outcome or None, choice=choice or None, surface=surface,
                pattern_key=self.pattern_key, turn_id=obs["turn_id"],
                tool_call_id=obs["tool_call_id"], detail=self.description,
            )
        except Exception:
            logger.debug("Approval audit write failed (event=%s)", event, exc_info=True)


def _delegation_policy_block(description: str, pattern_key: str, pattern_keys: list[str]) -> Optional[dict]:
    """Settle a delegated child's gate from ``delegation.subagent_approval`` before any prompt.

    Only subagent-originated gates (an approval-origin label is bound) are affected; a session's
    own approvals keep the surface's normal flow. ``deny``/``approve`` never notify the user;
    unset/``inherit`` returns None and the caller proceeds to ``_human_decision``.
    """
    from approval import gate as _gate

    origin = approval_context.get_approval_origin()
    policy = approval_context.subagent_approval_policy() if origin else ""
    if policy == "approve":
        logger.info("Delegation policy auto-approved a subagent command (%s): %s", origin, description)
        return _gate._approved()
    if policy == "deny":
        return _gate._denied(
            "BLOCKED: " + description + " was denied by delegation policy "
            "(delegation.subagent_approval: deny). Find an alternative approach that avoids this action.",
            pattern_key=pattern_key, description=description, outcome="denied",
        )
    return None


def _yolo_active() -> bool:
    """CLI ``--yolo`` (process-scoped, frozen at import) or gateway ``/yolo``
    (session-scoped; a managed ``approvals.max_mode`` cap keeps an armed bypass inert).
    Hardline / deny-rule floors run BEFORE this everywhere."""
    from approval import gate as _gate

    if _gate._YOLO_MODE_FROZEN or (
        _gate.is_current_session_yolo_enabled() and approval_context.session_yolo_allowed()
    ):
        return True
    from gateway.session_finite import unattended_turn
    return unattended_turn()

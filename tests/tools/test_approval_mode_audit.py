"""Audit mode changes in the durable approval ledger (ADR-044/053 delta).

Hermes already stores every human approval as a paired ``asked``/``decided`` row in
``state.db`` (``approval_events``) — richer than Mercury's JSONL. The missing half was the
policy shift itself: ``/approvals`` mode changes and session YOLO toggles were not recorded.
This adds ``mode`` events to the same ledger, best-effort.
"""

from contextlib import contextmanager

import pytest

import approval.gate as approval_module
from approval import context as approval_context


def _rows(session_id):
    from hermes_state_approvals import list_approval_events
    return list_approval_events(session_id)


@contextmanager
def _bound(session_id):
    tokens = approval_context.set_current_observability_context(
        turn_id="turn-1", tool_call_id="call-1", session_id=session_id)
    try:
        yield
    finally:
        approval_context.reset_current_observability_context(tokens)


class TestRecordModeEvent:
    def test_writes_mode_row(self):
        from hermes_state_approvals import record_mode_event

        assert record_mode_event(mode="off", previous="manual", surface="test",
                                 session_id="sess-mode-direct") is True
        rows = [r for r in _rows("sess-mode-direct") if r["event"] == "mode"]
        assert len(rows) == 1
        assert rows[0]["outcome"] == "off"
        assert rows[0]["choice"] == "manual"
        assert rows[0]["detail"] == "manual->off"


class TestSessionYoloAudit:
    def test_toggle_writes_one_row_per_change(self, monkeypatch):
        monkeypatch.setattr(approval_module, "_release_permission_mode_dependents", lambda key: None)
        approval_module.clear_session("yolo-audit")
        try:
            with _bound("sess-yolo"):
                approval_module._set_session_yolo("yolo-audit", True)
                approval_module._set_session_yolo("yolo-audit", True)  # idempotent: no second row
                approval_module._set_session_yolo("yolo-audit", False)

            rows = [r for r in _rows("sess-yolo") if r["event"] == "mode"]
            assert [r["outcome"] for r in rows] == ["yolo_on", "yolo_off"]
            assert all(r["surface"] == "session" for r in rows)
        finally:
            approval_module.clear_session("yolo-audit")


class TestApprovalsCommandAudit:
    def test_mode_change_is_audited(self, monkeypatch):
        from hermes_cli import approval_mode

        modes = iter(["manual", "off"])
        monkeypatch.setattr(approval_mode, "_effective_mode", lambda: next(modes))
        monkeypatch.setattr("hermes_cli.config.set_config_value", lambda *a, **k: None)

        with _bound("sess-approvals"):
            result = approval_mode.run_approval_mode_command("off")
        assert result.ok is True and result.changed is True

        rows = [r for r in _rows("sess-approvals") if r["event"] == "mode"]
        assert len(rows) == 1
        assert rows[0]["outcome"] == "off"
        assert rows[0]["detail"] == "manual->off"

    def test_unchanged_mode_is_not_audited(self, monkeypatch):
        from hermes_cli import approval_mode

        monkeypatch.setattr(approval_mode, "_effective_mode", lambda: "manual")
        monkeypatch.setattr("hermes_cli.config.set_config_value", lambda *a, **k: None)

        with _bound("sess-approvals-nochange"):
            result = approval_mode.run_approval_mode_command("manual")
        assert result.changed is False
        assert [r for r in _rows("sess-approvals-nochange") if r["event"] == "mode"] == []

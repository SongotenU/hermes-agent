"""Durable 7-day reasoning-effort rejection memory (ADR-041 delta).

A 400 "unsupported reasoning_effort" was remembered only per session; a new session paid
the same 400 once. The cache persists it per (provider, endpoint, model) for 7 days and the
wire builder consults it before sending a level.
"""

import json

import pytest

from agent.reasoning_rejection_cache import (
    _cache_path,
    clear_rejection,
    lookup_rejection,
    record_rejection,
)


class FakeAgent:
    provider = "openrouter"
    base_url = "https://relay.example.com/v1/"
    model = "thinker-9"

    def __init__(self):
        self.reasoning_config = {"enabled": True, "effort": "max"}
        self._reasoning_effort_rejected = False
        self._reasoning_effort_levels = ()
        self._reasoning_disable_rejected = False
        self._reasoning_floor_required = False
        self._wire_reasoning_config = None
        self._ephemeral_reasoning_off = False
        self.log_prefix = ""
        self._printed = []

    def _vprint(self, *args, **kwargs):
        self._printed.append(args[0] if args else "")


class TestCache:
    def test_record_and_lookup(self):
        record_rejection("openrouter", "https://relay.example.com/v1", "thinker-9",
                         ("low", "medium", "high"))
        entry = lookup_rejection("openrouter", "https://relay.example.com/v1/", "thinker-9")
        assert entry is not None
        assert entry["levels"] == ["low", "medium", "high"]

    def test_route_identity_normalization(self):
        record_rejection("p", "https://Relay.Example.com/v1/", "m")
        assert lookup_rejection("p", "https://relay.example.com/v1", "m") is not None
        assert lookup_rejection("p", "https://other.example.com/v1", "m") is None
        assert lookup_rejection("q", "https://relay.example.com/v1", "m") is None
        assert lookup_rejection("p", "https://relay.example.com/v1", "other") is None

    def test_expired_entry_ignored(self, monkeypatch):
        import agent.reasoning_rejection_cache as cache
        record_rejection("p", "https://x/v1", "m", ())
        monkeypatch.setattr(cache, "CACHE_TTL_SECONDS", 0)
        assert lookup_rejection("p", "https://x/v1", "m") is None

    def test_corrupt_file_is_empty_and_writes_recover(self):
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        assert lookup_rejection("p", "https://x/v1", "m") is None
        record_rejection("p", "https://x/v1", "m", ("low",))
        entry = lookup_rejection("p", "https://x/v1", "m")
        assert entry is not None
        assert entry["levels"] == ["low"]

    def test_clear(self):
        record_rejection("p", "https://x/v1", "m")
        clear_rejection("p", "https://x/v1", "m")
        assert lookup_rejection("p", "https://x/v1", "m") is None

    def test_entry_is_bounded(self, monkeypatch):
        import agent.reasoning_rejection_cache as cache
        monkeypatch.setattr(cache, "MAX_ENTRIES", 3)
        for i in range(5):
            record_rejection("p", f"https://x{i}/v1", "m")
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
        assert len(data) <= 3


class TestWireBuilder:
    def test_cached_bare_rejection_omits_reasoning(self):
        from agent.chat_completion_helpers import _reasoning_config_for_wire

        record_rejection(FakeAgent.provider, FakeAgent.base_url, FakeAgent.model, ())
        agent = FakeAgent()
        assert _reasoning_config_for_wire(agent) is None
        assert agent._reasoning_effort_rejected is True

    def test_cached_levels_clamp_effort(self):
        from agent.chat_completion_helpers import _reasoning_config_for_wire

        record_rejection(FakeAgent.provider, FakeAgent.base_url, FakeAgent.model,
                         ("low", "medium", "high"))
        agent = FakeAgent()
        cfg = _reasoning_config_for_wire(agent)
        assert isinstance(cfg, dict)
        assert cfg["effort"] == "high"  # nearest weaker than "max"

    def test_no_cache_changes_nothing(self):
        from agent.chat_completion_helpers import _reasoning_config_for_wire

        agent = FakeAgent()
        assert _reasoning_config_for_wire(agent) == {"enabled": True, "effort": "max"}


class TestRecoveryRecords:
    def test_listed_levels_are_persisted(self, monkeypatch):
        import agent.reasoning_effort as re_mod
        from agent.turn_recovery import _recover_rejected_effort

        monkeypatch.setattr(re_mod, "chat_endpoint_efforts", lambda model, base_url: ("low", "medium", "high"))
        agent = FakeAgent()
        _recover_rejected_effort(
            agent, "reasoning_effort 'max' is not supported by the chat template, "
                   "supported levels: low, medium, high",
            {"enabled": True, "effort": "max"})
        entry = lookup_rejection(agent.provider, agent.base_url, agent.model)
        assert entry is not None
        assert entry["levels"] == ["low", "medium", "high"]

    def test_bare_rejection_persists_empty_levels(self, monkeypatch):
        import agent.reasoning_effort as re_mod
        from agent.turn_recovery import _recover_rejected_effort

        monkeypatch.setattr(re_mod, "chat_endpoint_efforts", lambda model, base_url: ("low", "medium", "high"))
        agent = FakeAgent()
        _recover_rejected_effort(agent, "unsupported reasoning_effort", {"enabled": True, "effort": "max"})
        entry = lookup_rejection(agent.provider, agent.base_url, agent.model)
        assert entry is not None
        assert entry["levels"] == []
        assert agent._reasoning_effort_rejected is True

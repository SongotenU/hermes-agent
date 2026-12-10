"""Verified-proof line + "unverified" label for agent-made skills (ADR-027 port).

Hermes already records agent provenance (``created_by: agent``) and usage counts. The delta
ported here: ``skill_manage(action='create', verified=...)`` stores the creator's proof line,
and the system-prompt skill index labels an agent-made skill that has neither proof nor a
recorded reuse as unverified. The label clears on the first use or when a proof line exists.
"""

import json
from unittest.mock import patch

import pytest

from agent.prompt_builder import _apply_unverified_labels, _unverified_agent_skill_names
from tools.skill_usage import (
    _empty_record,
    is_unverified_agent_skill,
    load_usage,
    record_created,
)


class TestIsUnverifiedAgentSkill:
    def test_agent_made_unused_unverified(self):
        record = {**_empty_record(), "created_by": "agent", "use_count": 0}
        assert is_unverified_agent_skill(record) is True

    def test_agent_made_with_proof_is_verified(self):
        record = {**_empty_record(), "created_by": "agent", "verified": "ran the pipeline end-to-end"}
        assert is_unverified_agent_skill(record) is False

    def test_agent_made_after_use_is_verified(self):
        record = {**_empty_record(), "created_by": "agent", "use_count": 1}
        assert is_unverified_agent_skill(record) is False

    def test_foreground_created_never_labelled(self):
        record = {**_empty_record(), "created_by": "learn", "use_count": 0}
        assert is_unverified_agent_skill(record) is False
        assert is_unverified_agent_skill(None) is False


class TestRecordCreatedVerified:
    def test_stores_proof_and_timestamp(self):
        record_created("proof-skill", agent_created=True, verified="  pytest tests/cron passed  ")
        rec = load_usage()["proof-skill"]
        assert rec["verified"] == "pytest tests/cron passed"
        assert rec["verified_at"]

    def test_no_proof_stays_none(self):
        record_created("bare-skill", agent_created=True)
        rec = load_usage()["bare-skill"]
        assert rec["verified"] is None
        assert rec["verified_at"] is None

    def test_proof_is_capped(self):
        record_created("long-proof", agent_created=True, verified="x" * 300)
        assert len(load_usage()["long-proof"]["verified"]) == 200


class TestIndexLabel:
    def test_label_applied_and_cleared(self):
        record_created("self-made-one", agent_created=True)
        unverified = _unverified_agent_skill_names()
        assert "self-made-one" in unverified

        categories = {"coding": [("self-made-one", "Use when x. Do y."),
                                 ("user-skill", "Use when z.")]}
        _apply_unverified_labels(categories, unverified)
        rows = dict(categories["coding"])
        assert rows["self-made-one"].endswith("[unverified — agent-made, not yet used again]")
        assert rows["user-skill"] == "Use when z."

    def test_empty_desc_gets_bare_marker(self):
        categories = {"coding": [("unnamed", "")]}
        _apply_unverified_labels(categories, {"unnamed"})
        assert categories["coding"][0][1].startswith("[unverified")

    def test_label_gone_after_use(self):
        from tools.skill_usage import bump_use

        record_created("used-skill", agent_created=True)
        bump_use("used-skill")
        assert "used-skill" not in _unverified_agent_skill_names()


class TestSkillManageVerified:
    @pytest.fixture()
    def skill_dir(self, tmp_path):
        with patch("tools.skills_tool.SKILLS_DIR", tmp_path), \
             patch("agent.skill_utils.get_all_skills_dirs", return_value=[tmp_path]):
            yield tmp_path

    CONTENT = """\
---
name: verified-skill
description: A skill created with a proof line.
---

# Verified

Step 1.
"""

    def test_create_persists_verified_proof(self, skill_dir):
        from tools.skill_manager_tool import skill_manage

        raw = skill_manage(action="create", name="verified-skill", content=self.CONTENT,
                           verified="ran the end-to-end path")
        result = json.loads(raw)
        assert result["success"] is True
        assert result["verified"] == "ran the end-to-end path"
        assert load_usage()["verified-skill"]["verified"] == "ran the end-to-end path"

    def test_create_without_proof_still_works(self, skill_dir):
        from tools.skill_manager_tool import skill_manage

        raw = skill_manage(action="create", name="plain-skill", content=self.CONTENT)
        assert json.loads(raw)["success"] is True
        assert load_usage()["plain-skill"]["verified"] is None

    def test_overlong_proof_rejected_before_write(self, skill_dir):
        from tools.skill_manager_tool import skill_manage

        raw = skill_manage(action="create", name="too-long", content=self.CONTENT,
                           verified="y" * 201)
        result = json.loads(raw)
        assert result["success"] is False
        assert "200" in result["error"]
        assert not (skill_dir / "too-long").exists()

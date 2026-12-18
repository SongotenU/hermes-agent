"""Auto-disable a recurring cron job after N consecutive failed runs.

ADR-032 (Mercury) port: a job that keeps failing is paused — *loudly*: the
failure message that crosses the threshold gains a notice saying the job was
paused and how to resume it. Hermes already nudges at
``cron.failure_nudge_threshold``; this adds the opt-in action. Default is 0
(off), so an unconfigured profile keeps today's behaviour exactly.

Transient causes with their own recovery ladders (model unreachable, storage
busy, provider quota hold) never trip the auto-disable: pausing a healthy job
during a provider outage is worse than the wasted retries.
"""

import pytest

from cron.jobs import create_job, get_job, mark_job_run, resume_job



def _record(job_id: str) -> dict:
    record = get_job(job_id)
    assert record is not None
    return record


@pytest.fixture()
def tmp_cron_dir(tmp_path, monkeypatch):
    """Redirect cron storage to a temp directory."""
    monkeypatch.setattr("cron.jobs.CRON_DIR", tmp_path / "cron")
    monkeypatch.setattr("cron.jobs.JOBS_FILE", tmp_path / "cron" / "jobs.json")
    monkeypatch.setattr("cron.jobs.OUTPUT_DIR", tmp_path / "cron" / "output")
    return tmp_path


@pytest.fixture()
def threshold(monkeypatch):
    """Set the auto-disable threshold without touching real config."""
    def _set(value: int):
        monkeypatch.setattr("cron.jobs._auto_disable_after_failures", lambda: value)
    return _set


class TestAutoDisable:
    def test_threshold_pauses_recurring_job(self, tmp_cron_dir, threshold):
        threshold(3)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        for i in range(3):
            assert mark_job_run(job["id"], success=False, error=f"boom {i}") is True

        record = _record(job["id"])
        assert record["enabled"] is False
        assert record["state"] == "paused"
        assert record["paused_reason"] and "3 consecutive" in record["paused_reason"]
        assert record["auto_disabled"]["failures"] == 3
        assert record["failure_streak"] == 3

    def test_below_threshold_stays_scheduled(self, tmp_cron_dir, threshold):
        threshold(3)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="one")
        mark_job_run(job["id"], success=False, error="two")

        record = _record(job["id"])
        assert record["enabled"] is True
        assert record["state"] != "paused"
        assert record.get("auto_disabled") is None

    def test_default_off_never_pauses(self, tmp_cron_dir):
        """No threshold configured (default 0): five failures change nothing."""
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        for i in range(5):
            mark_job_run(job["id"], success=False, error=f"boom {i}")

        record = _record(job["id"])
        assert record["enabled"] is True
        assert record["state"] != "paused"

    def test_success_resets_streak_before_threshold(self, tmp_cron_dir, threshold):
        threshold(3)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="one")
        mark_job_run(job["id"], success=False, error="two")
        mark_job_run(job["id"], success=True)
        mark_job_run(job["id"], success=False, error="three")
        mark_job_run(job["id"], success=False, error="four")

        record = _record(job["id"])
        assert record["enabled"] is True
        assert record.get("auto_disabled") is None

    def test_transient_model_unreachable_does_not_trip(self, tmp_cron_dir, threshold):
        threshold(2)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="DNS failure", model_unreachable=True)
        mark_job_run(job["id"], success=False, error="DNS failure", model_unreachable=True)

        record = _record(job["id"])
        assert record["enabled"] is True
        assert record.get("auto_disabled") is None

    def test_quota_hold_does_not_trip(self, tmp_cron_dir, threshold):
        threshold(1)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="429", quota_hold_seconds=600)

        record = _record(job["id"])
        assert record["enabled"] is True
        assert record.get("auto_disabled") is None

    def test_resume_clears_auto_disabled_marker(self, tmp_cron_dir, threshold):
        threshold(1)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="boom")

        resumed = resume_job(job["id"])
        assert resumed is not None
        assert resumed["enabled"] is True
        assert resumed.get("auto_disabled") is None

    def test_notice_names_the_pause_and_resume_command(self, tmp_cron_dir, threshold):
        from cron.scheduler import _auto_disable_notice

        threshold(2)
        job = create_job(prompt="Watch the fleet", schedule="every 1h")
        mark_job_run(job["id"], success=False, error="one")
        assert _auto_disable_notice(_record(job["id"])) == ""

        mark_job_run(job["id"], success=False, error="two")
        notice = _auto_disable_notice(_record(job["id"]))
        assert "paused automatically" in notice
        assert "2 consecutive" in notice
        assert "hermes cron resume " in notice

        # A resumed job carries no auto-disable marker, so the notice is gone.
        resumed = resume_job(job["id"])
        assert resumed is not None
        assert _auto_disable_notice(_record(job["id"])) == ""

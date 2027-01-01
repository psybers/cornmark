"""Reference Compose worker isolation regression tests (ADR 0148)."""

from pathlib import Path
from typing import Any, cast

import yaml


def _compose() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    return cast(dict[str, Any], yaml.safe_load(path.read_text()))


def _queues(service: str) -> set[str]:
    command = cast(list[str], _compose()["services"][service]["command"])
    return set(command[command.index("-Q") + 1].split(","))


def test_job_trigger_workers_are_process_isolated_from_late_acked_workers() -> None:
    """Long acknowledged job triggers must not share a worker process with
    ordinary tasks whose broker recovery still depends on late acks."""
    assert _queues("worker") == {"celery"}
    assert _queues("extract-worker") == {"extract"}
    assert _queues("job-worker") == {"sync"}
    assert _queues("heavy-worker") == {"heavy"}
    assert _queues("runner-worker") == {"runner"}

    ordinary = _queues("worker") | _queues("extract-worker")
    job_only = _queues("job-worker") | _queues("heavy-worker") | _queues("runner-worker")
    assert ordinary.isdisjoint(job_only)


def test_grouping_parallelism_setting_is_passed_to_backend_services() -> None:
    """The operator tuning knob must reach the heavy worker container."""
    env = cast(dict[str, Any], _compose()["x-backend-env"])
    assert "CORNMARK_GROUPING_ITEM_PARALLELISM" in env

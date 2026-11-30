"""Testing-related doit tasks."""

import os
from typing import Any

from doit.tools import title_with_actions


def _positive_int(value: object) -> int | None:
    """Return ``value`` when it is an int above zero, else ``None``."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def usable_cpu_count() -> int:
    """Return the number of CPUs this process may use, at least 1.

    Prefers ``os.process_cpu_count()`` (3.13+), then the scheduler affinity, then
    ``os.cpu_count()``. pytest-xdist's ``-n auto`` prefers the host's physical core
    count over the affinity, so overlapping runs oversubscribe (#1343).
    """
    process_cpu_count = getattr(os, "process_cpu_count", None)
    if process_cpu_count is not None:
        found: int | None = _positive_int(process_cpu_count())
        if found is not None:
            return found
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        found = _positive_int(len(affinity(0)))
        if found is not None:
            return found
    found = _positive_int(os.cpu_count())
    return found if found is not None else 1


def _xdist_workers_arg() -> str:
    """Return the ``-n`` value: ``auto`` when the xdist env override is set, else a count."""
    if os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return "auto"
    return str(usable_cpu_count())


def task_test() -> dict[str, Any]:
    """Run pytest with parallel execution and terse failure output.

    ``-q -rfE --tb=short`` keeps the short tracebacks and the failure summary but drops
    the one ``PASSED`` line per test that ``-v`` printed (#1075). For per-test output,
    run ``uv run pytest -v`` directly.

    Passes ``-n <usable CPUs>`` rather than ``-n auto`` (#1343). When
    ``PYTEST_XDIST_AUTO_NUM_WORKERS`` is set, ``-n auto`` is kept so xdist's own
    override applies.

    ``env_check`` runs first (#1033): see ``tools/doit/quality.py::task_check``.
    """
    return {
        "task_dep": ["env_check"],
        "actions": [f"uv run pytest -n {_xdist_workers_arg()} -q -rfE --tb=short"],
        "title": title_with_actions,
        "verbosity": 0,
    }


def task_coverage() -> dict[str, Any]:
    """Run pytest with coverage (note: parallel execution disabled for accurate coverage)."""
    return {
        "actions": [
            "uv run pytest "
            "--cov --cov-report=term-missing "
            "--cov-report=html:tmp/htmlcov --cov-report=xml:tmp/coverage.xml -v"
        ],
        "title": title_with_actions,
    }


def task_mutate() -> dict[str, Any]:
    """Run mutation testing with mutmut."""
    return {
        "actions": [
            "uv run mutmut run",
            "uv run mutmut results",
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }

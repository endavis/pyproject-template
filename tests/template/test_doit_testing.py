"""Tests for tools/doit/testing.py task wiring."""

from __future__ import annotations

import os
import shlex

import pytest

from tools.doit.testing import task_test, usable_cpu_count


class TestTaskTest:
    """``task_test`` depends on ``env_check`` first (#1033).

    ``env_check`` warns, without failing, when the environment has drifted
    from ``uv.lock`` — the replacement for the ``post-merge``/``post-checkout``
    pre-commit hooks that used to auto-sync on checkout.
    """

    def test_depends_on_env_check(self) -> None:
        assert "env_check" in task_test()["task_dep"]

    @staticmethod
    def _tokens() -> list[str]:
        action = task_test()["actions"][0]
        assert isinstance(action, str)
        return shlex.split(action)

    def test_still_runs_pytest_in_parallel(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """#1343: an explicit worker count from usable CPUs, not ``-n auto``."""
        monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
        tokens = self._tokens()
        assert tokens[:3] == ["uv", "run", "pytest"]
        assert "-n" in tokens
        assert tokens[tokens.index("-n") + 1] == str(usable_cpu_count())

    def test_env_override_keeps_auto(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
        tokens = self._tokens()
        assert tokens[tokens.index("-n") + 1] == "auto"

    def test_empty_env_override_is_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "")
        tokens = self._tokens()
        assert tokens[tokens.index("-n") + 1] == str(usable_cpu_count())

    def test_failure_output_is_terse(self) -> None:
        """#1075: quiet, failure summary and short tracebacks."""
        tokens = self._tokens()
        assert "-q" in tokens
        assert "-rfE" in tokens
        assert "--tb=short" in tokens

    def test_has_no_verbose_flag(self) -> None:
        """#1075: ``-v`` prints one PASSED line per test into the failure dump."""
        tokens = self._tokens()
        assert not {"-v", "-vv", "--verbose"} & set(tokens)

    def test_verbosity_is_zero(self) -> None:
        assert task_test()["verbosity"] == 0


class TestUsableCpuCount:
    """#1343: CPUs this process may use, with a fallback chain and a floor of 1."""

    def test_uses_process_cpu_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "process_cpu_count", lambda: 5, raising=False)
        assert usable_cpu_count() == 5

    def test_falls_back_to_affinity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1, 2}, raising=False)
        assert usable_cpu_count() == 3

    def test_falls_back_to_cpu_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.delattr(os, "sched_getaffinity", raising=False)
        monkeypatch.setattr(os, "cpu_count", lambda: 7)
        assert usable_cpu_count() == 7

    def test_floor_is_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.delattr(os, "sched_getaffinity", raising=False)
        monkeypatch.setattr(os, "cpu_count", lambda: None)
        assert usable_cpu_count() == 1

    def test_none_process_cpu_count_falls_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "process_cpu_count", lambda: None, raising=False)
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1}, raising=False)
        assert usable_cpu_count() == 2

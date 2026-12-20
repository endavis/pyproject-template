"""Tests for the read-only settings check in tools/doit/repo_sync.py (#1487)."""

import io
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from tools.doit import discover_tasks
from tools.doit.repo_settings_file import RepoSettings
from tools.doit.repo_sync import (
    DIFFERENT,
    SAME,
    UNKNOWN,
    check_repo_settings,
    compare,
)


def _states(findings: list[Any]) -> dict[str, str]:
    return {f.path: f.state for f in findings}


class TestCompare:
    def test_equal_different_and_absent(self) -> None:
        found = _states(compare({"a": 1, "b": 2, "c": 3}, {"a": 1, "b": 9}, "x"))
        assert found == {"x.a": SAME, "x.b": DIFFERENT, "x.c": UNKNOWN}

    def test_extra_live_key_is_ignored(self) -> None:
        assert _states(compare({"a": 1}, {"a": 1, "z": 5}, "")) == {"a": SAME}

    def test_list_order_is_ignored(self) -> None:
        assert _states(compare({"l": ["a", "b"]}, {"l": ["b", "a"]}, "")) == {"l": SAME}

    def test_list_of_tables_matches_distinct_items(self) -> None:
        wanted = [{"context": "a"}, {"context": "b"}]
        live = [{"context": "b", "extra": 1}, {"context": "a"}]
        assert all(f.state == SAME for f in compare(wanted, live, "c"))

    @pytest.mark.parametrize("wanted", [[], [{"actor_id": 5}]], ids=["none-wanted", "one-wanted"])
    def test_extra_live_table_in_a_list_is_a_difference(self, wanted: list[dict[str, int]]) -> None:
        live = [{"actor_id": 5}, {"actor_id": 7}]
        found = compare({"bypass_actors": wanted}, {"bypass_actors": live}, "")
        extra = [f.live for f in found if f.state == "different"]
        assert extra == [item for item in live if item not in wanted]

    def test_extra_live_rule_is_a_difference(self) -> None:
        found = compare([{"type": "a"}], [{"type": "a"}, {"type": "b"}], "rules")
        assert DIFFERENT in {f.state for f in found}

    def test_missing_live_rule_is_a_difference(self) -> None:
        found = compare([{"type": "a"}, {"type": "b"}], [{"type": "a"}], "rules")
        assert DIFFERENT in {f.state for f in found}

    def test_rule_parameters_are_compared(self) -> None:
        wanted = [{"type": "a", "parameters": {"n": 1}}]
        live = [{"type": "a", "parameters": {"n": 2}}]
        assert DIFFERENT in {f.state for f in compare(wanted, live, "rules")}


REPO_REPLY: dict[str, Any] = {
    "has_issues": True,
    "has_wiki": False,
    "allow_forking": False,
    "owner": {"type": "User"},
    "security_and_analysis": {"secret_scanning": {"status": "enabled"}},
}

SETTINGS = RepoSettings(
    repository={"has_issues": True, "has_wiki": False, "allow_forking": True},
    security={"secret_scanning": "enabled"},
    code_scanning={"default_setup": "not-configured"},
    pages={"branch": "gh-pages", "path": "/"},
    rulesets=(
        {
            "name": "main",
            "target": "branch",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [{"type": "deletion"}],
        },
    ),
)

RULESET_LIVE: dict[str, Any] = {
    "id": 1,
    "name": "main",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [{"type": "deletion"}],
}


def _reply(payload: Any) -> dict[str, Any]:  # noqa: ANN401  # a JSON reply of any shape
    return {"stdout": json.dumps(payload)}


def _refused(code: int) -> subprocess.CalledProcessError:
    return subprocess.CalledProcessError(1, ["gh"], stderr=f"gh: x (HTTP {code})")


def _wire(mock: MagicMock, overrides: dict[tuple[str, ...], Any] | None = None) -> None:
    routes: dict[tuple[str, ...], Any] = {
        ("gh", "api", "repos/{owner}/{repo}"): _reply(REPO_REPLY),
        ("gh", "api", "repos/{owner}/{repo}/code-scanning/default-setup"): _reply(
            {"state": "not-configured"}
        ),
        ("gh", "api", "repos/{owner}/{repo}/pages"): _reply(
            {"source": {"branch": "gh-pages", "path": "/"}}
        ),
        ("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply(
            [{"id": 1, "name": "main", "target": "branch"}]
        ),
        ("gh", "api", "repos/{owner}/{repo}/rulesets/1"): _reply(RULESET_LIVE),
    }
    routes.update(overrides or {})
    mock.register(routes)


def _run(tmp_path: Path, settings: RepoSettings = SETTINGS) -> tuple[int, str]:
    buf = io.StringIO()
    code = check_repo_settings(settings, root=tmp_path, console=Console(file=buf, width=200))
    return code, buf.getvalue()


@pytest.fixture(autouse=True)
def _no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOIT_GH_RETRIES", "0")


class TestCheck:
    def test_only_unknown_exits_zero(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess)
        code, out = _run(tmp_path)
        assert code == 0
        # allow_forking is skipped for a user-owned repository, so nothing is unknown here.
        assert "0 different" in out

    def test_difference_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(
            mock_subprocess,
            {("gh", "api", "repos/{owner}/{repo}"): _reply({**REPO_REPLY, "has_issues": False})},
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "repository.has_issues" in out

    def test_allow_forking_compared_for_organization(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        org = {**REPO_REPLY, "owner": {"type": "Organization"}}
        _wire(mock_subprocess, {("gh", "api", "repos/{owner}/{repo}"): _reply(org)})
        code, out = _run(tmp_path)
        assert code == 1
        assert "repository.allow_forking" in out

    @pytest.mark.parametrize("status", [403, 404])
    def test_refused_side_endpoints_are_unknown(
        self, mock_subprocess: MagicMock, tmp_path: Path, status: int
    ) -> None:
        base = "repos/{owner}/{repo}"
        _wire(
            mock_subprocess,
            {
                ("gh", "api", f"{base}/code-scanning/default-setup"): _refused(status),
                ("gh", "api", f"{base}/pages"): _refused(status),
                ("gh", "api", f"{base}/rulesets?includes_parents=false"): _refused(status),
            },
        )
        code, out = _run(tmp_path)
        assert code == 0
        assert "3 unknown" in out

    def test_server_error_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(
            mock_subprocess,
            {
                ("gh", "api", "repos/{owner}/{repo}/pages"): subprocess.CalledProcessError(
                    1, ["gh"], stderr="HTTP 500"
                )
            },
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "pages" in out

    def test_main_get_failure_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess, {("gh", "api", "repos/{owner}/{repo}"): _refused(404)})
        code, _ = _run(tmp_path)
        assert code == 1

    def test_no_ruleset_on_github_is_a_difference(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        _wire(
            mock_subprocess,
            {("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply([])},
        )
        code, _ = _run(tmp_path)
        assert code == 1

    def test_ruleset_found_by_condition_under_another_name(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        _wire(
            mock_subprocess,
            {
                ("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply(
                    [{"id": 1, "name": "other", "target": "branch"}]
                ),
            },
        )
        code, _ = _run(tmp_path)
        assert code == 0

    def test_never_writes(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess)
        _run(tmp_path)
        for call in mock_subprocess.call_args_list:
            cmd = call.args[0]
            assert "--method" not in cmd
            assert cmd[:3] != ["gh", "label", "create"]
            assert cmd[:3] != ["gh", "label", "edit"]
            assert cmd[:3] != ["gh", "label", "delete"]

    def test_labels_compared_and_extras_listed(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        (tmp_path / ".github").mkdir()
        (tmp_path / ".github" / "labels.yml").write_text(
            "- name: bug\n  color: ff0000\n  description: broken\n- name: new\n", encoding="utf-8"
        )
        _wire(
            mock_subprocess,
            {
                ("gh", "label", "list"): _reply(
                    [
                        {"name": "bug", "color": "00ff00", "description": "broken"},
                        {"name": "only-live", "color": "000000", "description": ""},
                    ]
                )
            },
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "labels[bug].color" in out
        assert "labels[new]" in out
        assert "only-live" in out


def test_task_is_discovered_and_read_only() -> None:
    task = discover_tasks()["task_repo_settings_check"]()
    assert task["verbosity"] == 2
    assert [p["name"] for p in task["params"]] == ["file"]

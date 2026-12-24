"""Tests for the mutation start check workflow (#1547).

The ``paths:`` filter decides when the check runs. A path of ``[tool.mutmut]`` that is missing
from it lets a pull request change what mutmut runs without running the check. The helpers take
the configuration as an argument, so other values can be tested as well as this project's.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "mutation-start.yml"
SCRIPT = "tools/mutation_start_check.py"
# Files of the project that the run reads whatever [tool.mutmut] says.
ALWAYS = (
    "pyproject.toml",
    "uv.lock",
    "tests/conftest.py",
    SCRIPT,
    ".github/workflows/mutation-start.yml",
)


def _workflow() -> dict[Any, Any]:
    # PyYAML reads the key `on` as the boolean True.
    data: dict[Any, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    return data


def _filter() -> list[str]:
    paths: list[str] = _workflow()[True]["pull_request"]["paths"]
    return paths


def _mutmut_config() -> dict[str, Any]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    config: dict[str, Any] = data["tool"]["mutmut"]
    return config


def _directory_pattern(entry: str) -> str:
    return entry.rstrip("/") + "/**"


def missing_paths(config: dict[str, Any], filter_paths: list[str]) -> list[str]:
    """Return what the run depends on that *filter_paths* does not list.

    A source path or ``also_copy`` directory is listed as ``<dir>/**``; a selected test or an
    ``also_copy`` file as itself.
    """
    wanted: list[str] = [*ALWAYS]
    wanted += [_directory_pattern(p) for p in config.get("source_paths", [])]
    wanted += list(config.get("pytest_add_cli_args_test_selection", []))
    for entry in config.get("also_copy", []):
        wanted.append(_directory_pattern(entry) if entry.endswith("/") else entry)
    return [p for p in wanted if p not in filter_paths]


def test_filter_covers_this_projects_mutmut_config() -> None:
    assert missing_paths(_mutmut_config(), _filter()) == []


def test_each_missing_entry_is_reported() -> None:
    config = {
        "source_paths": ["lib/"],
        "pytest_add_cli_args_test_selection": ["tests/test_a.py"],
        "also_copy": ["data/", "top.txt"],
    }
    missing = missing_paths(config, ["pyproject.toml", "uv.lock"])
    assert "lib/**" in missing
    assert "tests/test_a.py" in missing
    assert "data/**" in missing
    assert "top.txt" in missing


def test_a_complete_filter_reports_nothing() -> None:
    config = {"source_paths": ["lib/"], "pytest_add_cli_args_test_selection": ["tests/test_a.py"]}
    assert missing_paths(config, [*ALWAYS, "lib/**", "tests/test_a.py"]) == []


def test_only_the_pull_request_trigger() -> None:
    triggers = _workflow()[True]
    assert list(triggers) == ["pull_request"]
    assert triggers["pull_request"]["branches"] == ["main"]


def test_permissions_are_contents_read_only() -> None:
    workflow = _workflow()
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert "permissions" not in job


def test_runs_the_script_and_checks_out_without_credentials() -> None:
    steps = next(iter(_workflow()["jobs"].values()))["steps"]
    assert any(SCRIPT in step.get("run", "") for step in steps)
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["persist-credentials"] is False


def test_no_secrets_and_no_expression_in_a_run_script() -> None:
    text = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "secrets." not in text
    assert "pull_request_target" not in text
    for job in _workflow()["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step


def test_the_job_is_not_a_required_status_check() -> None:
    settings = tomllib.loads((ROOT / ".github" / "repo-settings.toml").read_text(encoding="utf-8"))
    required: set[str] = set()
    for ruleset in settings.get("rulesets", []):
        for rule in ruleset.get("rules", []):
            if rule.get("type") == "required_status_checks":
                checks = rule["parameters"]["required_status_checks"]
                required |= {check["context"] for check in checks}
    assert required, "no required status checks found: the parse is wrong"
    for job_id, job in _workflow()["jobs"].items():
        assert job_id not in required
        assert job["name"] not in required

"""Tests for repo_settings.py: applying a project's committed settings (#1487)."""

from __future__ import annotations

import sys
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pytest


class TestCheckAdminAccess:
    """Tests for check_admin_access (#1034)."""

    def test_true_when_token_has_admin(self) -> None:
        from tools.pyproject_template.repo_settings import check_admin_access

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value={"permissions": {"admin": True}},
        ):
            assert check_admin_access("user/repo") is True

    def test_false_when_token_lacks_admin(self, capsys: pytest.CaptureFixture[str]) -> None:
        from tools.pyproject_template.repo_settings import check_admin_access

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value={"permissions": {"admin": False}},
        ):
            assert check_admin_access("user/repo") is False

        err = capsys.readouterr().err
        assert "Administration" in err

    def test_false_when_permissions_missing(self) -> None:
        from tools.pyproject_template.repo_settings import check_admin_access

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value={},
        ):
            assert check_admin_access("user/repo") is False

    def test_false_on_api_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        from tools.pyproject_template.repo_settings import check_admin_access

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh", stderr="HTTP 404: Not Found"),
        ):
            assert check_admin_access("user/repo") is False

        assert "Could not read repository settings" in capsys.readouterr().err


def test_committed_file_enables_vulnerability_alerts() -> None:
    from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, load_repo_settings

    root = Path(__file__).resolve().parents[2]
    settings = load_repo_settings(root / DEFAULT_SETTINGS_FILE)
    assert settings.security["vulnerability_alerts"] == "enabled"


def test_committed_file_requires_approval_for_all_external_contributors() -> None:
    from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, load_repo_settings

    root = Path(__file__).resolve().parents[2]
    settings = load_repo_settings(root / DEFAULT_SETTINGS_FILE)
    assert settings.actions == {"fork_pr_approval": "all_external_contributors"}


class TestMainRuleset:
    """The branch rules new projects get: the file's ``[[rulesets]]`` table (#1403, #1487)."""

    ROOT: ClassVar[Path] = Path(__file__).resolve().parents[2]
    WORKFLOWS: ClassVar[Path] = ROOT / ".github" / "workflows"

    @classmethod
    def _ruleset(cls) -> dict[str, Any]:
        from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, load_repo_settings

        settings = load_repo_settings(cls.ROOT / DEFAULT_SETTINGS_FILE)
        assert len(settings.rulesets) == 1
        ruleset: dict[str, Any] = settings.rulesets[0]
        return ruleset

    @classmethod
    def _rule(cls, name: str) -> dict[str, Any]:
        matches = [r for r in cls._ruleset()["rules"] if r["type"] == name]
        assert len(matches) == 1
        rule: dict[str, Any] = matches[0]
        return rule

    def test_required_checks_are_label_and_ci_and_strict(self) -> None:
        params = self._rule("required_status_checks")["parameters"]
        assert [c["context"] for c in params["required_status_checks"]] == [
            "require-label",
            "ci-complete",
        ]
        assert params["strict_required_status_checks_policy"] is True

    def test_bypass_is_admin_role_on_pull_requests_only(self) -> None:
        assert self._ruleset()["bypass_actors"] == [
            {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}
        ]

    def test_other_rules_and_conditions(self) -> None:
        ruleset = self._ruleset()
        types = {r["type"] for r in ruleset["rules"]}
        assert types == {
            "deletion",
            "non_fast_forward",
            "creation",
            "required_linear_history",
            "required_signatures",
            "pull_request",
            "code_scanning",
            "code_quality",
            "required_status_checks",
        }
        pr = self._rule("pull_request")["parameters"]
        assert pr["allowed_merge_methods"] == ["squash"]
        assert pr["required_review_thread_resolution"] is True
        assert ruleset["target"] == "branch"
        assert ruleset["enforcement"] == "active"
        assert ruleset["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]

    def test_each_context_is_a_job_in_a_shipped_workflow(self) -> None:
        ci = (self.WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        gate = (self.WORKFLOWS / "merge-gate.yml").read_text(encoding="utf-8")
        assert "\n  ci-complete:\n    if: always()\n" in ci
        assert "\n  require-label:\n" in gate
        for text in (ci, gate):
            assert "pull_request:\n    branches: [main]" in text
            assert "paths:" not in text
            assert "paths-ignore:" not in text


class TestSyncLabelsFromFile:
    """Tests for sync_labels_from_file."""

    @pytest.fixture
    def labels_file(self, tmp_path: Path) -> str:
        path = tmp_path / "labels.yml"
        path.write_text("- name: bug\n  color: d73a4a\n", encoding="utf-8")
        return str(path)

    def test_runs_doit_labels_sync_against_the_target_repo(self, labels_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert sync_labels_from_file("user/repo", file=labels_file) is True

        args, kwargs = mock_run.call_args
        assert args[0] == ["uv", "run", "doit", "repo_labels_sync", f"--file={labels_file}"]
        assert kwargs["env"]["GH_REPO"] == "user/repo"

    def test_returns_false_when_labels_sync_fails(self, labels_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 1),
            ),
        ):
            assert sync_labels_from_file("user/repo", file=labels_file) is False

    def test_dry_run_passes_the_flag(self, labels_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert sync_labels_from_file("user/repo", file=labels_file, dry_run=True) is True
        assert mock_run.call_args.args[0][-1] == "--dry-run"

    def test_fails_without_a_fallback_when_uv_is_missing(self, labels_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value=None),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert sync_labels_from_file("user/repo", file=labels_file) is False
        mock_run.assert_not_called()

    def test_fails_without_a_fallback_when_labels_file_is_missing(self, tmp_path: Path) -> None:
        """A bootstrap-only checkout has no .github/labels.yml."""
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert sync_labels_from_file("user/repo", file=str(tmp_path / "none.yml")) is False
        mock_run.assert_not_called()

    def test_module_imports_no_third_party_packages(self) -> None:
        """manage.py runs under a bare interpreter, so this module must stay stdlib-only."""
        import ast

        from tools.pyproject_template import repo_settings

        source = Path(repo_settings.__file__).read_text(encoding="utf-8")
        roots = {
            (node.module or "").split(".")[0]
            if isinstance(node, ast.ImportFrom)
            else alias.name.split(".")[0]
            for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "level", 0) == 0
            for alias in node.names
        }
        assert roots <= set(sys.stdlib_module_names) | {"utils"}


class TestConfigureActionsEventPolicy:
    """Tests for configure_actions_event_policy (#1369)."""

    @pytest.fixture
    def workflow_in_cwd(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        wf = tmp_path / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "dependabot-automerge.yml").write_text("on: pull_request_target\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

    @pytest.mark.usefixtures("workflow_in_cwd")
    def test_runs_doit_task_against_the_target_repo(self) -> None:
        from tools.pyproject_template.repo_settings import configure_actions_event_policy

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert configure_actions_event_policy("user/repo") is True

        args, kwargs = mock_run.call_args
        assert args[0] == ["uv", "run", "doit", "repo_actions_policy"]
        assert kwargs["env"]["GH_REPO"] == "user/repo"

    @pytest.mark.usefixtures("workflow_in_cwd")
    def test_returns_false_on_nonzero_exit(self) -> None:
        from tools.pyproject_template.repo_settings import configure_actions_event_policy

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 1),
            ),
        ):
            assert configure_actions_event_policy("user/repo") is False

    @pytest.mark.usefixtures("workflow_in_cwd")
    def test_returns_false_without_uv(self) -> None:
        from tools.pyproject_template.repo_settings import configure_actions_event_policy

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value=None),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert configure_actions_event_policy("user/repo") is False
        mock_run.assert_not_called()

    def test_returns_false_without_workflows(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tools.pyproject_template.repo_settings import configure_actions_event_policy

        monkeypatch.chdir(tmp_path)
        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert configure_actions_event_policy("user/repo") is False
        mock_run.assert_not_called()

    @pytest.mark.usefixtures("workflow_in_cwd")
    def test_dry_run_passes_the_flag(self) -> None:
        from tools.pyproject_template.repo_settings import configure_actions_event_policy

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert configure_actions_event_policy("user/repo", dry_run=True) is True
        assert mock_run.call_args.args[0] == [
            "uv",
            "run",
            "doit",
            "repo_actions_policy",
            "--dry-run",
        ]


class TestSyncSettingsFromFile:
    """Tests for sync_settings_from_file: it starts ``doit repo_settings_sync``."""

    @pytest.fixture
    def settings_file(self, tmp_path: Path) -> str:
        path = tmp_path / "repo-settings.toml"
        path.write_text("[repository]\nhas_wiki = false\n", encoding="utf-8")
        return str(path)

    def test_runs_the_sync_task_against_the_target_repo(self, settings_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_settings_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert sync_settings_from_file("user/repo", file=settings_file) is True

        args, kwargs = mock_run.call_args
        assert args[0] == ["uv", "run", "doit", "repo_settings_sync", f"--file={settings_file}"]
        assert kwargs["env"]["GH_REPO"] == "user/repo"

    def test_dry_run_passes_the_flag(self, settings_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_settings_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 0),
            ) as mock_run,
        ):
            assert sync_settings_from_file("user/repo", file=settings_file, dry_run=True) is True
        assert mock_run.call_args.args[0][-1] == "--dry-run"

    def test_returns_false_on_nonzero_exit(self, settings_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_settings_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch(
                "tools.pyproject_template.repo_settings.subprocess.run",
                return_value=CompletedProcess([], 1),
            ),
        ):
            assert sync_settings_from_file("user/repo", file=settings_file) is False

    def test_fails_without_uv_or_the_file(self, settings_file: str, tmp_path: Path) -> None:
        from tools.pyproject_template.repo_settings import sync_settings_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value=None),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert sync_settings_from_file("user/repo", file=settings_file) is False
        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
        ):
            assert sync_settings_from_file("user/repo", file=str(tmp_path / "none.toml")) is False
        mock_run.assert_not_called()


class TestUpdateAllRepoSettings:
    """Tests for update_all_repo_settings (#1487)."""

    MOD = "tools.pyproject_template.repo_settings"

    @pytest.fixture
    def project(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        (tmp_path / ".github" / "workflows").mkdir(parents=True)
        (tmp_path / ".github" / "repo-settings.toml").write_text("", encoding="utf-8")
        (tmp_path / ".github" / "labels.yml").write_text("[]\n", encoding="utf-8")
        (tmp_path / ".github" / "workflows" / "dependabot-automerge.yml").write_text(
            "on: pull_request_target\n", encoding="utf-8"
        )
        monkeypatch.chdir(tmp_path)
        return tmp_path

    @pytest.mark.usefixtures("project")
    def test_runs_labels_policy_then_settings_last(self) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(f"{self.MOD}.shutil.which", return_value="/bin/uv"),
            patch(f"{self.MOD}.check_admin_access", return_value=True) as admin,
            patch(f"{self.MOD}.subprocess.run", return_value=CompletedProcess([], 0)) as run,
        ):
            assert update_all_repo_settings("user/repo") is True

        admin.assert_called_once_with("user/repo")
        tasks = [c.args[0][3] for c in run.call_args_list]
        assert tasks == ["repo_labels_sync", "repo_actions_policy", "repo_settings_sync"]

    @pytest.mark.usefixtures("project")
    def test_dry_run_skips_the_admin_check_and_passes_the_flag(self) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(f"{self.MOD}.shutil.which", return_value="/bin/uv"),
            patch(f"{self.MOD}.check_admin_access") as admin,
            patch(f"{self.MOD}.subprocess.run", return_value=CompletedProcess([], 0)) as run,
        ):
            assert update_all_repo_settings("user/repo", dry_run=True) is True

        admin.assert_not_called()
        assert [c.args[0][-1] for c in run.call_args_list] == ["--dry-run"] * 3

    @pytest.mark.usefixtures("project")
    def test_stops_when_admin_check_fails(self) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(f"{self.MOD}.shutil.which", return_value="/bin/uv"),
            patch(f"{self.MOD}.check_admin_access", return_value=False),
            patch(f"{self.MOD}.subprocess.run") as run,
        ):
            assert update_all_repo_settings("user/repo") is False
        run.assert_not_called()

    @pytest.mark.usefixtures("project")
    def test_a_failed_step_does_not_stop_later_steps(self) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(f"{self.MOD}.shutil.which", return_value="/bin/uv"),
            patch(f"{self.MOD}.check_admin_access", return_value=True),
            patch(
                f"{self.MOD}.subprocess.run",
                side_effect=[
                    CompletedProcess([], 1),
                    CompletedProcess([], 0),
                    CompletedProcess([], 0),
                ],
            ) as run,
        ):
            assert update_all_repo_settings("user/repo") is False
        assert run.call_count == 3

    @pytest.mark.parametrize("missing", [".github/repo-settings.toml", ".github/labels.yml"])
    def test_missing_file_returns_false_and_starts_nothing(
        self, project: Path, missing: str
    ) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        (project / missing).unlink()
        with (
            patch(f"{self.MOD}.shutil.which", return_value="/bin/uv"),
            patch(f"{self.MOD}.check_admin_access") as admin,
            patch(f"{self.MOD}.subprocess.run") as run,
            patch(f"{self.MOD}.GitHubCLI.api") as api,
        ):
            assert update_all_repo_settings("user/repo") is False
        run.assert_not_called()
        admin.assert_not_called()
        api.assert_not_called()

    @pytest.mark.usefixtures("project")
    def test_missing_uv_returns_false_and_starts_nothing(self) -> None:
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(f"{self.MOD}.shutil.which", return_value=None),
            patch(f"{self.MOD}.subprocess.run") as run,
        ):
            assert update_all_repo_settings("user/repo") is False
        run.assert_not_called()

    def test_module_has_no_live_template_reads(self) -> None:
        """Nothing is read from the template repository (ADR-9034)."""
        from tools.pyproject_template import repo_settings

        source = Path(repo_settings.__file__).read_text(encoding="utf-8")
        for removed in ("TEMPLATE_REPO", "MAIN_RULESET", "MANAGED_REPOSITORY_SETTINGS"):
            assert removed not in source
        assert not hasattr(repo_settings, "replicate_labels")


class TestActionRepoSettings:
    """``manage.py repo`` applies the committed files only (#1487)."""

    @staticmethod
    def _manager() -> MagicMock:
        manager = MagicMock()
        manager.settings.github_user = "user"
        manager.settings.github_repo = "repo"
        return manager

    def _run(self, *, dry_run: bool, result: bool, present: bool = True) -> tuple[int, Any]:
        from tools.pyproject_template import manage

        with (
            patch(
                "repo_settings.update_all_repo_settings",
                return_value=result,
            ) as update,
            patch.object(manage, "_settings_prerequisites_missing", return_value=not present),
        ):
            code = manage.action_repo_settings(self._manager(), dry_run)
        return code, update

    def test_dry_run_calls_the_updater_in_dry_run_mode(self) -> None:
        code, update = self._run(dry_run=True, result=True)
        assert code == 0
        update.assert_called_once_with(repo_full="user/repo", dry_run=True)

    def test_passes_no_description(self) -> None:
        _, update = self._run(dry_run=False, result=True)
        assert update.call_args.kwargs == {"repo_full": "user/repo", "dry_run": False}

    def test_missing_prerequisites_return_one(self) -> None:
        code, _ = self._run(dry_run=False, result=False, present=False)
        assert code == 1

    def test_partial_failure_keeps_returning_zero(self) -> None:
        code, _ = self._run(dry_run=False, result=False)
        assert code == 0

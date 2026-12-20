"""Tests for repo_settings.py repository settings functionality."""

from __future__ import annotations

import sys
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess
from typing import Any, ClassVar
from unittest.mock import patch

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


class TestDisableCodeqlDefaultSetup:
    """Tests for disable_codeql_default_setup (#1034)."""

    def test_configured_sends_patch(self) -> None:
        from tools.pyproject_template.repo_settings import disable_codeql_default_setup

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[{"state": "configured"}, None],
        ) as mock_api:
            assert disable_codeql_default_setup("user/repo") is True

        assert mock_api.call_count == 2
        patch_call = mock_api.call_args_list[1]
        assert patch_call.kwargs.get("method") == "PATCH"
        assert patch_call.kwargs.get("data") == {"state": "not-configured"}

    def test_not_configured_sends_no_patch(self) -> None:
        from tools.pyproject_template.repo_settings import disable_codeql_default_setup

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value={"state": "not-configured"},
        ) as mock_api:
            assert disable_codeql_default_setup("user/repo") is True

        assert mock_api.call_count == 1

    def test_get_403_warns_with_all_causes_and_no_security_events_mention(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from tools.pyproject_template.repo_settings import disable_codeql_default_setup

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh", stderr="HTTP 403: Forbidden"),
        ):
            assert disable_codeql_default_setup("user/repo") is False

        out = capsys.readouterr().out
        assert "Administration permission" in out
        assert "Advanced Security" in out
        assert "archived" in out
        assert "security_events" not in out

    def test_patch_403_warns(self, capsys: pytest.CaptureFixture[str]) -> None:
        from tools.pyproject_template.repo_settings import disable_codeql_default_setup

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[
                {"state": "configured"},
                CalledProcessError(1, "gh", stderr="HTTP 403: Forbidden"),
            ],
        ):
            assert disable_codeql_default_setup("user/repo") is False

        out = capsys.readouterr().out
        assert "Administration permission" in out
        assert "Advanced Security" in out
        assert "archived" in out
        assert "security_events" not in out

    def test_non_403_get_failure_warns_without_the_403_causes(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from tools.pyproject_template.repo_settings import disable_codeql_default_setup

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh", stderr="HTTP 500: Internal Server Error"),
        ):
            assert disable_codeql_default_setup("user/repo") is False

        out = capsys.readouterr().out
        assert "Failed to check CodeQL default setup" in out


class TestConfigureRepositorySettings:
    """Tests for configure_repository_settings function."""

    def test_configure_repository_settings_success(self) -> None:
        """Test successful repository settings configuration."""
        from tools.pyproject_template.repo_settings import configure_repository_settings

        mock_template_settings = {
            "description": "Template description",
            "has_issues": True,
            "has_wiki": False,
            "allow_squash_merge": True,
            # Read-only fields that should be filtered
            "id": 123,
            "node_id": "abc",
            "full_name": "old/name",
        }

        mock_owner_info = {"type": "User"}

        with (
            patch(
                "tools.pyproject_template.repo_settings.GitHubCLI.api",
                side_effect=[mock_template_settings, mock_owner_info, None],
            ) as mock_api,
        ):
            result = configure_repository_settings(
                repo_full="user/repo",
                description="New description",
                visibility="public",
            )

            assert result is True
            # Verify API was called correctly
            assert mock_api.call_count == 3

    def test_configure_repository_settings_failure(self) -> None:
        """Test repository settings configuration handles failure."""
        from subprocess import CalledProcessError

        from tools.pyproject_template.repo_settings import configure_repository_settings

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh", stderr="Error"),
        ):
            result = configure_repository_settings(
                repo_full="user/repo",
                description="Description",
            )

            assert result is False

    @staticmethod
    def _template_response() -> dict[str, object]:
        return {
            # Managed
            "has_issues": True,
            "has_wiki": False,
            "has_projects": True,
            "has_discussions": False,
            "allow_squash_merge": True,
            "allow_merge_commit": False,
            "allow_rebase_merge": False,
            "allow_auto_merge": True,
            "allow_update_branch": True,
            "delete_branch_on_merge": True,
            "squash_merge_commit_title": "PR_TITLE",
            "squash_merge_commit_message": "PR_BODY",
            "merge_commit_title": "MERGE_MESSAGE",
            "merge_commit_message": "PR_TITLE",
            "web_commit_signoff_required": False,
            "allow_forking": True,
            "security_and_analysis": {"secret_scanning": {"status": "enabled"}},
            # Unmanaged
            "description": "Template description",
            "topics": ["python", "template"],
            "archived": False,
            "visibility": "public",
            "private": False,
            "is_template": True,
            "default_branch": "main",
            "homepage": "https://example.invalid",
            "id": 123,
            "node_id": "abc",
            "name": "template",
            "full_name": "owner/template",
            "html_url": "https://github.com/owner/template",
            "temp_clone_token": "token",
            "some_future_field": "value",
        }

    _EXPECTED_MANAGED: ClassVar[dict[str, object]] = {
        "has_issues": True,
        "has_wiki": False,
        "has_projects": True,
        "has_discussions": False,
        "allow_squash_merge": True,
        "allow_merge_commit": False,
        "allow_rebase_merge": False,
        "allow_auto_merge": True,
        "allow_update_branch": True,
        "delete_branch_on_merge": True,
        "squash_merge_commit_title": "PR_TITLE",
        "squash_merge_commit_message": "PR_BODY",
        "merge_commit_title": "MERGE_MESSAGE",
        "merge_commit_message": "PR_TITLE",
        "web_commit_signoff_required": False,
    }

    def test_patch_contains_only_managed_settings(self) -> None:
        from tools.pyproject_template.repo_settings import configure_repository_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.GitHubCLI.api",
                side_effect=[self._template_response(), {"type": "User"}, None],
            ) as mock_api,
            patch("tools.pyproject_template.repo_settings._configure_security_settings"),
        ):
            assert configure_repository_settings("user/repo", "Mine", "public") is True

        patch_call = mock_api.call_args_list[2]
        assert patch_call.kwargs["method"] == "PATCH"
        assert patch_call.kwargs["data"] == {**self._EXPECTED_MANAGED, "description": "Mine"}

    def test_none_and_missing_values_are_skipped(self) -> None:
        from tools.pyproject_template.repo_settings import configure_repository_settings

        response: dict[str, object] = {"has_issues": True, "has_wiki": None, "allow_forking": None}
        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[response, {"type": "Organization"}, None],
        ) as mock_api:
            assert configure_repository_settings("org/repo", "Mine") is True

        assert mock_api.call_args_list[2].kwargs["data"] == {
            "has_issues": True,
            "description": "Mine",
        }

    def test_allow_forking_sent_for_organization_owner(self) -> None:
        from tools.pyproject_template.repo_settings import configure_repository_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.GitHubCLI.api",
                side_effect=[self._template_response(), {"type": "Organization"}, None],
            ) as mock_api,
            patch("tools.pyproject_template.repo_settings._configure_security_settings"),
        ):
            assert configure_repository_settings("org/repo", "Mine") is True

        assert mock_api.call_args_list[2].kwargs["data"] == {
            **self._EXPECTED_MANAGED,
            "allow_forking": True,
            "description": "Mine",
        }

    def test_security_step_receives_template_security_settings(self) -> None:
        from tools.pyproject_template.repo_settings import configure_repository_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.GitHubCLI.api",
                side_effect=[self._template_response(), {"type": "User"}, None],
            ),
            patch(
                "tools.pyproject_template.repo_settings._configure_security_settings"
            ) as mock_security,
        ):
            configure_repository_settings("user/repo", "Mine", "public")

        mock_security.assert_called_once_with(
            "user/repo", {"secret_scanning": {"status": "enabled"}}, "public"
        )


class TestMainRuleset:
    """The branch rules new projects get are defined in code (#1403)."""

    WORKFLOWS: ClassVar[Path] = Path(__file__).resolve().parents[2] / ".github" / "workflows"

    @staticmethod
    def _rule(name: str) -> dict[str, Any]:
        from tools.pyproject_template.repo_settings import MAIN_RULESET

        matches = [r for r in MAIN_RULESET["rules"] if r["type"] == name]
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
        from tools.pyproject_template.repo_settings import MAIN_RULESET

        assert MAIN_RULESET["bypass_actors"] == [
            {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}
        ]

    def test_other_rules_and_conditions(self) -> None:
        from tools.pyproject_template.repo_settings import MAIN_RULESET

        types = {r["type"] for r in MAIN_RULESET["rules"]}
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
        assert MAIN_RULESET["target"] == "branch"
        assert MAIN_RULESET["enforcement"] == "active"
        assert MAIN_RULESET["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]

    def test_each_context_is_a_job_in_a_shipped_workflow(self) -> None:
        ci = (self.WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        gate = (self.WORKFLOWS / "merge-gate.yml").read_text(encoding="utf-8")
        assert "\n  ci-complete:\n    if: always()\n" in ci
        assert "\n  require-label:\n" in gate
        for text in (ci, gate):
            assert "pull_request:\n    branches: [main]" in text
            assert "paths:" not in text
            assert "paths-ignore:" not in text


class TestConfigureBranchProtection:
    """Tests for configure_branch_protection function."""

    def test_configure_branch_protection_creates_new_ruleset(self) -> None:
        """POSTs MAIN_RULESET when no ruleset exists; never reads the template."""
        from tools.pyproject_template.repo_settings import MAIN_RULESET, configure_branch_protection

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[
                [],  # GET existing rulesets in target repo
                None,  # POST new ruleset
            ],
        ) as mock_api:
            result = configure_branch_protection(repo_full="user/repo")
            assert result is True
            assert mock_api.call_count == 2
            last_call = mock_api.call_args_list[1]
            assert last_call.kwargs.get("method") == "POST"
            assert "rulesets" in last_call.args[0]
            assert "rulesets/" not in last_call.args[0]  # No ID in URL for POST
            assert last_call.kwargs["data"] == MAIN_RULESET
            assert all("pyproject-template" not in c.args[0] for c in mock_api.call_args_list)

    def test_configure_branch_protection_updates_existing_ruleset(self) -> None:
        """Test updating an existing ruleset instead of creating a duplicate."""
        from tools.pyproject_template.repo_settings import configure_branch_protection

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[
                [{"id": 99, "name": "main"}],  # GET existing rulesets: same name
                None,  # PUT existing ruleset
            ],
        ) as mock_api:
            result = configure_branch_protection(repo_full="user/repo")
            assert result is True
            assert mock_api.call_count == 2
            last_call = mock_api.call_args_list[1]
            assert last_call.kwargs.get("method") == "PUT"
            assert "rulesets/99" in last_call.args[0]  # Uses existing ID

    def test_configure_branch_protection_failure_returns_false(self) -> None:
        from tools.pyproject_template.repo_settings import configure_branch_protection

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh", stderr="boom"),
        ):
            assert configure_branch_protection(repo_full="user/repo") is False

    def test_configure_branch_protection_matches_differently_named_ruleset_by_conditions(
        self,
    ) -> None:
        """A differently-named ruleset covering ~DEFAULT_BRANCH is updated, not duplicated (#1034).

        Reported in #1034: a repo names its ruleset 'protect-default' while the template's is
        'main', both targeting the same branch via ~DEFAULT_BRANCH. Matching by name alone would
        create a duplicate; this must PUT the existing one instead, keeping its own name.
        """
        from tools.pyproject_template.repo_settings import configure_branch_protection

        mock_existing_rulesets = [{"id": 99, "name": "protect-default", "target": "branch"}]
        mock_full_existing_ruleset = {
            "id": 99,
            "name": "protect-default",
            "target": "branch",
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        }

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[
                mock_existing_rulesets,  # GET existing rulesets in target repo
                mock_full_existing_ruleset,  # GET full existing ruleset details (match check)
                None,  # PUT existing ruleset
            ],
        ) as mock_api:
            result = configure_branch_protection(repo_full="user/repo")
            assert result is True
            assert mock_api.call_count == 3
            put_call = mock_api.call_args_list[2]
            assert put_call.kwargs.get("method") == "PUT"
            assert "rulesets/99" in put_call.args[0]
            # The existing ruleset's own name is kept, not renamed to MAIN_RULESET's.
            assert put_call.kwargs["data"]["name"] == "protect-default"

    def test_configure_branch_protection_does_not_match_unrelated_ruleset(self) -> None:
        """A ruleset with a different name/target and no ~DEFAULT_BRANCH condition isn't matched."""
        from tools.pyproject_template.repo_settings import configure_branch_protection

        mock_existing_rulesets = [{"id": 99, "name": "tag-protection", "target": "tag"}]

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[
                mock_existing_rulesets,
                None,  # POST new ruleset (no full fetch of 'tag-protection': target mismatch)
            ],
        ) as mock_api:
            result = configure_branch_protection(repo_full="user/repo")
            assert result is True
            assert mock_api.call_count == 2
            post_call = mock_api.call_args_list[1]
            assert post_call.kwargs.get("method") == "POST"
            assert "rulesets/" not in post_call.args[0]


class TestReplicateLabels:
    """Tests for replicate_labels function."""

    def test_replicate_labels_success(self) -> None:
        """Test successful label replication."""
        from tools.pyproject_template.repo_settings import replicate_labels

        mock_labels = [
            {"name": "bug", "color": "d73a4a", "description": "Bug report"},
            {"name": "enhancement", "color": "a2eeef", "description": "New feature"},
        ]

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=[mock_labels, None, None],
        ):
            result = replicate_labels(repo_full="user/repo")
            assert result is True

    def test_replicate_labels_empty(self) -> None:
        """Test label replication when template has no labels."""
        from tools.pyproject_template.repo_settings import replicate_labels

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value=[],
        ):
            result = replicate_labels(repo_full="user/repo")
            assert result is False


class TestSyncLabelsFromFile:
    """Tests for sync_labels_from_file, the create+update replacement for replicate_labels."""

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
            patch("tools.pyproject_template.repo_settings.replicate_labels") as mock_replicate,
        ):
            assert sync_labels_from_file("user/repo", file=labels_file) is False
        mock_replicate.assert_not_called()

    def test_falls_back_when_uv_is_missing(self, labels_file: str) -> None:
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value=None),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
            patch(
                "tools.pyproject_template.repo_settings.replicate_labels", return_value=True
            ) as mock_replicate,
        ):
            assert sync_labels_from_file("user/repo", file=labels_file) is True
        mock_run.assert_not_called()
        mock_replicate.assert_called_once_with("user/repo")

    def test_falls_back_when_labels_file_is_missing(self, tmp_path: Path) -> None:
        """A bootstrap-only checkout has no .github/labels.yml."""
        from tools.pyproject_template.repo_settings import sync_labels_from_file

        with (
            patch("tools.pyproject_template.repo_settings.shutil.which", return_value="/bin/uv"),
            patch("tools.pyproject_template.repo_settings.subprocess.run") as mock_run,
            patch(
                "tools.pyproject_template.repo_settings.replicate_labels", return_value=False
            ) as mock_replicate,
        ):
            assert sync_labels_from_file("user/repo", file=str(tmp_path / "none.yml")) is False
        mock_run.assert_not_called()
        mock_replicate.assert_called_once_with("user/repo")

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


class TestEnableGithubPages:
    """Tests for enable_github_pages function."""

    def test_enable_github_pages_success(self) -> None:
        """Test successful GitHub Pages enablement."""
        from tools.pyproject_template.repo_settings import enable_github_pages

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            return_value=None,
        ):
            result = enable_github_pages(repo_full="user/repo")
            assert result is True

    def test_enable_github_pages_no_branch(self) -> None:
        """Test GitHub Pages when gh-pages branch doesn't exist."""
        from subprocess import CalledProcessError

        from tools.pyproject_template.repo_settings import enable_github_pages

        with patch(
            "tools.pyproject_template.repo_settings.GitHubCLI.api",
            side_effect=CalledProcessError(1, "gh"),
        ):
            result = enable_github_pages(repo_full="user/repo")
            assert result is False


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


class TestUpdateAllRepoSettings:
    """Tests for update_all_repo_settings convenience function.

    CodeQL default setup is checked by :func:`disable_codeql_default_setup`, not
    skipped: CodeQL scanning itself still runs from the committed
    ``.github/workflows/codeql.yml`` workflow file the template generator copies
    into every new repository, but a repo that synced the template after already
    using GitHub's own CodeQL default setup needs that switched off too (#431, #1034).
    """

    def test_update_all_repo_settings_success(self) -> None:
        """Test that update_all_repo_settings calls all configuration functions, in order."""
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.check_admin_access",
                return_value=True,
            ) as mock_admin,
            patch(
                "tools.pyproject_template.repo_settings.configure_repository_settings",
                return_value=True,
            ) as mock_repo,
            patch(
                "tools.pyproject_template.repo_settings.configure_branch_protection",
                return_value=True,
            ) as mock_branch,
            patch(
                "tools.pyproject_template.repo_settings.configure_actions_event_policy",
                return_value=True,
            ) as mock_policy,
            patch(
                "tools.pyproject_template.repo_settings.disable_codeql_default_setup",
                return_value=True,
            ) as mock_codeql,
            patch(
                "tools.pyproject_template.repo_settings.sync_labels_from_file",
                return_value=True,
            ) as mock_labels,
            patch(
                "tools.pyproject_template.repo_settings.enable_github_pages",
                return_value=True,
            ) as mock_pages,
        ):
            result = update_all_repo_settings(
                repo_full="user/repo",
                description="Description",
            )

            assert result is True
            mock_admin.assert_called_once()
            mock_repo.assert_called_once()
            mock_branch.assert_called_once()
            mock_policy.assert_called_once()
            mock_codeql.assert_called_once()
            mock_labels.assert_called_once()
            mock_pages.assert_called_once()

    def test_update_all_repo_settings_partial_failure(self) -> None:
        """Test that update_all_repo_settings returns False if any step fails."""
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.check_admin_access",
                return_value=True,
            ),
            patch(
                "tools.pyproject_template.repo_settings.configure_repository_settings",
                return_value=True,
            ),
            patch(
                "tools.pyproject_template.repo_settings.configure_branch_protection",
                return_value=False,  # This one fails
            ),
            patch(
                "tools.pyproject_template.repo_settings.configure_actions_event_policy",
                return_value=True,
            ),
            patch(
                "tools.pyproject_template.repo_settings.disable_codeql_default_setup",
                return_value=True,
            ),
            patch(
                "tools.pyproject_template.repo_settings.sync_labels_from_file",
                return_value=True,
            ),
            patch(
                "tools.pyproject_template.repo_settings.enable_github_pages",
                return_value=True,
            ),
        ):
            result = update_all_repo_settings(
                repo_full="user/repo",
                description="Description",
            )

            assert result is False

    def test_update_all_repo_settings_stops_when_admin_check_fails(self) -> None:
        """A failed admin check returns False before any other step runs (#1034)."""
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        with (
            patch(
                "tools.pyproject_template.repo_settings.check_admin_access",
                return_value=False,
            ) as mock_admin,
            patch(
                "tools.pyproject_template.repo_settings.configure_repository_settings",
            ) as mock_repo,
            patch(
                "tools.pyproject_template.repo_settings.configure_branch_protection",
            ) as mock_branch,
            patch(
                "tools.pyproject_template.repo_settings.configure_actions_event_policy",
            ) as mock_policy,
            patch(
                "tools.pyproject_template.repo_settings.disable_codeql_default_setup",
            ) as mock_codeql,
            patch(
                "tools.pyproject_template.repo_settings.sync_labels_from_file",
            ) as mock_labels,
            patch(
                "tools.pyproject_template.repo_settings.enable_github_pages",
            ) as mock_pages,
        ):
            result = update_all_repo_settings(
                repo_full="user/repo",
                description="Description",
            )

            assert result is False
            mock_admin.assert_called_once()
            mock_repo.assert_not_called()
            mock_branch.assert_not_called()
            mock_policy.assert_not_called()
            mock_codeql.assert_not_called()
            mock_labels.assert_not_called()
            mock_pages.assert_not_called()

    def test_policy_failure_does_not_stop_later_steps(self) -> None:
        """A failed Actions policy step still runs the rest, and the result is False."""
        from tools.pyproject_template.repo_settings import update_all_repo_settings

        base = "tools.pyproject_template.repo_settings."
        with (
            patch(base + "check_admin_access", return_value=True),
            patch(base + "configure_repository_settings", return_value=True),
            patch(base + "configure_branch_protection", return_value=True),
            patch(base + "configure_actions_event_policy", return_value=False),
            patch(base + "disable_codeql_default_setup", return_value=True) as mock_codeql,
            patch(base + "sync_labels_from_file", return_value=True) as mock_labels,
            patch(base + "enable_github_pages", return_value=True) as mock_pages,
        ):
            result = update_all_repo_settings(repo_full="user/repo", description="d")

        assert result is False
        mock_codeql.assert_called_once()
        mock_labels.assert_called_once()
        mock_pages.assert_called_once()


class TestSettingsFileMatchesCode:
    """The committed settings file carries the values the code holds today (#1487).

    Temporary: removed together with the constants once the file is what is applied.
    """

    def test_ruleset_equals_main_ruleset(self) -> None:
        from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, load_repo_settings
        from tools.pyproject_template.repo_settings import MAIN_RULESET

        root = Path(__file__).resolve().parents[2]
        settings = load_repo_settings(root / DEFAULT_SETTINGS_FILE)
        assert list(settings.rulesets) == [MAIN_RULESET]

    def test_repository_keys_equal_managed_settings(self) -> None:
        from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, load_repo_settings
        from tools.pyproject_template.repo_settings import MANAGED_REPOSITORY_SETTINGS

        root = Path(__file__).resolve().parents[2]
        settings = load_repo_settings(root / DEFAULT_SETTINGS_FILE)
        assert set(settings.repository) == {*MANAGED_REPOSITORY_SETTINGS, "allow_forking"}

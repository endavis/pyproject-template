"""Tests for setup_repo.py repository setup functionality."""

from __future__ import annotations

import contextlib
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


class TestRepositorySetup:
    """Tests for RepositorySetup class."""

    def test_init_creates_empty_config(self) -> None:
        """Test that __init__ creates empty config dict."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()
        assert setup.config == {}
        assert setup.start_dir is not None

    def test_template_full_is_set(self) -> None:
        """Test that TEMPLATE_FULL is set from utils."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        assert RepositorySetup.TEMPLATE_FULL == "endavis/pyproject-template"

    def test_print_banner_outputs_text(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Test that print_banner outputs the welcome message."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()
        setup.print_banner()

        captured = capsys.readouterr()
        assert "Python Project Template" in captured.out
        assert "Repository Setup" in captured.out

    def test_check_requirements_fails_without_git(self) -> None:
        """Test that check_requirements exits if git is not installed."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.command_exists", return_value=False),
            pytest.raises(SystemExit),
        ):
            setup.check_requirements()

    def test_check_requirements_fails_without_gh(self) -> None:
        """Test that check_requirements exits if gh CLI is not installed."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        def mock_command_exists(cmd: str) -> bool:
            return cmd == "git"  # git exists, gh doesn't

        with (
            patch(
                "tools.pyproject_template.setup_repo.command_exists",
                side_effect=mock_command_exists,
            ),
            pytest.raises(SystemExit),
        ):
            setup.check_requirements()

    def test_check_requirements_fails_without_gh_auth(self) -> None:
        """Test that check_requirements exits if gh is not authenticated."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.command_exists", return_value=True),
            # `gh --version` runs before the auth check, so it must be mocked or
            # the test shells out to the real binary (#710).
            patch(
                "tools.pyproject_template.setup_repo.subprocess.run",
                return_value=MagicMock(stdout="gh version 0.0.0\n"),
            ),
            patch(
                "tools.pyproject_template.setup_repo.GitHubCLI.is_authenticated",
                return_value=False,
            ),
            pytest.raises(SystemExit),
        ):
            setup.check_requirements()

    def test_check_requirements_passes_with_all_requirements(self) -> None:
        """Test that check_requirements passes when all requirements met."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        versions = {
            "gh": "gh version 2.0.0\n",
            "git": "git version 2.40.0\n",
            "uv": "uv 0.5.0\n",
        }

        def _fake_run(cmd: list[str], *_a: object, **_kw: object) -> MagicMock:
            return MagicMock(stdout=versions[cmd[0]])

        with (
            patch("tools.pyproject_template.setup_repo.command_exists", return_value=True),
            # gh, git and uv are each invoked for their version string. Without
            # this the test shells out to all three real binaries (#710).
            patch(
                "tools.pyproject_template.setup_repo.subprocess.run", side_effect=_fake_run
            ) as mock_run,
            patch(
                "tools.pyproject_template.setup_repo.GitHubCLI.is_authenticated",
                return_value=True,
            ),
            patch.object(setup, "_check_token_permissions"),
        ):
            setup.check_requirements()

        # Assert what it actually did, rather than only that it did not raise.
        assert [call.args[0][0] for call in mock_run.call_args_list] == ["gh", "git", "uv"]

    def test_gather_inputs_with_git_config(self) -> None:
        """Test that gather_inputs uses git config values as defaults."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        def mock_get_git_config(key: str, default: str = "") -> str:
            configs = {
                "user.name": "Test User",
                "user.email": "test@example.com",
            }
            return configs.get(key, default)

        def mock_prompt(_question: str, default: str = "") -> str:
            # Return defaults for all prompts
            return default if default else "test_value"

        # Track calls to prompt_confirm to return appropriate values
        confirm_calls = []

        def mock_prompt_confirm(_question: str, default: bool = False) -> bool:
            confirm_calls.append(True)
            if len(confirm_calls) == 1:
                return False  # "Create in organization?" -> No
            if len(confirm_calls) == 2:
                return True  # "Make repository public?" -> Yes
            return True  # "Proceed with these settings?" -> Yes

        mock_api_response = {"login": "testuser"}

        with (
            patch(
                "tools.pyproject_template.setup_repo.get_git_config",
                side_effect=mock_get_git_config,
            ),
            patch(
                "tools.pyproject_template.setup_repo.prompt",
                side_effect=mock_prompt,
            ),
            patch(
                "tools.pyproject_template.setup_repo.prompt_confirm",
                side_effect=mock_prompt_confirm,
            ),
            patch(
                "tools.pyproject_template.setup_repo.GitHubCLI.api",
                return_value=mock_api_response,
            ),
        ):
            setup.gather_inputs()

            assert setup.config["author_name"] == "Test User"
            assert setup.config["author_email"] == "test@example.com"
            assert setup.config["repo_owner"] == "testuser"


class TestCleanupTemplateSuite:
    """Tests for RepositorySetup.cleanup_template_suite().

    These tests cover the auto-removal of the template management suite
    from spawned consumer projects (issue #465). They mock
    ``cleanup_template_files`` and ``subprocess.run`` so no real filesystem
    or git effects occur.
    """

    def _make_cleanup_result(
        self,
        *,
        deleted_files: list[Path] | None = None,
        deleted_dirs: list[Path] | None = None,
    ) -> MagicMock:
        """Build a CleanupResult-compatible mock.

        ``cleanup_template_files`` returns a ``CleanupResult`` (NamedTuple).
        Only ``deleted_files`` and ``deleted_dirs`` are consulted by
        ``cleanup_template_suite``; supplying a MagicMock with those
        attributes is sufficient.
        """
        result = MagicMock()
        result.deleted_files = deleted_files or []
        result.deleted_dirs = deleted_dirs or []
        result.failed = []
        result.mkdocs_updated = False
        return result

    def test_cleanup_invokes_cleanup_template_files_with_all_mode(self) -> None:
        """cleanup_template_suite() passes CleanupMode.ALL to cleanup_template_files."""
        from tools.pyproject_template.setup_repo import CleanupMode, RepositorySetup

        setup = RepositorySetup()

        # Simulate at least one deleted file so the git path is exercised.
        fake_result = self._make_cleanup_result(deleted_files=[Path("bootstrap.py")])

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ) as mock_cleanup,
            patch("tools.pyproject_template.setup_repo.subprocess.run"),
        ):
            setup.cleanup_template_suite()

        # Assert it was called exactly once with CleanupMode.ALL.
        mock_cleanup.assert_called_once()
        _, kwargs = mock_cleanup.call_args
        args = mock_cleanup.call_args.args
        assert args[0] == CleanupMode.ALL
        # root is passed as a keyword argument.
        assert "root" in kwargs

    def test_cleanup_uses_current_working_directory_as_root(self) -> None:
        """cleanup_template_suite() passes Path.cwd() as the root."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        fake_result = self._make_cleanup_result(deleted_files=[Path("bootstrap.py")])

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ) as mock_cleanup,
            patch("tools.pyproject_template.setup_repo.subprocess.run"),
        ):
            setup.cleanup_template_suite()

        _, kwargs = mock_cleanup.call_args
        assert kwargs["root"] == Path.cwd()

    def test_cleanup_commits_and_pushes_after_successful_cleanup(self) -> None:
        """After deletions, cleanup_template_suite() stages, commits, and pushes."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        fake_result = self._make_cleanup_result(
            deleted_files=[Path("bootstrap.py")],
            deleted_dirs=[Path("tools/pyproject_template")],
        )

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ),
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
        ):
            setup.cleanup_template_suite()

        # Collect the first positional argument (the command list) for each call.
        commands = [call.args[0] for call in mock_run.call_args_list]

        # Verify add -A was called.
        assert any(cmd[:2] == ["git", "add"] and "-A" in cmd for cmd in commands), (
            f"Expected 'git add -A' in commands, got: {commands}"
        )

        # Verify commit --no-verify was called with the expected subject.
        commit_calls = [
            cmd for cmd in commands if len(cmd) >= 3 and cmd[0] == "git" and cmd[1] == "commit"
        ]
        assert commit_calls, f"Expected 'git commit' call, got: {commands}"
        commit_cmd = commit_calls[0]
        assert "--no-verify" in commit_cmd
        # The commit message is the argument after -m.
        assert "-m" in commit_cmd
        msg_index = commit_cmd.index("-m") + 1
        assert "chore: remove template management suite" in commit_cmd[msg_index]

        # Verify push was called.
        assert ["git", "push"] in commands, f"Expected 'git push' in commands, got: {commands}"

    def _commands(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, commit: bool
    ) -> list[list[str]]:
        """Run cleanup_template_suite() in *tmp_path* and return the git commands it ran."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        monkeypatch.chdir(tmp_path)
        exclude = tmp_path / ".config" / "pyproject_template" / "sync-exclude.toml"
        exclude.parent.mkdir(parents=True)
        exclude.write_text('exclude = ["bootstrap.py"]\n', encoding="utf-8")
        (exclude.parent / "settings.toml").write_text("# carried over\n", encoding="utf-8")
        setup = RepositorySetup()
        setup.template_commit = ("a" * 40, "2026-01-02") if commit else None
        fake_result = self._make_cleanup_result(deleted_files=[Path("bootstrap.py")])
        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ),
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
        ):
            setup.cleanup_template_suite()
        return [call.args[0] for call in mock_run.call_args_list]

    def test_commit_holds_settings_and_sync_exclude(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both kept files are force-added, and a carried-over settings.toml is replaced (#1406)."""
        commands = self._commands(tmp_path, monkeypatch, commit=True)

        forced = [cmd[-1] for cmd in commands if cmd[:3] == ["git", "add", "-f"]]
        assert forced == [
            ".config/pyproject_template/settings.toml",
            ".config/pyproject_template/sync-exclude.toml",
        ]
        settings = (tmp_path / ".config" / "pyproject_template" / "settings.toml").read_text(
            encoding="utf-8"
        )
        assert "carried over" not in settings
        assert "a" * 40 in settings

    def test_commit_holds_only_sync_exclude_without_a_template_lookup(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands = self._commands(tmp_path, monkeypatch, commit=False)

        forced = [cmd[-1] for cmd in commands if cmd[:3] == ["git", "add", "-f"]]
        assert forced == [".config/pyproject_template/sync-exclude.toml"]
        assert any(cmd[:2] == ["git", "commit"] for cmd in commands)

    def test_cleanup_skips_commit_when_nothing_was_deleted(self) -> None:
        """cleanup_template_suite() does not commit when no files were deleted.

        Guards against an empty git commit when a consumer re-runs setup on a
        project that has already been cleaned.
        """
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        # No deletions performed.
        fake_result = self._make_cleanup_result()

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ),
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
        ):
            setup.cleanup_template_suite()

        # No git subprocess calls should have been made.
        assert mock_run.call_count == 0

    def test_cleanup_logs_warning_and_does_not_raise_on_failure(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """cleanup_template_suite() swallows exceptions rather than re-raising.

        A cleanup failure must not block the user from using their freshly
        spawned repository, so the method must log a warning and return
        normally.
        """
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                side_effect=OSError("permission denied"),
            ),
            patch("tools.pyproject_template.setup_repo.subprocess.run"),
        ):
            # Must not raise.
            setup.cleanup_template_suite()

        captured = capsys.readouterr()
        combined = captured.out + captured.err
        # Warning text should surface the exception.
        assert "Template suite cleanup failed" in combined
        assert "permission denied" in combined

    def test_cleanup_logs_warning_when_git_commit_fails(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """cleanup_template_suite() handles subprocess failures defensively."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        fake_result = self._make_cleanup_result(deleted_files=[Path("bootstrap.py")])

        def mock_run(cmd: list[str], **_kwargs: object) -> object:
            if len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "commit":
                raise subprocess.CalledProcessError(1, cmd, b"", b"hook rejected")
            return MagicMock(returncode=0)

        with (
            patch(
                "tools.pyproject_template.setup_repo.cleanup_template_files",
                return_value=fake_result,
            ),
            patch("tools.pyproject_template.setup_repo.subprocess.run", side_effect=mock_run),
        ):
            # Must not raise.
            setup.cleanup_template_suite()

        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "Template suite cleanup failed" in combined


class TestRunOrder:
    """Tests for RepositorySetup.run() ordering.

    The critical ordering requirement introduced by issue #465 is that
    ``cleanup_template_suite`` must run AFTER the development environment
    is set up (so ``doit code_check`` still has the template tests available)
    and BEFORE the manual steps are printed (so the printed summary
    reflects the cleaned tree).
    """

    def test_run_invokes_cleanup_between_env_setup_and_manual_steps(self) -> None:
        """run() calls cleanup_template_suite() between env-setup and manual-steps."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        # Track the order that the orchestration methods are called.
        call_order: list[str] = []

        def make_tracker(name: str) -> object:
            def _tracked(*_args: object, **_kwargs: object) -> None:
                call_order.append(name)

            return _tracked

        # Patch every orchestration step on the instance. We use
        # ``patch.object`` so each MagicMock records on the ``setup``
        # instance without polluting other tests.
        with (
            patch.object(setup, "print_banner", side_effect=make_tracker("print_banner")),
            patch.object(
                setup, "check_requirements", side_effect=make_tracker("check_requirements")
            ),
            patch.object(setup, "gather_inputs", side_effect=make_tracker("gather_inputs")),
            patch.object(
                setup,
                "create_github_repository",
                side_effect=make_tracker("create_github_repository"),
            ),
            patch.object(
                setup,
                "configure_repository_settings",
                side_effect=make_tracker("configure_repository_settings"),
            ),
            patch.object(
                setup,
                "configure_branch_protection",
                side_effect=make_tracker("configure_branch_protection"),
            ),
            patch.object(setup, "replicate_labels", side_effect=make_tracker("replicate_labels")),
            patch.object(
                setup, "enable_github_pages", side_effect=make_tracker("enable_github_pages")
            ),
            patch.object(setup, "clone_repository", side_effect=make_tracker("clone_repository")),
            patch.object(
                setup,
                "configure_placeholders",
                side_effect=make_tracker("configure_placeholders"),
            ),
            patch.object(
                setup,
                "setup_development_environment",
                side_effect=make_tracker("setup_development_environment"),
            ),
            patch.object(
                setup,
                "configure_actions_event_policy",
                side_effect=make_tracker("configure_actions_event_policy"),
            ),
            patch.object(
                setup,
                "cleanup_template_suite",
                side_effect=make_tracker("cleanup_template_suite"),
            ),
            patch.object(
                setup,
                "verify_post_cleanup",
                side_effect=make_tracker("verify_post_cleanup"),
            ),
            patch.object(
                setup, "print_manual_steps", side_effect=make_tracker("print_manual_steps")
            ),
        ):
            setup.run()

        # cleanup_template_suite must appear after setup_development_environment
        # and before print_manual_steps.
        assert "setup_development_environment" in call_order
        assert "cleanup_template_suite" in call_order
        assert "verify_post_cleanup" in call_order
        assert "print_manual_steps" in call_order

        env_idx = call_order.index("setup_development_environment")
        cleanup_idx = call_order.index("cleanup_template_suite")
        verify_idx = call_order.index("verify_post_cleanup")
        manual_idx = call_order.index("print_manual_steps")

        policy_idx = call_order.index("configure_actions_event_policy")
        assert env_idx < policy_idx < cleanup_idx, (
            f"Expected setup_development_environment < configure_actions_event_policy < "
            f"cleanup_template_suite, got order: {call_order}"
        )

        assert env_idx < cleanup_idx < verify_idx < manual_idx, (
            f"Expected setup_development_environment < cleanup_template_suite < "
            f"verify_post_cleanup < print_manual_steps, got order: {call_order}"
        )

    def test_run_applies_branch_rules_after_last_push_to_main(self) -> None:
        """run() applies the branch rules after cleanup_template_suite (#1403).

        cleanup_template_suite is the wizard's last push to main; the rules
        require signed commits and a pull request, so applying them earlier
        would reject that push.
        """
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()
        call_order: list[str] = []
        steps = [
            "print_banner",
            "check_requirements",
            "gather_inputs",
            "create_github_repository",
            "configure_repository_settings",
            "configure_branch_protection",
            "replicate_labels",
            "enable_github_pages",
            "clone_repository",
            "configure_placeholders",
            "setup_development_environment",
            "configure_actions_event_policy",
            "cleanup_template_suite",
            "verify_post_cleanup",
            "print_manual_steps",
        ]
        with contextlib.ExitStack() as stack:
            for name in steps:
                stack.enter_context(
                    patch.object(setup, name, side_effect=lambda n=name: call_order.append(n))
                )
            setup.run()

        assert call_order.index("cleanup_template_suite") < call_order.index(
            "configure_branch_protection"
        ), call_order
        assert call_order.index("configure_branch_protection") < call_order.index(
            "verify_post_cleanup"
        ), call_order


class TestVerifyPostCleanup:
    """Tests for RepositorySetup.verify_post_cleanup().

    Issue #469: after ``cleanup_template_suite`` removes ``bootstrap.py``
    and the template management suite, any doit task that referenced those
    files becomes broken. ``verify_post_cleanup`` re-runs ``doit code_check`` to
    surface the failure in the spawned repo. It must be LENIENT — log a
    diagnostic and return without raising or ``sys.exit`` — so the wizard
    still reaches ``print_manual_steps`` and the user sees the final
    instructions.
    """

    def test_runs_doit_check_in_current_directory(self) -> None:
        """verify_post_cleanup invokes ``uv run doit code_check``."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            setup.verify_post_cleanup()

        assert mock_run.call_count == 1
        # Grab the command argument (first positional) from the call.
        cmd = mock_run.call_args.args[0]
        assert cmd == ["uv", "run", "doit", "code_check"]

    def test_success_emits_success_message_and_does_not_raise(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """When doit code_check returns 0, method returns silently with a success message."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            # Must not raise.
            setup.verify_post_cleanup()

        # Output should include the success marker but NOT the failure
        # diagnostic.
        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "Post-cleanup validation checks passed" in combined
        assert "Validation failed *after* cleanup" not in combined

    def test_failure_logs_diagnostic_and_does_not_raise(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """When doit code_check returns non-zero, method logs diagnostic and returns.

        The diagnostic marker ``Validation failed *after* cleanup`` must
        appear in the output so the user can correlate the failure with
        the post-cleanup phase.
        """
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1)
            # Must not raise — no SystemExit, no other exception.
            setup.verify_post_cleanup()

        captured = capsys.readouterr()
        combined = captured.out + captured.err
        # Specific diagnostic marker we can assert on.
        assert "Validation failed *after* cleanup" in combined

    def test_failure_does_not_call_sys_exit(self) -> None:
        """verify_post_cleanup must not sys.exit on failure.

        Issue #469 explicitly requires lenient handling because the GitHub
        repo has already been created and partially configured — forcing
        an exit would leave the user stranded with no path to the manual
        steps summary.
        """
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
            patch("tools.pyproject_template.setup_repo.sys.exit") as mock_exit,
        ):
            mock_run.return_value = MagicMock(returncode=1)
            setup.verify_post_cleanup()

        mock_exit.assert_not_called()

    def test_filenotfounderror_handled_gracefully(self, capsys: pytest.CaptureFixture[str]) -> None:
        """If ``uv`` is missing from PATH, surface a diagnostic but do not raise."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with patch(
            "tools.pyproject_template.setup_repo.subprocess.run",
            side_effect=FileNotFoundError("uv not found"),
        ):
            # Must not raise.
            setup.verify_post_cleanup()

        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert "Validation failed *after* cleanup" in combined


class TestConfigurePlaceholdersTemplateTestsRemoval:
    """Tests for RepositorySetup.configure_placeholders() template-tests removal.

    Issue #463: spawned consumer projects must not ship with the template-only
    test suite. Issue #731 narrowed *which* tests that means: the wizard sheds
    ``TEMPLATE_OWNED_TEST_FILES`` and keeps the suites covering ``tools/doit/``
    and ``tools/hooks/``, because that code ships to the spawned project and is
    measured by its coverage gate. Removing the directory wholesale left the
    generated project failing its own first CI run.

    This verifies the narrowed contract and that shedding is a no-op when
    ``tests/template/`` is absent.
    """

    @staticmethod
    def _minimum_config() -> dict[str, str]:
        """Return the minimum config dict ``configure_placeholders()`` requires."""
        return {
            "repo_owner": "testuser",
            "repo_name": "Test Project",
            "package_name": "test_pkg",
            "pypi_name": "test-pkg",
            "description": "A test project",
            "author_name": "Test Author",
            "author_email": "test@example.com",
        }

    def test_configure_placeholders_sheds_template_owned_tests_only(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """configure_placeholders() sheds the owned list and keeps tooling tests."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        # Simulate a cloned consumer project: one template-owned test and one
        # test covering tools/doit/, which ships to the spawned project.
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "package_name"\n', encoding="utf-8"
        )
        template_tests_dir = tmp_path / "tests" / "template"
        template_tests_dir.mkdir(parents=True)
        (template_tests_dir / "__init__.py").write_text("", encoding="utf-8")
        (template_tests_dir / "test_cleanup.py").write_text("# template test", encoding="utf-8")
        (template_tests_dir / "test_doit_adr.py").write_text("# tooling test", encoding="utf-8")

        monkeypatch.chdir(tmp_path)

        setup = RepositorySetup()
        setup.config = self._minimum_config()

        # Mock subprocess.run so git add/commit/push does not execute.
        with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            setup.configure_placeholders()

        assert not (template_tests_dir / "test_cleanup.py").exists(), (
            "template-owned tests should have been shed by configure_placeholders()"
        )
        assert (template_tests_dir / "test_doit_adr.py").exists(), (
            "tests covering tools/doit/ must survive — that code ships downstream (#731)"
        )
        # The parent tests/ directory should still exist.
        assert (tmp_path / "tests").exists()

    def test_configure_placeholders_noop_when_tests_template_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """configure_placeholders() does not raise when tests/template/ is absent."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "package_name"\n', encoding="utf-8"
        )
        # No tests/template/ directory; just an empty tests/ directory.
        (tmp_path / "tests").mkdir()

        monkeypatch.chdir(tmp_path)

        setup = RepositorySetup()
        setup.config = self._minimum_config()

        with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            # Must not raise even though tests/template/ does not exist.
            setup.configure_placeholders()

        assert (tmp_path / "tests").exists()
        assert not (tmp_path / "tests" / "template").exists()
        # Configuration ran: the package name was substituted.
        assert 'name = "test-pkg"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")


class TestCheckTokenPermissions:
    """Hermetic tests for ``_check_token_permissions``.

    These exist because the branch was previously reached only incidentally,
    through a test that shells out to the *real* ``gh auth status``. That made
    coverage depend on the developer's GitHub auth state: on a machine holding
    a PAT the warning branch ran, on CI it did not, and the reported percentage
    differed by 34 statements between the two. Mocking the subprocess pins the
    behaviour so both branches are exercised everywhere.
    """

    def test_warns_when_token_is_a_fine_grained_pat(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A ``github_pat_`` token prints the required-permissions guidance."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
            patch("tools.pyproject_template.setup_repo.prompt_confirm", return_value=True),
        ):
            mock_run.return_value = MagicMock(stderr="Token: github_pat_xxx", stdout="")
            setup._check_token_permissions()

        out = capsys.readouterr().out
        assert "Personal Access Token" in out
        assert "Administration: Read and write" in out

    def test_warns_when_token_is_an_oauth_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        """A ``gho_`` token takes the same branch — the check ORs both markers."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
            patch("tools.pyproject_template.setup_repo.prompt_confirm", return_value=True),
        ):
            mock_run.return_value = MagicMock(stderr="", stdout="Token: gho_xxx")
            setup._check_token_permissions()

        assert "Personal Access Token" in capsys.readouterr().out

    def test_exits_when_permissions_are_not_confirmed(self) -> None:
        """Declining the confirmation aborts setup rather than continuing."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
            patch("tools.pyproject_template.setup_repo.prompt_confirm", return_value=False),
            pytest.raises(SystemExit) as exc_info,
        ):
            mock_run.return_value = MagicMock(stderr="github_pat_xxx", stdout="")
            setup._check_token_permissions()

        assert exc_info.value.code == 1

    def test_accepts_an_unrecognised_token_without_prompting(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Output carrying neither marker is reported as OAuth and never prompts."""
        from tools.pyproject_template.setup_repo import RepositorySetup

        setup = RepositorySetup()

        with (
            patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run,
            patch("tools.pyproject_template.setup_repo.prompt_confirm") as mock_confirm,
        ):
            mock_run.return_value = MagicMock(stderr="Logged in to github.com", stdout="")
            setup._check_token_permissions()

        mock_confirm.assert_not_called()
        assert "OAuth" in capsys.readouterr().out

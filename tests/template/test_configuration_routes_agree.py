"""The new-project wizard and ``configure.py`` configure a project the same way (#1405).

``RepositorySetup.configure_placeholders`` used to carry its own copy of the
replacement logic, and the copy drifted from ``configure.run_configure``. It now
calls ``run_configure``; these tests keep it that way and cover the steps around
it: the template sync record, the stop on a failed configuration, and the order
``manage.py create`` runs its steps in.

Template-owned: it targets code the wizards shed. No test here touches the network;
GitHub and the template lookup are mocked, and git runs against ``tmp_path`` repos.
"""

from __future__ import annotations

import ast
import contextlib
import importlib
import shlex
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from tools.pyproject_template import manage as manage_module
from tools.pyproject_template import setup_repo as wizard_module
from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files
from tools.pyproject_template.configure import run_configure

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_RECORD = ".config/pyproject_template/settings.toml"
TEMPLATE_COMMIT = ("a" * 40, "2026-01-02")

_real_run = subprocess.run


def _git(cwd: Path, *args: str) -> str:
    result = _real_run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "commit.gpgsign", "false")
    _git(path, "config", "tag.gpgsign", "false")


def _copy_tracked_tree(dest: Path) -> None:
    listing = _real_run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True, capture_output=True
    ).stdout.decode()
    for rel in filter(None, listing.split("\0")):
        src = REPO_ROOT / rel
        if not src.is_file():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(src.read_bytes())
    _init_repo(dest)
    _git(dest, "add", "-A")
    _git(dest, "commit", "-q", "--no-verify", "-m", "chore: template snapshot")


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def _config(owner: str) -> dict[str, str]:
    return {
        "repo_owner": owner,
        "repo_name": "my-tool",
        "repo_full": f"{owner}/my-tool",
        "package_name": "mytool",
        "pypi_name": "my-tool",
        "description": "A tool",
        "author_name": "Ann Author",
        "author_email": "ann@example.org",
        "visibility": "public",
    }


def _defaults(config: dict[str, str]) -> dict[str, str]:
    return {
        "project_name": config["repo_name"],
        "package_name": config["package_name"],
        "pypi_name": config["pypi_name"],
        "description": config["description"],
        "author_name": config["author_name"],
        "author_email": config["author_email"],
        "maintainer_name": config["author_name"],
        "maintainer_email": config["author_email"],
        "github_user": config["repo_owner"],
        "github_repo": config["repo_name"],
    }


@pytest.fixture(scope="module")
def template_copy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One committed copy of the tracked tree, copied again for each route."""
    root = tmp_path_factory.mktemp("template") / "tree"
    _copy_tracked_tree(root)
    return root


def _run_wizard_route(tree: Path, config: dict[str, str], pushes: list[list[str]]) -> None:
    def fake_run(
        cmd: list[str], *, check: bool = False, **_ignored: object
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["git", "push"]:
            pushes.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return _real_run(cmd, check=check, capture_output=True, text=True)

    setup = wizard_module.RepositorySetup()
    setup.config = dict(config)
    with patch("tools.pyproject_template.setup_repo.subprocess.run", side_effect=fake_run):
        setup.configure_placeholders()


@pytest.mark.parametrize("owner", ["my-org", "exampleuser"])
def test_wizard_and_configure_produce_the_same_project(
    template_copy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: str
) -> None:
    """Route A (the wizard) and route B (``run_configure``) end with identical trees."""
    config = _config(owner)
    route_a, route_b = tmp_path / "a", tmp_path / "b"
    _clone_tree(template_copy, route_a)
    _clone_tree(template_copy, route_b)

    pushes: list[list[str]] = []
    monkeypatch.chdir(route_a)
    _run_wizard_route(route_a, config, pushes)

    monkeypatch.chdir(route_b)
    assert run_configure(auto=True, yes=True, defaults=_defaults(config)) == 0

    for route in (route_a, route_b):
        cleanup_template_files(CleanupMode.ALL, root=route)

    snap_a, snap_b = _snapshot(route_a), _snapshot(route_b)
    assert snap_a.keys() == snap_b.keys()
    differing = [name for name in snap_a if snap_a[name] != snap_b[name]]
    assert not differing

    # Equality alone would pass if both routes were wrong.
    root_commit = _git(route_a, "rev-list", "--max-parents=0", "HEAD").splitlines()[0]
    assert _git(route_a, "rev-parse", "v0.0.0^{commit}") == root_commit
    assert _git(route_b, "rev-parse", "v0.0.0^{commit}") == root_commit
    assert pushes == [["git", "push"]], "a plain push sends no tags"

    readme = snap_a["README.md"].decode()
    assert "README.template.md" not in snap_a
    assert "my-tool" in readme
    pyproject = snap_a["pyproject.toml"].decode()
    assert 'name = "my-tool"' in pyproject
    for name, content in snap_a.items():
        if name.startswith("examples/") and name.endswith(".py"):
            ast.parse(content.decode(), filename=name)
    assert "username: str" in snap_a["examples/api/schemas.py"].decode()
    issue_config = snap_a[".github/ISSUE_TEMPLATE/config.yml"].decode()
    assert f"https://github.com/{owner}/my-tool/discussions" in issue_config
    codeowners = snap_a[".github/CODEOWNERS"].decode()
    assert f"* @{owner}" in codeowners
    assert "@username" not in codeowners
    assert "ann@example.org" in snap_a[".github/SECURITY.md"].decode()
    assert "security@example.com" not in snap_a[".github/SECURITY.md"].decode()


def _clone_tree(source: Path, dest: Path) -> None:
    """Copy *source* (a committed tree) into *dest* with its git history."""
    _real_run(["git", "clone", "-q", str(source), str(dest)], check=True, capture_output=True)
    _git(dest, "config", "user.name", "Test")
    _git(dest, "config", "user.email", "test@example.com")
    _git(dest, "config", "commit.gpgsign", "false")
    _git(dest, "config", "tag.gpgsign", "false")


# ---------------------------------------------------------------------------
# The steps around configuration, run through both routes.
# ---------------------------------------------------------------------------

STEPS = (
    "print_banner",
    "check_requirements",
    "configure_repository_settings",
    "replicate_labels",
    "enable_github_pages",
    "clone_repository",
    "configure_placeholders",
    "setup_development_environment",
    "configure_actions_event_policy",
    "cleanup_template_suite",
    "configure_branch_protection",
    "verify_post_cleanup",
    "print_manual_steps",
)


def _manage_setup_module() -> ModuleType:
    """The ``setup_repo`` module ``manage.py`` imports (top-level, not the package's)."""
    return importlib.import_module("setup_repo")


def _manager(config: dict[str, str]) -> MagicMock:
    manager = MagicMock()
    manager.settings.github_user = config["repo_owner"]
    manager.settings.github_repo = config["repo_name"]
    manager.settings.description = config["description"]
    manager.settings.package_name = config["package_name"]
    manager.settings.pypi_name = config["pypi_name"]
    manager.settings.author_name = config["author_name"]
    manager.settings.author_email = config["author_email"]
    return manager


def _drive(route: str, config: dict[str, str]) -> int:
    """Run one full creation through *route*, with the steps already patched."""
    if route == "wizard":
        setup = wizard_module.RepositorySetup()
        setup.config = dict(config)
        with patch.object(setup, "gather_inputs"):
            try:
                setup.run()
            except SystemExit as e:
                return int(e.code) if isinstance(e.code, int) else 1
        return 0
    return int(manage_module.action_create_project(_manager(config), False))


def _module_for(route: str) -> ModuleType:
    return wizard_module if route == "wizard" else _manage_setup_module()


def _patch_steps(
    stack: contextlib.ExitStack, module: ModuleType, calls: list[str], skip: set[str]
) -> None:
    for name in STEPS:
        if name in skip:
            continue
        stack.enter_context(
            patch.object(
                module.RepositorySetup, name, side_effect=lambda *a, n=name, **k: calls.append(n)
            )
        )


def _prepared_clone(tmp_path: Path) -> tuple[Path, Path]:
    """A clone with a bare remote, holding a small template suite."""
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "-q", "--bare", "-b", "main")
    clone = tmp_path / "clone"
    _init_repo(clone)
    (clone / "bootstrap.py").write_text("# template\n", encoding="utf-8")
    (clone / "tools" / "pyproject_template").mkdir(parents=True)
    (clone / "tools" / "pyproject_template" / "utils.py").write_text("# t\n", encoding="utf-8")
    (clone / "README.md").write_text("# project\n", encoding="utf-8")
    (clone / ".config" / "pyproject_template").mkdir(parents=True)
    (clone / ".config" / "pyproject_template" / "settings.toml").write_text(
        "[template]\ncommit = 'old'\n", encoding="utf-8"
    )
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "--no-verify", "-m", "chore: initial")
    _git(clone, "remote", "add", "origin", str(remote))
    _git(clone, "push", "-q", "-u", "origin", "main")
    return clone, remote


@pytest.mark.parametrize("route", ["wizard", "manage"])
def test_sync_record_is_in_the_single_cleanup_commit(
    route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record lands in the cleanup commit on both routes, with no extra commit or push."""
    clone, remote = _prepared_clone(tmp_path)
    monkeypatch.chdir(clone)
    before = int(_git(clone, "rev-list", "--count", "HEAD"))
    module = _module_for(route)
    events: list[str] = []

    def fake_lookup() -> tuple[str, str]:
        events.append("lookup")
        return TEMPLATE_COMMIT

    def fake_api(*_a: object, **_k: object) -> None:
        events.append("create")

    with contextlib.ExitStack() as stack:
        _patch_steps(
            stack, module, events, skip={"cleanup_template_suite", "configure_branch_protection"}
        )
        stack.enter_context(patch.object(module, "get_template_latest_commit", fake_lookup))
        stack.enter_context(patch.object(module.GitHubCLI, "api", fake_api))
        stack.enter_context(patch("time.sleep"))
        stack.enter_context(
            patch.object(
                module.RepositorySetup,
                "configure_branch_protection",
                side_effect=lambda *a, **k: events.append(
                    f"rules:{_git(remote, 'rev-parse', 'main')}"
                ),
            )
        )
        assert _drive(route, _config("my-org")) == 0

    # The lookup is before the repository is created, not after the clone.
    assert events.index("lookup") < events.index("create") < events.index("clone_repository")

    assert int(_git(clone, "rev-list", "--count", "HEAD")) == before + 1
    changed = _git(clone, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert SETTINGS_RECORD in changed
    assert "bootstrap.py" in changed
    record = (clone / SETTINGS_RECORD).read_text(encoding="utf-8")
    assert TEMPLATE_COMMIT[0] in record
    assert TEMPLATE_COMMIT[1] in record
    assert not (clone / "bootstrap.py").exists()
    head = _git(clone, "rev-parse", "HEAD")
    assert _git(remote, "rev-parse", "main") == head
    # The rules are applied after that push, and nothing is pushed after them.
    assert events[-3:-1] == [f"rules:{head}", "verify_post_cleanup"]


@pytest.mark.parametrize("route", ["wizard", "manage"])
def test_failed_template_lookup_warns_and_leaves_no_record(
    route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, _remote = _prepared_clone(tmp_path)
    monkeypatch.chdir(clone)
    module = _module_for(route)
    with contextlib.ExitStack() as stack:
        _patch_steps(stack, module, [], skip={"cleanup_template_suite"})
        stack.enter_context(patch.object(module, "get_template_latest_commit", lambda: None))
        stack.enter_context(patch.object(module.GitHubCLI, "api", MagicMock()))
        stack.enter_context(patch("time.sleep"))
        assert _drive(route, _config("my-org")) == 0

    assert "template sync record" in capsys.readouterr().out
    assert not (clone / SETTINGS_RECORD).exists()
    # The suite's own .config directory was deleted and nothing replaced it.
    assert SETTINGS_RECORD not in _git(clone, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    assert "bootstrap.py" in _git(clone, "show", "--name-only", "--format=", "HEAD").splitlines()


@pytest.mark.parametrize("route", ["wizard", "manage"])
@pytest.mark.parametrize("failure", ["nonzero", "systemexit"])
def test_failed_configuration_stops_provisioning(
    route: str,
    failure: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone, remote = _prepared_clone(tmp_path)
    monkeypatch.chdir(clone)
    module = _module_for(route)
    calls: list[str] = []
    remote_head = _git(remote, "rev-parse", "main")
    local_head = _git(clone, "rev-parse", "HEAD")

    def broken(*_a: object, **_k: object) -> int:
        if failure == "systemexit":
            raise SystemExit("Missing required value")
        return 1

    with contextlib.ExitStack() as stack:
        _patch_steps(stack, module, calls, skip={"configure_placeholders"})
        stack.enter_context(patch.object(module, "run_configure", broken))
        stack.enter_context(patch.object(module, "get_template_latest_commit", lambda: None))
        stack.enter_context(patch.object(module.GitHubCLI, "api", MagicMock()))
        stack.enter_context(patch("time.sleep"))
        assert _drive(route, _config("my-org")) != 0

    for later in (
        "setup_development_environment",
        "configure_actions_event_policy",
        "cleanup_template_suite",
        "configure_branch_protection",
        "verify_post_cleanup",
        "print_manual_steps",
    ):
        assert later not in calls
    assert _git(clone, "rev-parse", "HEAD") == local_head
    assert _git(remote, "rev-parse", "main") == remote_head

    out = capsys.readouterr().out
    assert str(clone) in out
    assert "python tools/pyproject_template/manage.py configure" in out
    assert "python tools/pyproject_template/cleanup.py --all" in out
    assert "python tools/pyproject_template/manage.py repo" in out


def _printed_commands(output: str) -> list[list[str]]:
    return [
        shlex.split(line.strip())
        for line in output.splitlines()
        if line.strip().startswith("python tools/pyproject_template/")
    ]


def test_every_printed_command_is_accepted_by_the_real_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The commands a failed configuration prints parse against the tools' own CLIs."""
    from tools.pyproject_template import cleanup

    monkeypatch.chdir(tmp_path)
    setup = wizard_module.RepositorySetup()
    setup.config = _config("my-org")
    setup.report_configuration_failure(wizard_module.ConfigurationFailed("boom"))
    commands = _printed_commands(capsys.readouterr().out)
    assert [cmd[1] for cmd in commands] == [
        "tools/pyproject_template/manage.py",
        "tools/pyproject_template/cleanup.py",
        "tools/pyproject_template/manage.py",
    ]
    for cmd in commands:
        assert (REPO_ROOT / cmd[1]).is_file()

    configure_cmd, cleanup_cmd, repo_cmd = commands
    assert manage_module.parse_args(configure_cmd[2:]).command == "configure"
    assert manage_module.parse_args(repo_cmd[2:]).command == "repo"
    # cleanup.py parses sys.argv; --dry-run keeps the check from deleting anything.
    monkeypatch.setattr(sys, "argv", ["cleanup.py", *cleanup_cmd[2:], "--dry-run"])
    assert cleanup.main() == 0


def test_a_failure_after_configuring_does_not_print_the_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    setup = wizard_module.RepositorySetup()
    setup.config = _config("my-org")
    setup.report_configuration_failure(
        wizard_module.ConfigurationFailed("push failed", configured=True)
    )
    out = capsys.readouterr().out
    assert "manage.py configure" not in out
    assert "git push" in out


# ---------------------------------------------------------------------------
# Wizard inputs and manual steps
# ---------------------------------------------------------------------------


def test_gather_inputs_asks_again_after_an_invalid_email() -> None:
    emails = iter(["not-an-email", "ann@example.org"])
    asked: list[str] = []

    def fake_prompt(question: str, default: str = "") -> str:
        asked.append(question)
        if question == "Author email":
            return next(emails)
        return default or "x"

    with (
        patch.object(wizard_module, "prompt", fake_prompt),
        patch.object(wizard_module, "prompt_confirm", return_value=False) as confirm,
        patch.object(wizard_module.GitHubCLI, "api", return_value={"login": "me"}),
        patch.object(wizard_module, "get_git_config", return_value=""),
    ):
        confirm.side_effect = lambda question, default=False: question.startswith("Proceed")
        setup = wizard_module.RepositorySetup()
        setup.gather_inputs()

    assert asked.count("Author email") == 2
    assert setup.config["author_email"] == "ann@example.org"


def test_manual_steps_point_at_trusted_publishing_not_tokens(
    capsys: pytest.CaptureFixture[str],
) -> None:
    setup = wizard_module.RepositorySetup()
    setup.config = _config("my-org")
    setup.print_manual_steps()
    out = capsys.readouterr().out
    assert "repo_publish_setup" in out
    assert "PYPI_TOKEN" not in out
    assert "v0.0.0" in out


# ---------------------------------------------------------------------------
# manage.py create
# ---------------------------------------------------------------------------


def test_manage_create_runs_the_steps_in_order() -> None:
    module = _manage_setup_module()
    calls: list[str] = []
    with contextlib.ExitStack() as stack:
        _patch_steps(stack, module, calls, skip={"print_banner", "check_requirements"})
        for name in ("print_banner", "check_requirements"):
            stack.enter_context(patch.object(module.RepositorySetup, name))
        stack.enter_context(
            patch.object(
                module.RepositorySetup,
                "create_github_repository",
                side_effect=lambda *a, **k: calls.append("create_github_repository"),
            )
        )
        assert manage_module.action_create_project(_manager(_config("my-org")), False) == 0

    environment = calls.index("setup_development_environment")
    assert (
        environment
        < calls.index("configure_actions_event_policy")
        < calls.index("cleanup_template_suite")
        < calls.index("configure_branch_protection")
        < calls.index("verify_post_cleanup")
    )
    assert calls.index("configure_branch_protection") > calls.index("cleanup_template_suite")


@pytest.mark.parametrize(
    "change", [{"author_name": ""}, {"description": ""}, {"author_email": "not-an-email"}]
)
def test_manage_create_validates_before_calling_github(change: dict[str, str]) -> None:
    module = _manage_setup_module()
    config = {**_config("my-org"), **change}
    with (
        patch.object(module.RepositorySetup, "create_github_repository") as create,
        patch.object(module.RepositorySetup, "check_requirements") as check,
    ):
        assert manage_module.action_create_project(_manager(config), False) == 1
    create.assert_not_called()
    check.assert_not_called()


def test_manage_create_dry_run_makes_no_calls() -> None:
    module = _manage_setup_module()
    with contextlib.ExitStack() as stack:
        mocks = [
            stack.enter_context(patch.object(module.RepositorySetup, name)) for name in STEPS
        ] + [stack.enter_context(patch.object(module.RepositorySetup, "create_github_repository"))]
        assert manage_module.action_create_project(_manager(_config("my-org")), True) == 0
    assert not any(mock.called for mock in mocks)


# ---------------------------------------------------------------------------
# run_configure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("show", [True, False])
def test_run_configure_next_steps_can_be_hidden(
    show: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "package_name"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code = run_configure(
        auto=True,
        yes=True,
        defaults=_defaults(_config("my-org")),
        show_next_steps=show,
    )
    assert code == 0
    assert ("Next Steps" in capsys.readouterr().out) is show

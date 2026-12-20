"""Checks a generated project runs on itself pass in every way it can be generated (#1466).

#1406, #1407, #1415, #1416 and #1448 had one cause: the template's checks passed, and the
project that ``configure`` and ``cleanup`` produce from it failed its own. This test builds
that project -- once per variant, shared by every test in the session, also across xdist
workers -- and runs the checks the project's own CI and hooks run, inside it:

- ``configured``: ``run_configure`` only.
- ``setup``: configure, then ``cleanup --setup``.
- ``all``: configure, then ``cleanup --all``.
- ``tests_package``: as ``all``, plus the ``tests/__init__.py`` and the two ``[tool.mypy]``
  options ``docs/template/consumer-notes.md`` documents for a project with a tests package.

Each check is a real failure of the template when it fails: nothing is skipped or xfailed
to make it pass. The suite itself is never run here, only collected.

Template-owned: it drives ``run_configure`` and ``cleanup``, which a project sheds
(ADR-9017), and is listed in ``TEMPLATE_OWNED_TEST_FILES``. No network, no GitHub, no
install: the subprocesses run offline against the current interpreter, with the new
project's ``src`` on ``PYTHONPATH`` standing in for the install.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest
import yaml

from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files
from tools.pyproject_template.configure import run_configure

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "mytool"
THIS_FILE = Path(__file__).name

LOCK_TIMEOUT_SECONDS = 300.0
LOCK_POLL_SECONDS = 0.2

VARIANTS = ("configured", "setup", "all", "tests_package")

# Scanner test files the search below must find; a rename that drops one from the
# search would otherwise shrink this test's coverage without failing it.
KNOWN_SCANNERS = {
    "test_doc_doit_commands.py",
    "test_docs_dev_sync.py",
    "test_documented_paths.py",
    "test_instruction_pointers.py",
    "test_markdown_links.py",
    "test_security_triage_skill.py",
}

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


def _defaults() -> dict[str, str]:
    return {
        "project_name": "my-tool",
        "package_name": PACKAGE,
        "pypi_name": "my-tool",
        "description": "A tool",
        "author_name": "Ann Author",
        "author_email": "ann@example.org",
        "maintainer_name": "Ann Author",
        "maintainer_email": "ann@example.org",
        "github_user": "my-org",
        "github_repo": "my-tool",
    }


def _commit_deletions(root: Path) -> None:
    _git(root, "add", "-A")
    # -f in case the ignore rules cover the directory, as the wizard does; the
    # file is absent when no cleanup ran.
    exclude = ".config/pyproject_template/sync-exclude.toml"
    if (root / exclude).is_file():
        _git(root, "add", "-f", "--", exclude)
    _git(root, "commit", "-q", "--no-verify", "-m", "chore: generated project")


def _scanner_files(root: Path) -> list[str]:
    return sorted(
        path.name
        for path in (root / "tests").glob("test_*.py")
        if re.search(r'doc_scan|"ls-files"', path.read_text(encoding="utf-8"))
    )


def _scrubbed_env() -> dict[str, str]:
    """The environment without the outer pytest run's, coverage's and git's settings."""
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYTEST_", "COV_", "COVERAGE", "GIT_"))
    }


def _enable_tests_package(root: Path) -> None:
    """Add ``tests/__init__.py`` and the documented ``[tool.mypy]`` options (#1448)."""
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    mypy_table = tomllib.loads(text)["tool"]["mypy"]
    assert "mypy_path" not in mypy_table
    assert "explicit_package_bases" not in mypy_table
    header = "[tool.mypy]\n"
    assert text.count(header) == 1
    patched = text.replace(
        header, header + 'mypy_path = ["src", "tests"]\nexplicit_package_bases = true\n'
    )
    pyproject.write_text(patched, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")


def _build(name: str, root: Path) -> None:
    _copy_tracked_tree(root)
    mode = {"setup": CleanupMode.SETUP_ONLY, "all": CleanupMode.ALL}.get(name)
    if name == "tests_package":
        mode = CleanupMode.ALL
    with pytest.MonkeyPatch.context() as patcher:
        patcher.chdir(root)
        assert run_configure(auto=True, yes=True, defaults=_defaults()) == 0
        if mode is not None:
            cleanup_template_files(mode, root=root)
    # gitignored and normally written by the install.
    (root / "src" / PACKAGE / "_version.py").write_text('__version__ = "0.0.0"\n', encoding="utf-8")
    if name == "tests_package":
        _enable_tests_package(root)
    _commit_deletions(root)


def _shared_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.getbasetemp()
    # An xdist worker's basetemp is <session>/popen-gwN; share one level up.
    parent = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    root = parent / "generated-projects"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _build_once(name: str, shared: Path) -> Path:
    """Build variant *name* under *shared* once per session, whichever worker gets there first."""
    done = shared / f"{name}.done"
    lock = shared / f"{name}.lock"
    tree = shared / name
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        if done.exists():
            return tree
        try:
            os.mkdir(lock)
        except FileExistsError:
            if time.monotonic() > deadline:
                raise RuntimeError(
                    f"timed out after {LOCK_TIMEOUT_SECONDS:.0f}s waiting for {lock}; "
                    "a worker that held it may have died, so delete it and rerun"
                ) from None
            time.sleep(LOCK_POLL_SECONDS)
            continue
        try:
            if not done.exists():
                if tree.exists():
                    shutil.rmtree(tree)
                _build(name, tree)
                done.touch()
        finally:
            os.rmdir(lock)
        return tree


@pytest.fixture(scope="module", params=VARIANTS, ids=VARIANTS)
def project(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A generated project, shared by the session. Tests read it and never modify it."""
    name = str(request.param)
    return _build_once(name, _shared_root(tmp_path_factory))


def _env(tree: Path) -> dict[str, str]:
    env = _scrubbed_env()
    env.update(
        {
            "UV_NO_SYNC": "1",
            "UV_OFFLINE": "1",
            "UV_PROJECT_ENVIRONMENT": sys.prefix,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(tree / "src"),
            "MYPY_CACHE_DIR": str(tree / ".mypy_cache_check"),
        }
    )
    return env


def _run(tree: Path, args: list[str]) -> tuple[int, str]:
    """Run *args* in *tree*; return (exit code, stdout + stderr)."""
    result = _real_run(
        args,
        cwd=tree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        # A child may write its platform's encoding; a message must not be lost over that.
        errors="replace",
        check=False,
        env=_env(tree),
    )
    assert not (tree / ".venv").exists(), f"{args} created {tree / '.venv'}"
    return result.returncode, result.stdout + result.stderr


def _tail(output: str, size: int = 3000) -> str:
    return output[-size:]


def _doit_args(tree: Path, check: str) -> list[str]:
    # The database goes outside the tree: doit writes it into the working directory.
    return [
        sys.executable,
        "-m",
        "doit",
        f"--db-file={tree.parent / f'{tree.name}-{check}.doit.db'}",
    ]


def test_ruff_check_passes(project: Path) -> None:
    code, output = _run(project, [sys.executable, "-m", "ruff", "check", "--no-cache", "."])
    assert code == 0, f"ruff check failed in {project.name}:\n{_tail(output)}"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "doit code_type_check runs only in the Linux lint job, and mypy evaluates "
        "sys.platform branches for the host with warn_unreachable on"
    ),
)
def test_type_check_hook_passes(project: Path) -> None:
    """The command the project's own ``mypy`` pre-commit hook runs exits 0."""
    config = yaml.safe_load((project / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    entries = [
        hook["entry"]
        for repo in config["repos"]
        for hook in repo["hooks"]
        if hook.get("id") == "mypy"
    ]
    assert len(entries) == 1, f"expected one mypy hook, found {entries}"
    words = shlex.split(entries[0])
    assert words[:2] == ["uv", "run"], f"unexpected mypy hook entry: {entries[0]}"
    rest = words[2:]
    if rest[0] == "doit":
        args = [*_doit_args(project, "type-check"), *rest[1:]]
    else:
        args = [sys.executable, "-m", rest[0], *rest[1:]]
    code, output = _run(project, args)
    assert code == 0, f"{entries[0]} failed in {project.name}:\n{_tail(output)}"


def test_tests_are_collectable(project: Path) -> None:
    """``pytest --collect-only`` imports every shipped test module without an error."""
    code, output = _run(
        project,
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--ignore=tests/template/{THIS_FILE}",
        ],
    )
    assert code == 0, f"collection failed in {project.name}:\n{_tail(output)}"
    errors = [line for line in output.splitlines() if re.match(r"ERROR |\d+ errors?\b", line)]
    assert not errors, f"collection errors in {project.name}:\n" + "\n".join(errors)
    assert THIS_FILE not in output, f"{THIS_FILE} was collected in {project.name}"


# ``setup`` and ``all`` are left out: ``test_shipped_doc_tests_after_cleanup.py`` runs the
# same scanners in both, before and after the deletions are committed.
@pytest.mark.parametrize("project", ["configured", "tests_package"], indirect=True)
def test_shipped_doc_tests_pass(project: Path) -> None:
    """Every shipped doc scanner passes in the project."""
    scanners = _scanner_files(project)
    assert set(scanners) >= KNOWN_SCANNERS, (
        f"scanner files not found: {KNOWN_SCANNERS - set(scanners)}"
    )
    code, output = _run(
        project,
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rfE",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "-o",
            "addopts=",
            *(f"tests/{name}" for name in scanners),
        ],
    )
    failing = [line for line in output.splitlines() if line.startswith(("FAILED ", "ERROR "))]
    assert code == 0, (
        f"{len(failing)} failing in {project.name}\n" + "\n".join(failing) + "\n" + _tail(output)
    )


def test_doit_lists_the_check_tasks(project: Path) -> None:
    db_file, *_ = _doit_args(project, "list")[3:]
    code, output = _run(project, [sys.executable, "-m", "doit", "list", db_file])
    assert code == 0, f"doit list failed in {project.name}:\n{_tail(output)}"
    for task in ("code_check", "code_type_check"):
        assert task in output, f"{task} missing from doit list in {project.name}:\n{_tail(output)}"

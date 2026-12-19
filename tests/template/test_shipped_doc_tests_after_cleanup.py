"""The doc tests a project ships still pass after ``cleanup --all`` (#1406).

``cleanup --all`` deletes ``docs/template/``, ``tools/pyproject_template/`` and
``tools/doit/template_clean.py``. The shipped doc scanners read ``git ls-files``,
which lists a deleted file until its deletion is committed, and they name paths
and doit tasks the deletion removed. This test builds a project the way a user
does -- configure, then ``cleanup --all`` -- and runs every shipped scanner in it,
before and after the deletions are committed, so a scanner that stops tolerating
the deletions fails here instead of in the new project.

Template-owned: it drives ``run_configure`` and ``cleanup``, which a project sheds.
No network and no GitHub; git runs against a scratch copy of the tracked tree.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files
from tools.pyproject_template.configure import run_configure

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "mytool"

# Scanner test files the glob below must find; a rename that drops one from the
# search would otherwise shrink this test's coverage without failing it.
KNOWN_SCANNERS = {
    "test_doc_doit_commands.py",
    "test_docs_dev_sync.py",
    "test_documented_paths.py",
    "test_instruction_pointers.py",
    "test_markdown_links.py",
    "test_security_triage_skill.py",
}

# What a planted mistake in a markdown file must trip, per scanner test file.
PLANTED_DOC = """# Planted

[a broken link](no-such-file.md)

[a broken anchor](../README.md#no-such-heading-anywhere)

See `docs/no-such-dir/missing-file.md` for details.

```bash
uv run doit no_such_task_anywhere
```
"""
PLANTED_FAILS = (
    "test_markdown_links.py",
    "test_instruction_pointers.py",
    "test_documented_paths.py",
    "test_doc_doit_commands.py",
)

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


def _configure_and_clean(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure *root* as a new project, then run ``cleanup --all`` in it."""
    monkeypatch.chdir(root)
    assert run_configure(auto=True, yes=True, defaults=_defaults()) == 0
    cleanup_template_files(CleanupMode.ALL, root=root)
    # gitignored and normally written by the install; test_documented_paths needs it.
    version_file = root / "src" / PACKAGE / "_version.py"
    version_file.write_text('__version__ = "0.0.0"\n', encoding="utf-8")


def _commit_deletions(root: Path) -> None:
    _git(root, "add", "-A")
    # -f in case the ignore rules cover the directory, as the wizard does.
    _git(root, "add", "-f", "--", ".config/pyproject_template/sync-exclude.toml")
    _git(root, "commit", "-q", "--no-verify", "-m", "chore: remove template suite")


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


def _run_pytest(root: Path, names: list[str]) -> tuple[int, list[str], str]:
    """Run the named test files in *root*; return (exit code, failing ids, full output)."""
    result = _real_run(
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
            *(f"tests/{name}" for name in names),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=_scrubbed_env(),
    )
    failing = [
        line for line in result.stdout.splitlines() if line.startswith(("FAILED ", "ERROR "))
    ]
    return result.returncode, failing, result.stdout


@pytest.fixture(scope="module")
def template_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One committed copy of the tracked tree, cloned again for each project."""
    root = tmp_path_factory.mktemp("template") / "tree"
    _copy_tracked_tree(root)
    return root


def _clone(source: Path, dest: Path) -> None:
    _real_run(["git", "clone", "-q", str(source), str(dest)], check=True, capture_output=True)
    for key, value in (
        ("user.name", "Test"),
        ("user.email", "test@example.com"),
        ("commit.gpgsign", "false"),
        ("tag.gpgsign", "false"),
    ):
        _git(dest, "config", key, value)


def test_shipped_doc_tests_pass_after_cleanup_all(
    template_tree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every shipped doc scanner passes in a cleaned project, committed or not."""
    root = tmp_path / "project"
    _clone(template_tree, root)
    _configure_and_clean(root, monkeypatch)

    scanners = _scanner_files(root)
    assert set(scanners) >= KNOWN_SCANNERS, (
        f"scanner files not found: {KNOWN_SCANNERS - set(scanners)}"
    )

    # Before the deletions are committed, `git ls-files --cached` still lists them.
    code, failing, tail = _run_pytest(root, scanners)
    assert code == 0, (
        f"uncommitted: {len(failing)} failing\n" + "\n".join(failing) + "\n" + tail[-3000:]
    )

    _commit_deletions(root)
    code, failing, tail = _run_pytest(root, scanners)
    assert code == 0, (
        f"committed: {len(failing)} failing\n" + "\n".join(failing) + "\n" + tail[-3000:]
    )


def test_cleanup_all_keeps_settings_and_records_the_removed_paths(
    template_tree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``cleanup --all`` leaves the project's own config files and writes sync-exclude.toml."""
    root = tmp_path / "project"
    _clone(template_tree, root)
    config_dir = root / ".config" / "pyproject_template"
    config_dir.mkdir(parents=True)
    (config_dir / "settings.toml").write_text('[template]\ncommit = "abc"\n', encoding="utf-8")
    (config_dir / "agents.local.toml").write_text("# mine\n", encoding="utf-8")

    _configure_and_clean(root, monkeypatch)

    assert (config_dir / "settings.toml").read_text(encoding="utf-8") == (
        '[template]\ncommit = "abc"\n'
    )
    assert (config_dir / "agents.local.toml").read_text(encoding="utf-8") == "# mine\n"
    recorded = (config_dir / "sync-exclude.toml").read_text(encoding="utf-8")
    for pattern in ("docs/template/*", "tools/pyproject_template/*", "bootstrap.py"):
        assert f'"{pattern}"' in recorded


@pytest.fixture(scope="module")
def cleaned_tree(template_tree: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A configured, cleaned and committed project."""
    root = tmp_path_factory.mktemp("cleaned") / "project"
    _clone(template_tree, root)
    with pytest.MonkeyPatch.context() as patcher:
        _configure_and_clean(root, patcher)
    _commit_deletions(root)
    return root


@pytest.mark.parametrize("where", ["template", "cleaned"])
def test_a_planted_documentation_mistake_still_fails(
    where: str, template_tree: Path, cleaned_tree: Path, tmp_path: Path
) -> None:
    """The tolerance for deleted files does not hide a real broken link, anchor, path or task."""
    source = template_tree if where == "template" else cleaned_tree
    root = tmp_path / "planted"
    shutil.copytree(source, root)
    (root / "docs" / "planted-mistakes.md").write_text(PLANTED_DOC, encoding="utf-8")
    if where == "cleaned":
        (root / "src" / PACKAGE / "_version.py").write_text('__version__ = "0.0.0"\n')

    for name in PLANTED_FAILS:
        code, _failing, tail = _run_pytest(root, [name])
        assert code != 0, f"{name} passed with a planted mistake in {where}\n{tail[-3000:]}"
        assert "planted-mistakes" in tail, f"{name} failed for another reason:\n{tail[-3000:]}"

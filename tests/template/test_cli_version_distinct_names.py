"""``--version`` works when the PyPI name differs from the import name (#1419).

The shipped CLI once passed the import name to ``click.version_option(package_name=...)``,
which click looks up as an installed distribution. With PyPI name ``my-tool`` and package
``mytool`` that lookup fails. Names differing only in ``-`` and ``_`` hide the fault, so this
configures a scratch project whose two names really differ.

Template-owned: it drives ``run_configure``, which a project sheds. No network.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tools.pyproject_template.configure import run_configure

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "mytool"
_real_run = subprocess.run


def _git(cwd: Path, *args: str) -> None:
    _real_run(["git", *args], cwd=cwd, check=True, capture_output=True)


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
    _git(dest, "init", "-q", "-b", "main")


def test_version_option_with_distinct_pypi_and_import_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The configured CLI prints its version though no distribution is named like the package."""
    root = tmp_path / "project"
    root.mkdir()
    _copy_tracked_tree(root)
    monkeypatch.chdir(root)
    defaults = {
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
    assert run_configure(auto=True, yes=True, defaults=defaults) == 0

    # gitignored and normally written by the build; stands in for the installed version.
    version_file = root / "src" / PACKAGE / "_version.py"
    version_file.write_text('__version__ = "1.2.3"\n', encoding="utf-8")

    code = (
        "import sys; sys.path.insert(0, sys.argv.pop(1));"
        "from mytool.cli import main; main(prog_name='my-tool')"
    )
    result = _real_run(
        [sys.executable, "-c", code, str(root / "src"), "--version"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "1.2.3" in result.stdout

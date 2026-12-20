"""Re-running configuration keeps a configured project's CHANGELOG.md (#1447).

Only the template's own changelog is reset; the next-steps list omits
``git init`` in an existing repository. Template-owned: it targets code the
wizards shed.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tools.pyproject_template.utils import (
    CHANGELOG_RESET_CONTENT,
    is_template_changelog_state,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

TEMPLATE_HISTORY = (
    "# Changelog\n\n## [Unreleased]\n\n## v1.0.0 (2026-01-01)\n\n### Feat\n\n- template feature\n"
)
PROJECT_EDIT = "# Changelog\n\n## [Unreleased]\n\n## v1.4.0 (2026-02-02)\n\n- my own release\n"

DEFAULTS = {
    "project_name": "My Tool",
    "package_name": "mytool",
    "pypi_name": "my-tool",
    "description": "A tool",
    "author_name": "Test Author",
    "author_email": "author@real.example",
    "github_user": "example-user",
    "github_repo": "my-tool",
}


def _scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for rel in ("pyproject.toml", "mkdocs.yml", "README.template.md", "README.md"):
        shutil.copy(REPO_ROOT / rel, tmp_path / rel)
    (tmp_path / "src" / "package_name").mkdir(parents=True)
    (tmp_path / "src" / "package_name" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(TEMPLATE_HISTORY, encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def _configure(**kwargs: bool) -> int:
    from tools.pyproject_template.configure import run_configure

    with patch("tools.pyproject_template.configure.get_git_config", return_value=""):
        return run_configure(auto=True, yes=True, defaults=dict(DEFAULTS), **kwargs)


def test_first_configuration_resets_template_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _scratch(tmp_path, monkeypatch)
    assert _configure() == 0
    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG_RESET_CONTENT


def test_second_configuration_keeps_edited_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _scratch(tmp_path, monkeypatch)
    assert _configure() == 0
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_bytes(PROJECT_EDIT.encode("utf-8"))
    assert _configure() == 0
    assert changelog.read_bytes() == PROJECT_EDIT.encode("utf-8")


def test_configured_project_keeps_untagged_handwritten_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _scratch(tmp_path, monkeypatch)
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        text.replace('name = "package_name"', 'name = "my-tool"', 1), encoding="utf-8"
    )
    (tmp_path / "CHANGELOG.md").write_text(PROJECT_EDIT, encoding="utf-8")
    assert not (tmp_path / ".git").exists()
    assert _configure() == 0
    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == PROJECT_EDIT


def test_wizard_route_keeps_configured_changelog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.pyproject_template.setup_repo import RepositorySetup

    (tmp_path / "CHANGELOG.md").write_text(PROJECT_EDIT, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-tool"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    setup = RepositorySetup()
    setup.config = {
        "repo_owner": "testuser",
        "repo_name": "Test Project",
        "package_name": "test_pkg",
        "pypi_name": "test-pkg",
        "description": "A test project",
        "author_name": "Test Author",
        "author_email": "test@example.com",
    }
    with patch("tools.pyproject_template.setup_repo.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        setup.configure_placeholders()

    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == PROJECT_EDIT


def test_helper_values(tmp_path: Path) -> None:
    assert is_template_changelog_state(tmp_path) is False  # missing file
    (tmp_path / "pyproject.toml").write_text("[project\nname = ", encoding="utf-8")
    assert is_template_changelog_state(tmp_path) is False  # unparsable
    (tmp_path / "pyproject.toml").write_text("[tool.x]\na = 1\n", encoding="utf-8")
    assert is_template_changelog_state(tmp_path) is False  # no name
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-tool"\n', encoding="utf-8")
    assert is_template_changelog_state(tmp_path) is False
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "package_name"\n', encoding="utf-8")
    assert is_template_changelog_state(tmp_path) is True


def test_next_steps_omit_git_init_in_existing_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _scratch(tmp_path, monkeypatch)
    (tmp_path / ".git").mkdir()
    assert _configure() == 0
    out = capsys.readouterr().out
    assert "git init" not in out.split("Next Steps", 1)[1]
    assert "2. Install dependencies" in out


def test_next_steps_show_git_init_without_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _scratch(tmp_path, monkeypatch)
    assert _configure() == 0
    out = capsys.readouterr().out
    assert "2. Initialize git repository: git init" in out
    assert "3. Install dependencies" in out

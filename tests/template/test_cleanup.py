"""Tests for cleanup.py template file cleanup functionality."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import pytest

from tools.pyproject_template.cleanup import SCRUB_REWRITES, ScrubRewrite, scrub_template_references


class TestCleanupMode:
    """Tests for CleanupMode enum."""

    def test_cleanup_mode_values(self) -> None:
        """Test that CleanupMode has expected values."""
        from tools.pyproject_template.cleanup import CleanupMode

        assert CleanupMode.SETUP_ONLY.value == "setup"
        assert CleanupMode.ALL.value == "all"


class TestGetFilesToDelete:
    """Tests for get_files_to_delete function."""

    def test_get_files_setup_only(self, tmp_path: Path) -> None:
        """Test get_files_to_delete returns setup files for SETUP_ONLY mode."""
        from tools.pyproject_template.cleanup import CleanupMode, get_files_to_delete

        # Create some setup files
        (tmp_path / "bootstrap.py").touch()
        tools_dir = tmp_path / "tools" / "pyproject_template"
        tools_dir.mkdir(parents=True)
        (tools_dir / "setup_repo.py").touch()
        # This one should NOT be deleted in SETUP_ONLY mode
        (tools_dir / "manage.py").touch()

        files = get_files_to_delete(CleanupMode.SETUP_ONLY, tmp_path)

        file_names = [f.name for f in files]
        assert "bootstrap.py" in file_names
        assert "setup_repo.py" in file_names
        assert "manage.py" not in file_names

    def test_get_files_all(self, tmp_path: Path) -> None:
        """Test get_files_to_delete returns all template files for ALL mode."""
        from tools.pyproject_template.cleanup import CleanupMode, get_files_to_delete

        # Create template files
        (tmp_path / "bootstrap.py").touch()
        tools_dir = tmp_path / "tools" / "pyproject_template"
        tools_dir.mkdir(parents=True)
        (tools_dir / "setup_repo.py").touch()
        (tools_dir / "manage.py").touch()
        (tools_dir / "cleanup.py").touch()

        files = get_files_to_delete(CleanupMode.ALL, tmp_path)

        file_names = [f.name for f in files]
        assert "bootstrap.py" in file_names
        assert "setup_repo.py" in file_names
        assert "manage.py" in file_names
        assert "cleanup.py" in file_names

    def test_get_files_nonexistent(self, tmp_path: Path) -> None:
        """Test get_files_to_delete returns empty list when no files exist."""
        from tools.pyproject_template.cleanup import CleanupMode, get_files_to_delete

        files = get_files_to_delete(CleanupMode.SETUP_ONLY, tmp_path)
        assert files == []


class TestGetDirsToDelete:
    """Tests for get_dirs_to_delete function."""

    def test_get_dirs_setup_only(self, tmp_path: Path) -> None:
        """Test get_dirs_to_delete returns empty for SETUP_ONLY mode."""
        from tools.pyproject_template.cleanup import CleanupMode, get_dirs_to_delete

        # Create directories
        (tmp_path / "tools" / "pyproject_template").mkdir(parents=True)

        dirs = get_dirs_to_delete(CleanupMode.SETUP_ONLY, tmp_path)
        assert dirs == []

    def test_get_dirs_all(self, tmp_path: Path) -> None:
        """Test get_dirs_to_delete returns directories for ALL mode."""
        from tools.pyproject_template.cleanup import CleanupMode, get_dirs_to_delete

        # Create directories
        (tmp_path / "tools" / "pyproject_template").mkdir(parents=True)
        (tmp_path / "docs" / "template").mkdir(parents=True)
        (tmp_path / ".config" / "pyproject_template").mkdir(parents=True)

        dirs = get_dirs_to_delete(CleanupMode.ALL, tmp_path)

        dir_names = [d.name for d in dirs]
        assert "pyproject_template" in dir_names


class TestUpdateMkdocsNav:
    """Tests for update_mkdocs_nav function."""

    def test_update_mkdocs_nav_removes_template_section(self, tmp_path: Path) -> None:
        """Test that Template section is removed from mkdocs.yml."""
        from tools.pyproject_template.cleanup import update_mkdocs_nav

        mkdocs_content = """\
nav:
  - Home: index.md
  - Template:
      - Overview: template/index.md
      - Manager: template/manage.md
  - Development:
      - Setup: development/setup.md
"""
        mkdocs_file = tmp_path / "mkdocs.yml"
        mkdocs_file.write_text(mkdocs_content, encoding="utf-8")

        result = update_mkdocs_nav(tmp_path, dry_run=False)

        assert result is True
        new_content = mkdocs_file.read_text(encoding="utf-8")
        assert "Template:" not in new_content
        assert "template/index.md" not in new_content
        assert "Development:" in new_content

    def test_update_mkdocs_nav_no_template_section(self, tmp_path: Path) -> None:
        """Test update_mkdocs_nav when no Template section exists."""
        from tools.pyproject_template.cleanup import update_mkdocs_nav

        mkdocs_content = """\
nav:
  - Home: index.md
  - Development:
      - Setup: development/setup.md
"""
        mkdocs_file = tmp_path / "mkdocs.yml"
        mkdocs_file.write_text(mkdocs_content, encoding="utf-8")

        result = update_mkdocs_nav(tmp_path, dry_run=False)
        assert result is False

    def test_update_mkdocs_nav_dry_run(self, tmp_path: Path) -> None:
        """Test update_mkdocs_nav dry run doesn't modify file."""
        from tools.pyproject_template.cleanup import update_mkdocs_nav

        mkdocs_content = """\
nav:
  - Home: index.md
  - Template:
      - Overview: template/index.md
"""
        mkdocs_file = tmp_path / "mkdocs.yml"
        mkdocs_file.write_text(mkdocs_content, encoding="utf-8")

        result = update_mkdocs_nav(tmp_path, dry_run=True)

        assert result is True
        # Content should be unchanged
        assert mkdocs_file.read_text(encoding="utf-8") == mkdocs_content

    def test_update_mkdocs_nav_no_file(self, tmp_path: Path) -> None:
        """Test update_mkdocs_nav when mkdocs.yml doesn't exist."""
        from tools.pyproject_template.cleanup import update_mkdocs_nav

        result = update_mkdocs_nav(tmp_path, dry_run=False)
        assert result is False


class TestCleanupTemplateFiles:
    """Tests for cleanup_template_files function."""

    def test_cleanup_setup_only(self, tmp_path: Path) -> None:
        """Test cleanup in SETUP_ONLY mode deletes only setup files."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        # Create files
        (tmp_path / "bootstrap.py").touch()
        tools_dir = tmp_path / "tools" / "pyproject_template"
        tools_dir.mkdir(parents=True)
        (tools_dir / "setup_repo.py").touch()
        (tools_dir / "manage.py").touch()  # Should NOT be deleted

        result = cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path)

        assert not (tmp_path / "bootstrap.py").exists()
        assert not (tools_dir / "setup_repo.py").exists()
        assert (tools_dir / "manage.py").exists()  # Should still exist
        assert len(result.deleted_files) >= 2
        assert len(result.deleted_dirs) == 0

    def test_cleanup_all(self, tmp_path: Path) -> None:
        """Test cleanup in ALL mode deletes all template files and directories."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        # Create files and directories
        (tmp_path / "bootstrap.py").touch()
        tools_dir = tmp_path / "tools" / "pyproject_template"
        tools_dir.mkdir(parents=True)
        (tools_dir / "setup_repo.py").touch()
        (tools_dir / "manage.py").touch()
        (tools_dir / "__init__.py").touch()

        # Create mkdocs.yml with Template section
        mkdocs_content = """\
nav:
  - Home: index.md
  - Template:
      - Overview: template/index.md
"""
        (tmp_path / "mkdocs.yml").write_text(mkdocs_content, encoding="utf-8")

        result = cleanup_template_files(CleanupMode.ALL, tmp_path)

        assert not (tmp_path / "bootstrap.py").exists()
        assert not tools_dir.exists()
        assert result.mkdocs_updated is True

    def test_cleanup_dry_run(self, tmp_path: Path) -> None:
        """Test cleanup dry run doesn't delete files."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        # Create files
        bootstrap = tmp_path / "bootstrap.py"
        bootstrap.touch()

        result = cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path, dry_run=True)

        # File should still exist
        assert bootstrap.exists()
        # But should be in the list of files that would be deleted
        assert any(f.name == "bootstrap.py" for f in result.deleted_files)

    def test_cleanup_no_files(self, tmp_path: Path) -> None:
        """Test cleanup when no template files exist."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        result = cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path)

        assert result.deleted_files == []
        assert result.deleted_dirs == []
        assert result.failed == []


class TestPromptCleanup:
    """Tests for prompt_cleanup function."""

    def test_prompt_cleanup_setup_only(self) -> None:
        """Test prompt_cleanup returns SETUP_ONLY for choice 1."""
        from tools.pyproject_template.cleanup import CleanupMode, prompt_cleanup

        with patch("builtins.input", return_value="1"):
            result = prompt_cleanup()
            assert result == CleanupMode.SETUP_ONLY

    def test_prompt_cleanup_all(self) -> None:
        """Test prompt_cleanup returns ALL for choice 2."""
        from tools.pyproject_template.cleanup import CleanupMode, prompt_cleanup

        with patch("builtins.input", return_value="2"):
            result = prompt_cleanup()
            assert result == CleanupMode.ALL

    def test_prompt_cleanup_keep(self) -> None:
        """Test prompt_cleanup returns None for choice 3."""
        from tools.pyproject_template.cleanup import prompt_cleanup

        with patch("builtins.input", return_value="3"):
            result = prompt_cleanup()
            assert result is None

    def test_prompt_cleanup_invalid_then_valid(self) -> None:
        """Test prompt_cleanup handles invalid input then valid."""
        from tools.pyproject_template.cleanup import CleanupMode, prompt_cleanup

        with patch("builtins.input", side_effect=["invalid", "1"]):
            result = prompt_cleanup()
            assert result == CleanupMode.SETUP_ONLY

    def test_prompt_cleanup_keyboard_interrupt(self) -> None:
        """Test prompt_cleanup handles keyboard interrupt."""
        from tools.pyproject_template.cleanup import prompt_cleanup

        with patch("builtins.input", side_effect=KeyboardInterrupt):
            result = prompt_cleanup()
            assert result is None


class TestMain:
    """Tests for main entry point."""

    def test_main_setup_flag(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test main with --setup flag."""
        from tools.pyproject_template.cleanup import main

        monkeypatch.chdir(tmp_path)

        # Create a file to delete
        (tmp_path / "bootstrap.py").touch()

        with patch("sys.argv", ["cleanup.py", "--setup"]):
            result = main()
            assert result == 0

    def test_main_dry_run(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test main with --dry-run flag."""
        from tools.pyproject_template.cleanup import main

        monkeypatch.chdir(tmp_path)

        # Create a file
        bootstrap = tmp_path / "bootstrap.py"
        bootstrap.touch()

        with patch("sys.argv", ["cleanup.py", "--setup", "--dry-run"]):
            result = main()
            assert result == 0
            assert bootstrap.exists()  # Should not be deleted

    def test_main_conflicting_flags(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test main with conflicting --setup and --all flags."""
        from tools.pyproject_template.cleanup import main

        monkeypatch.chdir(tmp_path)

        with patch("sys.argv", ["cleanup.py", "--setup", "--all"]):
            result = main()
            assert result == 1


class TestScrubTemplateReferences:
    """Tests for ``scrub_template_references``.

    Verifies each of the three target files gets cleaned up correctly and
    that the scrubber is idempotent. Addresses issue #469.
    """

    _PYPROJECT_WITH_STANZA = """\
[tool.mypy]
strict = true

[[tool.mypy.overrides]]
module = "doit.*"
ignore_missing_imports = true

[[tool.mypy.overrides]]
# Standalone scripts using sys.path manipulation; excluded from discovery
# but still followed via imports from bootstrap.py
module = "tools.pyproject_template.*"
follow_imports = "skip"

[tool.pytest.ini_options]
minversion = "8.0"
"""

    _PYPROJECT_WITHOUT_STANZA = """\
[tool.mypy]
strict = true

[[tool.mypy.overrides]]
module = "doit.*"
ignore_missing_imports = true

[tool.pytest.ini_options]
minversion = "8.0"
"""

    # Mirrors the pyproject.toml state that ``doit pyproject_format`` produces
    # before the scrubber runs in the wizard: mypy overrides are normalized
    # into an ``overrides = [...]`` inline array, and the mypy ``exclude``
    # brackets get space-padded. Exercises every new scrub pattern added for
    # the #469 follow-up in one realistic fixture.
    _PYPROJECT_POST_FMT_WITH_TEMPLATE_REFS = """\
[tool.ruff]
line-length = 100

lint.per-file-ignores."tests/benchmarks/*.py" = [
  "ANN401",
]
lint.per-file-ignores."tools/pyproject_template/*.py" = [
  "ANN401",
  "RUF022",
]

[tool.mypy]
strict = true
exclude = [ ".claude/", ".codex/" ]
overrides = [
  { module = "doit.*", ignore_missing_imports = true },
  # Standalone scripts using sys.path manipulation; excluded from discovery
  # but still followed via imports from bootstrap.py
  { module = "tools.pyproject_template.*", follow_imports = "skip" },
]

[tool.pytest.ini_options]
minversion = "8.0"
"""

    _DOIT_REF_WITH_TEMPLATE_CLEAN = """\
# Doit Tasks Reference

| Target | Acts on |
| --- | --- |
| `install` | Installing |
| `template` | Template cleanup |

| Target | Tasks | Purpose |
| --- | --- | --- |
| `install` | `install_project` | Install deps |
| `template` | `template_clean` | Template cleanup |

## Testing Tasks

### `code_test`

Run tests.

### `template_clean`

Remove template-specific files after project setup.

```bash
doit template_clean --setup
```

**Setup mode (`--setup`)** removes:
- `bootstrap.py`

### `package_build`

Build the package.
"""

    _DOIT_REF_WITHOUT_TEMPLATE_CLEAN = """\
# Doit Tasks Reference

| Target | Acts on |
| --- | --- |
| `install` | Installing |

| Target | Tasks | Purpose |
| --- | --- | --- |
| `install` | `install_project` | Install deps |

## Testing Tasks

### `code_test`

Run tests.

### `package_build`

Build the package.
"""

    # Mirrors the live ``docs/development/github-repository-settings.md`` intro
    # block (lines 14-22): an H1 heading, the three-sentence intro paragraph
    # with the broken ``repo_settings.py`` link in the middle, and the next
    # paragraph that points at the New Project Setup guide.
    _GITHUB_SETTINGS_WITH_TEMPLATE_REFS = """\
# GitHub Repository Settings

Complete reference for the GitHub repository settings this template expects.
New repositories created from the template are configured automatically by
[`repo_settings.py`](../../tools/pyproject_template/repo_settings.py) via
`update_all_repo_settings()`. This page documents what each setting is, why
it is needed, and whether it is set automatically or requires manual action.

For the initial setup workflow, see the [New Project Setup](../template/new-project.md) guide.

## Repository Settings

These are the general repository-level settings applied by
`configure_repository_settings()`.

| Setting | Value | Purpose |
| :--- | :--- | :--- |
| **Default branch** | `main` | Standard branch for PRs and CI |

## Security Settings

Security features are configured by `_configure_security_settings()` in
`repo_settings.py`.

| Setting | Status | Purpose |
| :--- | :--- | :--- |
| **Secret scanning** | Enabled | Detects accidentally committed secrets |
"""

    # Already-scrubbed equivalent of ``_GITHUB_SETTINGS_WITH_TEMPLATE_REFS``.
    # The intro paragraph collapses from three sentences to two (sentence 2 is
    # gone) and the Security Settings introductory paragraph is gone; the
    # surrounding heading and table sit directly together.
    _GITHUB_SETTINGS_WITHOUT_TEMPLATE_REFS = """\
# GitHub Repository Settings

Complete reference for the GitHub repository settings this template expects.
This page documents what each setting is, why
it is needed, and whether it is set automatically or requires manual action.

For the initial setup workflow, see the [New Project Setup](../template/new-project.md) guide.

## Repository Settings

These are the general repository-level settings applied by
`configure_repository_settings()`.

| Setting | Value | Purpose |
| :--- | :--- | :--- |
| **Default branch** | `main` | Standard branch for PRs and CI |

## Security Settings

| Setting | Status | Purpose |
| :--- | :--- | :--- |
| **Secret scanning** | Enabled | Detects accidentally committed secrets |
"""

    # Mirrors the live ``docs/development/release-and-automation.md`` block
    # (lines 88-109): the "Before your first pre-release" subsection plus the
    # full "New projects (bootstrap flow)" paragraph + code block, followed by
    # the still-correct "Existing projects" paragraph + code block.
    _RELEASE_AUTO_WITH_TEMPLATE_REFS = """\
### Before your first pre-release

`doit release_create --prerelease=alpha|beta|rc` requires a baseline `v*` tag so
commitizen has an anchor version to bump from.

**New projects (bootstrap flow).** `tools/pyproject_template/configure.py`
auto-seeds a `v0.0.0` tag on the root commit, so nothing else is required —
only push it when you're ready:

```bash
git push origin v0.0.0
```

**Existing projects (synced from the template before the auto-seed
landed).** Seed the baseline tag manually, once per project:

```bash
git tag v0.0.0 "$(git rev-list --max-parents=0 HEAD | head -1)"
git push origin v0.0.0
```
"""

    # Already-scrubbed equivalent of ``_RELEASE_AUTO_WITH_TEMPLATE_REFS``: the
    # broken ``configure.py`` link is gone but the lead, the "push it when
    # ready" instruction, and the trailing code block all survive.
    _RELEASE_AUTO_WITHOUT_TEMPLATE_REFS = """\
### Before your first pre-release

`doit release_create --prerelease=alpha|beta|rc` requires a baseline `v*` tag so
commitizen has an anchor version to bump from.

**New projects (bootstrap flow).** A `v0.0.0` tag is auto-seeded on the
root commit during initial setup, so nothing else is required — only push
it when you're ready:

```bash
git push origin v0.0.0
```

**Existing projects (synced from the template before the auto-seed
landed).** Seed the baseline tag manually, once per project:

```bash
git tag v0.0.0 "$(git rev-list --max-parents=0 HEAD | head -1)"
git push origin v0.0.0
```
"""

    def test_scrubs_pyproject_when_stanza_present(self, tmp_path: Path) -> None:
        """pyproject.toml stanza is removed when present."""
        from tools.pyproject_template.cleanup import scrub_template_references

        (tmp_path / "pyproject.toml").write_text(self._PYPROJECT_WITH_STANZA, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        new = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
        assert "tools.pyproject_template" not in new
        # The unrelated doit.* override must survive.
        assert 'module = "doit.*"' in new
        assert tmp_path / "pyproject.toml" in changed

    def test_pyproject_noop_when_stanza_absent(self, tmp_path: Path) -> None:
        """Already-scrubbed pyproject.toml is left unchanged."""
        from tools.pyproject_template.cleanup import scrub_template_references

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(self._PYPROJECT_WITHOUT_STANZA, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        assert pyproject not in changed
        assert pyproject.read_text(encoding="utf-8") == self._PYPROJECT_WITHOUT_STANZA

    def test_scrubs_doit_reference_section_and_toc(self, tmp_path: Path) -> None:
        """doit-tasks-reference.md section removed and TOC row rewritten."""
        from tools.pyproject_template.cleanup import scrub_template_references

        doit_ref = tmp_path / "docs" / "development" / "doit-tasks-reference.md"
        doit_ref.parent.mkdir(parents=True)
        doit_ref.write_text(self._DOIT_REF_WITH_TEMPLATE_CLEAN, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        new = doit_ref.read_text(encoding="utf-8")
        assert "template_clean" not in new
        # Both ``template`` target table rows are removed.
        assert "| `template` |" not in new
        assert "| `install` | `install_project` | Install deps |" in new
        # The surrounding sections still exist.
        assert "### `code_test`" in new
        assert "### `package_build`" in new
        assert doit_ref in changed

    def test_doit_reference_noop_when_template_clean_absent(self, tmp_path: Path) -> None:
        """Already-scrubbed doit-tasks-reference.md is left unchanged."""
        from tools.pyproject_template.cleanup import scrub_template_references

        doit_ref = tmp_path / "docs" / "development" / "doit-tasks-reference.md"
        doit_ref.parent.mkdir(parents=True)
        doit_ref.write_text(self._DOIT_REF_WITHOUT_TEMPLATE_CLEAN, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        assert doit_ref not in changed
        assert doit_ref.read_text(encoding="utf-8") == self._DOIT_REF_WITHOUT_TEMPLATE_CLEAN

    def test_scrubs_pyproject_post_fmt_inline_overrides(self, tmp_path: Path) -> None:
        """Post-fmt inline-array mypy override is scrubbed (#469 follow-up).

        The wizard runs ``doit pyproject_format`` before cleanup, which rewrites
        the template's ``[[tool.mypy.overrides]]`` stanza form into an inline
        array entry — the original scrubber only matched the stanza form, so
        the reference survived into spawned projects.
        """
        from tools.pyproject_template.cleanup import scrub_template_references

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(self._PYPROJECT_POST_FMT_WITH_TEMPLATE_REFS, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        new = pyproject.read_text(encoding="utf-8")
        # Every mention of the template path is gone.
        assert "tools/pyproject_template" not in new
        assert "tools.pyproject_template" not in new
        # Unrelated overrides and excludes survive.
        assert 'module = "doit.*"' in new
        assert '".claude/"' in new
        assert '".codex/"' in new
        assert '".codex/"' in new
        # The unrelated ruff per-file-ignores block survives.
        assert 'lint.per-file-ignores."tests/benchmarks/*.py"' in new
        assert pyproject in changed

    def test_scrubs_pyproject_ruff_perfile_ignores(self, tmp_path: Path) -> None:
        """Ruff ``per-file-ignores`` block for the template path is removed (#469 follow-up)."""
        from tools.pyproject_template.cleanup import scrub_template_references

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            'lint.per-file-ignores."tools/pyproject_template/*.py" = [\n'
            '  "ANN401",\n'
            '  "RUF022",\n'
            "]\n"
            "\n"
            "[tool.pytest.ini_options]\n"
            'minversion = "8.0"\n',
            encoding="utf-8",
        )

        changed = scrub_template_references(tmp_path)

        new = pyproject.read_text(encoding="utf-8")
        assert 'lint.per-file-ignores."tools/pyproject_template' not in new
        assert "[tool.pytest.ini_options]" in new
        assert pyproject in changed

    def test_scrub_is_idempotent(self, tmp_path: Path) -> None:
        """Running the scrubber twice must change nothing on the second pass."""
        from tools.pyproject_template.cleanup import scrub_template_references

        # Use the realistic post-``pyproject_format`` fixture so the idempotency
        # check exercises every new pattern introduced in the #469 follow-up.
        (tmp_path / "pyproject.toml").write_text(
            self._PYPROJECT_POST_FMT_WITH_TEMPLATE_REFS, encoding="utf-8"
        )
        doit_ref = tmp_path / "docs" / "development" / "doit-tasks-reference.md"
        doit_ref.parent.mkdir(parents=True)
        doit_ref.write_text(self._DOIT_REF_WITH_TEMPLATE_CLEAN, encoding="utf-8")

        # First pass: changes expected.
        first_changed = scrub_template_references(tmp_path)
        assert first_changed  # non-empty list

        # Snapshot the post-first-pass file contents.
        snapshots = {path: path.read_text(encoding="utf-8") for path in first_changed}

        # Second pass: nothing should change.
        second_changed = scrub_template_references(tmp_path)
        assert second_changed == []

        for path, original in snapshots.items():
            assert path.read_text(encoding="utf-8") == original

    def test_dry_run_does_not_write_files(self, tmp_path: Path) -> None:
        """Under dry_run=True the files are not modified."""
        from tools.pyproject_template.cleanup import scrub_template_references

        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(self._PYPROJECT_WITH_STANZA, encoding="utf-8")

        changed = scrub_template_references(tmp_path, dry_run=True)

        # File still has the stanza — nothing was written.
        assert pyproject.read_text(encoding="utf-8") == self._PYPROJECT_WITH_STANZA
        # But the change is still reported.
        assert pyproject in changed

    def test_no_target_files_returns_empty(self, tmp_path: Path) -> None:
        """When none of the three target files exist, return an empty list."""
        from tools.pyproject_template.cleanup import scrub_template_references

        changed = scrub_template_references(tmp_path)
        assert changed == []

    def test_scrubs_github_settings_repo_settings_intro(self, tmp_path: Path) -> None:
        """Intro paragraph: ONLY the broken-link sentence is removed (#474).

        Surgical scrub. The first sentence (``Complete reference for the
        GitHub repository settings...``) and the doc-purpose sentence
        (``This page documents...``) must both survive; only the middle
        sentence pointing at deleted ``repo_settings.py`` goes away.
        """
        from tools.pyproject_template.cleanup import scrub_template_references

        github_settings = tmp_path / "docs" / "development" / "github-repository-settings.md"
        github_settings.parent.mkdir(parents=True)
        github_settings.write_text(self._GITHUB_SETTINGS_WITH_TEMPLATE_REFS, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        new = github_settings.read_text(encoding="utf-8")
        # The broken-link sentence is gone.
        assert "tools/pyproject_template/repo_settings.py" not in new
        assert "update_all_repo_settings()" not in new
        # The first sentence survives.
        assert "Complete reference for the GitHub repository settings this template expects." in new
        # The doc-purpose sentence survives.
        assert "This page documents what each setting is" in new
        assert github_settings in changed

    def test_scrubs_release_automation_new_projects_paragraph(self, tmp_path: Path) -> None:
        """release-and-automation.md: paragraph rewritten, surroundings intact (#474).

        The lead ``**New projects (bootstrap flow).**`` and the
        ``git push origin v0.0.0`` code block underneath must survive
        untouched. Only the broken ``configure.py`` link is removed; the
        replacement prose still tells the user the v0.0.0 tag exists.
        """
        from tools.pyproject_template.cleanup import scrub_template_references

        release_auto = tmp_path / "docs" / "development" / "release-and-automation.md"
        release_auto.parent.mkdir(parents=True)
        release_auto.write_text(self._RELEASE_AUTO_WITH_TEMPLATE_REFS, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        new = release_auto.read_text(encoding="utf-8")
        # The broken link is gone.
        assert "tools/pyproject_template/configure.py" not in new
        # The lead survives (paragraph was rewritten, not stripped).
        assert "**New projects (bootstrap flow).**" in new
        # The trailing code block survives untouched.
        assert "```bash\ngit push origin v0.0.0\n```" in new
        # The user-facing instruction is preserved with the new wording.
        assert "auto-seeded on the" in new
        assert "only push" in new
        # The unrelated "Existing projects" paragraph + code block survive.
        assert "**Existing projects (synced from the template before the auto-seed" in new
        assert release_auto in changed

    def test_scrub_idempotent_for_new_targets(self, tmp_path: Path) -> None:
        """Second pass on already-scrubbed new-target files is a no-op (#474)."""
        from tools.pyproject_template.cleanup import scrub_template_references

        github_settings = tmp_path / "docs" / "development" / "github-repository-settings.md"
        github_settings.parent.mkdir(parents=True)
        github_settings.write_text(self._GITHUB_SETTINGS_WITH_TEMPLATE_REFS, encoding="utf-8")

        release_auto = tmp_path / "docs" / "development" / "release-and-automation.md"
        release_auto.write_text(self._RELEASE_AUTO_WITH_TEMPLATE_REFS, encoding="utf-8")

        # First pass: changes expected on both files.
        first_changed = scrub_template_references(tmp_path)
        assert github_settings in first_changed
        assert release_auto in first_changed

        # Snapshot the post-first-pass file contents.
        snapshots = {path: path.read_text(encoding="utf-8") for path in first_changed}

        # Second pass: nothing changes.
        second_changed = scrub_template_references(tmp_path)
        assert second_changed == []

        for path, original in snapshots.items():
            assert path.read_text(encoding="utf-8") == original

    def test_dry_run_does_not_write_new_targets(self, tmp_path: Path) -> None:
        """Under dry_run=True the new-target files are reported but not written (#474)."""
        from tools.pyproject_template.cleanup import scrub_template_references

        github_settings = tmp_path / "docs" / "development" / "github-repository-settings.md"
        github_settings.parent.mkdir(parents=True)
        github_settings.write_text(self._GITHUB_SETTINGS_WITH_TEMPLATE_REFS, encoding="utf-8")

        release_auto = tmp_path / "docs" / "development" / "release-and-automation.md"
        release_auto.write_text(self._RELEASE_AUTO_WITH_TEMPLATE_REFS, encoding="utf-8")

        changed = scrub_template_references(tmp_path, dry_run=True)

        # Both files are reported as would-change.
        assert github_settings in changed
        assert release_auto in changed
        # But nothing was written.
        assert (
            github_settings.read_text(encoding="utf-8") == self._GITHUB_SETTINGS_WITH_TEMPLATE_REFS
        )
        assert release_auto.read_text(encoding="utf-8") == self._RELEASE_AUTO_WITH_TEMPLATE_REFS


REPO_ROOT = Path(__file__).resolve().parents[2]

_SUITE_MENTION = "tools/pyproject_template"


def _non_legacy(name: str | None = None) -> list[ScrubRewrite]:
    return [r for r in SCRUB_REWRITES if not r.legacy and (name is None or r.name == name)]


@pytest.fixture(scope="module")
def formatted_pyproject(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The real pyproject.toml after ``pyproject-fmt``, as the wizard feeds the scrubber."""
    path = tmp_path_factory.mktemp("pyproject_fmt") / "pyproject.toml"
    path.write_text((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8")
    # Exit code 1 means the formatter rewrote the file, which is expected here.
    result = subprocess.run(
        [sys.executable, "-m", "pyproject_fmt", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    text = path.read_text(encoding="utf-8")
    tomllib.loads(text)
    assert text != (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return text


def _real_forms(target: str, formatted_pyproject: str) -> list[str]:
    """Every form of ``target`` a spawned project can hold when the scrubber runs."""
    forms = [(REPO_ROOT / target).read_text(encoding="utf-8")]
    if target == "pyproject.toml":
        forms.append(formatted_pyproject)
    return forms


class TestScrubRewritesReachRealFiles:
    """Every rewrite must change the real shipped file, not only a hand-built fixture.

    The unit tests above feed the scrubber fixtures written to match its own
    patterns, so they pass even when the real file has drifted away from them
    (#1416). Legacy patterns are excluded: matching an old wording proves
    nothing about the file as shipped.
    """

    @pytest.mark.parametrize("name", sorted({r.name for r in SCRUB_REWRITES}))
    def test_non_legacy_patterns_change_every_real_form(
        self, name: str, formatted_pyproject: str
    ) -> None:
        rewrites = _non_legacy(name)
        assert rewrites, f"{name} has only legacy patterns"
        target = rewrites[0].target
        for form in _real_forms(target, formatted_pyproject):
            new = form
            for rewrite in rewrites:
                new = rewrite.pattern.sub(rewrite.replacement, new)
            assert new != form, f"{name}: non-legacy patterns do not change {target}"

    @pytest.mark.parametrize(
        "rewrite",
        _non_legacy(),
        ids=[f"{r.name}-{i}" for i, r in enumerate(_non_legacy())],
    )
    def test_each_non_legacy_pattern_matches_a_real_form(
        self, rewrite: ScrubRewrite, formatted_pyproject: str
    ) -> None:
        forms = _real_forms(rewrite.target, formatted_pyproject)
        assert any(rewrite.pattern.search(form) for form in forms), (
            f"{rewrite.name}: pattern {rewrite.pattern.pattern!r} matches no real form"
        )

    @pytest.mark.parametrize(
        "rewrite, opening",
        [
            (
                _non_legacy("pyproject-ruff-per-file-ignores")[0],
                '"tools/pyproject_template/*.py" = [\n',
            ),
            (
                _non_legacy("pyproject-ruff-per-file-ignores")[1],
                'lint.per-file-ignores."tools/pyproject_template/*.py" = [\n',
            ),
        ],
        ids=["table-form", "dotted-form"],
    )
    def test_ruff_ignores_pattern_does_not_backtrack_exponentially(
        self, rewrite: ScrubRewrite, opening: str
    ) -> None:
        """A body of tab-only lines with no closing ``]`` must fail fast (CodeQL py/redos).

        An ambiguous body line such as ``[ \\t]+[^\\n]*`` lets the engine split each
        run of tabs many ways, so the time doubles with every added line. The search
        runs in a child process so a regression fails on the timeout instead of
        hanging the test run; no duration is measured.
        """
        text = opening + "\t\t\n" * 40
        code = "import re, sys; re.compile(sys.argv[1], int(sys.argv[2])).search(sys.argv[3])"
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    code,
                    rewrite.pattern.pattern,
                    str(rewrite.pattern.flags),
                    text,
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired:
            pytest.fail(f"{rewrite.pattern.pattern!r} backtracks exponentially on tab-only lines")
        assert result.returncode == 0, result.stderr

    @pytest.mark.parametrize("form", ["shipped", "formatted"])
    def test_whole_run_on_real_pyproject(
        self, form: str, formatted_pyproject: str, tmp_path: Path
    ) -> None:
        original = (
            (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
            if form == "shipped"
            else formatted_pyproject
        )
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(original, encoding="utf-8")

        changed = scrub_template_references(tmp_path)

        assert changed == [pyproject]
        new = pyproject.read_text(encoding="utf-8")

        expected = tomllib.loads(original)
        ruff_ignores = expected["tool"]["ruff"]["lint"]["per-file-ignores"]
        del ruff_ignores["tools/pyproject_template/*.py"]
        overrides = expected["tool"]["mypy"]["overrides"]
        remaining = [o for o in overrides if "check_template_updates" not in o["module"]]
        assert len(remaining) == len(overrides) - 1
        expected["tool"]["mypy"]["overrides"] = remaining
        assert tomllib.loads(new) == expected
        assert {"module": "doit.*", "ignore_missing_imports": True} in remaining
        assert "tests/benchmarks/*.py" in ruff_ignores

        # Only the coverage ``run.omit`` entry and its comment may still name the suite.
        mentions = [line for line in new.splitlines() if _SUITE_MENTION in line]
        assert len(mentions) == 2, mentions
        assert mentions[0].startswith("# tools/pyproject_template/ is the template's own")
        assert "omit" in mentions[1]
        omit = tomllib.loads(new)["tool"]["coverage"]["run"]["omit"]
        assert omit == ["tools/pyproject_template/*"]

        # Idempotent: a second run changes nothing.
        assert scrub_template_references(tmp_path) == []
        assert pyproject.read_text(encoding="utf-8") == new

    def test_release_doc_keeps_the_rest_of_the_paragraph(self, tmp_path: Path) -> None:
        doc = tmp_path / "docs" / "development" / "release-and-automation.md"
        doc.parent.mkdir(parents=True)
        original = (REPO_ROOT / "docs/development/release-and-automation.md").read_text(
            encoding="utf-8"
        )
        doc.write_text(original, encoding="utf-8")

        assert scrub_template_references(tmp_path) == [doc]

        new = doc.read_text(encoding="utf-8")
        assert "configure.py" not in new
        flat = " ".join(new.split())  # the paragraph wraps lines
        assert "stays local" in flat
        assert "starts the release workflow" in flat
        assert "```bash\ngit push origin v0.0.0\n```" in new


class TestCleanupAllDeletesTemplateCleanTask:
    """Regression test for issue #469: ``tools/doit/template_clean.py`` goes away.

    The doit task file imports the template cleanup module, which is deleted
    under ``CleanupMode.ALL``. Leaving the task behind is misleading because
    it would fail on invocation in a spawned repo.
    """

    def test_cleanup_all_deletes_template_clean_task(self, tmp_path: Path) -> None:
        """template_clean.py is in ALL_TEMPLATE_FILES and gets deleted."""
        from tools.pyproject_template.cleanup import (
            ALL_TEMPLATE_FILES,
            CleanupMode,
            cleanup_template_files,
        )

        # Verify the constant itself lists the file (documents intent).
        assert "tools/doit/template_clean.py" in ALL_TEMPLATE_FILES

        # Create the file and run ALL-mode cleanup.
        template_clean = tmp_path / "tools" / "doit" / "template_clean.py"
        template_clean.parent.mkdir(parents=True)
        template_clean.write_text("# placeholder", encoding="utf-8")

        result = cleanup_template_files(CleanupMode.ALL, tmp_path)

        assert not template_clean.exists()
        # And the deleted_files list reflects the removal.
        assert any(p.name == "template_clean.py" for p in result.deleted_files)

    def test_cleanup_setup_only_leaves_template_clean_task(self, tmp_path: Path) -> None:
        """Under SETUP_ONLY mode, template_clean.py survives (bug-#469 scope)."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        template_clean = tmp_path / "tools" / "doit" / "template_clean.py"
        template_clean.parent.mkdir(parents=True)
        template_clean.write_text("# placeholder", encoding="utf-8")

        cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path)

        assert template_clean.exists()


class TestCleanupAllInvokesScrubber:
    """``cleanup_template_files(CleanupMode.ALL)`` calls the scrubber."""

    def test_all_mode_scrubs_pyproject(self, tmp_path: Path) -> None:
        """ALL-mode cleanup removes the tools.pyproject_template mypy override."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        pyproject_content = (
            "[tool.mypy]\n"
            "strict = true\n"
            "\n"
            "[[tool.mypy.overrides]]\n"
            "# Standalone scripts using sys.path manipulation; excluded from discovery\n"
            "# but still followed via imports from bootstrap.py\n"
            'module = "tools.pyproject_template.*"\n'
            'follow_imports = "skip"\n'
            "\n"
            "[tool.pytest.ini_options]\n"
            'minversion = "8.0"\n'
        )
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(pyproject_content, encoding="utf-8")

        # We need at least one deletable file so ALL-mode has work to do.
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.ALL, tmp_path)

        new = pyproject.read_text(encoding="utf-8")
        assert "tools.pyproject_template" not in new

    def test_setup_only_mode_does_not_scrub(self, tmp_path: Path) -> None:
        """SETUP_ONLY mode leaves scrubber targets untouched."""
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        pyproject_content = (
            "[[tool.mypy.overrides]]\n"
            "# guarded\n"
            'module = "tools.pyproject_template.*"\n'
            'follow_imports = "skip"\n'
            "\n"
        )
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(pyproject_content, encoding="utf-8")
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path)

        # Scrubber must not run under SETUP_ONLY.
        assert pyproject.read_text(encoding="utf-8") == pyproject_content

    def test_all_mode_invokes_regenerate_and_check(self, tmp_path: Path) -> None:
        """ALL-mode invokes ``regenerate_doc_toc`` AND ``check_stale_template_references`` (#474).

        Mocks both helpers so we don't depend on the real subprocess; asserts
        that they're each called exactly once. Also asserts the SETUP_ONLY path
        regenerates the TOC but never runs the stale-reference sweep (#1415).
        """
        from tools.pyproject_template import cleanup as cleanup_module
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        # ALL-mode needs at least one deletable file so the function reaches
        # the post-cleanup helpers.
        (tmp_path / "bootstrap.py").touch()

        with (
            patch.object(cleanup_module, "regenerate_doc_toc", return_value=False) as mock_regen,
            patch.object(
                cleanup_module, "check_stale_template_references", return_value=[]
            ) as mock_check,
        ):
            cleanup_template_files(CleanupMode.ALL, tmp_path)

        mock_regen.assert_called_once_with(tmp_path, dry_run=False)
        mock_check.assert_called_once_with(tmp_path)

        # SETUP_ONLY mode regenerates the TOC but never runs the stale-reference sweep.
        (tmp_path / "bootstrap.py").touch()  # recreate (was deleted above)
        with (
            patch.object(cleanup_module, "regenerate_doc_toc", return_value=False) as mock_regen2,
            patch.object(
                cleanup_module, "check_stale_template_references", return_value=[]
            ) as mock_check2,
        ):
            cleanup_template_files(CleanupMode.SETUP_ONLY, tmp_path)

        mock_regen2.assert_called_once_with(tmp_path, dry_run=False)
        mock_check2.assert_not_called()


class TestRegenerateDocToc:
    """Tests for ``regenerate_doc_toc`` (issue #474)."""

    def test_returns_false_when_script_missing(self, tmp_path: Path) -> None:
        """No ``tools/generate_doc_toc.py`` -> return False, no exception."""
        from tools.pyproject_template.cleanup import regenerate_doc_toc

        # Only a TOC; no generator script.
        toc = tmp_path / "docs" / "TABLE_OF_CONTENTS.md"
        toc.parent.mkdir(parents=True)
        toc.write_text("# TOC\n", encoding="utf-8")

        assert regenerate_doc_toc(tmp_path) is False

    def test_returns_false_when_toc_missing(self, tmp_path: Path) -> None:
        """No ``docs/TABLE_OF_CONTENTS.md`` -> return False."""
        from tools.pyproject_template.cleanup import regenerate_doc_toc

        # Only a script; no TOC.
        script = tmp_path / "tools" / "generate_doc_toc.py"
        script.parent.mkdir(parents=True)
        script.write_text("print('hi')\n", encoding="utf-8")

        assert regenerate_doc_toc(tmp_path) is False

    def test_invokes_subprocess_and_reports_change(self, tmp_path: Path) -> None:
        """Mocked subprocess: exit 1 -> True, exit 0 -> False, exit 2 -> False (warns)."""
        from tools.pyproject_template.cleanup import regenerate_doc_toc

        # Both files must exist for the function to invoke the subprocess.
        script = tmp_path / "tools" / "generate_doc_toc.py"
        script.parent.mkdir(parents=True)
        script.write_text("print('hi')\n", encoding="utf-8")
        toc = tmp_path / "docs" / "TABLE_OF_CONTENTS.md"
        toc.parent.mkdir(parents=True)
        toc.write_text("# TOC\n", encoding="utf-8")

        # Exit 1 = changes written -> True.
        completed_changed = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
        with patch("subprocess.run", return_value=completed_changed) as mock_run:
            assert regenerate_doc_toc(tmp_path) is True
            mock_run.assert_called_once()

        # Exit 0 = no change -> False (success path, but nothing happened).
        completed_nochange = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        )
        with patch("subprocess.run", return_value=completed_nochange):
            assert regenerate_doc_toc(tmp_path) is False

        # Exit 2 = real failure -> False (warning logged).
        completed_failed = subprocess.CompletedProcess(
            args=[], returncode=2, stdout="", stderr="boom"
        )
        with patch("subprocess.run", return_value=completed_failed):
            assert regenerate_doc_toc(tmp_path) is False

    def test_dry_run_does_not_invoke_subprocess(self, tmp_path: Path) -> None:
        """Under dry_run=True the subprocess is NOT invoked; returns True."""
        from tools.pyproject_template.cleanup import regenerate_doc_toc

        script = tmp_path / "tools" / "generate_doc_toc.py"
        script.parent.mkdir(parents=True)
        script.write_text("print('hi')\n", encoding="utf-8")
        toc = tmp_path / "docs" / "TABLE_OF_CONTENTS.md"
        toc.parent.mkdir(parents=True)
        toc.write_text("# TOC\n", encoding="utf-8")

        with patch("subprocess.run") as mock_run:
            assert regenerate_doc_toc(tmp_path, dry_run=True) is True
            mock_run.assert_not_called()


class TestCheckStaleTemplateReferences:
    """Tests for ``check_stale_template_references`` (issue #474)."""

    def test_returns_empty_when_docs_clean(self, tmp_path: Path) -> None:
        """Clean docs tree (no markers) -> empty list."""
        from tools.pyproject_template.cleanup import check_stale_template_references

        clean_doc = tmp_path / "docs" / "guide.md"
        clean_doc.parent.mkdir(parents=True)
        clean_doc.write_text("# Guide\n\nNothing template-y here.\n", encoding="utf-8")

        assert check_stale_template_references(tmp_path) == []

    def test_detects_pyproject_template_marker_in_docs(self, tmp_path: Path) -> None:
        """``tools/pyproject_template/`` in a doc -> reported with line number."""
        from tools.pyproject_template.cleanup import check_stale_template_references

        bad_doc = tmp_path / "docs" / "guide.md"
        bad_doc.parent.mkdir(parents=True)
        bad_doc.write_text(
            "# Guide\n\nSee `tools/pyproject_template/foo.py` for details.\n",
            encoding="utf-8",
        )

        survivors = check_stale_template_references(tmp_path)
        assert len(survivors) == 1
        path, line_no, content = survivors[0]
        assert path == bad_doc
        assert line_no == 3
        assert "tools/pyproject_template/foo.py" in content

    def test_detects_template_tools_reference_marker(self, tmp_path: Path) -> None:
        """``template/tools-reference.md`` in a doc -> reported."""
        from tools.pyproject_template.cleanup import check_stale_template_references

        bad_doc = tmp_path / "docs" / "TABLE_OF_CONTENTS.md"
        bad_doc.parent.mkdir(parents=True)
        bad_doc.write_text(
            "# TOC\n\n- [Tools](template/tools-reference.md)\n",
            encoding="utf-8",
        )

        survivors = check_stale_template_references(tmp_path)
        assert len(survivors) == 1
        path, _, content = survivors[0]
        assert path == bad_doc
        assert "template/tools-reference.md" in content

    def test_skips_missing_docs_directory(self, tmp_path: Path) -> None:
        """No ``docs/`` directory -> empty list (and README still scanned if present)."""
        from tools.pyproject_template.cleanup import check_stale_template_references

        # No docs/ at all.
        assert check_stale_template_references(tmp_path) == []

        # Add a clean README to confirm it's scanned without error.
        readme = tmp_path / "README.md"
        readme.write_text("# Hi\nNothing template-y here.\n", encoding="utf-8")
        assert check_stale_template_references(tmp_path) == []

    def test_scans_readme_at_root(self, tmp_path: Path) -> None:
        """``README.md`` with a marker is reported."""
        from tools.pyproject_template.cleanup import check_stale_template_references

        readme = tmp_path / "README.md"
        readme.write_text(
            "# Project\n\nRun `tools/doit/template_clean.py --setup` to clean up.\n",
            encoding="utf-8",
        )

        survivors = check_stale_template_references(tmp_path)
        assert len(survivors) == 1
        path, line_no, content = survivors[0]
        assert path == readme
        assert line_no == 3
        assert "tools/doit/template_clean" in content


class TestSetupFilesIncludesTemplateOwnedTests:
    """SETUP_FILES must include every template-owned test so downstream sheds them.

    This is the structural invariant: the single source of truth
    ``TEMPLATE_OWNED_TEST_FILES`` must be fully reflected in ``SETUP_FILES``.
    A mismatch means a tooling test could silently remain in a downstream project.
    """

    def test_setup_files_contains_all_template_owned_test_files(self) -> None:
        """Every path in TEMPLATE_OWNED_TEST_FILES is present in SETUP_FILES."""
        from tools.pyproject_template.cleanup import SETUP_FILES
        from tools.pyproject_template.utils import TEMPLATE_OWNED_TEST_FILES

        missing = [p for p in TEMPLATE_OWNED_TEST_FILES if p not in SETUP_FILES]
        assert not missing, (
            f"SETUP_FILES is missing template-owned test paths: {missing}. "
            "Ensure SETUP_FILES uses *TEMPLATE_OWNED_TEST_FILES in cleanup.py."
        )

    def test_setup_only_cleanup_targets_include_owned_tests(self, tmp_path: Path) -> None:
        """``get_files_to_delete`` for SETUP_ONLY lists template-owned tests when present."""
        from tools.pyproject_template.cleanup import CleanupMode, get_files_to_delete
        from tools.pyproject_template.utils import TEMPLATE_OWNED_TEST_FILES

        # Create one of the owned test files on disk so get_files_to_delete can find it.
        sample_rel = TEMPLATE_OWNED_TEST_FILES[0]
        sample_path = tmp_path / sample_rel
        sample_path.parent.mkdir(parents=True, exist_ok=True)
        sample_path.write_text("# placeholder\n", encoding="utf-8")

        files = get_files_to_delete(CleanupMode.SETUP_ONLY, tmp_path)
        file_posix = [f.relative_to(tmp_path).as_posix() for f in files]
        assert sample_rel in file_posix, (
            f"{sample_rel!r} was not targeted by SETUP_ONLY cleanup. "
            "Check that SETUP_FILES includes *TEMPLATE_OWNED_TEST_FILES."
        )


class TestRecordSyncExcludes:
    """`cleanup --all` records the paths it deletes in sync-exclude.toml (#1406)."""

    @staticmethod
    def _path(root: Path) -> Path:
        return root / ".config" / "pyproject_template" / "sync-exclude.toml"

    @staticmethod
    def _load(path: Path) -> dict[str, object]:
        import tomllib

        return tomllib.loads(path.read_bytes().decode("utf-8"))

    def test_absent_file_is_created(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        added = record_sync_excludes(tmp_path)

        assert added == CLEANUP_SYNC_EXCLUDES
        assert self._load(self._path(tmp_path)) == {"exclude": CLEANUP_SYNC_EXCLUDES}

    def test_empty_file_gets_a_new_array(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text("", encoding="utf-8")

        record_sync_excludes(tmp_path)

        assert self._load(self._path(tmp_path)) == {"exclude": CLEANUP_SYNC_EXCLUDES}

    def test_one_line_array_keeps_the_projects_entries(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text('exclude = ["examples/*"]\n', encoding="utf-8")

        record_sync_excludes(tmp_path)

        assert self._load(self._path(tmp_path)) == {
            "exclude": [*CLEANUP_SYNC_EXCLUDES, "examples/*"]
        }

    def test_empty_array_is_extended(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text("exclude = []\n", encoding="utf-8")

        record_sync_excludes(tmp_path)

        assert self._load(self._path(tmp_path)) == {"exclude": CLEANUP_SYNC_EXCLUDES}

    def test_multi_line_array_keeps_comments_and_other_keys(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        original = (
            "# mine\nname = 'x'\nexclude = [\n    # keep my example\n    'examples/*',\n]\n"
            "[other]\nexclude = ['not-this-one']\n"
        )
        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text(original, encoding="utf-8")

        record_sync_excludes(tmp_path)

        text = self._path(tmp_path).read_text(encoding="utf-8")
        assert "# mine" in text
        assert "# keep my example" in text
        assert self._load(self._path(tmp_path)) == {
            "name": "x",
            "exclude": [*CLEANUP_SYNC_EXCLUDES, "examples/*"],
            "other": {"exclude": ["not-this-one"]},
        }

    def test_only_missing_entries_are_added(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text('exclude = ["bootstrap.py"]\n', encoding="utf-8")

        added = record_sync_excludes(tmp_path)

        assert "bootstrap.py" not in added
        recorded = self._load(self._path(tmp_path))["exclude"]
        assert isinstance(recorded, list)
        assert sorted(recorded) == sorted(CLEANUP_SYNC_EXCLUDES)

    def test_crlf_line_endings_survive(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_bytes(b'# mine\r\nexclude = [\r\n    "examples/*",\r\n]\r\n')

        record_sync_excludes(tmp_path)

        raw = self._path(tmp_path).read_bytes()
        assert raw.count(b"\r\n") == raw.count(b"\n")
        assert self._load(self._path(tmp_path)) == {
            "exclude": [*CLEANUP_SYNC_EXCLUDES, "examples/*"]
        }

    def test_file_without_an_exclude_key_gets_one(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text("# only a comment\n[table]\nkey = 1\n", encoding="utf-8")

        record_sync_excludes(tmp_path)

        assert self._load(self._path(tmp_path)) == {
            "exclude": CLEANUP_SYNC_EXCLUDES,
            "table": {"key": 1},
        }

    @pytest.mark.parametrize("content", ["not = valid toml [[\n", 'exclude = "a string"\n'])
    def test_unusable_file_is_left_untouched_with_a_warning(
        self, tmp_path: Path, content: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from tools.pyproject_template.cleanup import record_sync_excludes

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text(content, encoding="utf-8")

        assert record_sync_excludes(tmp_path) == []

        assert self._path(tmp_path).read_text(encoding="utf-8") == content
        assert "docs/template/*" in capsys.readouterr().out

    def test_second_run_changes_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import record_sync_excludes

        record_sync_excludes(tmp_path)
        first = self._path(tmp_path).read_bytes()

        assert record_sync_excludes(tmp_path) == []
        assert self._path(tmp_path).read_bytes() == first

    def test_dry_run_reports_and_writes_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CLEANUP_SYNC_EXCLUDES, record_sync_excludes

        assert record_sync_excludes(tmp_path, dry_run=True) == CLEANUP_SYNC_EXCLUDES
        assert not self._path(tmp_path).exists()

    def test_cleanup_all_keeps_the_config_directory(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import (
            CleanupMode,
            cleanup_template_files,
        )

        config = tmp_path / ".config" / "pyproject_template"
        config.mkdir(parents=True)
        (config / "settings.toml").write_text("# mine\n", encoding="utf-8")
        (config / "agents.local.toml").write_text("# agents\n", encoding="utf-8")
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.ALL, root=tmp_path)

        assert (config / "settings.toml").read_text(encoding="utf-8") == "# mine\n"
        assert (config / "agents.local.toml").read_text(encoding="utf-8") == "# agents\n"
        assert (config / "sync-exclude.toml").is_file()

    def test_cleanup_all_dry_run_writes_no_sync_exclude(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.ALL, root=tmp_path, dry_run=True)

        assert not self._path(tmp_path).exists()


class TestSetupModeRecordsAndFixesDocs:
    """`cleanup --setup` records the four removed paths, fixes the nav and the TOC (#1415)."""

    FOUR: ClassVar[list[str]] = [
        "bootstrap.py",
        "tools/pyproject_template/setup_repo.py",
        "docs/template/new-project.md",
        "docs/template/migration.md",
    ]
    NAV = (
        "nav:\n"
        "  - Home: index.md\n"
        "  - Template:\n"
        "      - Overview: template/index.md\n"
        "      - New Project Setup: template/new-project.md\n"
        "      - Migration Guide: template/migration.md\n"
        "      - Tools Reference: template/tools-reference.md\n"
        "  - Decisions:\n"
        "      - Overview: decisions/README.md\n"
    )

    @staticmethod
    def _path(root: Path) -> Path:
        return root / ".config" / "pyproject_template" / "sync-exclude.toml"

    @staticmethod
    def _load(path: Path) -> dict[str, object]:
        import tomllib

        return tomllib.loads(path.read_bytes().decode("utf-8"))

    def test_setup_excludes_are_the_four_exact_paths(self) -> None:
        from tools.pyproject_template.cleanup import SETUP_SYNC_EXCLUDES

        assert SETUP_SYNC_EXCLUDES == self.FOUR
        assert not any("*" in entry for entry in SETUP_SYNC_EXCLUDES)

    def test_setup_records_exactly_the_four_entries(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)

        assert self._load(self._path(tmp_path))["exclude"] == self.FOUR

    def test_setup_then_all_gives_the_union_without_duplicates(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import (
            CLEANUP_SYNC_EXCLUDES,
            CleanupMode,
            cleanup_template_files,
        )

        (tmp_path / "bootstrap.py").touch()
        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)
        (tmp_path / "bootstrap.py").touch()
        cleanup_template_files(CleanupMode.ALL, root=tmp_path)

        recorded = self._load(self._path(tmp_path))["exclude"]
        assert isinstance(recorded, list)
        assert len(recorded) == len(set(recorded))
        assert set(recorded) == set(self.FOUR) | set(CLEANUP_SYNC_EXCLUDES)

    def test_setup_twice_changes_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        (tmp_path / "mkdocs.yml").write_bytes(self.NAV.encode("utf-8"))
        (tmp_path / "bootstrap.py").touch()
        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)
        first = (self._path(tmp_path).read_bytes(), (tmp_path / "mkdocs.yml").read_bytes())

        (tmp_path / "bootstrap.py").touch()
        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)

        assert (self._path(tmp_path).read_bytes(), (tmp_path / "mkdocs.yml").read_bytes()) == first

    def test_setup_keeps_comments_and_existing_entries(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text('# mine\nexclude = [\n    "mine/*",\n]\n', encoding="utf-8")
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)

        text = self._path(tmp_path).read_text(encoding="utf-8")
        assert "# mine" in text
        recorded = self._load(self._path(tmp_path))["exclude"]
        assert isinstance(recorded, list)
        assert set(recorded) == {"mine/*", *self.FOUR}

    def test_setup_leaves_a_malformed_file_untouched(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        self._path(tmp_path).parent.mkdir(parents=True)
        self._path(tmp_path).write_text("exclude = [\n", encoding="utf-8")
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path)

        assert self._path(tmp_path).read_text(encoding="utf-8") == "exclude = [\n"

    def test_setup_dry_run_changes_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files

        (tmp_path / "mkdocs.yml").write_bytes(self.NAV.encode("utf-8"))
        (tmp_path / "bootstrap.py").touch()

        cleanup_template_files(CleanupMode.SETUP_ONLY, root=tmp_path, dry_run=True)

        assert not self._path(tmp_path).exists()
        assert (tmp_path / "mkdocs.yml").read_bytes() == self.NAV.encode("utf-8")
        assert (tmp_path / "bootstrap.py").exists()

    def test_nav_removes_only_the_two_deleted_pages(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import remove_setup_nav_lines

        (tmp_path / "mkdocs.yml").write_bytes(self.NAV.encode("utf-8"))

        assert remove_setup_nav_lines(tmp_path) is True

        text = (tmp_path / "mkdocs.yml").read_text(encoding="utf-8")
        assert "new-project.md" not in text
        assert "migration.md" not in text
        for kept in ("Template:", "template/index.md", "template/tools-reference.md"):
            assert kept in text

    @pytest.mark.parametrize(
        "line",
        [
            '      - "New Project Setup": "template/new-project.md"\n',
            "      - 'Migration': 'template/migration.md'\n",
            "      - template/migration.md\n",
            "          - Migration Guide:   template/migration.md   \n",
        ],
    )
    def test_nav_handles_quotes_bare_targets_and_indent(self, tmp_path: Path, line: str) -> None:
        from tools.pyproject_template.cleanup import remove_setup_nav_lines

        content = f"nav:\n  - Template:\n      - Overview: template/index.md\n{line}"
        (tmp_path / "mkdocs.yml").write_bytes(content.encode("utf-8"))

        assert remove_setup_nav_lines(tmp_path) is True

        assert (tmp_path / "mkdocs.yml").read_bytes() == (
            b"nav:\n  - Template:\n      - Overview: template/index.md\n"
        )

    def test_nav_preserves_crlf_line_endings(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import remove_setup_nav_lines

        (tmp_path / "mkdocs.yml").write_bytes(self.NAV.replace("\n", "\r\n").encode("utf-8"))

        assert remove_setup_nav_lines(tmp_path) is True

        data = (tmp_path / "mkdocs.yml").read_bytes()
        assert b"new-project.md" not in data
        assert data.count(b"\r\n") == data.count(b"\n")
        assert b"template/tools-reference.md\r\n" in data

    def test_nav_without_the_pages_is_a_no_op(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import remove_setup_nav_lines

        content = b"nav:\n  - Home: index.md\n"
        (tmp_path / "mkdocs.yml").write_bytes(content)

        assert remove_setup_nav_lines(tmp_path) is False
        assert (tmp_path / "mkdocs.yml").read_bytes() == content
        assert remove_setup_nav_lines(tmp_path / "missing") is False


class TestEditsAndDetection:
    """``edit_files_for_cleanup``, ``detect_cleanup_mode`` and ``paths_shed`` (#1488)."""

    def _mkdocs(self, root: Path) -> Path:
        path = root / "mkdocs.yml"
        path.write_text(
            "nav:\n  - Home: index.md\n  - Template:\n      - Index: template/index.md\n"
            "      - New: template/new-project.md\n",
            encoding="utf-8",
        )
        return path

    def test_edits_change_files_and_delete_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, edit_files_for_cleanup

        mkdocs = self._mkdocs(tmp_path)
        page = tmp_path / "docs" / "template" / "index.md"
        page.parent.mkdir(parents=True)
        page.write_text("x", encoding="utf-8")
        assert edit_files_for_cleanup(CleanupMode.SETUP_ONLY, tmp_path) is True
        assert "new-project" not in mkdocs.read_text(encoding="utf-8")
        assert "Template:" in mkdocs.read_text(encoding="utf-8")
        assert edit_files_for_cleanup(CleanupMode.ALL, tmp_path) is True
        assert "Template:" not in mkdocs.read_text(encoding="utf-8")
        assert page.is_file()

    def test_dry_run_changes_nothing(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, edit_files_for_cleanup

        mkdocs = self._mkdocs(tmp_path)
        before = mkdocs.read_bytes()
        assert edit_files_for_cleanup(CleanupMode.ALL, tmp_path, dry_run=True) is True
        assert mkdocs.read_bytes() == before

    def test_detects_a_recorded_all(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import (
            CLEANUP_SYNC_EXCLUDES,
            CleanupMode,
            detect_cleanup_mode,
        )

        (tmp_path / "docs" / "template").mkdir(parents=True)
        assert detect_cleanup_mode(tmp_path, list(CLEANUP_SYNC_EXCLUDES)) == CleanupMode.ALL

    def test_detects_all_from_the_missing_suite(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, detect_cleanup_mode

        assert detect_cleanup_mode(tmp_path, []) == CleanupMode.ALL

    def test_detects_setup_recorded_or_by_absence(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import (
            SETUP_SYNC_EXCLUDES,
            CleanupMode,
            detect_cleanup_mode,
        )

        (tmp_path / "docs" / "template").mkdir(parents=True)
        (tmp_path / "docs" / "template" / "index.md").write_text("x", encoding="utf-8")
        assert detect_cleanup_mode(tmp_path, list(SETUP_SYNC_EXCLUDES)) == CleanupMode.SETUP_ONLY
        assert detect_cleanup_mode(tmp_path, []) == CleanupMode.SETUP_ONLY

    def test_detects_none_when_nothing_was_cleaned(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import SETUP_SYNC_EXCLUDES, detect_cleanup_mode

        (tmp_path / "docs" / "template").mkdir(parents=True)
        (tmp_path / "docs" / "template" / "new-project.md").write_text("x", encoding="utf-8")
        assert detect_cleanup_mode(tmp_path, list(SETUP_SYNC_EXCLUDES[:2])) is None

    def test_paths_shed_lists_files_and_directory_contents(self, tmp_path: Path) -> None:
        from tools.pyproject_template.cleanup import CleanupMode, paths_shed

        for rel in ("bootstrap.py", "tools/pyproject_template/x.py", "docs/index.md"):
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text("x", encoding="utf-8")
        assert paths_shed(CleanupMode.SETUP_ONLY, tmp_path) == {"bootstrap.py"}
        assert paths_shed(CleanupMode.ALL, tmp_path) == {
            "bootstrap.py",
            "tools/pyproject_template/x.py",
        }

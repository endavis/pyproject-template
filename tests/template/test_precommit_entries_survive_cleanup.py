"""Guard that no pre-commit hook entry names a path that cleanup deletes (#1407).

``tests/test_precommit_entry_paths.py`` only checks that named paths exist, so it
passes in the template, where ``bootstrap.py`` still exists. This test checks each
hook entry against what cleanup deletes, taken from cleanup's own definitions.

Template-owned: it imports ``tools.pyproject_template``, which configuration sheds.
"""

from __future__ import annotations

import shlex
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import yaml

from tools.pyproject_template.cleanup import (
    ALL_TEMPLATE_DIRS,
    ALL_TEMPLATE_FILES,
    SETUP_FILES,
    CleanupMode,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG = REPO_ROOT / ".pre-commit-config.yaml"


def _deleted(mode: CleanupMode) -> tuple[set[PurePosixPath], set[PurePosixPath]]:
    """Return ``(files, dirs)`` cleanup deletes in ``mode``, relative to the root."""
    files = list(SETUP_FILES)
    dirs: list[str] = []
    if mode == CleanupMode.ALL:
        files.extend(ALL_TEMPLATE_FILES)
        dirs.extend(ALL_TEMPLATE_DIRS)
    return {PurePosixPath(f) for f in files}, {PurePosixPath(d) for d in dirs}


def _entry_tokens(config: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ``(hook id, token)`` for each path-like token of every hook entry."""
    tokens: list[tuple[str, str]] = []
    for repo in config.get("repos", []):
        for hook in repo.get("hooks", []):
            if "entry" not in hook:
                continue
            for token in shlex.split(hook["entry"]):
                if token.startswith("-") or any(c.isspace() for c in token):
                    continue
                tokens.append((hook["id"], token))
    return tokens


def _doomed_tokens(config: dict[str, Any], mode: CleanupMode) -> list[str]:
    """Return ``hook: token`` for each entry token cleanup deletes in ``mode``."""
    files, dirs = _deleted(mode)
    doomed: list[str] = []
    for hook_id, token in _entry_tokens(config):
        path = PurePosixPath(Path(token).as_posix())
        if path in files or any(path == d or d in path.parents for d in dirs):
            doomed.append(f"{hook_id}: {token}")
    return doomed


@pytest.mark.parametrize("mode", list(CleanupMode))
def test_hook_entries_name_nothing_cleanup_deletes(mode: CleanupMode) -> None:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert _doomed_tokens(config, mode) == []


def test_deleted_file_and_dir_are_detected() -> None:
    setup_file = SETUP_FILES[0]
    under_dir = f"{ALL_TEMPLATE_DIRS[0]}/some_module.py"
    config = {
        "repos": [
            {
                "hooks": [
                    {"id": "a", "entry": f"uv run mypy src/ {setup_file}"},
                    {"id": "b", "entry": f"uv run tool -x {under_dir}"},
                    {"id": "c", "entry": "uv run mypy src/ tests/"},
                ]
            }
        ]
    }
    assert _doomed_tokens(config, CleanupMode.SETUP_ONLY) == [f"a: {setup_file}"]
    assert _doomed_tokens(config, CleanupMode.ALL) == [
        f"a: {setup_file}",
        f"b: {under_dir}",
    ]

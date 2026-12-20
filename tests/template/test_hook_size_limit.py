"""The dangerous-command hook stays within a recorded line budget (#1467, #1489).

ADR-9019 asks that the hook stay small enough to audit. The hook is the entry file
plus the parts in ``command_hook/`` beside it, and this test makes the budget a checked
rule with two limits: ``HOOK_FILE_LINE_LIMIT`` for each file, so no part becomes the
new single file, and ``HOOK_LINE_LIMIT`` for all of them together. Each is the present
size rounded up, not a target. Raising one needs a reason written in ADR-9019 in the same
change, so the last test requires the record to carry both limits as written.

Template-owned: the hook ships to projects, which may extend it, but the limits
are the template maintainers' budget (ADR-9017, ADR-9019).
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_PATH = REPO_ROOT / "tools" / "hooks" / "ai" / "block-dangerous-commands.py"
ADR_PATH = (
    REPO_ROOT
    / "docs"
    / "decisions"
    / "9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md"
)

PARTS_DIR = HOOK_PATH.parent / "command_hook"

# Total over the entry file and every part. It exceeds the old single-file limit of 5400
# by the module headers, imports and the loader the split adds (#1489).
HOOK_LINE_LIMIT = 5800
# Each file on its own. Lowered as code moved out of the entry file, down to 1000 once the
# last part moved (#1489).
HOOK_FILE_LINE_LIMIT = 1000


def _hook_files() -> list[Path]:
    """The entry file and every part, in a stable order."""
    return [HOOK_PATH, *sorted(PARTS_DIR.glob("*.py"))]


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_each_hook_file_is_within_its_line_limit() -> None:
    """No single file has more lines than the per-file limit ADR-9019 records."""
    over = {
        str(path.relative_to(REPO_ROOT)): _line_count(path)
        for path in _hook_files()
        if _line_count(path) > HOOK_FILE_LINE_LIMIT
    }
    assert not over, (
        f"over the per-file limit of {HOOK_FILE_LINE_LIMIT} lines: {over}. "
        "ADR-9019 asks that the hook stay small enough to audit: move code into a "
        "smaller part first. Or raise HOOK_FILE_LINE_LIMIT in "
        "tests/template/test_hook_size_limit.py in the same change, with the "
        "reason written in ADR-9019."
    )


def test_hook_is_within_total_line_limit() -> None:
    """The entry file and the parts together have no more lines than the total limit."""
    total = sum(_line_count(path) for path in _hook_files())
    assert total <= HOOK_LINE_LIMIT, (
        f"the hook has {total} lines in all, over the limit of {HOOK_LINE_LIMIT}. "
        "ADR-9019 asks that the hook stay small enough to audit: make something "
        "smaller or remove something first. Or raise HOOK_LINE_LIMIT in "
        "tests/template/test_hook_size_limit.py in the same change, with the "
        "reason written in ADR-9019."
    )


def test_adr_records_the_limits() -> None:
    """ADR-9019 contains both limits as written, so raising one touches the record."""
    text = ADR_PATH.read_text(encoding="utf-8")
    for limit in (HOOK_LINE_LIMIT, HOOK_FILE_LINE_LIMIT):
        assert f"{limit}" in text, (
            f"ADR-9019 does not mention the limit {limit}. "
            "Write the new limit and the reason for it into ADR-9019."
        )

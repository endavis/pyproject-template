"""The dangerous-command hook stays within a recorded line budget (#1467).

ADR-9019 asks that the hook stay small enough to audit. This test makes that
a checked rule: one limit, ``HOOK_LINE_LIMIT``, compared with the hook's line
count. The limit is the present size rounded up to the next hundred, not a
target. Raising it needs a reason written in ADR-9019 in the same change, so
the second test requires the record to carry the limit as written.

Template-owned: the hook ships to projects, which may extend it, but the limit
is the template maintainers' budget (ADR-9017, ADR-9019).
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

HOOK_LINE_LIMIT = 5400


def test_hook_is_within_line_limit() -> None:
    """The hook has no more lines than the limit ADR-9019 records."""
    lines = len(HOOK_PATH.read_text(encoding="utf-8").splitlines())
    assert lines <= HOOK_LINE_LIMIT, (
        f"{HOOK_PATH.name} has {lines} lines, over the limit of {HOOK_LINE_LIMIT}. "
        "ADR-9019 asks that the hook stay small enough to audit: make something "
        "smaller or remove something first. Or raise HOOK_LINE_LIMIT in "
        "tests/template/test_hook_size_limit.py in the same change, with the "
        "reason written in ADR-9019."
    )


def test_adr_records_the_limit() -> None:
    """ADR-9019 contains the limit as written, so raising it touches the record."""
    text = ADR_PATH.read_text(encoding="utf-8")
    assert f"{HOOK_LINE_LIMIT}" in text, (
        f"ADR-9019 does not mention the limit {HOOK_LINE_LIMIT}. "
        "Write the new limit and the reason for it into ADR-9019."
    )

"""What every shared workflow skill must get right, whatever its sentences say (#1486).

A skill is read by an agent that runs the commands in it. So the checks are about commands,
steps and registration, not about wording:

- a command that a skill tells an agent to run is one that the command hook allows;
- a `doit` command names a real task and real options;
- "Step N" points at a step that exists;
- the skill is listed in the slash command reference.

Links, anchors and paths are checked for all markdown files by `test_markdown_links.py`,
`test_instruction_pointers.py` and `test_documented_paths.py`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from hook_loader import DANGEROUS_HOOK_PATH, load_hook
from skill_doc import REPO_ROOT, code_spans, frontmatter, shell_lines, skill_path, skill_text

from tools.doit import discover_tasks
from tools.doit.skills import SHARED_SKILLS

if TYPE_CHECKING:
    import types

SLASH_COMMANDS = REPO_ROOT / "docs" / "development" / "ai" / "slash-commands.md"

# These skills give most of their commands inline, so their inline code is run through the
# hook too. In other skills inline code also names commands that only the user may run.
WORKFLOW_SKILLS = ("create-pr", "implement-issue", "implement-issues", "merge-pr")

_INLINE_COMMAND = re.compile(r"(?:git|gh|uv|doit|cd) ")
_PLACEHOLDER = re.compile(r"<([^<>\n]*)>")
_DOIT = re.compile(r"(?<![\w-])doit ([a-z]\w*)([^|;&]*)")
_PLAIN_FORCE = re.compile(r"\bgit push\b[^|;&]*\s(?:--force|-f)(?!\S)")
_OPTION = re.compile(r"(?<!\S)--([a-z][\w-]*)")


@pytest.fixture(scope="module")
def _loaded_hook() -> types.ModuleType:
    module: types.ModuleType = load_hook(DANGEROUS_HOOK_PATH, "hook_for_skill_structure")
    return module


@pytest.fixture
def hook(_loaded_hook: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """The command hook, independent of the developer's opt-in and of the checked-out branch."""
    monkeypatch.delenv("ALLOW_AI_READY_TO_MERGE", raising=False)
    monkeypatch.setattr(_loaded_hook, "get_current_branch", lambda *_args, **_kwargs: "feat/1-x")
    return _loaded_hook


def _blocked(hook: types.ModuleType, commands: list[str]) -> dict[str, str]:
    """Return the commands that the hook blocks, with its reason.

    A placeholder such as ``<branch>`` becomes a plain word: the shell would read the angle
    brackets as redirections.
    """
    blocked = {}
    for command in commands:
        plain = _PLACEHOLDER.sub(lambda m: re.sub(r"\W+", "-", m[1]).strip("-") or "x", command)
        is_blocked, reason = hook.check_command(plain)
        if is_blocked:
            blocked[command] = reason
    return blocked


def _doit_options(task: str) -> set[str] | None:
    """Return the long options of *task*, or None when there is no such task."""
    creator = discover_tasks().get(f"task_{task}")
    if creator is None:
        return None
    definition = creator()
    params = definition.get("params", []) if isinstance(definition, dict) else []
    return {p[key] for p in params for key in ("long", "inverse") if p.get(key)}


def _wrong_doit_commands(text: str) -> list[str]:
    wrong = []
    for command in shell_lines(text) + code_spans(text):
        for task, arguments in _DOIT.findall(command):
            options = _doit_options(task)
            if options is None:
                wrong.append(f"{command}: no task {task}")
                continue
            wrong += [
                f"{command}: {task} has no --{name}"
                for name in _OPTION.findall(arguments)
                if name not in options
            ]
    return wrong


@pytest.mark.parametrize("name", SHARED_SKILLS)
def test_frontmatter_names_the_skill_and_describes_it(name: str) -> None:
    """Every host finds a skill by its name and picks it by its description."""
    fields = frontmatter(skill_text(name))
    assert fields["name"] == name
    assert str(fields.get("description", "")).strip()


@pytest.mark.parametrize("name", SHARED_SKILLS)
def test_the_hook_allows_every_command_in_a_code_block(name: str, hook: types.ModuleType) -> None:
    """The hook is what enforces "never skip hooks, never override a block, never add the label"."""
    assert _blocked(hook, shell_lines(skill_text(name))) == {}


@pytest.mark.parametrize("name", WORKFLOW_SKILLS)
def test_the_hook_allows_every_inline_command_of_a_workflow_skill(
    name: str, hook: types.ModuleType
) -> None:
    commands = [span for span in code_spans(skill_text(name)) if _INLINE_COMMAND.match(span)]
    assert commands
    assert _blocked(hook, commands) == {}


@pytest.mark.parametrize("name", SHARED_SKILLS)
def test_no_command_forces_a_push_without_a_lease(name: str) -> None:
    """The hook lets a plain forced push to a feature branch through, so it is checked here."""
    text = skill_text(name)
    commands = shell_lines(text) + [c for c in code_spans(text) if _INLINE_COMMAND.match(c)]
    assert [c for c in commands if _PLAIN_FORCE.search(c)] == []


@pytest.mark.parametrize("name", SHARED_SKILLS)
def test_doit_commands_name_real_tasks_and_options(name: str) -> None:
    assert _wrong_doit_commands(skill_text(name)) == []


@pytest.mark.parametrize("name", SHARED_SKILLS)
def test_step_references_point_at_a_step(name: str) -> None:
    """A step number must exist in the skill itself or in a skill that it links to."""
    text = skill_text(name)
    linked = {name, *re.findall(r"\.\./([\w-]+)/SKILL\.md", text)}
    steps = {
        number
        for skill in linked
        if skill_path(skill).is_file()
        for number in re.findall(r"^#+ Step (\d+)", skill_text(skill), re.MULTILINE)
    }
    assert set(re.findall(r"\bSteps? (\d+)", text)) <= steps


def test_slash_command_reference_lists_every_shared_skill() -> None:
    text = SLASH_COMMANDS.read_text(encoding="utf-8")
    start = text.index("## Shared workflow skills")
    shared_list = text[start:].split("\n\n", 2)[1].split(" are written once", 1)[0]
    assert set(re.findall(r"`([\w-]+)`", shared_list)) == set(SHARED_SKILLS)


def test_the_hook_check_sees_a_blocked_command(hook: types.ModuleType) -> None:
    text = "```bash\ngit commit \\\n  --no-verify -m <subject>\ngit status\n```\n"
    assert list(_blocked(hook, shell_lines(text))) == ["git commit --no-verify -m <subject>"]


def test_the_doit_check_sees_a_wrong_task_and_a_wrong_option() -> None:
    text = "Run `doit pr_merge --pr=<n> --no-such-option`, then `doit no_such_task`.\n"
    wrong = _wrong_doit_commands(text)
    assert len(wrong) == 2
    assert "--no-such-option" in wrong[0]
    assert "no_such_task" in wrong[1]

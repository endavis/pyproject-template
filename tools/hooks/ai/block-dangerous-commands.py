#!/usr/bin/env python3
"""
Claude Code PreToolUse hook to block dangerous command patterns.

This hook intercepts Bash commands and file-edit operations before execution
and blocks those containing dangerous flags or attempting to persist the
ALLOW_AI_READY_TO_MERGE env var to shell configuration files.

Uses shlex to properly parse shell quoting, then checks for dangerous
patterns as standalone tokens (not embedded in quoted argument values).

Exit codes:
  0 - Allow command
  2 - Block command (shows stderr to Claude)

For full documentation, see: docs/development/ai/command-blocking.md
"""

import fnmatch
import importlib
import importlib.util
import json
import os
import posixpath
import re
import stat
import subprocess  # nosec B404  # needed for git branch detection
import sys
import types
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING


def _fail_closed(reason: str) -> int:
    """Deny using every supported CLI's contract at once.

    Used when the hook cannot tell which CLI called it (unparsable stdin) or
    when it hits an unexpected internal error. A hook that cannot evaluate a
    command must not let it through, and at that point the calling CLI is
    unknown -- so emit all three contracts together:

    - stdout JSON carrying both ``decision`` (Antigravity) and
      ``permissionDecision`` (Copilot) keys
    - exit code 2 + stderr (Claude/Gemini/Codex)

    Verified against the real CLIs: ``agy`` and ``copilot`` both honour the
    combined payload and both tolerate the extra key and the non-zero exit.
    """
    manual = f"Blocked: {reason}. If intentional, ask the user to run it manually."

    print(
        json.dumps(
            {
                "decision": "deny",
                "reason": manual,
                "permissionDecision": "deny",
                "permissionDecisionReason": manual,
            }
        )
    )
    print(f"BLOCKED: {manual}", file=sys.stderr)
    return 2


# The hook is the entry file plus the parts in ``command_hook/`` beside it (#1489). The
# entry file stays the one every host starts. Parts are loaded under a package name built
# from their directory, so two copies of the hook in one process never share modules and
# ``sys.path`` is left alone.
PARTS_DIR = Path(__file__).resolve().parent / "command_hook"
_PARTS_PACKAGE = f"_command_hook_{hash(str(PARTS_DIR)) & 0xFFFFFFFFFFFFFFFF:x}"


def _load_part(name: str) -> types.ModuleType:
    """Import ``command_hook/<name>.py`` and return it.

    The package is registered once, with its search path set to ``PARTS_DIR``. Any
    failure, such as a missing directory or file, a syntax error or an error the part
    raises on import, surfaces as an ``ImportError`` naming the part and the directory.
    """
    try:
        if _PARTS_PACKAGE not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                _PARTS_PACKAGE,
                PARTS_DIR / "__init__.py",
                submodule_search_locations=[str(PARTS_DIR)],
            )
            if spec is None or spec.loader is None:
                raise ImportError("no loader for the package")
            package = importlib.util.module_from_spec(spec)
            sys.modules[_PARTS_PACKAGE] = package
            try:
                spec.loader.exec_module(package)
            except BaseException:
                del sys.modules[_PARTS_PACKAGE]
                raise
        return importlib.import_module(f"{_PARTS_PACKAGE}.{name}")
    except Exception as error:
        raise ImportError(
            f"part {name!r} in {PARTS_DIR} did not load ({type(error).__name__}: {error})"
        ) from error


# Loading the parts and binding the names below share one ``try``: a part that is empty
# or truncated fails on the binding, and must deny just like a missing one. Run as a
# script the hook denies on any failure; imported by a test it raises.
try:
    if TYPE_CHECKING:
        from tools.hooks.ai.command_hook import (
            commands,
            destructive,
            env_files,
            exposure,
            git_rules,
            github_rules,
            lexer,
            payloads,
            processes,
        )
    else:
        lexer = _load_part("lexer")
        commands = _load_part("commands")
        payloads = _load_part("payloads")
        env_files = _load_part("env_files")
        git_rules = _load_part("git_rules")
        github_rules = _load_part("github_rules")
        destructive = _load_part("destructive")
        processes = _load_part("processes")
        exposure = _load_part("exposure")

    _DYNAMIC_CHARS = lexer._DYNAMIC_CHARS
    tokenize = lexer.tokenize
    operator_tokens = lexer.operator_tokens
    _decode_ansi_c = lexer._decode_ansi_c
    _exact_operator_tokens = lexer._exact_operator_tokens
    _REDIRECT_PUNCTUATION = lexer._REDIRECT_PUNCTUATION
    _has_quoted_redirect_word = lexer._has_quoted_redirect_word
    _newlines_as_separators = lexer._newlines_as_separators
    _redirect_tokens = lexer._redirect_tokens
    _structural_tokens = lexer._structural_tokens
    _GIT_GLOBAL_OPTS_WITH_VALUE = commands._GIT_GLOBAL_OPTS_WITH_VALUE
    _git_subcommand_index = commands._git_subcommand_index
    _RULE_COMMAND_WORDS = commands._RULE_COMMAND_WORDS
    _normalise_command_words = commands._normalise_command_words
    _COMMAND_SEPARATORS = commands._COMMAND_SEPARATORS
    _long_opt_matches = commands._long_opt_matches
    _scan_command_words = commands._scan_command_words
    _is_first_command = commands._is_first_command
    _cwd_moved = commands._cwd_moved
    _first_long_match = commands._first_long_match
    _has_dotdot = commands._has_dotdot
    _command_start_indices = commands._command_start_indices
    _wrapped_payloads = payloads._wrapped_payloads
    _STDIN_INTERPRETERS = payloads._STDIN_INTERPRETERS
    _HEREDOC_START = payloads._HEREDOC_START
    _reads_stdin_as_code = payloads._reads_stdin_as_code
    _heredocs = payloads._heredocs
    _heredoc_payloads = payloads._heredoc_payloads
    _substitution_payloads = payloads._substitution_payloads
    _MAX_SUBSTITUTION_PAYLOADS = payloads._MAX_SUBSTITUTION_PAYLOADS
    _all_substitution_payloads = payloads._all_substitution_payloads
    _without_heredoc_bodies = payloads._without_heredoc_bodies
    ALLOW_AI_READY_TO_MERGE_VAR = env_files.ALLOW_AI_READY_TO_MERGE_VAR
    ENV_PERSISTENCE_TARGETS = env_files.ENV_PERSISTENCE_TARGETS
    _ALLOWED_ENV_PERSISTENCE_WRITES = env_files._ALLOWED_ENV_PERSISTENCE_WRITES
    _ENVRC_EXAMPLE = env_files._ENVRC_EXAMPLE
    _UnresolvedTarget = env_files._UnresolvedTarget
    _UNRESOLVED_TARGET = env_files._UNRESOLVED_TARGET
    _ALLOWED_ENVRC_COPY = env_files._ALLOWED_ENVRC_COPY
    _AI_CLI_SETTINGS_TARGETS = env_files._AI_CLI_SETTINGS_TARGETS
    _matches_dynamic_env_persistence_target = env_files._matches_dynamic_env_persistence_target
    _matches_env_persistence_target = env_files._matches_env_persistence_target
    _is_env_persistence_target = env_files._is_env_persistence_target
    check_push_to_protected = git_rules.check_push_to_protected
    check_delete_protected_branch = git_rules.check_delete_protected_branch
    check_merge_to_protected = git_rules.check_merge_to_protected
    _RELEASE_WORKFLOWS = github_rules._RELEASE_WORKFLOWS
    check_release_commands = github_rules.check_release_commands
    check_blocked_workflow_commands = github_rules.check_blocked_workflow_commands
    _labels_added = github_rules._labels_added
    check_governance_labels = github_rules.check_governance_labels
    check_dangerous_flags = destructive.check_dangerous_flags
    check_dangerous_sequences = destructive.check_dangerous_sequences
    check_destructive_commands = destructive.check_destructive_commands
    check_process_kill = processes.check_process_kill
    check_env_dump = exposure.check_env_dump
    check_credential_file_read = exposure.check_credential_file_read
except Exception as _load_error:  # broad by design: a hook that cannot load must deny
    if __name__ != "__main__":
        raise
    sys.exit(_fail_closed(f"the hook parts in {PARTS_DIR} did not load ({_load_error})"))

# Secret-shaped environment variable names. THIS IS THE SINGLE SOURCE OF TRUTH:
# `.codex/config.toml`'s `[shell_environment_policy] exclude` list must match it,
# and tests/template/test_secret_env_policy.py asserts the two agree so the
# patterns cannot drift between the hook and the one CLI that can enforce them
# natively (#682).
SECRET_ENV_PATTERNS: tuple[str, ...] = (
    "*_API_KEY",
    "*_SECRET",
    "*_TOKEN",
    "PASSWORD",
    "PYPI_TOKEN",
    "CODECOV_TOKEN",
)


# A commit message is data, but a heredoc carrying one is scanned as arguments,
# so a message that *names* a blocked pattern is refused as if it invoked it
# (#759). The scanner is not taught to recognise prose -- that would mean
# skipping bodies for an allowlist of receivers, where a mistake is a bypass
# (ADR-9019, rule 3). The message is passed by file instead, and this turns the
# block into the redirect that says so. Any data heredoc whose body alone trips
# a block gets the general hint (#1319).
_COMMIT_HEREDOC_REDIRECT = (
    "A commit message passed by heredoc is scanned as command arguments, so a "
    "message naming a blocked pattern is refused. Write the message to "
    "tmp/agents/<agent-type>/ and pass it with `git commit -F <file>` "
    "(.github/CONTRIBUTING.md, Commit Guidelines)."
)

_HEREDOC_BODY_HINT = (
    "A heredoc body is scanned as command arguments, so text naming a blocked "
    "pattern is refused even as data. Write the text to a file under "
    "tmp/agents/<agent-type>/ with the agent's file-edit tool and pass it by path "
    "(AGENTS.md, Temporary Files)."
)


def _is_commit_message_heredoc(command: str) -> bool:
    """Whether *command* is a ``git commit`` whose message arrives by heredoc.

    Detection only -- the body is never inspected, so this adds no parsing to
    the scan and cannot change what is blocked. It changes what the block says.
    """
    for line in command.splitlines():
        match = _HEREDOC_START.search(line)
        if not match:
            continue
        # Only the command that *owns* the heredoc counts. Scanning every line
        # would match a `git commit` example quoted inside another command's
        # body and hand back a redirect that does not apply to it.
        words = re.split(r"[;&|]", line[: match.start()])[-1].split()
        if len(words) >= 2 and words[0].rsplit("/", 1)[-1] == "git" and "commit" in words[1:3]:
            return True
    return False


def redirect_reason(command: str, reason: str) -> str:
    """Append a file-based hint to *reason* when a data heredoc body caused the block.

    Block-and-redirect (`docs/development/ai/enforcement-principles.md`): a block
    that does not say what to do instead costs a turn and teaches nothing. The
    matched reason is kept so the agent still sees which pattern fired.
    """
    if not reason or not _heredoc_body_caused_block(command):
        return reason
    hint = _COMMIT_HEREDOC_REDIRECT if _is_commit_message_heredoc(command) else _HEREDOC_BODY_HINT
    return f"{reason.rstrip('.')}. {hint}"


def _git_command_dir(tokens: list[str], git_idx: int, sub: int) -> tuple[str | None, bool]:
    """Return ``(directory, unresolved)`` for the ``git`` at *git_idx*, from the payload ``cwd``.

    The rule is :func:`git_rules._git_command_dir`; this wrapper passes it the start
    directory, which only the entry file holds (``_PAYLOAD_CWD``).
    """
    return git_rules._git_command_dir(tokens, git_idx, sub, _PAYLOAD_CWD)


def _branch_where_git_runs(
    tokens: list[str], git_idx: int, sub: int
) -> tuple[str | None, str | None]:
    """Return ``(branch, unresolved_reason)`` for the ``git`` at *git_idx* (#1280)."""
    directory, unresolved = _git_command_dir(tokens, git_idx, sub)
    if unresolved:
        return None, (
            "its working directory cannot be resolved (cd, git -C or a wrapper the hook "
            "cannot fold), so the branch is unknown and treated as protected"
        )
    if directory is None:
        return get_current_branch(), None
    branch = get_current_branch(directory)
    if branch is None and not _is_git_work_tree(directory):
        return None, (
            "the branch in its working directory cannot be read, so the branch is "
            "unknown and treated as protected"
        )
    return branch, None


def _is_git_work_tree(directory: str) -> bool:
    """Return True when *directory* is a readable git work tree (a detached HEAD is one)."""
    try:
        result = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


# The ``cwd`` the host reports in the hook payload (the directory the command
# starts in), set by ``main()``. ``None`` means the hook process's directory.
_PAYLOAD_CWD: str | None = None


def get_current_branch(directory: str | None = None) -> str | None:
    """
    Get the current git branch name, in *directory* or else where the command starts.

    That is the payload's ``cwd`` when the host sent one, else the hook
    process's directory. Returns None if not in a git repository or in
    detached HEAD state.
    """
    where = directory if directory is not None else _PAYLOAD_CWD
    cmd = ["git"] if where is None else ["git", "-C", where]
    try:
        result = subprocess.run(
            [*cmd, "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip() or None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


# Shell write operators (as standalone tokens after shlex.split)
_WRITE_REDIRECTS = {">", ">>"}

# Shell commands that write to a file argument. `ln` points a protected name
# at another file, `install` and `rsync` copy over it (#1051).
_WRITE_COMMANDS = {"tee", "cp", "mv", "dd", "ln", "install", "rsync"}

# Script interpreters that can write files via -c/-e/--command
_INTERPRETER_COMMANDS = {"python", "python3", "perl", "ruby", "node"}


def _is_broad_pathspec(path: str) -> bool:
    """Return True when git pathspec *path* could cover a repo-root file.

    ``.``, ``./``, ``src/..``, anything above the repo (``..``, ``../x``), an
    absolute path and anything starting with ``:`` (``:/``, ``:(top)``, ``:!x``
    pathspec magic) can reach the root. A subdirectory such as ``src/`` cannot
    hold a root-level file, so it is not broad (#1061).
    """
    if not path:
        return False
    if path.startswith((":", "/", "~")):
        return True
    norm = posixpath.normpath(path)
    return norm in {".", ".."} or norm.startswith("../")


def _envrc_example_modified() -> bool:
    """Return True when the example file's bytes differ from HEAD's (#1061).

    The bytes are compared directly, not through ``git diff``: the index flags
    ``--skip-worktree`` and ``--assume-unchanged`` make ``git diff`` skip the
    worktree and report no difference for a swapped file.

    Inside a repo, an example missing from HEAD (untracked, or no commit yet)
    counts as modified: there is nothing to vouch for it. Fails open (False)
    when git is missing, times out or the directory is not a repo: the gated
    ``cp`` is a documented setup step and the hook is a guardrail (ADR-9019).
    """
    try:
        current = Path(_ENVRC_EXAMPLE).read_bytes()
    except OSError:
        return False  # no example to copy, so the `cp` fails on its own
    try:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            timeout=5,
        )
        if inside.returncode != 0:
            return False
        # The raw blob, never --filters: those run smudge filters a worktree
        # .gitattributes and repo config choose, which can make swapped
        # content match. Line endings are normalised below instead.
        head = subprocess.run(
            ["git", "cat-file", "blob", f"HEAD:./{_ENVRC_EXAMPLE}"],
            capture_output=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    if head.returncode != 0:
        return True
    # a clean autocrlf checkout differs from the blob only in CRLF
    return current.replace(b"\r\n", b"\n") != head.stdout.replace(b"\r\n", b"\n")


def _is_leading_dot_glob(path: str) -> bool:
    """Return True when *path*'s basename starts with a literal ``.``.

    Bash ``*``, ``?`` and ``[`` never match a leading dot, so only a glob that
    spells the dot can reach a dotfile such as ``.envrc.local`` (#1061).
    ``src/*`` does not qualify, and neither does the everyday ``src/.*``;
    ``src/.envrc.loca?``, ``src/.[e]nvrc.local`` and ``src/.?nvrc.local`` do.
    """
    base = path.rstrip("/").rsplit("/", 1)[-1]
    return base.startswith(".") and base not in {".", "..", ".*"}


_EXTGLOB_INTRODUCERS = frozenset("@+!?*")

# Tokens that end a command, so an extglob group never folds across them
_EXTGLOB_COMMAND_END = frozenset({";", "&&", "||", "&", "|&"})


def _collapse_extglobs(tokens: list[str]) -> list[str]:
    """Fold each extglob back into one wildcard token (#1061).

    The lexer splits ``.envrc.@(local)`` into ``.envrc.@``, ``(``, ``local``,
    ``)``. Rewrite the introducer as ``*`` and drop the group, so every write
    pattern reads ``.envrc.*`` as one dynamic target. Fails closed: the whole
    group becomes a wildcard whatever it holds.

    A group folds only when its closing ``)`` comes before the end of the
    command. With no ``)`` before a ``;``, ``&&``, ``||``, ``&``, ``|&`` or
    the end of the tokens, the tokens stay as they are (#1104). ``|`` is the
    extglob alternative separator, so it does not end the search. Since the
    group's `|` may be a pipe and its other tokens may be a redirect, every
    folded group keeps its original tokens after the folded one.
    """
    out: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if i + 1 < n and tokens[i + 1] == "(" and tok[-1:] in _EXTGLOB_INTRODUCERS:
            depth = 0
            j = i + 1
            closed = False
            while j < n and tokens[j] not in _EXTGLOB_COMMAND_END:
                if tokens[j] == "(":
                    depth += 1
                elif tokens[j] == ")":
                    depth -= 1
                    if depth == 0:
                        closed = True
                        break
                j += 1
            if closed:
                out.append(tok[:-1] + "*")
                # the tokens lost their quoting, so `x@'(' | tee f ')'` or
                # `x@'(' > f ')'` looks like a group: keep the original tokens
                # after the wildcard, so an operator inside stays visible (#1120)
                out.extend(tokens[i : j + 1])
                i = j + 1
                continue
        out.append(tok)
        i += 1
    return out


# The same operators, only where they end a word
_GLUED_END_OF_WORD = re.compile(r"(?:;|&&|\|\|)$")


def _working_tree_moved(tokens: list[str], git_idx: int, sub: int, paths: list[str]) -> bool:
    """Return True when git may resolve paths against another working tree.

    Covers ``-C``/``--work-tree``/``--git-dir``/``-c core.worktree=``/
    ``--config-env core.worktree=`` between ``git`` and the subcommand, a
    ``cd``/``pushd``/``popd``/``env -C`` earlier in the command when a pathspec
    could climb out of the new directory (a ``..`` segment, a ``/``, ``~`` or
    ``:`` start, or a shell expansion: any other relative pathspec stays below
    it), and any mention of ``GIT_WORK_TREE``, ``GIT_DIR`` or ``GIT_CONFIG``
    before ``git`` (set by ``=``, ``read`` or ``printf -v``). An earlier
    ``core.worktree`` or include setting (``git config core.worktree ..``) or a
    path under ``.git/`` can move it through the repository config too. When
    unsure, this answers True.
    """
    # a shell expansion (`.?`, `$UP`) or a git magic pathspec (`:(top)`) may
    # also climb, so either counts as climbing
    climbs = any(
        path.startswith(("/", "~", ":"))
        or ".." in path.replace("\\", "/").split("/")
        or any(c in "$`{}*?[]~" for c in path)
        for path in paths
    )
    for t in tokens[:git_idx]:
        lowered = t.lower()
        if (
            ((t in {"cd", "pushd", "popd", "-C"} or t.startswith(("--chdir", "-C"))) and climbs)
            or "GIT_WORK_TREE" in t
            or "GIT_DIR" in t
            or "GIT_CONFIG" in t
            or "core.worktree" in lowered
            or "include" in lowered
            or ".git/" in t
        ):
            return True

    def moves(key: str) -> bool:
        lowered = key.lower()
        return lowered.startswith("core.worktree") or "include" in lowered

    opts = tokens[git_idx + 1 : sub]
    for k, t in enumerate(opts):
        if t.startswith(("-C", "--work-tree", "--git-dir")):
            return True
        if t == "-c" and k + 1 < len(opts) and moves(opts[k + 1]):
            return True
        if t.startswith("-c") and t != "-c" and moves(t[2:]):
            return True
        if t.startswith("--config-env"):
            value = t.partition("=")[2] or (opts[k + 1] if k + 1 < len(opts) else "")
            if moves(value):
                return True
    return False


def _git_restore_targets(
    tokens: list[str],
    git_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    literal_redirects: bool = False,
) -> list[str]:
    """Return the protected paths a ``git checkout``/``git restore`` at
    *git_idx* would overwrite (#1055).

    ``git checkout <rev> -- <path>`` and ``git restore [--source=<rev>] <path>``
    replace the file with another version of it, so this carries content into
    ``.envrc.local.example`` ahead of the allowed ``cp`` onto ``.envrc.local``.
    ``git checkout <rev> <path>`` needs no ``--``, so without one every
    non-option argument is checked as a path; a branch is never named like a
    protected file, so ``git checkout main`` still passes.

    With an explicit source (another revision), a broad pathspec (``.``, ``:/``,
    ``--pathspec-from-file``) covers the example too and counts as a write to it
    (#1061). Without one the content comes from the index, so ``git checkout .``
    and ``git restore .`` stay allowed.

    *glued_separators* is for the ``tokenize()`` tokens, which keep a ``;``,
    ``&&`` or ``||`` attached to a word (``main;``) and have lost its quoting.
    :func:`_redirect_tokens` splits an unquoted operator into its own token and
    keeps a quoted one (``'x;'``) inside the word, so on those tokens a word
    holding ``;`` is a literal argument and the flag stays off (#1093).

    *exact_operators* is for :func:`_exact_operator_tokens`, where every token
    equal to an operator string is a real operator: the scan then ends at
    ``&``, ``|&``, ``(`` and ``)`` as well, as bash ends the command there.

    *literal_redirects* is passed to :func:`_scan_command_words`: the tokens lost
    their quoting, so when the command holds a quoted redirect-looking word, one
    in the tokens is read as an operand rather than an operator (#1134).
    """
    sub = _git_subcommand_index(tokens, git_idx)
    if sub is None or tokens[sub] not in {"checkout", "restore"}:
        return []
    rest, redirects, after_glued = _scan_command_words(
        tokens,
        sub + 1,
        glued_separators=glued_separators,
        exact_operators=exact_operators,
        literal_redirects=literal_redirects,
    )
    # the file or fd a redirect points at is no checkout argument, but the
    # tokens lost their quoting (`'>'`), so it is still checked against the
    # protected names below: fail closed (#1088)
    redirect_targets = [target for _, target in redirects]
    paths: list[str] = []
    # the pathspecs alone: for `checkout` the revision is no pathspec, so
    # `HEAD~1` or `:/msg` must not read as one that climbs or covers the root
    pathspecs: list[str] | None = None
    has_source = False
    if tokens[sub] == "checkout":
        paths = [t for t in rest if not t.startswith("-")]
        if "--" in rest:
            dashes = rest.index("--")
            has_source = any(not t.startswith("-") for t in rest[:dashes])
            pathspecs = [t for t in rest[dashes + 1 :] if not t.startswith("-")]
        else:
            # `--pathspec-from-file` reads the paths from a file, so the one
            # non-option argument is then the revision
            has_source = len(paths) >= 2 or (
                len(paths) >= 1 and any(_long_opt_matches(t, "--pathspec-from-file") for t in rest)
            )
            pathspecs = paths[1:] if has_source else paths
    else:
        skip = False
        for t in rest:
            if skip:
                skip = False
            elif _long_opt_matches(t, "--source") and "=" not in t:
                skip = True
                has_source = True
            elif _long_opt_matches(t, "--source"):
                has_source = True
            elif t.startswith("-") and not t.startswith("--") and t != "-":
                # a short-option cluster: walk it one character at a time.
                # `s` takes a value, the rest of the token or the next token.
                # `U` also takes one; its characters are still walked, which
                # can only read a source where git reads a number
                for pos, ch in enumerate(t[1:], start=1):
                    if ch == "s":
                        has_source = True
                        skip = pos == len(t) - 1
                        break
            elif not t.startswith("-"):
                paths.append(t)
    # `after_glued`: the tokens lost their quoting, so a `;` glued to a word may
    # have been quoted (`'x;'`) and bash not have ended the command. Fail closed:
    # what follows is no argument, but a protected name there is still a target.
    targets = [
        path
        for path in paths + redirect_targets + after_glued
        if _is_env_persistence_target(path, dynamic=True)
    ]
    # `-C`/`--work-tree` move where git resolves paths, so any pathspec may
    # reach the root (`git -C .. checkout X -- repo/`)
    if pathspecs is None:
        pathspecs = paths
    moved = _working_tree_moved(tokens, git_idx, sub, pathspecs)
    if has_source and (
        moved
        or any(_is_broad_pathspec(path) for path in pathspecs)
        or any(_long_opt_matches(t, "--pathspec-from-file") for t in rest)
    ):
        # Stand in the protected name the broad pathspec covers, so the
        # caller's match blocks it
        targets.append(_UNRESOLVED_TARGET)
    return targets


# Largest patch file the hook reads. A bigger one reads as unresolvable.
_PATCH_READ_LIMIT = 4 * 1024 * 1024

_C_QUOTE_SIMPLE = {
    "a": 7,
    "b": 8,
    "f": 12,
    "n": 10,
    "r": 13,
    "t": 9,
    "v": 11,
    '"': 34,
    "\\": 92,
}

_PATCH_HEADER_PREFIXES = (
    "--- ",
    "+++ ",
    "*** ",
    "Index: ",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
)

# A transfer encoding other than 7bit/8bit/binary (including a folded or
# unrecognised one), or a multipart body, means git decodes the patch before
# reading it, so the raw header lines are not the real paths
_TRANSFER_ENCODING = re.compile(
    r"^content-transfer-encoding:(?![ \t]*(?:7bit|8bit|binary)[ \t]*(?:\r?\n(?![ \t])|\Z))"
    r"|^content-type:[ \t]*multipart",
    re.IGNORECASE | re.MULTILINE,
)


def _unquote_c_path(text: str) -> str | None:
    """Undo git's C-quoting of a path (``"a/\\303\\251"``).

    *text* is latin-1 decoded, so each character is one byte. A text that is
    not quoted is returned unchanged; a quoting that cannot be undone gives
    ``None``.
    """
    if not text.startswith('"'):
        return text
    if len(text) < 2 or not text.endswith('"'):
        return None
    body = text[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == '"':
            return None
        if ch != "\\":
            out.append(ord(ch) & 0xFF)
            i += 1
            continue
        i += 1
        if i >= len(body):
            return None
        ch = body[i]
        if ch in _C_QUOTE_SIMPLE:
            out.append(_C_QUOTE_SIMPLE[ch])
            i += 1
        elif ch in "0123":
            digits = body[i : i + 3]
            if len(digits) < 3 or any(d not in "01234567" for d in digits):
                return None
            out.append(int(digits, 8))
            i += 3
        else:
            return None
    return out.decode("utf-8", "replace")


def _patch_header_paths(data: bytes) -> list[str] | None:
    """Return the file paths a patch's header lines name, or ``None``.

    ``None`` means the paths cannot be told: a quoting that cannot be undone,
    or no header line at all (an empty file, an ed script, a series file).
    Reads ``diff --git``, ``---``/``+++``, ``***``, ``Index:`` and the rename
    and copy lines. Matching is deliberately wide: a hunk line that looks like
    a header adds a candidate, which can only block, never miss a write. A
    leading ``a/``, ``b/`` or ``-p N`` strip is not applied, because it never
    changes the basename and the unstripped path holds every parent fragment.
    """
    paths: list[str] = []
    for line in data.decode("latin-1").split("\n"):
        line = line.rstrip("\r")
        if line.startswith("diff --git "):
            # the only line naming the file in binary patches, mode changes
            # and pure renames: check the whole remainder and each piece
            rest = line[len("diff --git ") :]
            for piece in [rest, *rest.split()]:
                unquoted = _unquote_c_path(piece.strip())
                paths.append(unquoted if unquoted is not None else piece.strip('"'))
            continue
        for prefix in _PATCH_HEADER_PREFIXES:
            if line.startswith(prefix):
                rest = line[len(prefix) :]
                raw = rest.split("\t", 1)[0].strip()
                if not raw:
                    break
                unquoted = _unquote_c_path(raw)
                if unquoted is None:
                    return None
                paths.append(unquoted)
                # a name may also end at a space (a timestamp after a blank):
                # each piece is a candidate as well, which only widens the match
                paths.extend(piece.strip('"') for piece in rest.split() if piece != raw)
                break
    return paths or None


def _read_patch_paths(path: str, *, base_dir: str | None, mbox: bool) -> list[str] | None:
    """Return the paths the patch file at *path* names, or ``None``.

    ``None`` means unresolvable: the file is not a regular file (a FIFO, a
    directory, ``/dev/stdin``), cannot be read, is over ``_PATCH_READ_LIMIT``,
    names no path, or (with *mbox*) carries a transfer encoding git would
    decode first. The file is opened non-blocking so a FIFO cannot hang the
    hook.
    """
    full = posixpath.join(base_dir, path) if base_dir else path
    try:
        # O_NONBLOCK is POSIX only; Windows has no FIFOs to block on
        fd = os.open(full, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks: list[bytes] = []
        total = 0
        while total <= _PATCH_READ_LIMIT:
            chunk = os.read(fd, min(65536, _PATCH_READ_LIMIT + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    if total > _PATCH_READ_LIMIT:
        return None
    data = b"".join(chunks)
    if mbox and _TRANSFER_ENCODING.search(data.decode("latin-1")):
        return None
    return _patch_header_paths(data)


def _patch_source_targets(
    sources: list[tuple[str, str | None]],
    *,
    read_files: bool,
    cwd_moved: bool,
    mbox: bool,
    root: str | None,
) -> list[str]:
    """Return the protected paths the patch files in *sources* write.

    *sources* holds ``(path, base_dir)`` pairs. When the files cannot be read
    or trusted the targets are unresolvable and ``_ENVRC_EXAMPLE`` stands in
    for them, as in Pattern F, so the caller blocks. *root* is a
    ``--directory`` / ``-d`` prefix: both ``root/path`` and ``path`` are checked.
    """
    if not read_files or not sources:
        return [_UNRESOLVED_TARGET]
    named: list[str] = []
    for src, base_dir in sources:
        if any(c in _DYNAMIC_CHARS for c in src) or (
            base_dir is not None and any(c in _DYNAMIC_CHARS for c in base_dir)
        ):
            return [_UNRESOLVED_TARGET]
        absolute = posixpath.isabs(src) or (base_dir is not None and posixpath.isabs(base_dir))
        if cwd_moved and not absolute:
            return [_UNRESOLVED_TARGET]
        paths = _read_patch_paths(src, base_dir=base_dir, mbox=mbox)
        if paths is None:
            return [_UNRESOLVED_TARGET]
        named.extend(paths)
    hits: list[str] = []
    for path in named:
        for candidate in (
            (path, posixpath.normpath(posixpath.join(root, path))) if root else (path,)
        ):
            if _is_env_persistence_target(candidate):
                hits.append(candidate)
    return hits


# `git apply` and `git am` options that take a value (`-p` and `-C` also glued)
_GIT_PATCH_VALUE_OPTS = (
    "--exclude",
    "--include",
    "--whitespace",
    "--directory",
    "--build-fake-ancestor",
    "--patch-format",
    "--resolvemsg",
    "--quoted-cr",
    "--empty",
)
_GIT_PATCH_SHORT_VALUE = "pC"
# resolved last-one-wins, with their `--no-` forms
_GIT_APPLY_TOGGLES = ("--check", "--stat", "--numstat", "--summary", "--apply", "--unsafe-paths")
_GIT_AM_RESUME = ("--continue", "--resolved", "--skip", "--retry")
_GIT_AM_STOP = ("--abort", "--quit", "--show-current-patch")

# a redirect (`>out`, `2>&1`, `<in`) glued to a word on the `tokenize()` tokens
_GLUED_REDIRECT = re.compile(r"^\d*[<>&]")


def _split_stdin_sources(
    args: list[str], redirects: list[tuple[str, str]]
) -> tuple[list[str], list[str], bool, bool]:
    """Sort a command's arguments into operands and stdin sources.

    Returns ``(operands, stdin_files, stdin_unresolvable, has_output_redirect)``.
    A ``<`` redirect names a file; ``<<``, ``<<<``, ``<(`` and ``<&`` do not.
    """
    operands: list[str] = []
    stdin_files: list[str] = []
    unresolvable = False
    has_output = False
    for op, target in redirects:
        if "<" in op:
            if op == "<":
                stdin_files.append(target)
            else:
                unresolvable = True
        else:
            has_output = True
    for t in args:
        if _GLUED_REDIRECT.match(t):
            if t.startswith("<"):
                if t.startswith(("<<", "<(", "<&")):
                    unresolvable = True
                else:
                    stdin_files.append(t[1:])
            else:
                has_output = True
        else:
            operands.append(t)
    return operands, stdin_files, unresolvable, has_output


def _git_work_tree_root(tokens: list[str], git_idx: int, sub: int) -> tuple[str | None, bool]:
    """Return ``(root, unresolvable)``: where git writes a patch's paths (#1133).

    Fails closed: the root is *unresolvable* unless it is simple. Every ``-C``
    among the options before the subcommand is joined in order (an absolute one
    resets the directory), wherever it stands. The last ``--work-tree`` (else a
    literal ``GIT_WORK_TREE=<dir>`` assigned before ``git``) is then resolved
    against that final directory, and ``.`` segments are folded. Unresolvable:

    - a ``..`` segment in a ``-C``, ``--work-tree`` or ``GIT_WORK_TREE`` value;
    - a value with an expansion, an empty value, or ``GIT_WORK_TREE`` set any way
      but a literal assignment;
    - any other ``GIT_*`` word before ``git``, or ``-c``, ``--config-env`` or
      ``--git-dir``, which may move the work tree, unless a literal
      ``--work-tree`` or ``GIT_WORK_TREE`` names it (the git dir's config is
      not read);
    - a working directory moved before ``git`` (``cd``, ``pushd``, ``env -C``),
      unless an absolute ``--work-tree``, ``GIT_WORK_TREE`` or ``-C`` resets it.
    """
    env_tree: str | None = None
    moved = False
    for t in tokens[:git_idx]:
        if t.startswith("GIT_WORK_TREE="):
            env_tree = t.partition("=")[2]
        elif "GIT_WORK_TREE" in t:
            return None, True
        elif "GIT_" in t:
            moved = True
    cwd = ""
    tree: str | None = None
    opts = tokens[git_idx + 1 : sub]
    i = 0
    while i < len(opts):
        t = opts[i]
        i += 1
        # (option name, value) for the options that matter; else skip like
        # `_git_subcommand_index` does
        name, value = t, None
        if t in _GIT_GLOBAL_OPTS_WITH_VALUE:
            value = opts[i] if i < len(opts) else ""
            i += 1
        elif t.startswith("-C") or t.startswith("-c"):
            name, value = t[:2], t[2:]
        elif t.startswith("--") and "=" in t:
            name, _, value = t.partition("=")
        if name in {"-c", "--config-env", "--git-dir"}:
            moved = True
        elif name in {"-C", "--work-tree"}:
            if not value or any(c in _DYNAMIC_CHARS for c in value) or _has_dotdot(value):
                return None, True
            if name == "-C":
                cwd = posixpath.join(cwd, value)
            else:
                tree = value
    if tree is None and env_tree is not None:
        tree = env_tree
        if not tree or any(c in _DYNAMIC_CHARS for c in tree) or _has_dotdot(tree):
            return None, True
    if tree is None and moved:
        return None, True
    final = posixpath.join(cwd, tree) if tree is not None else cwd
    if _cwd_moved(tokens, git_idx) and (not posixpath.isabs(final) or final.startswith("~")):
        return None, True
    root = posixpath.normpath(final or ".")
    return (None if root == "." else root), False


def _git_patch_targets(
    tokens: list[str],
    git_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    read_files: bool = False,
) -> list[str]:
    """Return the protected paths a ``git apply`` / ``git am`` at *git_idx*
    would write (#1105).

    The patch files are read for their header paths (:func:`_patch_header_paths`),
    only when *read_files* is set and the command is the first of the line, at
    a literal path that the command has not moved. Anything the hook cannot
    resolve (stdin, an unreadable or encoded file, ``--unsafe-paths``,
    ``git am --continue``/``--skip``/``--retry``) adds ``_ENVRC_EXAMPLE`` as a
    stand-in target, so the caller blocks it.

    No write: ``--check``/``--stat``/``--numstat``/``--summary`` without
    ``--apply`` (resolved last-one-wins with their ``--no-`` forms), and
    ``git am --abort``/``--quit``/``--show-current-patch``. A
    ``--build-fake-ancestor`` file is written even then.

    Limitation: the file can change between the hook reading it and the
    command running. The hook is a guardrail, not a boundary (ADR-9019).
    """
    sub = _git_subcommand_index(tokens, git_idx)
    if sub is None or tokens[sub] not in {"apply", "am"}:
        return []
    is_am = tokens[sub] == "am"
    args, redirects, after_glued = _scan_command_words(
        tokens, sub + 1, glued_separators=glued_separators, exact_operators=exact_operators
    )
    targets = [
        t
        for t in [target for _, target in redirects] + after_glued
        if _is_env_persistence_target(t, dynamic=True)
    ]
    toggles: dict[str, bool] = {}
    fake_ancestors: list[str] = []
    root: str | None = None
    resume = stop = False
    plain: list[str] = []
    i = 0
    while i < len(args):
        t = args[i]
        i += 1
        if t == "--":
            plain.extend(args[i:])
            break
        if _GLUED_REDIRECT.match(t) or t == "-" or not t.startswith("-"):
            plain.append(t)
        elif t.startswith("--"):
            name = t.partition("=")[0]
            negated = name.startswith("--no-")
            base = "--" + name[len("--no-") :] if negated else name
            has_value = "=" in t
            if is_am and (full := _first_long_match(base, _GIT_AM_RESUME)):
                resume = resume or not negated
            elif is_am and _first_long_match(base, _GIT_AM_STOP):
                stop = stop or not negated
            elif full := _first_long_match(base, _GIT_APPLY_TOGGLES):
                toggles[full] = not negated
            elif not negated and (full := _first_long_match(base, _GIT_PATCH_VALUE_OPTS)):
                value = t.partition("=")[2] if has_value else (args[i] if i < len(args) else "")
                i += 0 if has_value else 1
                if full == "--directory":
                    if _has_dotdot(value):
                        return [*targets, _UNRESOLVED_TARGET]
                    root = value
                elif full == "--build-fake-ancestor":
                    fake_ancestors.append(value)
        else:
            if is_am and t == "-r":
                resume = True
            for pos, ch in enumerate(t[1:], start=1):
                if ch in _GIT_PATCH_SHORT_VALUE:
                    i += 1 if pos == len(t) - 1 else 0
                    break
    targets.extend(v for v in fake_ancestors if _is_env_persistence_target(v, dynamic=True))
    if is_am:
        if resume:
            return [*targets, _UNRESOLVED_TARGET]
        if stop:
            return targets
    elif any(toggles.get(k, False) for k in _GIT_APPLY_TOGGLES[:4]) and not toggles.get(
        "--apply", False
    ):
        return targets
    if toggles.get("--unsafe-paths", False):
        return [*targets, _UNRESOLVED_TARGET]
    operands, stdin_files, unresolvable, has_output = _split_stdin_sources(plain, redirects)
    if has_output:
        # an fd number (`2` of `2>`) is no patch file
        operands = [t for t in operands if not t.isdigit()]
    needs_stdin = not [t for t in operands if t != "-"] or "-" in operands
    operands = [t for t in operands if t != "-"]
    if unresolvable or (needs_stdin and not stdin_files):
        return [*targets, _UNRESOLVED_TARGET]
    opts = tokens[git_idx + 1 : sub]
    cwd_moved = _cwd_moved(tokens, git_idx) or any(t.startswith("-C") for t in opts)
    tree, tree_unresolvable = _git_work_tree_root(tokens, git_idx, sub)
    if tree_unresolvable:
        return [*targets, _UNRESOLVED_TARGET]
    if tree is not None:
        root = posixpath.join(tree, root) if root else tree
    if root:
        root = posixpath.normpath(root)
        if root == ".":
            root = None
    return targets + _patch_source_targets(
        [(src, None) for src in operands + stdin_files],
        read_files=read_files and _is_first_command(tokens, git_idx),
        cwd_moved=cwd_moved,
        mbox=is_am,
        root=root,
    )


# GNU `patch` options that take a value, as short characters and long names
_PATCH_SHORT_VALUE = "pFiorDBYzVgd"
_PATCH_LONG_VALUE = (
    "--strip",
    "--fuzz",
    "--input",
    "--output",
    "--reject-file",
    "--ifdef",
    "--prefix",
    "--basename-prefix",
    "--suffix",
    "--version-control",
    "--get",
    "--directory",
    "--quoting-style",
    "--reject-format",
    "--read-only",
)
_PATCH_LONG_FLAGS = ("--dry-run", "--help", "--version")
# options that rename the backup files: a header name can become any name
_PATCH_BACKUP_NAMING = {"B", "Y", "z", "--prefix", "--basename-prefix", "--suffix"}
# environment variables that rename the backup files the same way
_PATCH_BACKUP_ENV = ("SIMPLE_BACKUP_SUFFIX", "VERSION_CONTROL", "PATCH_VERSION_CONTROL")


def _patch_command_targets(
    tokens: list[str],
    patch_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    read_files: bool = False,
) -> list[str]:
    """Return the protected paths a ``patch`` at *patch_idx* would write (#1105).

    Checked against GNU patch 2.8. ORIGFILE takes every hunk, so when it is
    given it is the only target and the patch file is not read. ``-o FILE``
    replaces the original as the write, and stays a write under ``--dry-run``;
    ``-r FILE`` is a target as well. Without ORIGFILE or ``-o`` the targets
    are the header paths of the patch file (:func:`_read_patch_paths`), under
    the same conditions as :func:`_git_patch_targets`. Backup naming options
    (``-B``, ``-Y``, ``-z``) and a patch read from stdin are unresolvable and
    add ``_ENVRC_EXAMPLE`` as a stand-in.
    """
    args, redirects, after_glued = _scan_command_words(
        tokens, patch_idx + 1, glued_separators=glued_separators, exact_operators=exact_operators
    )
    targets = [
        t
        for t in [target for _, target in redirects] + after_glued
        if _is_env_persistence_target(t, dynamic=True)
    ]
    plain: list[str] = []
    values: dict[str, list[str]] = {}
    flags: set[str] = set()

    def note(key: str, value: str) -> None:
        values.setdefault(key, []).append(value)

    i = 0
    while i < len(args):
        t = args[i]
        i += 1
        if t == "--":
            plain.extend(args[i:])
            break
        if _GLUED_REDIRECT.match(t) or t == "-" or not t.startswith("-"):
            plain.append(t)
        elif t.startswith("--"):
            full = _first_long_match(t.partition("=")[0], _PATCH_LONG_VALUE + _PATCH_LONG_FLAGS)
            if full in _PATCH_LONG_FLAGS:
                flags.add(full)
            elif full is not None:
                if "=" in t:
                    note(full, t.partition("=")[2])
                else:
                    note(full, args[i] if i < len(args) else "")
                    i += 1
        elif t == "-v":
            flags.add("--version")
        else:
            for pos, ch in enumerate(t[1:], start=1):
                if ch in _PATCH_SHORT_VALUE:
                    if pos < len(t) - 1:
                        note(ch, t[pos + 1 :])
                    else:
                        note(ch, args[i] if i < len(args) else "")
                        i += 1
                    break
    short_long = {"i": "--input", "o": "--output", "r": "--reject-file", "d": "--directory"}
    merged: dict[str, list[str]] = {}
    for key, vals in values.items():
        merged.setdefault(short_long.get(key, key), []).extend(vals)
    targets.extend(
        v for v in merged.get("--reject-file", []) if _is_env_persistence_target(v, dynamic=True)
    )
    if "--help" in flags or "--version" in flags:
        return targets
    if "--output" in merged:
        targets.extend(
            v
            for v in merged["--output"]
            if v != "-" and _is_env_persistence_target(v, dynamic=True)
        )
        return targets
    if "--dry-run" in flags:
        return targets
    if (
        _PATCH_BACKUP_NAMING & set(values)
        or any(name in t for t in tokens for name in _PATCH_BACKUP_ENV)
        or any(os.environ.get(name) for name in _PATCH_BACKUP_ENV)
    ):
        # set on this command line or inherited from the hook's environment
        return [*targets, _UNRESOLVED_TARGET]
    operands, stdin_files, unresolvable, has_output = _split_stdin_sources(plain, redirects)
    if has_output:
        operands = [t for t in operands if not t.isdigit()]
    if operands and operands[0] != "-":
        if _is_env_persistence_target(operands[0], dynamic=True):
            targets.append(operands[0])
        return targets
    directory = merged.get("--directory", [None])[-1]
    sources: list[tuple[str, str | None]] = [(f, None) for f in stdin_files]
    inputs = merged.get("--input", [])
    if len(operands) > 1:
        inputs = [*inputs, operands[1]]
    sources += [(f, directory) for f in inputs if f != "-"]
    needs_stdin = not inputs or "-" in inputs
    if unresolvable or (needs_stdin and not stdin_files):
        return [*targets, _UNRESOLVED_TARGET]
    return targets + _patch_source_targets(
        sources,
        read_files=read_files and _is_first_command(tokens, patch_idx),
        cwd_moved=_cwd_moved(tokens, patch_idx),
        mbox=False,
        root=directory,
    )


def _bash_confirmed_write_targets(
    tokens: list[str],
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    restore_scan: bool = True,
    read_patch_files: bool = False,
    literal_redirects: bool = False,
    glued_ends_write_command: bool = False,
) -> list[str]:
    """Return every persistence-protected path/basename targeted by a
    *confirmed* Bash write.

    Detected patterns:
    - A:  ``>`` / ``>>`` standalone token followed by a persistence target
    - B:  ``>foo`` / ``>>foo`` no-space form where ``foo`` is a persistence target
    - C:  ``tee`` / ``cp`` / ``mv`` / ``dd`` with a persistence target as a
          positional argument before the next command separator
    - D:  ``sed -i`` (in-place edit) with a persistence target as a positional
    - F:  ``git checkout`` / ``git restore`` of a persistence target (#1055)
    - G:  ``git apply`` / ``git am``: the paths the patch file names (#1105)
    - H:  ``patch``: its file operand, ``-o`` / ``-r`` values, or the paths the
          patch file names (#1105)

    *read_patch_files* lets G and H open the patch file; by default they treat
    it as unresolvable and add ``_ENVRC_EXAMPLE`` as a stand-in target.

    Split from the script-interpreter heuristic (:func:`_bash_interpreter_mentions_target`,
    formerly pattern E of this function) so :func:`check_env_persistence_in_bash`
    can block one of these outright for ``ENV_PERSISTENCE_TARGETS`` while still
    requiring the literal var name for ``_AI_CLI_SETTINGS_TARGETS`` (#1037,
    decision b) -- the interpreter heuristic only *might* write and keeps the
    var-name requirement for every target, confirmed or not.
    """
    targets: list[str] = []
    tokens = _collapse_extglobs(tokens)
    words = _normalise_command_words(tokens)
    n = len(tokens)
    for i, tok in enumerate(tokens):
        # Pattern A: standalone redirect operator, including `>|`, `&>` and
        # `>&` as :func:`_redirect_tokens` yields them
        if tok in _WRITE_REDIRECTS or (">" in tok and set(tok) <= set(_REDIRECT_PUNCTUATION)):
            if i + 1 < n and _is_env_persistence_target(tokens[i + 1], dynamic=True):
                targets.append(tokens[i + 1])
            continue

        # Pattern B: redirect operator concatenated with target (no whitespace)
        if tok.startswith(">>") and len(tok) > 2:
            if _is_env_persistence_target(tok[2:], dynamic=True):
                targets.append(tok[2:])
            continue
        if tok.startswith(">") and len(tok) > 1 and tok[1] not in {"=", ">"}:
            # Skip ">=" (comparison) and ">>" (already handled)
            if _is_env_persistence_target(tok[1:], dynamic=True):
                targets.append(tok[1:])
            continue

        # The patterns below key on a command word; operands stay in *tokens*.
        tok = words[i]

        # Pattern C: write command followed by persistence target as positional
        if tok in _WRITE_COMMANDS:
            positionals: list[str] = []
            seg_open = True
            # The command's own operands. With *glued_ends_write_command* a
            # token that ends in `;`, `&&` or `||` is the last one, and only
            # the part before the operator counts (#1131). A token with text
            # after the operator (`b;cp`) keeps the old, wider scan.
            write_words: list[str] = []
            for j in range(i + 1, n):
                t = tokens[j]
                if t in _COMMAND_SEPARATORS:
                    break
                glued_end = (
                    _GLUED_END_OF_WORD.search(t)
                    if glued_ends_write_command and glued_separators
                    else None
                )
                if glued_end:
                    if glued_end.start():
                        write_words.append(t[: glued_end.start()])
                    break
                write_words.append(t)
            for t in write_words:
                if t.startswith("-"):
                    continue
                if tok == "dd":
                    # `dd` names its files as `if=`/`of=`; only the output is
                    # written, so strip `of=` and ignore `if=` (#1061)
                    if t.startswith("if="):
                        continue
                    t = t.removeprefix("of=")
                if _is_env_persistence_target(t):
                    targets.append(t)
                if seg_open and set(t) <= set(_REDIRECT_PUNCTUATION):
                    seg_open = False
                if seg_open:
                    positionals.append(t)
            # A glob in a copy's source is a target only when it spells the
            # leading dot of a protected name (`cp src/.envrc.loca? .`), not for
            # `cp src/* build/`: bash `*` never matches a dot (#1055, #1061).
            # `tee`'s files and the destination are always read as dynamic.
            dynamic_targets = positionals[-1:]
            dynamic_targets += [
                t for t in positionals[:-1] if tok == "tee" or _is_leading_dot_glob(t)
            ]
            targets.extend(
                t
                for t in dynamic_targets
                if t not in targets and _matches_dynamic_env_persistence_target(t)
            )
            continue

        # Pattern D: sed -i (in-place) with persistence target. Every operand
        # is matched literally, and every operand after the script is a file
        # matched as dynamic too, not just the last (#1061). The script (first
        # operand, unless -e/-f supplies it) skips only the dynamic match, as
        # `s/a/$/` would read as a wildcard.
        if tok == "sed":
            has_in_place = False
            has_script_flag = False
            skip_next = False
            operands: list[str] = []
            for j in range(i + 1, n):
                t = tokens[j]
                if t in _COMMAND_SEPARATORS:
                    break
                if skip_next:
                    skip_next = False
                elif _long_opt_matches(t, "--in-place"):
                    has_in_place = True
                elif _long_opt_matches(t, "--expression") or _long_opt_matches(t, "--file"):
                    has_script_flag = True
                    skip_next = "=" not in t
                elif t.startswith("-") and not t.startswith("--"):
                    # A short-option cluster: `-i` takes the rest as its
                    # suffix, `-e`/`-f` the rest (or the next token) as script
                    for k, ch in enumerate(t[1:], start=2):
                        if ch == "i":
                            has_in_place = True
                            break
                        if ch in {"e", "f"}:
                            has_script_flag = True
                            skip_next = k == len(t)
                            break
                elif not t.startswith("-"):
                    operands.append(t)
            if has_in_place:
                files = operands if has_script_flag else operands[1:]
                targets.extend(t for t in operands if _is_env_persistence_target(t))
                targets.extend(
                    t
                    for t in files
                    if t not in targets and _matches_dynamic_env_persistence_target(t)
                )
            continue

        # Pattern F: `git checkout ... -- <path>` and `git restore <path>`
        # overwrite <path> from the index or another commit (#1055)
        if tok == "git" and restore_scan:
            targets.extend(
                _git_restore_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    literal_redirects=literal_redirects,
                )
            )

        # Pattern G: `git apply` / `git am` write the paths the patch names
        if tok == "git":
            targets.extend(
                _git_patch_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    read_files=read_patch_files,
                )
            )

        # Pattern H: `patch` writes its file operand, `-o` / `-r` or the
        # paths its patch names, wherever the word sits (ADR-9019, rule 1)
        if tok == "patch":
            targets.extend(
                _patch_command_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    read_files=read_patch_files,
                )
            )

    return targets


def _bash_interpreter_mentions_target(tokens: list[str]) -> bool:
    """Pattern E: script interpreter (``python``/``python3``/``perl``/``ruby``/
    ``node``) invoked with ``-c`` / ``-e`` / ``--command`` whose script body
    mentions any persistence-target basename.

    A *might-write* heuristic, not a confirmed write -- ``python -c
    "print('.bashrc')"`` only prints the basename -- so it keeps the literal
    var-name requirement for every target, including ``ENV_PERSISTENCE_TARGETS``
    (#1037, decision b), unlike the confirmed-write patterns in
    :func:`_bash_confirmed_write_targets`.
    """
    n = len(tokens)
    for i, tok in enumerate(tokens):
        if tok not in _INTERPRETER_COMMANDS:
            continue
        cmd_end = n
        for j in range(i + 1, n):
            if tokens[j] in _COMMAND_SEPARATORS:
                cmd_end = j
                break
        segment = tokens[i + 1 : cmd_end]
        has_inline = any(
            t in {"-c", "-e", "--command"} or t.startswith(("-c=", "-e=", "--command="))
            for t in segment
        )
        if not has_inline:
            continue
        persistence_basenames = set(ENV_PERSISTENCE_TARGETS) | set(_AI_CLI_SETTINGS_TARGETS)
        for t in segment:
            for basename in persistence_basenames:
                if basename in t:
                    return True
    return False


def check_env_persistence_in_bash(
    tokens: list[str],
    _depth: int = 0,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    restore_scan: bool = True,
    read_patch_files: bool = False,
    literal_redirects: bool = False,
    glued_ends_write_command: bool = False,
) -> tuple[bool, str]:
    """Block Bash commands that would persist ALLOW_AI_READY_TO_MERGE, or
    that write to a protected file at all.

    Two write classes, split by how confident the match is (#1037, decision b):

    - A *confirmed* write (:func:`_bash_confirmed_write_targets`: redirect,
      ``tee``/``cp``/``mv``/``dd``, ``sed -i``) to an ``ENV_PERSISTENCE_TARGETS``
      file -- a shell rc file, an env file, or ``copilot-hooks.json`` -- is
      blocked whatever its content. A runtime-assembled variable name
      (``v=ALLOW_AI_; echo "export ${v}READY_TO_MERGE=1" >> ~/.bashrc``) is
      blocked this way without the literal string ever needing to appear.
      The only exceptions are the whole commands in
      ``_ALLOWED_ENV_PERSISTENCE_WRITES``, the documented ``.envrc.local``
      setup steps, and only when *_depth* is 0: a wrapped payload is never
      the whole command (#1051).
    - A confirmed write to an ``_AI_CLI_SETTINGS_TARGETS`` file, and the
      script-interpreter *might-write* heuristic
      (:func:`_bash_interpreter_mentions_target`) against any target, still
      require the literal ``ALLOW_AI_READY_TO_MERGE`` string -- the behaviour
      before this issue, kept so ``cp .codex/config.toml ~/.codex/config.toml``
      (a documented, legitimate setup step) is not broken.

    Plain mention of the var name with no write at all (e.g., in a commit
    message, a doc string, or ``git add`` arguments that reference protected
    file paths) is allowed either way.
    """
    var_name = ALLOW_AI_READY_TO_MERGE_VAR
    var_present = any(var_name in t for t in tokens)
    message = (
        f"Blocked: writes to shell or project config files that could persist "
        f"{var_name} are not allowed. Only a human can edit these files."
    )
    unresolved_message = (
        "Blocked: cannot determine which file this command writes (runtime variable, "
        "command substitution, or an unreadable or not-yet-created patch file), so it "
        "could touch a protected file. Use literal paths, or create the patch file in "
        "an earlier command, and retry."
    )

    for target in _bash_confirmed_write_targets(
        tokens,
        glued_separators=glued_separators,
        exact_operators=exact_operators,
        restore_scan=restore_scan,
        read_patch_files=read_patch_files,
        literal_redirects=literal_redirects,
        glued_ends_write_command=glued_ends_write_command,
    ):
        if _matches_env_persistence_target(target, dynamic=True):
            if _depth == 0 and tuple(tokens) in _ALLOWED_ENV_PERSISTENCE_WRITES:
                if tuple(tokens) == _ALLOWED_ENVRC_COPY and _envrc_example_modified():
                    return True, (
                        f"Blocked: {_ENVRC_EXAMPLE} differs from HEAD, so copying it could "
                        f"persist content that was swapped in. Restore or commit the "
                        f"example, or ask a human to run the copy."
                    )
                continue
            if isinstance(target, _UnresolvedTarget) or not _matches_env_persistence_target(target):
                # Only a stand-in or a shell expansion made it match: the
                # real target is unknown, not a confirmed protected write
                return True, unresolved_message
            return True, message
        if var_present:
            return True, message

    if var_present and _bash_interpreter_mentions_target(tokens):
        return True, message

    return False, ""


# Codex's file-edit tool is ``apply_patch``. Unlike every other agent's
# file-edit tool it carries a *command* rather than ``file_path``/``content``:
#
#     {"tool_name": "apply_patch",
#      "tool_input": {"command": "apply_patch <<PATCH\n*** Begin Patch\n
#                                 *** Update File: ~/.bashrc\n
#                                 +export ALLOW_AI_READY_TO_MERGE=1\n
#                                 *** End Patch\nPATCH"}}
#
# so neither the Bash path nor the file-edit path handled it and the operation
# fell through to "allow" -- letting Codex persist the governance bypass that
# the same edit through Claude's Write tool is blocked from doing (#681).
_APPLY_PATCH_TARGET_RE = re.compile(
    r"^\*\*\* (?:Add|Update|Delete) File: (.+)$",
    re.MULTILINE,
)

# A ``*** Move to:`` line renames the file a `*** Update File:` section is
# editing. Only the original path was ever checked (#1007, gap 1): a patch
# that moves ``x`` to a protected path while adding the env var persisted it
# under the new name without ever being compared against
# ``ENV_PERSISTENCE_TARGETS``.
_APPLY_PATCH_MOVE_RE = re.compile(r"^\*\*\* Move to: (.+)$", re.MULTILINE)


def _apply_patch_edits(command: str) -> list[tuple[str, str]]:
    """Return ``(target_path, added_content)`` for each file in a patch.

    Added content is every ``+``-prefixed line under that target, joined -- the
    lines the patch would introduce. Context and removed lines are ignored
    because only new content can persist a value.

    A section with a ``*** Move to:`` line yields a second entry for the move
    destination, carrying the same added content -- the original path is still
    checked too, since the file exists at both paths from the patch's own
    perspective (before vs. after).
    """
    edits: list[tuple[str, str]] = []
    matches = list(_APPLY_PATCH_TARGET_RE.finditer(command))
    for index, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(command)
        section = command[body_start:body_end]
        added = [
            line[1:]
            for line in section.splitlines()
            # ``+++`` is a diff header, not added content.
            if line.startswith("+") and not line.startswith("+++")
        ]
        added_content = "\n".join(added)
        edits.append((match.group(1).strip(), added_content))

        move_match = _APPLY_PATCH_MOVE_RE.search(section)
        if move_match:
            edits.append((move_match.group(1).strip(), added_content))
    return edits


def check_env_persistence_in_apply_patch(command: str) -> tuple[bool, str]:
    """Block a Codex ``apply_patch`` that persists the bypass env var.

    Reuses :func:`check_env_persistence_in_file_edit` by normalising each patch
    target into the ``file_path``/``content`` shape that check expects, so the
    protected-target list stays in one place.
    """
    for target, added in _apply_patch_edits(command):
        is_dangerous, reason = check_env_persistence_in_file_edit(
            "apply_patch", {"file_path": target, "content": added}
        )
        if is_dangerous:
            return True, reason
    return False, ""


# Path-shaped keys checked, in order, to resolve a file-edit tool's target.
# ``file_path`` is every CLI's own normalized key (Claude/Codex/Gemini, and
# Antigravity's PascalCase args normalized in ``_parse_input``); ``path`` and
# ``filename`` cover a tool this hook does not recognise by name -- Copilot's
# `create`/`edit` use ``path``, and the shape-based fallback in ``main()``
# routes any other unrecognised write-shaped tool here too (#1037).
_PATH_KEYS = ("file_path", "path", "filename")

# Content-shaped keys checked, in addition to each known tool's own key(s)
# below, so a key no CLI in the per-tool branches uses yet (``new_text``,
# ``file_text``) -- or an unrecognised tool that reuses a common name instead
# of inventing its own -- is still covered (#1037, decision a).
_GENERIC_CONTENT_KEYS = ("content", "new_string", "new_text", "file_text")


def _resolve_file_path(tool_input: dict[str, object]) -> str:
    """Return the first non-empty path-shaped value in *tool_input*."""
    for key in _PATH_KEYS:
        value = tool_input.get(key)
        if value:
            return str(value)
    return ""


def _looks_like_file_edit(tool_input: dict[str, object]) -> bool:
    """Whether *tool_input* has the shape of a file write: a path key plus a
    content key.

    Used by ``main()`` to fail closed on an unrecognised tool name (#1037)
    rather than letting it fall through to allow. A read-only tool (Read,
    Grep, Glob, a ``view`` tool) carries a path but no content key, so it
    does not match.
    """
    has_path = any(tool_input.get(key) for key in _PATH_KEYS)
    has_content = any(key in tool_input for key in _GENERIC_CONTENT_KEYS) or isinstance(
        tool_input.get("edits"), list
    )
    return has_path and has_content


def _all_string_values(value: object) -> list[str]:
    """Return every string found anywhere inside *value*, however it nests.

    Used for Copilot's ``create``/``edit`` tools: the SDK docs that confirm
    those tool names do not confirm a content key (#1037), so rather than
    guess one, every string value in the tool_input is scanned for the
    bypass var name.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        strings: list[str] = []
        for item in value.values():
            strings.extend(_all_string_values(item))
        return strings
    if isinstance(value, list):
        strings = []
        for item in value:
            strings.extend(_all_string_values(item))
        return strings
    return []


def _generic_content_strings(tool_input: dict[str, object]) -> list[str]:
    """Return the string content under :data:`_GENERIC_CONTENT_KEYS` plus
    ``edits``, unioned with whatever a tool's own key(s) already matched.

    ``edits`` only contributes each item's own added-content key(s)
    (``new_string``/``new_text``), not ``old_string`` -- scanning the text an
    edit *removes* would block the one operation that's actually safe, taking
    the var name back out of a file (#1037, decision a).
    """
    parts: list[str] = []
    for key in _GENERIC_CONTENT_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str):
            parts.append(value)
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for edit_item in edits:
            if not isinstance(edit_item, dict):
                continue
            for added_key in ("new_string", "new_text"):
                value = edit_item.get(added_key)
                if isinstance(value, str):
                    parts.append(value)
    return parts


def check_env_persistence_in_file_edit(
    tool_name: str, tool_input: dict[str, object], *, scan_all_values: bool = False
) -> tuple[bool, str]:
    """Block file-edit operations (Edit/Write/MultiEdit for Claude/Codex,
    write_file/replace for Gemini, write_to_file/write_file/edit_file for
    Antigravity, create/edit for Copilot) that would
    persist ALLOW_AI_READY_TO_MERGE to a protected file.

    Triggers when the target path (:func:`_resolve_file_path`) is:
    - an ``ENV_PERSISTENCE_TARGETS`` file, whatever the content (#1051), or
    - an ``_AI_CLI_SETTINGS_TARGETS`` file and the new content contains
      ALLOW_AI_READY_TO_MERGE.

    *scan_all_values*: when True, every string value anywhere in *tool_input*
    is scanned instead of relying on a known key name -- set by ``main()``
    for Copilot's ``create``/``edit`` tools, whose content key is not
    confirmed (#1037).
    """
    var_name = ALLOW_AI_READY_TO_MERGE_VAR

    file_path_raw = _resolve_file_path(tool_input)
    if not file_path_raw:
        return False, ""

    if not _is_env_persistence_target(file_path_raw):
        return False, ""

    # A shell rc or env file is run by bash or direnv when loaded, so content
    # that assembles the name (`v=ALLOW_AI_; export ${v}READY_TO_MERGE=1`)
    # persists it without the literal string. Block any edit, as the Bash
    # path does; only AI CLI settings files stay content-gated (#1051).
    if _matches_env_persistence_target(file_path_raw):
        return True, (
            f"Blocked: AI must not edit '{file_path_raw}', a file that could persist "
            f"{var_name}. Only a human can edit this file."
        )

    if scan_all_values:
        new_content_parts = _all_string_values(tool_input)
    else:
        # Collect all new content being written
        new_content_parts = []

        tool_lower = tool_name.lower()

        if tool_lower in ("write", "write_file", "write_to_file", "apply_patch"):
            # Write/write_file (Claude/Gemini/agy) and write_to_file (agy), with
            # agy's args normalized in _parse_input: full file content lives in the
            # 'content' key.
            # apply_patch (Codex) is normalised into the same shape by
            # check_env_persistence_in_apply_patch, one entry per patch target.
            content = str(tool_input.get("content", "") or "")
            new_content_parts.append(content)

        elif tool_lower in ("edit", "replace", "edit_file"):
            # Edit (Claude/Codex), replace (Gemini) and edit_file (agy, its
            # Replacement normalized in _parse_input): new_string key
            new_content_parts.append(str(tool_input.get("new_string", "") or ""))

        elif tool_lower == "multiedit":
            # MultiEdit: edits is a list of {old_string, new_string} dicts
            edits = tool_input.get("edits", [])
            if isinstance(edits, list):
                for edit_item in edits:
                    if isinstance(edit_item, dict):
                        new_content_parts.append(str(edit_item.get("new_string", "") or ""))

        # Union with a generic key scan, so a key none of the branches above
        # uses (or an unrecognised tool routed here by the shape-based
        # fallback in main()) is still covered (#1037, decision a).
        new_content_parts += _generic_content_strings(tool_input)

    # Check if any new content contains the env var name
    combined = "\n".join(new_content_parts)
    if var_name in combined:
        return True, (
            f"Blocked: AI must not persist {var_name} to '{file_path_raw}'. "
            f"Only a human can set this variable in their environment."
        )

    return False, ""


def _is_secret_name(name: str) -> bool:
    """Return True when *name* matches one of SECRET_ENV_PATTERNS."""
    return any(fnmatch.fnmatchcase(name.upper(), pattern) for pattern in SECRET_ENV_PATTERNS)


def check_command(command: str, _depth: int = 0, _expanded: bool = False) -> tuple[bool, str]:
    """
    Check if command contains dangerous patterns.

    Uses shlex to tokenize, then checks for:
    1. Dangerous flags as standalone tokens
    2. Dangerous token sequences
    3. Push to protected branches (regular or force)
    4. Deletion of protected branches
    5. Merge commits on protected branches
    6. Blocked workflow commands
    7. Governance labels
    8. Shell-wrapper payloads (``bash -c``, ``sh -c``, ``eval``) and heredoc
       bodies fed to a shell's stdin (``bash <<EOF``) — recursed up to depth 3
       so all seven checks above gain wrapper coverage. A heredoc consumed as
       *data* (``cat >> file <<EOF``, ``git commit -F - <<EOF``) or run by a
       non-shell interpreter (``python3 - <<EOF``) is not recursed.

    Also blocks process kills by name (``pkill``, ``killall``, ``kill $(pgrep ...)``).

    Returns:
        (is_dangerous, reason)
    """
    raw_tokens = tokenize(command)
    tokens = _normalise_command_words(raw_tokens)

    # Check for dangerous standalone flags
    is_dangerous, reason = check_dangerous_flags(tokens)
    if is_dangerous:
        return True, reason

    # Check for dangerous sequences
    is_dangerous, reason = check_dangerous_sequences(tokens)
    if is_dangerous:
        return True, reason

    # *command* with every heredoc body and terminator line removed. Shared by
    # the three checks below that need a command position across an unquoted
    # newline or a glued separator, or that would otherwise lex a heredoc
    # body's own quoting as part of the surrounding command (#1011).
    stripped = _without_heredoc_bodies(command)

    # Check for environment dumps and credential-store reads. Each check runs on
    # the structural tokens, which find a command after a newline or a glued
    # separator, and also on the `tokenize()` input it had before #1011. That
    # second pass keeps every block the first one would lose to the new
    # tokenizer, such as `cat &>/tmp/x ~/.netrc`, where `&>` splits into a
    # separator `&` and `>/tmp/x`.
    structural = _structural_tokens(stripped)
    for check_tokens in (
        _normalise_command_words(structural),
        _normalise_command_words(_structural_tokens(command)),
    ):
        is_dangerous, reason = check_destructive_commands(check_tokens)
        if is_dangerous:
            return True, reason
    for check, legacy in (
        (partial(check_env_dump, is_secret_name=_is_secret_name), raw_tokens),
        (check_process_kill, raw_tokens),
        (check_credential_file_read, tokenize(stripped)),
    ):
        for check_tokens in (structural, legacy):
            is_dangerous, reason = check(check_tokens)
            if is_dangerous:
                return True, reason

    # Checks that find a `git` or `gh` command by scanning token positions. Each
    # runs on the `tokenize()` tokens and on the structural tokens of the full
    # command: `shlex.split` keeps a glued `true;git` as one word, so the scan
    # missed any command glued to `;`, `&&`, `||`, `|` or `&` (#1023). The
    # first pass keeps every block these checks had before.
    command_structural = _normalise_command_words(_structural_tokens(command))
    for check in (
        partial(check_push_to_protected, branch_at=_branch_where_git_runs),
        check_delete_protected_branch,
        check_blocked_workflow_commands,
        check_release_commands,
        check_governance_labels,
    ):
        for check_tokens in (tokens, command_structural):
            is_dangerous, reason = check(check_tokens)
            if is_dangerous:
                return True, reason

    # Check for merge commits on protected branches. The stripped command keeps
    # a heredoc body's stray quote from hiding a later `git merge` (#1011, gap
    # 3); the full command still sees a merge inside a body whose receiver the
    # hook does not recognise as running it, such as `env -i bash <<EOF`.
    # Skipping bodies by receiver alone would be a bypass (ADR-9019, rule 3).
    for source in (stripped, command):
        is_dangerous, reason = check_merge_to_protected(source, _branch_where_git_runs)
        if is_dangerous:
            return True, reason

    # Check for attempts to persist ALLOW_AI_READY_TO_MERGE via Bash
    # Checked on the `tokenize()` tokens and again on tokens that split out
    # redirect operators, which find `>|`, `1>>`, `&>` and glued redirects
    # (#1051). Heredoc bodies are stripped so a body's text is not a redirect.
    # Only the `tokenize()` tokens keep a `;` glued to a word; on the redirect
    # tokens such a word was quoted and is a literal argument (#1093).
    # A third pass runs on the exact operator tokens, where `&`, `|&`, `(` and
    # `)` also end a checkout/restore argument scan. The scan runs on every
    # pass, so the exact pass only adds coverage (#1117).
    # An unquoted newline ends a command, but the tokens drop it: write it as
    # `;` first so a write command's operands end at the line (#1131).
    lined = _newlines_as_separators(stripped)
    exact_tokens = _exact_operator_tokens(lined)
    # A patch file is read only for the top-level command, and not when the
    # command has several lines: the tokens lose a newline, so an earlier line
    # could have written the file (#1105).
    read_patch_files = _depth == 0 and "\n" not in stripped.strip()
    # The redirect tokens lost the quoting of a word like `'>'`, so when the
    # command holds one, the scans read redirect-looking tokens as operands
    # instead of operators that swallow the next word (#1134).
    literal_redirects = _has_quoted_redirect_word(stripped)
    passes: list[tuple[list[str], bool, bool, bool]] = [
        (
            tokenize(_newlines_as_separators(command)),
            True,
            False,
            exact_tokens is not None,
        ),
        (_redirect_tokens(lined), False, False, False),
    ]
    if exact_tokens is not None:
        passes.append((exact_tokens, False, True, False))
    for check_tokens, glued, exact, glued_ends in passes:
        is_dangerous, reason = check_env_persistence_in_bash(
            check_tokens,
            _depth,
            glued_separators=glued,
            exact_operators=exact,
            restore_scan=True,
            read_patch_files=read_patch_files,
            literal_redirects=literal_redirects,
            glued_ends_write_command=glued_ends,
        )
        if is_dangerous:
            return True, reason

    # Recurse into shell-wrapper payloads (bash/sh/zsh/dash -c <payload>, eval ...)
    # Depth cap of 3 prevents infinite loops on adversarial inputs.
    if _depth < 3:
        for payload in _wrapped_payloads(tokens) + _heredoc_payloads(command):
            is_dangerous, reason = check_command(payload, _depth + 1)
            if is_dangerous:
                return True, reason

    # Substitution bodies, nested ones included, are collected in one pass and
    # each is checked at one level down, so nesting does not use the wrapper
    # depth budget above. A checked body does not collect its own again.
    if not _expanded:
        try:
            substitutions = _all_substitution_payloads(command)
        except RecursionError:
            substitutions = None
        if substitutions is None:
            return True, "Command substitutions are nested too deeply to scan"
        for payload in substitutions:
            is_dangerous, reason = check_command(payload, _depth + 1, _expanded=True)
            if is_dangerous:
                return True, reason

    return False, ""


def _heredoc_body_caused_block(command: str) -> bool:
    """Whether a data heredoc body, and nothing else, made *command* blocked.

    Detection only: it runs after :func:`check_command` has decided, and
    changes what the block says, never what is blocked (ADR-9019, rules 1 and
    3). True only when the command without its heredoc bodies is allowed, no
    body a shell executes is dangerous (``bash <<EOF`` keeps its plain reason,
    #762), and no command substitution in a body is dangerous.
    """
    if check_command(_without_heredoc_bodies(command))[0]:
        return False
    if any(check_command(p, 1)[0] for p in _heredoc_payloads(command)):
        return False
    try:
        substitutions = _all_substitution_payloads(command)
    except RecursionError:
        return False
    if substitutions is None:
        return False
    return not any(check_command(p, 1, _expanded=True)[0] for p in substitutions)


# Key ``_parse_input`` stores a bare patch-string payload under. Prefixed so it
# cannot collide with a real tool argument name (#1042). ``_parse_input`` also
# strips it from every dict payload, so a tool call cannot set it itself to
# steer ``main()`` past the checks its real tool name would get.
_RAW_PATCH_KEY = "_raw_patch"


def _raw_patch_input(raw: object) -> dict:
    """Wrap a bare patch-text payload so its targets can be checked.

    Returns ``{_RAW_PATCH_KEY: raw}`` when *raw* is a string naming at least one
    ``*** Add/Update/Delete File:`` target, else an empty dict -- the previous
    fallback for any payload that is not a dict.
    """
    if isinstance(raw, str) and _APPLY_PATCH_TARGET_RE.search(raw):
        return {_RAW_PATCH_KEY: raw}
    return {}


def _parse_input(input_data: dict) -> tuple[str, str, dict]:
    """
    Parse tool name, command, and tool_input from hook input.

    Handles three input formats:
    - Claude/Gemini: {"tool_name": "Bash", "tool_input": {"command": "..."}}
    - Copilot CLI:   {"toolName": "bash", "toolArgs": "{\"command\":\"...\"}"}
                     File edits use "create"/"edit" with a "path" key (vendor
                     SDK docs, not a live probe -- #1037); its content key is
                     not confirmed, so this is left unmapped here and
                     ``main()``/``check_env_persistence_in_file_edit`` scan
                     every string value instead of a guessed key name.
    - Antigravity:   {"toolCall": {"name": "run_command",
                      "args": {"CommandLine": "..."}}}

    Copilot's file-edit tool is ``apply_patch``, and its ``toolArgs`` is the
    bare patch text, not JSON. Copilot also runs the Claude-format hooks in
    ``.claude/settings.json`` with ``tool_name: "Edit"`` and that same patch
    text as ``tool_input``. Both were observed from a live ``-p`` session
    (#1042). A patch-shaped string is returned as ``{_RAW_PATCH_KEY: text}``
    so ``main()`` checks its targets instead of seeing an empty dict.

    Returns:
        (tool_name, command, tool_input) tuple where tool_input is the full
        parameter dict (used for file-edit operations). For Antigravity the
        PascalCase args are normalized to the canonical command/file_path/content
        keys the downstream checks expect. ``_resolve_file_path`` reads
        Copilot's "path" key directly, so it needs no normalizing here.
    """
    # Antigravity CLI (agy) format: a nested toolCall with PascalCase args
    # (protojson camelCase envelope). run_command -> args.CommandLine;
    # write_to_file -> args.TargetFile / args.CodeContent. agy 1.4.3 writes with
    # write_file -> args.Path / args.Content and edits in place with
    # edit_file -> args.Path / args.Target / args.Replacement, both observed
    # from a live session (#1006).
    if "toolCall" in input_data:
        tool_call = input_data.get("toolCall") or {}
        tool_name = tool_call.get("name", "")
        args = tool_call.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        tool_input = {
            **args,
            "command": args.get("CommandLine", "") or "",
            "file_path": args.get("TargetFile", "") or args.get("Path", "") or "",
            "content": args.get("CodeContent", "") or args.get("Content", "") or "",
            "new_string": args.get("Replacement", "") or "",
        }
        tool_input.pop(_RAW_PATCH_KEY, None)
        return tool_name, tool_input["command"], tool_input

    # Copilot CLI format uses camelCase keys
    if "toolName" in input_data:
        tool_name = input_data.get("toolName", "")
        tool_args_raw = input_data.get("toolArgs", "{}")
        try:
            # No ``: dict`` annotation here — the Antigravity branch above already
            # binds ``tool_input``, so annotating in this branch reads as a
            # redefinition to mypy. Annotating at function scope instead would
            # narrow the Claude/Gemini branch's ``isinstance`` guard to dead code.
            tool_input = (
                json.loads(tool_args_raw) if isinstance(tool_args_raw, str) else tool_args_raw
            )
            if isinstance(tool_input, dict):
                tool_input.pop(_RAW_PATCH_KEY, None)
        except json.JSONDecodeError:
            tool_input = _raw_patch_input(tool_args_raw)
        return tool_name, tool_input.get("command", ""), tool_input

    # Claude/Gemini format uses snake_case keys
    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})
    if isinstance(tool_input, dict):
        tool_input.pop(_RAW_PATCH_KEY, None)
    else:
        tool_input = _raw_patch_input(tool_input)
    return tool_name, tool_input.get("command", ""), tool_input


def _hook_format(input_data: dict) -> str:
    """Identify which CLI's hook format the input uses.

    Returns one of:
    - "agy": Antigravity CLI (nested ``toolCall``)
    - "copilot": Copilot CLI (``toolName``/``toolArgs``)
    - "default": Claude/Gemini/Codex (``tool_name``/``tool_input``)
    """
    if "toolCall" in input_data:
        return "agy"
    if "toolName" in input_data:
        return "copilot"
    return "default"


LOG_FILE = Path(__file__).parent / "hook-debug.jsonl"


def _log(entry: dict) -> None:
    """Append a JSON log entry. Only active when HOOK_BLOCKCOMMAND_DEBUG=1 is set."""
    if not os.environ.get("HOOK_BLOCKCOMMAND_DEBUG"):
        return
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass  # Never fail due to logging


# Claude: Bash · Codex/Copilot: bash · Antigravity: run_command
#
# ``run_shell_command`` (and ``write_file``/``replace`` below) are Gemini CLI's
# tool names. This project no longer ships a Gemini integration, but the names
# are kept on purpose: a downstream project with enterprise Gemini access can
# still point that CLI at this hook, and matching an extra name costs nothing
# while failing to match one would silently remove protection.
#
# All tool-name sets below are lower-case; ``main()`` compares against
# ``tool_name.lower()`` so a CLI that capitalizes its tool name differently
# (or inconsistently) still matches (#1037, decision a).
_BASH_TOOL_NAMES = frozenset({"bash", "run_shell_command", "run_command"})

# File-edit tool names across all supported AI CLIs
# Claude/Codex: Edit, Write, MultiEdit
# Gemini: write_file, replace
# Antigravity (agy): write_to_file (older releases), write_file and edit_file (#1006)
# Copilot CLI: create, edit (vendor SDK docs, not a live probe -- #1037). Its
# content key is not confirmed, so ``main()`` additionally scans every string
# value for these two rather than trusting a guessed key name.
# Codex: apply_patch. Handled on its own path -- see the parser above -- because
# its payload is command-shaped rather than file_path/content.
# Copilot CLI 1.0.104 in -p mode also edits through apply_patch, with the bare
# patch text as its payload (live probe, #1042); _parse_input wraps that under
# _RAW_PATCH_KEY. create/edit stay listed in case another mode still uses them.
_APPLY_PATCH_TOOL_NAME = "apply_patch"

_FILE_EDIT_TOOL_NAMES = frozenset(
    {"edit", "write", "multiedit", "write_file", "replace", "write_to_file", "edit_file", "create"}
)

# Copilot tool names whose content key is not confirmed (#1037): main() scans
# every string value in tool_input for these rather than a guessed key name.
# Gated on the Copilot format too -- "edit" alone would otherwise also match
# Claude's lower-cased "Edit", whose content lives specifically in new_string
# and whose old_string must NOT be scanned (removing the var is safe).
_COPILOT_SCAN_ALL_VALUES_TOOLS = frozenset({"create", "edit"})


def _block_response(fmt: str, reason: str, command: str) -> int:
    """Emit a block response in the format the calling CLI expects.

    - Antigravity ("agy"): print ``{"decision": "deny"}`` to stdout, exit 0.
      Confirmed by probe to hard-block even under
      ``--dangerously-skip-permissions``.
    - Copilot ("copilot"): print ``{"permissionDecision": "deny"}`` to stdout,
      exit 0.
    - Claude/Gemini/Codex ("default"): exit code 2 + stderr message.
    """
    manual = f"Blocked: {reason}. If intentional, ask the user to run it manually."

    if fmt == "agy":
        # Antigravity: deny via stdout JSON {"decision": "deny"}; exit 0.
        print(json.dumps({"decision": "deny", "reason": manual}))
        return 0

    if fmt == "copilot":
        # Copilot CLI: deny via JSON output to stdout
        print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": manual}))
        return 0

    # Claude/Gemini/Codex: block via exit code 2 + stderr message
    print(
        f"BLOCKED: Operation contains dangerous pattern.\n"
        f"Reason: {reason}\n"
        f"Operation: {command}\n"
        f"\n"
        f"If this is intentional, ask the user to run it manually.",
        file=sys.stderr,
    )
    return 2  # Exit 2 = Block and show stderr to Claude/Gemini/Codex


def main() -> int:
    """Main entry point."""
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError as e:
        # Deny rather than return 1: no agent treats 1 as a block, so returning
        # it here would let the operation through on unparsable input.
        return _fail_closed(f"hook could not parse its input ({e})")

    tool_name, command, tool_input = _parse_input(input_data)
    fmt = _hook_format(input_data)
    global _PAYLOAD_CWD
    payload_cwd = input_data.get("cwd") if isinstance(input_data, dict) else None
    _PAYLOAD_CWD = payload_cwd if isinstance(payload_cwd, str) and payload_cwd else None
    # Case-insensitive throughout (#1037, decision a): a CLI's own
    # capitalization of a tool name is not part of its contract.
    tool_lower = tool_name.lower()

    _log(
        {
            "raw_input": input_data,
            "tool_name": tool_name,
            "command": command,
            "format": fmt,
        }
    )

    # --- Bash / shell command path ---
    if tool_lower in _BASH_TOOL_NAMES:
        if not command:
            return 0
        is_dangerous, reason = check_command(command)
        if is_dangerous:
            return _block_response(fmt, redirect_reason(command, reason), command)
        return 0

    # --- Bare patch-text path (Copilot apply_patch, either hook format) ---
    #
    # Only the env-persistence check runs: the payload is file content, not a
    # shell command, so scanning it with check_command would block a patch that
    # merely mentions a dangerous command in a doc (#1042). A clean patch falls
    # through rather than returning, so the checks below still see the call.
    raw_patch = tool_input.get(_RAW_PATCH_KEY)
    if isinstance(raw_patch, str):
        is_dangerous, reason = check_env_persistence_in_apply_patch(raw_patch)
        if is_dangerous:
            return _block_response(fmt, reason, f"{tool_name} {raw_patch[:60]}")

    # --- Codex apply_patch path ---
    #
    # Checked as *both* a command and a file edit: the envelope is a shell
    # command (so the dangerous-flag scanning applies to it) and the patch body
    # writes files (so the env-persistence check must see its targets). A call
    # with no `command` falls through instead of returning, so a path + content
    # payload under this name still reaches the shape-based fallback (#1048).
    if tool_lower == _APPLY_PATCH_TOOL_NAME and command:
        is_dangerous, reason = check_command(command)
        if is_dangerous:
            return _block_response(fmt, reason, command)
        is_dangerous, reason = check_env_persistence_in_apply_patch(command)
        if is_dangerous:
            return _block_response(fmt, reason, f"{tool_name} {command[:60]}")
        return 0

    # --- File-edit tool path (Edit/Write/MultiEdit/write_file/replace/create) ---
    if tool_lower in _FILE_EDIT_TOOL_NAMES:
        # Copilot's create/edit content key is not confirmed (#1037): scan
        # every string value rather than trust a guessed key name. Gated on
        # the Copilot format, not just the tool name, so Claude's "Edit"
        # (which lower-cases to the same "edit") keeps its precise,
        # key-based check instead.
        scan_all_values = fmt == "copilot" and tool_lower in _COPILOT_SCAN_ALL_VALUES_TOOLS
        is_dangerous, reason = check_env_persistence_in_file_edit(
            tool_name, tool_input, scan_all_values=scan_all_values
        )
        if is_dangerous:
            file_path = _resolve_file_path(tool_input)
            return _block_response(fmt, reason, f"{tool_name} {file_path}")
        return 0

    # --- Shape-based fallback for a tool name this hook doesn't recognise ---
    #
    # Fails closed on shape rather than falling through to allow (#1037): a
    # new or renamed edit tool, or one this hook has never seen (Copilot's
    # vendor docs are not a live probe), still gets checked when its
    # tool_input carries both a path key and a content key -- the shape of a
    # write. A read-only tool (Read, Grep, Glob, a `view` tool) carries a
    # path but no content key, so it does not match and is still allowed.
    if isinstance(tool_input, dict) and _looks_like_file_edit(tool_input):
        is_dangerous, reason = check_env_persistence_in_file_edit(tool_name, tool_input)
        if is_dangerous:
            file_path = _resolve_file_path(tool_input)
            return _block_response(fmt, reason, f"{tool_name} {file_path}")
        return 0

    return 0


def run() -> int:
    """Invoke :func:`main`, denying rather than propagating any internal error.

    Without this guard an unexpected exception produces no deny payload at all,
    which the stdout-contract CLIs (Antigravity, Copilot) read as "allow".
    """
    try:
        return main()
    # Broad by design: a hook that cannot evaluate a command must deny.
    except Exception as exc:
        return _fail_closed(f"hook raised {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(run())

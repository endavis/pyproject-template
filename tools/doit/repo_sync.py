"""Compare the repository's live settings with ``.github/repo-settings.toml`` (#1487).

Read-only: every call is a ``GET`` or a list. A value the file names is ``same``,
``different`` or ``unknown``. ``unknown`` means GitHub did not return it: the key is
absent from a reply, or a side endpoint answered HTTP 403 or 404. Unknown is not a
difference. Only a key the file names is compared; extra live keys are ignored.

Nothing here imports a ``task_*`` name: ``discover_tasks()`` collects those as tasks.
"""

import json
import subprocess  # nosec B404  # subprocess is required for doit tasks
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from doit.tools import title_with_actions
from rich.console import Console
from rich.panel import Panel

from tools.doit.base import verbatim
from tools.doit.github import (
    DEFAULT_LABELS_FILE,
    _fetch_actions_policies,
    _fetch_actions_policy,
    _fetch_github_labels,
    _load_labels_file,
    _policy_matches,
    _run_gh_with_retry,
    desired_actions_policy,
)
from tools.doit.repo_settings_file import DEFAULT_SETTINGS_FILE, RepoSettings, load_repo_settings

_REPO = "repos/{owner}/{repo}"
SAME = "same"
DIFFERENT = "different"
UNKNOWN = "unknown"


class GhError(Exception):
    """A GitHub call failed in a way that is neither a value nor an unknown."""


@dataclass(frozen=True)
class Finding:
    """One compared value: where it is, its state, and the two values."""

    path: str
    state: str
    wanted: Any = None
    live: Any = None


def _refused(stderr: str) -> bool:
    return "HTTP 403" in stderr or "HTTP 404" in stderr


def _get(endpoint: str, *, required: bool = False) -> Any:  # noqa: ANN401  # a JSON value from GitHub
    """``GET`` *endpoint* and return its JSON, or ``None`` for an HTTP 403 or 404.

    Raises:
        GhError: Any other failure, or a 403 or 404 when *required* is set.
    """
    result = _run_gh_with_retry(["gh", "api", endpoint], check=False)
    if result.returncode == 0:
        try:
            return json.loads(result.stdout or "null")
        except json.JSONDecodeError as exc:
            raise GhError(f"GET {endpoint}: the reply is not JSON: {exc}") from exc
    stderr = (result.stderr or "").strip()
    if _refused(stderr) and not required:
        return None
    raise GhError(f"GET {endpoint} failed: {stderr}")


def _scalar_list(items: list[Any]) -> bool:
    return all(not isinstance(i, (dict, list)) for i in items)


def _compare_rules(wanted: list[Any], live: list[Any], path: str) -> list[Finding]:
    """Compare rule lists by ``type``: a missing or additional type is a difference."""
    findings: list[Finding] = []
    live_by_type = {r.get("type"): r for r in live if isinstance(r, dict)}
    wanted_types = [r.get("type") for r in wanted if isinstance(r, dict)]
    for rule in wanted:
        rtype = rule.get("type") if isinstance(rule, dict) else None
        sub = f"{path}[{rtype}]"
        if rtype not in live_by_type:
            findings.append(Finding(sub, DIFFERENT, rtype, None))
        else:
            findings.extend(compare(rule, live_by_type[rtype], sub))
    for rtype in live_by_type:
        if rtype not in wanted_types:
            findings.append(Finding(f"{path}[{rtype}]", DIFFERENT, None, rtype))
    return findings


def compare(wanted: Any, live: Any, path: str) -> list[Finding]:  # noqa: ANN401  # a JSON value from GitHub
    """Compare *wanted* with *live* and return one finding per value.

    Only keys in *wanted* count. An absent live key is ``unknown``. Lists match
    regardless of order, each wanted item to one distinct live item. A live item that is
    left over is a difference: an additional bypass actor changes what a ruleset allows.
    """
    if isinstance(wanted, dict):
        if not isinstance(live, dict):
            return [Finding(path, UNKNOWN if live is None else DIFFERENT, wanted, live)]
        findings: list[Finding] = []
        for key, value in wanted.items():
            sub = f"{path}.{key}" if path else key
            if key not in live or (live[key] is None and value is not None):
                findings.append(Finding(sub, UNKNOWN, value, None))
            else:
                findings.extend(compare(value, live[key], sub))
        return findings
    if isinstance(wanted, list):
        if not isinstance(live, list):
            return [Finding(path, UNKNOWN if live is None else DIFFERENT, wanted, live)]
        if wanted and all(isinstance(i, dict) and "type" in i for i in wanted):
            return _compare_rules(wanted, live, path)
        if _scalar_list(wanted) and _scalar_list(live):
            state = SAME if sorted(map(str, wanted)) == sorted(map(str, live)) else DIFFERENT
            return [Finding(path, state, wanted, live)]
        remaining = list(live)
        findings = []
        for index, item in enumerate(wanted):
            for candidate in remaining:
                if all(f.state != DIFFERENT for f in compare(item, candidate, path)):
                    remaining.remove(candidate)
                    findings.append(Finding(f"{path}[{index}]", SAME, item, candidate))
                    break
            else:
                findings.append(Finding(f"{path}[{index}]", DIFFERENT, item, None))
        findings.extend(Finding(f"{path}[extra]", DIFFERENT, None, item) for item in remaining)
        return findings
    return [Finding(path, SAME if wanted == live else DIFFERENT, wanted, live)]


def _repository_findings(settings: RepoSettings, repo: dict[str, Any]) -> list[Finding]:
    wanted = dict(settings.repository)
    owner = repo.get("owner")
    if not (isinstance(owner, dict) and owner.get("type") == "Organization"):
        wanted.pop("allow_forking", None)
    return compare(wanted, repo, "repository")


def _security_findings(settings: RepoSettings, repo: dict[str, Any]) -> list[Finding]:
    raw = repo.get("security_and_analysis")
    live: dict[str, Any] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict) and "status" in value:
                live[key] = value["status"]
    return compare(settings.security, live, "security")


def _code_scanning_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.code_scanning:
        return []
    live = _get(f"{_REPO}/code-scanning/default-setup")
    if not isinstance(live, dict):
        return compare(settings.code_scanning, None, "code_scanning")
    return compare(settings.code_scanning, {"default_setup": live.get("state")}, "code_scanning")


def _pages_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.pages:
        return []
    live = _get(f"{_REPO}/pages")
    source = live.get("source") if isinstance(live, dict) else None
    return compare(settings.pages, source, "pages")


def _covers_default_branch(ruleset: dict[str, Any]) -> bool:
    include = (ruleset.get("conditions") or {}).get("ref_name", {}).get("include", [])
    return "~DEFAULT_BRANCH" in include


def _find_live_ruleset(wanted: dict[str, Any], listed: list[Any]) -> dict[str, Any] | None:
    """Find the live ruleset by name, then by target plus ``~DEFAULT_BRANCH``."""
    entries = [r for r in listed if isinstance(r, dict) and "id" in r]
    for entry in entries:
        if entry.get("name") == wanted["name"]:
            full = _get(f"{_REPO}/rulesets/{entry['id']}")
            return full if isinstance(full, dict) else entry
    if not _covers_default_branch(wanted):
        return None
    for entry in entries:
        if entry.get("target") != wanted.get("target"):
            continue
        full = _get(f"{_REPO}/rulesets/{entry['id']}")
        if isinstance(full, dict) and _covers_default_branch(full):
            return full
    return None


def _ruleset_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.rulesets:
        return []
    listed = _get(f"{_REPO}/rulesets?includes_parents=false")
    findings: list[Finding] = []
    for wanted in settings.rulesets:
        path = f"rulesets[{wanted['name']}]"
        if listed is None:
            findings.append(Finding(path, UNKNOWN, wanted["name"], None))
            continue
        live = _find_live_ruleset(wanted, listed if isinstance(listed, list) else [])
        if live is None:
            findings.append(Finding(path, DIFFERENT, wanted["name"], None))
            continue
        compared = {k: v for k, v in wanted.items() if k != "name"}
        findings.extend(compare(compared, live, path))
    return findings


def _label_findings(root: Path, console: Console) -> tuple[list[Finding], list[str]]:
    """Compare ``labels.yml`` with GitHub; also return the labels only GitHub has."""
    path = root / DEFAULT_LABELS_FILE
    if not path.is_file():
        return [], []
    wanted = _load_labels_file(path, console)
    live = _fetch_github_labels(console)
    findings: list[Finding] = []
    for label in wanted:
        name = label["name"]
        current = live.get(name)
        if current is None:
            findings.append(Finding(f"labels[{name}]", DIFFERENT, label, None))
            continue
        findings.extend(
            compare(
                {"color": label["color"], "description": label["description"]},
                {
                    "color": str(current.get("color", "")).lower(),
                    "description": current.get("description", ""),
                },
                f"labels[{name}]",
            )
        )
    known = {label["name"] for label in wanted}
    return findings, sorted(n for n in live if n not in known)


def _actions_policy_findings(root: Path) -> list[Finding]:
    desired = desired_actions_policy(root)
    if desired is None:
        return []
    path = "actions_policy"
    try:
        policies = _fetch_actions_policies()
        match = next((p for p in policies if p.get("name") == desired["name"]), None)
        if match is None:
            return [Finding(path, DIFFERENT, desired["name"], None)]
        current = _fetch_actions_policy(int(match["id"]))
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        if _refused(stderr):
            return [Finding(path, UNKNOWN, desired["name"], None)]
        raise GhError(f"GET actions policies failed: {stderr}") from exc
    return [
        Finding(path, SAME if _policy_matches(current, desired) else DIFFERENT, desired["name"])
    ]


def check_repo_settings(settings: RepoSettings, *, root: Path, console: Console) -> int:
    """Compare *settings* with the live repository and return the exit code.

    Returns 0 when nothing is ``different`` (unknown values are counted and printed),
    1 on a difference or when a call fails. Makes no write call.
    """
    findings: list[Finding] = []
    extra_labels: list[str] = []
    try:
        repo = _get(_REPO, required=True)
        if not isinstance(repo, dict):
            raise GhError(f"GET {_REPO}: the reply is not an object")
        findings += _repository_findings(settings, repo)
        findings += _security_findings(settings, repo)
        findings += _code_scanning_findings(settings)
        findings += _pages_findings(settings)
        findings += _ruleset_findings(settings)
        label_findings, extra_labels = _label_findings(root, console)
        findings += label_findings
        findings += _actions_policy_findings(root)
    except GhError as exc:
        console.print(verbatim(str(exc), "red"))
        return 1

    for finding in findings:
        if finding.state == SAME:
            continue
        color = "red" if finding.state == DIFFERENT else "yellow"
        console.print(
            verbatim(
                f"{finding.state}: {finding.path}: file {finding.wanted!r}, live {finding.live!r}",
                color,
            )
        )
    if extra_labels:
        console.print(verbatim(f"labels only on GitHub: {', '.join(extra_labels)}", "cyan"))
    counts = {s: sum(1 for f in findings if f.state == s) for s in (SAME, DIFFERENT, UNKNOWN)}
    console.print(
        verbatim(
            f"{counts[SAME]} same, {counts[DIFFERENT]} different, {counts[UNKNOWN]} unknown",
            "bold",
        )
    )
    return 1 if counts[DIFFERENT] else 0


def task_repo_settings_check() -> dict[str, Any]:
    """Compare the live repository with ``.github/repo-settings.toml``. Changes nothing.

    Exit 0 when no value differs (values GitHub does not return are counted as unknown),
    1 when a value differs, the file is missing or invalid, or a call fails.

    Examples:
        doit repo_settings_check
        doit repo_settings_check --file=custom/repo-settings.toml
    """

    def check_action(file: str = DEFAULT_SETTINGS_FILE) -> None:
        console = Console()
        console.print()
        console.print(
            Panel.fit("[bold cyan]Repository Settings Check[/bold cyan]", border_style="cyan")
        )
        console.print()
        try:
            settings = load_repo_settings(Path(file))
        except ValueError as exc:
            console.print(verbatim(str(exc), "red"))
            sys.exit(1)
        code = check_repo_settings(settings, root=Path(), console=console)
        if code:
            sys.exit(code)

    return {
        "actions": [check_action],
        "params": [
            {
                "name": "file",
                "long": "file",
                "type": str,
                "default": DEFAULT_SETTINGS_FILE,
                "help": f"Path to the settings file (default: {DEFAULT_SETTINGS_FILE})",
            },
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }

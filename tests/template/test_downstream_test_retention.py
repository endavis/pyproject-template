"""Guards that a spawned project keeps the tests for the code it actually runs.

Three code paths turn the template into a real project, and all three used to
delete ``tests/template/`` wholesale:

- ``configure.py`` (the "Use this template" route)
- ``setup_repo.py`` (the ``bootstrap.py`` new-project wizard)
- ``cleanup --setup`` (an existing project adopting the template)

Only the third consulted ``TEMPLATE_OWNED_TEST_FILES``. The other two also removed
the suites covering ``tools/doit/`` and ``tools/hooks/`` — code that ships to the
spawned project and that the coverage gate in ``pyproject.toml`` measures. The
result was a generated project that failed its own first CI run at 33.98% against
a ``fail_under`` of 54 (#731).

These tests pin the shed set to one list and assert that the shipped tooling keeps
test coverage on the far side of it.

They also guard the opposite direction (#691). A test kept downstream must not
depend on something configuration deletes, or the spawned project inherits a test
that cannot pass. ADR-9017 states the membership rule both directions share: a
test is template-owned when its target does not survive configuration.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tools.pyproject_template.cleanup import (
    ALL_TEMPLATE_DIRS,
    ALL_TEMPLATE_FILES,
    SETUP_FILES,
    CleanupMode,
    get_files_to_delete,
)
from tools.pyproject_template.utils import (
    TEMPLATE_OWNED_TEST_FILES,
    remove_template_owned_tests,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_TESTS = REPO_ROOT / "tests" / "template"

# Tooling directories that ship to and run in the spawned project. Unlike
# tools/pyproject_template/, this code is not shed by any cleanup mode, so
# deleting its tests leaves the project running untested code — and short of
# the coverage gate it also inherits.
SHIPPED_TOOLING = ("tools/doit", "tools/hooks")

# The two wizard entry points that turn a clone into a real project. Both must
# shed through the shared helper rather than naming the directory themselves.
WIZARDS = (
    REPO_ROOT / "tools" / "pyproject_template" / "configure.py",
    REPO_ROOT / "tools" / "pyproject_template" / "setup_repo.py",
)


def _template_test_filenames() -> list[str]:
    """Every ``test_*.py`` filename currently in ``tests/template/``."""
    return sorted(p.name for p in TEMPLATE_TESTS.glob("test_*.py"))


def _populate(root: Path) -> Path:
    """Build a throwaway ``tests/template/`` mirroring the real filenames."""
    tests_dir = root / "tests" / "template"
    tests_dir.mkdir(parents=True)
    (tests_dir / "__init__.py").write_text("", encoding="utf-8")
    for name in _template_test_filenames():
        (tests_dir / name).write_text("# stub\n", encoding="utf-8")
    return tests_dir


def _uncovered_shipped_tooling(surviving: set[str]) -> list[str]:
    """Return the shipped tooling dirs no *surviving* test file references.

    Reads the real test bodies, so it reflects what the suite actually covers
    rather than a filename convention.
    """
    bodies = [(TEMPLATE_TESTS / name).read_text(encoding="utf-8") for name in sorted(surviving)]
    uncovered = []
    for shipped in SHIPPED_TOOLING:
        dotted = shipped.replace("/", ".")
        if not any(shipped in body or dotted in body for body in bodies):
            uncovered.append(shipped)
    return uncovered


def _path_literals(script: Path) -> set[str]:
    """Return every string passed to a ``Path(...)`` call in *script*."""
    tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
    literals: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Path"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            literals.add(node.args[0].value)
    return literals


def test_wizards_shed_through_the_shared_helper() -> None:
    """Neither wizard may name ``tests/template/`` and remove it wholesale again.

    The parity test below checks the helper. This checks that the wizards still
    *use* it — the pre-#731 defect was two hand-rolled ``shutil.rmtree`` calls
    sitting next to a list neither consulted.
    """
    for wizard in WIZARDS:
        source = wizard.read_text(encoding="utf-8")
        # setup_repo.py sheds through run_configure (#1405); configure.py holds the
        # call to the helper.
        configure = wizard.name == "configure.py"
        required = "remove_template_owned_tests(" if configure else "run_configure("
        assert required in source, (
            f"{wizard.name} must shed template tests via remove_template_owned_tests() "
            "(setup_repo.py: through run_configure)"
        )
        offenders = {literal for literal in _path_literals(wizard) if "tests/template" in literal}
        assert not offenders, (
            f"{wizard.name} names {offenders} directly. Shedding belongs in "
            "remove_template_owned_tests() so all paths stay in agreement (#731)."
        )


def test_wizard_and_cleanup_shed_the_same_tests(tmp_path: Path) -> None:
    """configure.py/setup_repo.py must shed exactly what ``cleanup --setup`` sheds.

    ADR-9017 calls ``TEMPLATE_OWNED_TEST_FILES`` the single authoritative list.
    This asserts that claim behaviourally rather than trusting the constant.
    """
    _populate(tmp_path)

    # Must be collected before the shed runs — get_files_to_delete only reports
    # files that still exist.
    cleanup_sheds = {
        path.relative_to(tmp_path).as_posix()
        for path in get_files_to_delete(CleanupMode.SETUP_ONLY, tmp_path)
        if path.as_posix().find("tests/template/") != -1
    }
    wizard_sheds = {
        path.relative_to(tmp_path).as_posix() for path in remove_template_owned_tests(tmp_path)
    }

    assert wizard_sheds == cleanup_sheds, (
        "The wizard and cleanup paths disagree about what is template-owned. "
        "Both must derive from TEMPLATE_OWNED_TEST_FILES (ADR-9017)."
    )


def test_shipped_tooling_keeps_its_tests(tmp_path: Path) -> None:
    """After shedding, surviving tests must still cover tools/doit/ and tools/hooks/."""
    _populate(tmp_path)
    shed = {path.name for path in remove_template_owned_tests(tmp_path)}
    surviving = {name for name in _template_test_filenames() if name not in shed}

    uncovered = _uncovered_shipped_tooling(surviving)
    assert not uncovered, (
        f"No surviving test covers {uncovered}. That code ships to the spawned "
        "project and is measured by the coverage gate in pyproject.toml; shedding "
        "its tests puts the generated project below fail_under on its first CI run."
    )


def test_retention_check_detects_the_regression() -> None:
    """The check above must fail when the tooling tests are gone.

    Without this, ``test_shipped_tooling_keeps_its_tests`` could pass because the
    scanner finds nothing to complain about rather than because coverage survives.
    Feeding it the pre-#731 shape — everything removed — must flag both dirs.
    """
    assert _uncovered_shipped_tooling(set()) == list(SHIPPED_TOOLING)


def test_template_only_tests_are_shed(tmp_path: Path) -> None:
    """Tests whose target does not survive configuration must still be removed."""
    _populate(tmp_path)
    shed = {path.name for path in remove_template_owned_tests(tmp_path)}

    for name in ("test_configure_paths.py", "test_readme_split.py", "test_cleanup.py"):
        assert name in shed, f"{name} targets a template-only artifact and must be shed"


def test_package_dir_survives_when_tests_remain(tmp_path: Path) -> None:
    """``tests/template/`` stays when downstream-owned tests are left in it."""
    tests_dir = _populate(tmp_path)
    remove_template_owned_tests(tmp_path)

    assert tests_dir.is_dir(), "tests/template/ must survive — it still holds tooling tests"
    assert (tests_dir / "test_doit_quality.py").is_file()


def test_package_dir_removed_once_empty(tmp_path: Path) -> None:
    """``tests/template/`` is dropped when shedding leaves nothing behind."""
    tests_dir = tmp_path / "tests" / "template"
    tests_dir.mkdir(parents=True)
    (tests_dir / "__init__.py").write_text("", encoding="utf-8")
    for rel in TEMPLATE_OWNED_TEST_FILES:
        (tmp_path / rel).write_text("# stub\n", encoding="utf-8")

    remove_template_owned_tests(tmp_path)

    assert not tests_dir.exists(), "an emptied tests/template/ should not be left behind"
    assert (tmp_path / "tests").is_dir(), "the parent tests/ directory must remain"


def test_shed_is_a_noop_when_already_clean(tmp_path: Path) -> None:
    """Running against a project with no tests/template/ must not raise."""
    (tmp_path / "tests").mkdir()

    assert remove_template_owned_tests(tmp_path) == []
    assert (tmp_path / "tests").is_dir()


# ---------------------------------------------------------------------------
# The other direction (#691): a kept test must not depend on something that
# configuration deletes.
# ---------------------------------------------------------------------------

# Paths that do not survive configuration, derived from cleanup's own lists so
# the two definitions cannot drift apart.
SHED_FILES = frozenset(SETUP_FILES) | frozenset(ALL_TEMPLATE_FILES)
SHED_DIRS = tuple(ALL_TEMPLATE_DIRS)

# Kept tests that legitimately reference a shed path because they *guard* the
# read at runtime. Add here — with a reason — rather than deleting the check.
GUARDED_READS: dict[str, str] = {}


def _repo_root_reads(source: str) -> set[str]:
    """Return relative paths built from ``REPO_ROOT / "a" / "b"`` chains.

    Anchored to the repo root deliberately. References inside ``tmp_path``
    fixtures are how several tests assert the *absent* case (``task_code_lint``
    includes ``bootstrap.py`` iff it exists), and docstrings cite shed files by
    name; neither is a real dependency, and a plain substring scan flags six
    such false positives.
    """
    reads: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Div):
            continue
        parts: list[str] = []
        cursor: ast.expr = node
        while isinstance(cursor, ast.BinOp) and isinstance(cursor.op, ast.Div):
            if isinstance(cursor.right, ast.Constant) and isinstance(cursor.right.value, str):
                parts.insert(0, cursor.right.value)
            cursor = cursor.left
        if isinstance(cursor, ast.Name) and cursor.id in {"REPO_ROOT", "PROJECT_ROOT"} and parts:
            reads.add("/".join(parts))
    return reads


def _shed_paths_read_by(test_file: Path) -> list[str]:
    """Return the shed paths *test_file* reads from the repo root."""
    reads = _repo_root_reads(test_file.read_text(encoding="utf-8"))
    return sorted(rel for rel in reads if rel in SHED_FILES or rel.startswith(SHED_DIRS))


def _kept_test_files() -> list[str]:
    """Filenames of the tests a spawned project keeps."""
    owned = {rel.split("/")[-1] for rel in TEMPLATE_OWNED_TEST_FILES}
    return [name for name in _template_test_filenames() if name not in owned]


def test_kept_tests_do_not_depend_on_shed_paths() -> None:
    """A test kept downstream must not read something configuration deletes.

    This is how ``test_readme_split.py`` and ``test_configure_paths.py`` came to
    be misfiled: both read artefacts that configuration consumes, and nothing
    noticed. The existing classification guard cannot catch them — it keys on
    ``tools.pyproject_template`` imports, which neither file has.
    """
    offenders = {}
    for name in _kept_test_files():
        if name in GUARDED_READS:
            continue
        shed_reads = _shed_paths_read_by(TEMPLATE_TESTS / name)
        if shed_reads:
            offenders[name] = shed_reads

    assert not offenders, (
        f"These tests ship downstream but read paths configuration deletes: {offenders}. "
        "Either add the file to TEMPLATE_OWNED_TEST_FILES, or guard the read and record "
        "it in GUARDED_READS with a reason (ADR-9017)."
    )


def test_shed_path_scanner_detects_template_only_tests() -> None:
    """The scanner must flag the two files that proved it was needed.

    Without this, the check above could pass because the scanner finds nothing
    anywhere rather than because the kept set is clean.
    """
    for name in ("test_configure_paths.py", "test_readme_split.py"):
        assert _shed_paths_read_by(TEMPLATE_TESTS / name), (
            f"{name} reads a path configuration consumes; the scanner must see it"
        )


def test_guarded_reads_allowlist_stays_honest() -> None:
    """Every allowlist entry must name a kept file that really reads a shed path.

    Stops the allowlist from accumulating entries that silence nothing, and from
    outliving the files it excuses.
    """
    kept = set(_kept_test_files())
    for name, reason in GUARDED_READS.items():
        assert name in kept, f"GUARDED_READS names {name}, which is not a kept test"
        assert _shed_paths_read_by(TEMPLATE_TESTS / name), (
            f"GUARDED_READS excuses {name}, but it no longer reads any shed path — drop the entry"
        )
        assert reason.strip(), f"GUARDED_READS[{name}] needs a reason"

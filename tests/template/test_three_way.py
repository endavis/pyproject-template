"""Tests for the three-way comparison in ``three_way`` and ``check --three-way`` (#1488)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest
from skill_doc import section, skill_text

from tools.pyproject_template import check_template_updates as ctu
from tools.pyproject_template import cleanup as cleanup_module
from tools.pyproject_template import manage
from tools.pyproject_template import three_way as tw
from tools.pyproject_template.cleanup import CleanupMode, cleanup_template_files
from tools.pyproject_template.configure import configure_files
from tools.pyproject_template.settings import write_configured_values
from tools.pyproject_template.three_way import Group
from tools.pyproject_template.utils import find_extracted_template, remove_template_owned_tests

OLD_SHA = "a" * 40
NEW_SHA = "b" * 40


def _write(root: Path, rel: str, content: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


class Trees:
    """A project and the old and new template trees under one scratch directory."""

    def __init__(self, base: Path) -> None:
        self.project = base / "project"
        self.old = base / "old"
        self.new = base / "new"
        for root in (self.project, self.old, self.new):
            root.mkdir()

    def classify(
        self, *, package: str | None = None, excludes: list[str] | None = None
    ) -> tw.ThreeWayResult:
        return tw.classify(
            self.project, self.old, self.new, package=package, excludes=excludes or []
        )


@pytest.fixture
def trees(tmp_path: Path) -> Trees:
    return Trees(tmp_path)


def _paths(result: tw.ThreeWayResult, group: Group) -> list[str]:
    return [item.path.as_posix() for item in result.files(group)]


class TestClassification:
    """One scratch project per row of the classification table."""

    def test_project_equal_to_new_is_silent(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "one\n")
        _write(trees.new, "f.txt", "two\n")
        _write(trees.project, "f.txt", "two\n")
        assert trees.classify().is_empty()

    def test_unchanged_in_template_and_edited_in_project(self, trees: Trees) -> None:
        for root in (trees.old, trees.new):
            _write(root, "f.txt", "same\n")
        _write(trees.project, "f.txt", "mine\n")
        assert _paths(trees.classify(), Group.PROJECT_ONLY) == ["f.txt"]

    def test_unchanged_in_template_and_missing_in_project(self, trees: Trees) -> None:
        for root in (trees.old, trees.new):
            _write(root, "f.txt", "same\n")
        assert _paths(trees.classify(), Group.PROJECT_ONLY) == ["f.txt"]

    def test_changed_in_template_only(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "one\n")
        _write(trees.new, "f.txt", "two\n")
        _write(trees.project, "f.txt", "one\n")
        assert _paths(trees.classify(), Group.TEMPLATE_ONLY) == ["f.txt"]

    def test_changed_in_both(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "one\n")
        _write(trees.new, "f.txt", "two\n")
        _write(trees.project, "f.txt", "three\n")
        assert _paths(trees.classify(), Group.BOTH) == ["f.txt"]

    def test_deleted_in_the_project_is_changed_in_both(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "one\n")
        _write(trees.new, "f.txt", "two\n")
        (item,) = trees.classify().files(Group.BOTH)
        assert item.detail == "deleted in the project"

    def test_added_in_the_template(self, trees: Trees) -> None:
        _write(trees.new, "new.txt", "fresh\n")
        assert _paths(trees.classify(), Group.ADDED) == ["new.txt"]

    def test_added_in_both_with_different_content(self, trees: Trees) -> None:
        _write(trees.new, "new.txt", "fresh\n")
        _write(trees.project, "new.txt", "other\n")
        (item,) = trees.classify().files(Group.BOTH)
        assert item.detail == "added in both"

    def test_removed_and_same_as_the_old_version(self, trees: Trees) -> None:
        _write(trees.old, "gone.txt", "bye\n")
        _write(trees.project, "gone.txt", "bye\n")
        (item,) = trees.classify().files(Group.REMOVED)
        assert item.path.as_posix() == "gone.txt"
        assert item.detail.startswith("same as")

    def test_removed_and_modified_in_the_project(self, trees: Trees) -> None:
        _write(trees.old, "gone.txt", "bye\n")
        _write(trees.project, "gone.txt", "edited\n")
        (item,) = trees.classify().files(Group.REMOVED)
        assert item.detail.startswith("differs from")

    def test_removed_and_absent_from_the_project_is_silent(self, trees: Trees) -> None:
        _write(trees.old, "gone.txt", "bye\n")
        assert trees.classify().is_empty()

    def test_every_group_in_one_report(self, trees: Trees) -> None:
        _write(trees.old, "t.txt", "1\n")
        _write(trees.new, "t.txt", "2\n")
        _write(trees.project, "t.txt", "1\n")
        _write(trees.old, "b.txt", "1\n")
        _write(trees.new, "b.txt", "2\n")
        _write(trees.project, "b.txt", "3\n")
        _write(trees.new, "a.txt", "x\n")
        _write(trees.old, "r.txt", "gone\n")
        _write(trees.project, "r.txt", "gone\n")
        for root in (trees.old, trees.new):
            _write(root, "p.txt", "same\n")
        _write(trees.project, "p.txt", "mine\n")
        result = trees.classify()
        assert {group: _paths(result, group) for group in Group} == {
            Group.TEMPLATE_ONLY: ["t.txt"],
            Group.BOTH: ["b.txt"],
            Group.ADDED: ["a.txt"],
            Group.REMOVED: ["r.txt"],
            Group.PROJECT_ONLY: ["p.txt"],
        }


class TestRenames:
    def test_exact_rename_the_project_has_is_listed_once(self, trees: Trees) -> None:
        body = "line\n" * 10
        _write(trees.old, "old_name.txt", body)
        _write(trees.new, "new_name.txt", body)
        _write(trees.project, "old_name.txt", body)
        result = trees.classify()
        assert _paths(result, Group.REMOVED) == ["old_name.txt"]
        assert result.files(Group.ADDED) == []

    def test_edited_rename_is_matched_locally(self, trees: Trees) -> None:
        old_body = "".join(f"line {i}\n" for i in range(20))
        new_body = old_body.replace("line 3\n", "changed\n")
        _write(trees.old, "old_name.txt", old_body)
        _write(trees.new, "new_name.txt", new_body)
        _write(trees.project, "old_name.txt", old_body)
        result = trees.classify()
        assert _paths(result, Group.REMOVED) == ["old_name.txt"]
        assert result.files(Group.ADDED) == []

    def test_ambiguous_rename_is_not_paired(self, trees: Trees) -> None:
        body = "".join(f"line {i}\n" for i in range(20))
        _write(trees.old, "one.txt", body)
        _write(trees.new, "two.txt", body + "x\n")
        _write(trees.new, "three.txt", body + "y\n")
        _write(trees.project, "one.txt", body)
        result = trees.classify()
        assert _paths(result, Group.REMOVED) == ["one.txt"]
        assert sorted(_paths(result, Group.ADDED)) == ["three.txt", "two.txt"]

    def test_rename_without_the_old_path_in_the_project_lists_the_new_one(
        self, trees: Trees
    ) -> None:
        body = "line\n" * 10
        _write(trees.old, "old_name.txt", body)
        _write(trees.new, "new_name.txt", body)
        result = trees.classify()
        (item,) = result.files(Group.ADDED)
        assert item.path.as_posix() == "new_name.txt"
        assert item.detail == "renamed from old_name.txt"
        assert result.files(Group.REMOVED) == []


class TestExcludesAndOwnership:
    def test_excludes_match_the_upstream_path(self, trees: Trees) -> None:
        _write(trees.new, "docs/x.md", "x\n")
        result = trees.classify(excludes=["docs/*"])
        assert result.is_empty()
        assert result.excluded == [Path("docs/x.md")]

    def test_suite_only_excludes_do_not_hide_a_file_the_project_has(self, trees: Trees) -> None:
        pattern = sorted(tw.SUITE_ONLY_EXCLUDES)[0]
        rel = "tools/pyproject_template/x.py"
        _write(trees.new, rel, "new\n")
        result = trees.classify(excludes=[pattern, "tools/pyproject_template/*"])
        assert result.excluded == [Path(rel)]
        _write(trees.project, rel, "mine\n")
        result = trees.classify(excludes=[pattern])
        assert result.excluded == []
        assert _paths(result, Group.BOTH) == [rel]

    def test_template_owned_tests_are_silent(self, trees: Trees) -> None:
        rel = "tests/template/test_three_way.py"
        _write(trees.new, rel, "new\n")
        assert trees.classify().is_empty()

    def test_a_removed_template_owned_test_the_project_has_is_listed(self, trees: Trees) -> None:
        rel = "tests/template/test_three_way.py"
        _write(trees.old, rel, "old\n")
        _write(trees.project, rel, "old\n")
        assert _paths(trees.classify(), Group.REMOVED) == [rel]

    def test_skipped_paths_are_ignored(self, trees: Trees) -> None:
        _write(trees.new, "uv.lock", "lock\n")
        _write(trees.new, "pkg/__pycache__/x.pyc", "x")
        assert trees.classify().is_empty()

    def test_package_name_maps_to_the_project_package(self, trees: Trees) -> None:
        _write(trees.old, "src/package_name/m.py", "1\n")
        _write(trees.new, "src/package_name/m.py", "2\n")
        _write(trees.project, "src/mypkg/m.py", "1\n")
        result = trees.classify(package="mypkg")
        (item,) = result.files(Group.TEMPLATE_ONLY)
        assert item.path.as_posix() == "src/mypkg/m.py"
        assert item.upstream_path.as_posix() == "src/package_name/m.py"

    def test_excludes_use_the_upstream_name_for_the_package(self, trees: Trees) -> None:
        _write(trees.new, "src/package_name/m.py", "2\n")
        result = trees.classify(package="mypkg", excludes=["src/package_name/*"])
        assert result.excluded == [Path("src/package_name/m.py")]


class TestExcludesThroughPrepareTrees:
    """The real command configures the trees first, which renames ``src/package_name`` (#1517)."""

    @staticmethod
    def _run(
        tmp_path: Path, excludes: list[str], *, package: str = "mypkg"
    ) -> tuple[tw.ThreeWayResult, tw.PreparedTrees]:
        project, old, new = (tmp_path / name for name in ("project", "old", "new"))
        _write(project, "pyproject.toml", f'[project]\nname = "{package}"\n')
        _write(project, f"src/{package}/cli.py", "mine\n")
        _write(project, f"src/{package}/core.py", "mine\n")
        for root, text in ((old, "1\n"), (new, "2\n")):
            _write(root, "src/package_name/cli.py", text)
            _write(root, "src/package_name/core.py", text)
        prepared = tw.prepare_trees(
            project, old, new, tmp_path / "compare", package=package, excludes=excludes
        )
        result = tw.classify(
            project,
            prepared.old_root,
            prepared.new_root,
            package=package,
            excludes=excludes,
            shed=prepared.shed,
        )
        return result, prepared

    @pytest.mark.parametrize(
        "pattern", ["src/package_name/cli.py", "src/mypkg/cli.py", "src/package_name/*"]
    )
    def test_the_documented_and_the_project_pattern_exclude(
        self, tmp_path: Path, pattern: str
    ) -> None:
        result, _ = self._run(tmp_path, [pattern])
        reported = [i.path.as_posix() for g in Group for i in result.files(g)]
        assert "src/mypkg/cli.py" not in reported
        assert Path("src/package_name/cli.py") in result.excluded
        if pattern.endswith("*"):
            assert [path for path in reported if path.startswith("src/")] == []

    def test_upstream_path_keeps_the_template_name_and_tree_path_exists(
        self, tmp_path: Path
    ) -> None:
        result, prepared = self._run(tmp_path, ["src/package_name/cli.py"])
        (item,) = result.files(Group.BOTH)
        assert item.path.as_posix() == "src/mypkg/core.py"
        assert item.upstream_path.as_posix() == "src/package_name/core.py"
        assert item.tree_path is not None
        assert (prepared.new_root / item.tree_path).exists()

    def test_a_project_whose_package_is_package_name(self, tmp_path: Path) -> None:
        result, _ = self._run(tmp_path, ["src/package_name/cli.py"], package="package_name")
        assert result.excluded == [Path("src/package_name/cli.py")]
        assert [i.path.as_posix() for i in result.files(Group.BOTH)] == ["src/package_name/core.py"]


class TestFileKinds:
    def test_binary_files_are_compared_by_bytes_and_labelled(self, trees: Trees) -> None:
        _write(trees.old, "b.bin", b"\x00\x01")
        _write(trees.new, "b.bin", b"\x00\x02")
        _write(trees.project, "b.bin", b"\x00\x01")
        (item,) = trees.classify().files(Group.TEMPLATE_ONLY)
        assert "binary" in item.detail

    def test_crlf_against_lf_is_not_a_difference(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", b"a\nb\n")
        _write(trees.new, "f.txt", b"a\nc\n")
        _write(trees.project, "f.txt", b"a\r\nc\r\n")
        assert trees.classify().is_empty()

    @pytest.mark.skipif(
        sys.platform == "win32", reason="symlinks need privileges and POSIX semantics on Windows"
    )
    def test_a_symlink_in_the_project_counts_as_changed(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "1\n")
        _write(trees.new, "f.txt", "2\n")
        target = _write(trees.project, "elsewhere.txt", "1\n")
        (trees.project / "f.txt").symlink_to(target)
        assert _paths(trees.classify(), Group.BOTH) == ["f.txt"]
        assert target.read_text(encoding="utf-8") == "1\n"

    @pytest.mark.skipif(sys.platform == "win32", reason="the executable bit is POSIX-only")
    def test_an_executable_bit_change_in_the_template_counts(self, trees: Trees) -> None:
        old = _write(trees.old, "run.sh", "echo\n")
        new = _write(trees.new, "run.sh", "echo\n")
        old.chmod(0o644)
        new.chmod(0o755)
        project = _write(trees.project, "run.sh", "mine\n")
        project.chmod(0o644)
        assert _paths(trees.classify(), Group.BOTH) == ["run.sh"]

    @pytest.mark.skipif(sys.platform == "win32", reason="the executable bit is POSIX-only")
    def test_a_change_of_only_the_executable_bit_is_listed_until_taken(self, trees: Trees) -> None:
        for root, mode in ((trees.old, 0o644), (trees.new, 0o755), (trees.project, 0o644)):
            _write(root, "run.sh", "echo\n").chmod(mode)
        assert _paths(trees.classify(), Group.TEMPLATE_ONLY) == ["run.sh"]
        (trees.project / "run.sh").chmod(0o755)
        assert trees.classify().is_empty()

    @pytest.mark.skipif(sys.platform == "win32", reason="the executable bit is POSIX-only")
    def test_the_projects_own_mode_is_never_a_difference(self, trees: Trees) -> None:
        for root in (trees.old, trees.new, trees.project):
            _write(root, "run.sh", "echo\n")
        (trees.project / "run.sh").chmod(0o755)
        assert trees.classify().is_empty()

    def test_classify_changes_nothing(self, trees: Trees) -> None:
        _write(trees.old, "f.txt", "1\n")
        _write(trees.new, "f.txt", "2\n")
        _write(trees.project, "f.txt", "3\n")
        _write(trees.old, "g.txt", "g\n")
        _write(trees.project, "g.txt", "g\n")

        def snapshot() -> dict[str, bytes]:
            return {
                p.relative_to(trees.project).as_posix(): p.read_bytes()
                for p in trees.project.rglob("*")
                if p.is_file()
            }

        before = snapshot()
        trees.classify()
        assert snapshot() == before


class TestReport:
    def _print(self, trees: Trees, capsys: pytest.CaptureFixture[str], **kwargs: bool) -> str:
        result = trees.classify()
        tw.print_three_way(
            result,
            project_root=trees.project,
            old_root=trees.old,
            new_root=trees.new,
            old_commit=OLD_SHA,
            new_commit=NEW_SHA,
            **kwargs,
        )
        return capsys.readouterr().out

    def test_header_names_both_commits(
        self, trees: Trees, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = self._print(trees, capsys)
        assert OLD_SHA[:7] in out
        assert NEW_SHA[:7] in out

    def test_every_group_label_is_printed(
        self, trees: Trees, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _write(trees.old, "t.txt", "1\n")
        _write(trees.new, "t.txt", "2\n")
        _write(trees.project, "t.txt", "1\n")
        _write(trees.old, "b.txt", "1\n")
        _write(trees.new, "b.txt", "2\n")
        _write(trees.project, "b.txt", "3\n")
        _write(trees.new, "a.txt", "x\n")
        _write(trees.old, "r.txt", "gone\n")
        _write(trees.project, "r.txt", "gone\n")
        for root in (trees.old, trees.new):
            _write(root, "p.txt", "same\n")
        _write(trees.project, "p.txt", "mine\n")
        out = self._print(trees, capsys)
        for group in Group:
            assert group.value in out
        assert "git merge-file -p" in out

    def test_project_only_files_are_listed_on_request(
        self, trees: Trees, capsys: pytest.CaptureFixture[str]
    ) -> None:
        for root in (trees.old, trees.new):
            _write(root, "p.txt", "same\n")
        _write(trees.project, "p.txt", "mine\n")
        quiet = self._print(trees, capsys)
        assert "p.txt" not in quiet
        assert "No template changes to take." in quiet
        assert "p.txt" in self._print(trees, capsys, show_project_changes=True)

    def test_an_empty_report_says_the_project_matches(
        self, trees: Trees, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert "matches the template perfectly" in self._print(trees, capsys)


class TestMovedHelpersStillReachable:
    def test_names_are_reachable_from_check_template_updates(self) -> None:
        # The scripts import siblings by bare name, so that is a different module
        # object from `tools.pyproject_template.three_way`.
        script_module = sys.modules[ctu.classify.__module__]
        assert hasattr(tw, "classify")
        for name in (
            "_SKIP_PATTERNS",
            "_is_skipped",
            "_map_to_project",
            "_git_blob_sha",
            "_Candidate",
            "_template_files",
            "removed_from_archives",
        ):
            assert getattr(ctu, name) is getattr(script_module, name)


class TestRunCheckUpdatesThreeWay:
    @pytest.fixture(autouse=True)
    def _isolated(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        self.project = tmp_path / "project"
        self.project.mkdir()
        monkeypatch.chdir(self.project)
        self.scratch = tmp_path / "scratch"
        self.scratch.mkdir()
        utils_module = sys.modules[ctu.github_api_request.__module__]
        with (
            mock.patch.object(utils_module, "github_token", return_value=None),
            mock.patch.object(ctu.urllib.request, "urlopen", side_effect=OSError("offline")),
        ):
            yield

    def _new_tree(self) -> Path:
        root = self.project / "tmp" / "extracted" / f"pyproject-template-{NEW_SHA}"
        root.mkdir(parents=True)
        return root

    def _old_tree(self) -> Path:
        root = self.scratch / f"pyproject-template-{OLD_SHA}"
        root.mkdir()
        return root

    def _download(self, new: Path, old: Path) -> mock.Mock:
        def fake(_target: Path, ref: str | None = None) -> Path:
            return old if ref == OLD_SHA else new

        return mock.Mock(side_effect=fake)

    def test_groups_are_reported_without_the_api_or_project_changes(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        new = self._new_tree()
        old = self._old_tree()
        _write(old, "f.txt", "1\n")
        _write(new, "f.txt", "2\n")
        _write(self.project, "f.txt", "1\n")
        before = (self.project / "f.txt").read_text(encoding="utf-8")
        with (
            mock.patch.object(ctu, "download_template", self._download(new, old)),
            mock.patch.object(ctu.urllib.request, "urlopen") as opener,
        ):
            code = ctu.run_check_updates(
                skip_changelog=True, keep_template=True, since_commit=OLD_SHA, three_way=True
            )
        out = capsys.readouterr().out
        assert code == 0
        opener.assert_not_called()
        assert Group.TEMPLATE_ONLY.value in out
        assert (self.project / "f.txt").read_text(encoding="utf-8") == before
        assert (new.parent / "compare" / "old" / "f.txt").is_file()
        assert new.is_dir()

    def test_compare_directory_is_not_taken_for_the_reviewed_extract(self) -> None:
        new = self._new_tree()
        old = self._old_tree()
        _write(old, "f.txt", "1\n")
        with mock.patch.object(ctu, "download_template", self._download(new, old)):
            ctu.run_check_updates(
                skip_changelog=True, keep_template=True, since_commit=OLD_SHA, three_way=True
            )
        assert find_extracted_template(self.project) == new

    def test_the_same_commit_needs_no_download(self, capsys: pytest.CaptureFixture[str]) -> None:
        new = self._new_tree()
        _write(new, "f.txt", "1\n")
        _write(self.project, "f.txt", "mine\n")
        download = mock.Mock(return_value=new)
        with mock.patch.object(ctu, "download_template", download):
            ctu.run_check_updates(
                skip_changelog=True, keep_template=True, since_commit=NEW_SHA, three_way=True
            )
        assert download.call_count == 1
        assert Group.PROJECT_ONLY.value in capsys.readouterr().out

    @pytest.mark.parametrize("recorded", [None, "", "not-a-sha"])
    def test_no_usable_commit_gives_the_two_way_report(
        self, recorded: str | None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        new = self._new_tree()
        _write(new, "f.txt", "1\n")
        with mock.patch.object(ctu, "download_template", mock.Mock(return_value=new)):
            ctu.run_check_updates(
                skip_changelog=True, keep_template=True, since_commit=recorded, three_way=True
            )
        out = capsys.readouterr().out
        assert "No recorded sync commit" in out
        assert "two-way report" in out
        assert "Files different from template" in out

    def test_a_failed_download_gives_the_two_way_report(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        new = self._new_tree()
        _write(new, "f.txt", "1\n")

        def fake(_target: Path, ref: str | None = None) -> Path:
            if ref == OLD_SHA:
                raise SystemExit(1)
            return new

        with mock.patch.object(ctu, "download_template", mock.Mock(side_effect=fake)):
            ctu.run_check_updates(
                skip_changelog=True, keep_template=True, since_commit=OLD_SHA, three_way=True
            )
        out = capsys.readouterr().out
        assert "could not be downloaded" in out
        assert "Files different from template" in out
        assert not (new.parent / "compare").exists()
        assert not (self.project / "tmp" / f"template-old-{OLD_SHA[:7]}").exists()

    def test_without_keep_template_everything_is_removed(self) -> None:
        new = self._new_tree()
        old = self._old_tree()
        _write(old, "f.txt", "1\n")
        with mock.patch.object(ctu, "download_template", self._download(new, old)):
            ctu.run_check_updates(skip_changelog=True, since_commit=OLD_SHA, three_way=True)
        assert not new.parent.exists()

    def test_the_default_is_the_two_way_report(self, capsys: pytest.CaptureFixture[str]) -> None:
        new = self._new_tree()
        _write(new, "f.txt", "1\n")
        with mock.patch.object(ctu, "download_template", mock.Mock(return_value=new)):
            ctu.run_check_updates(skip_changelog=True, keep_template=True, since_commit=OLD_SHA)
        assert "Comparing three versions" not in capsys.readouterr().out


class TestSkillGroups:
    def test_every_group_label_has_a_row_in_the_skills_triage_step(self) -> None:
        triage = section(skill_text("template-sync"), "### Step 5:")
        for group in Group:
            assert f"**{group.value}**" in triage


class TestFlags:
    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["check"], None),
            (["check", "--three-way"], True),
            (["--three-way", "check"], True),
            (["check", "--no-three-way"], False),
            (["--no-three-way", "check"], False),
        ],
    )
    def test_three_way_parses_before_and_after_check(
        self, argv: list[str], expected: bool | None
    ) -> None:
        assert manage.parse_args(argv).three_way is expected

    def test_show_project_changes_parses_before_and_after_check(self) -> None:
        assert manage.parse_args(["check", "--show-project-changes"]).show_project_changes
        assert manage.parse_args(["--show-project-changes", "check"]).show_project_changes
        assert not manage.parse_args(["check"]).show_project_changes

    def test_the_default_is_on_and_none_resolves_to_it(self) -> None:
        assert manage.THREE_WAY_DEFAULT is True
        manager = mock.Mock()
        manager.template_state.commit = OLD_SHA
        with mock.patch.object(manage, "run_check_updates", return_value=1) as run:
            manage.action_check_updates(manager, False)
        assert run.call_args.kwargs["three_way"] is True
        with mock.patch.object(manage, "run_check_updates", return_value=1) as run:
            manage.action_check_updates(manager, False, three_way=False)
        assert run.call_args.kwargs["three_way"] is False
        with mock.patch.object(manage, "run_check_updates", return_value=1) as run:
            manage.action_check_updates(manager, False, three_way=True, show_project_changes=True)
        assert run.call_args.kwargs["three_way"] is True
        assert run.call_args.kwargs["show_project_changes"] is True

    def test_check_without_a_flag_reaches_the_three_way_report(self) -> None:
        manager = mock.Mock()
        manager.template_state.commit = OLD_SHA
        with (
            mock.patch.object(manage, "SettingsManager", return_value=manager),
            mock.patch.object(manage, "run_check_updates", return_value=1) as run,
        ):
            manage.main(["--yes", "check"])
        assert run.call_args.kwargs["three_way"] is True

    def test_no_three_way_reaches_the_two_way_report(self) -> None:
        manager = mock.Mock()
        manager.template_state.commit = OLD_SHA
        with (
            mock.patch.object(manage, "SettingsManager", return_value=manager),
            mock.patch.object(manage, "run_check_updates", return_value=1) as run,
        ):
            manage.main(["--yes", "check", "--no-three-way"])
        assert run.call_args.kwargs["three_way"] is False

    def test_main_passes_the_flags_to_the_check(self) -> None:
        with (
            mock.patch.object(manage, "SettingsManager"),
            mock.patch.object(manage, "run_action", return_value=0) as run,
        ):
            manage.main(["check", "--three-way", "--show-project-changes"])
        assert run.call_args.kwargs["three_way"] is True
        assert run.call_args.kwargs["show_project_changes"] is True


REPO_ROOT = Path(__file__).resolve().parents[2]
_real_run = subprocess.run

# Distinct from each other and from every placeholder, so a value that lands in the
# wrong place shows up as a difference.
VALUES: dict[str, str] = {
    "project_name": "Zed Display",
    "package_name": "zedpkg",
    "pypi_name": "zed-dist",
    "description": "Zed does one thing",
    "author_name": "Ann Author",
    "author_email": "ann@corp.test",
    "maintainer_email": "sec@corp.test",
    "github_user": "zeduser",
    "github_repo": "zed-repo",
}


def _copy_tracked_tree(dest: Path) -> None:
    listing = _real_run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True, capture_output=True
    ).stdout.decode()
    for rel in filter(None, listing.split("\0")):
        source = REPO_ROOT / rel
        if not source.is_file() or source.is_symlink():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        target.chmod(source.stat().st_mode)


@pytest.fixture(scope="module")
def raw_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One copy of the tracked tree, standing in for a downloaded template."""
    root = tmp_path_factory.mktemp("raw") / "tree"
    _copy_tracked_tree(root)
    return root


def _configured_project(base: Path, raw: Path, mode: CleanupMode | None, *, record: bool) -> Path:
    """Configure a copy of *raw* the way ``configure`` and ``cleanup`` do."""
    project = base / "project"
    shutil.copytree(raw, project)
    configure_files(project, VALUES, reset_template_changelog=True, report=lambda _text: None)
    if record:
        write_configured_values(project, VALUES)
    remove_template_owned_tests(project)
    if mode is not None:
        # The table of contents is generated, and never reported.
        with mock.patch.object(cleanup_module, "regenerate_doc_toc"):
            cleanup_template_files(mode, project)
    return project


def _compare(
    project: Path, old: Path, new: Path, base: Path
) -> tuple[tw.ThreeWayResult, tw.PreparedTrees]:
    package = ctu._detect_project_package(project)
    excludes = ctu.load_sync_excludes(project)
    prepared = tw.prepare_trees(
        project, old, new, base / "compare", package=package, excludes=excludes
    )
    result = tw.classify(
        project,
        prepared.old_root,
        prepared.new_root,
        package=package,
        excludes=excludes,
        shed=prepared.shed,
    )
    return result, prepared


def _reported(result: tw.ThreeWayResult) -> dict[str, list[str]]:
    return {group.name: _paths(result, group) for group in Group if result.files(group)}


MODES = [None, CleanupMode.SETUP_ONLY, CleanupMode.ALL]


class TestConfiguredCopiesMatchTheProject:
    """The success criterion: a configured project shows nothing against its own commit."""

    @pytest.mark.parametrize("record", [True, False], ids=["recorded", "inferred"])
    @pytest.mark.parametrize("mode", MODES, ids=["configure", "setup", "all"])
    def test_every_group_is_empty(
        self, tmp_path: Path, raw_tree: Path, mode: CleanupMode | None, record: bool
    ) -> None:
        project = _configured_project(tmp_path, raw_tree, mode, record=record)
        result, prepared = _compare(project, raw_tree, raw_tree, tmp_path)
        assert _reported(result) == {}
        assert prepared.missing == []
        assert prepared.values == VALUES
        assert (prepared.mode.value if prepared.mode else None) == (mode.value if mode else None)

    def test_the_comparison_is_not_vacuous(self, tmp_path: Path, raw_tree: Path) -> None:
        project = _configured_project(tmp_path, raw_tree, None, record=True)
        unconfigured = tw.classify(project, raw_tree, raw_tree, package="zedpkg", excludes=[])
        assert len(unconfigured.files(Group.PROJECT_ONLY)) > 10

    def test_reinstalled_suite_after_cleanup_all_is_still_empty(
        self, tmp_path: Path, raw_tree: Path
    ) -> None:
        project = _configured_project(tmp_path, raw_tree, CleanupMode.ALL, record=True)
        installed = tmp_path / "installed"
        shutil.copytree(raw_tree, installed)
        configure_files(installed, VALUES, reset_template_changelog=True, report=lambda _text: None)
        for rel in ("tools/pyproject_template", "docs/template"):
            shutil.copytree(installed / rel, project / rel, dirs_exist_ok=True)
        for rel in ("tools/doit/template_clean.py", "bootstrap.py"):
            shutil.copy2(installed / rel, project / rel)
        result, _ = _compare(project, raw_tree, raw_tree, tmp_path)
        assert _reported(result) == {}

    def test_the_raw_extract_is_left_as_it_was(self, tmp_path: Path, raw_tree: Path) -> None:
        project = _configured_project(tmp_path, raw_tree, None, record=True)
        before = {p: p.read_bytes() for p in raw_tree.rglob("*") if p.is_file()}
        _compare(project, raw_tree, raw_tree, tmp_path)
        assert {p: p.read_bytes() for p in raw_tree.rglob("*") if p.is_file()} == before

    def test_one_copy_serves_both_sides_of_the_same_commit(
        self, tmp_path: Path, raw_tree: Path
    ) -> None:
        project = _configured_project(tmp_path, raw_tree, None, record=True)
        _, prepared = _compare(project, raw_tree, raw_tree, tmp_path)
        assert prepared.old_root == prepared.new_root == tmp_path / "compare" / "new"
        assert not (tmp_path / "compare" / "old").exists()


class TestEditsLandInTheRightGroups:
    def test_template_project_and_both_edits(self, tmp_path: Path, raw_tree: Path) -> None:
        old = tmp_path / "old"
        shutil.copytree(raw_tree, old)
        project = _configured_project(tmp_path, old, None, record=True)
        new = tmp_path / "new"
        shutil.copytree(old, new)
        template_only = "docs/index.md"
        project_only = "docs/development/ai/first-5-minutes.md"
        both = "docs/decisions/README.md"
        (new / template_only).write_text(
            (old / template_only).read_text(encoding="utf-8") + "\nTemplate line.\n",
            encoding="utf-8",
        )
        for rel in (project_only, both):
            (project / rel).write_text(
                (project / rel).read_text(encoding="utf-8") + "\nProject line.\n",
                encoding="utf-8",
            )
        (new / both).write_text(
            (old / both).read_text(encoding="utf-8") + "\nTemplate line.\n", encoding="utf-8"
        )
        result, _ = _compare(project, old, new, tmp_path)
        assert _reported(result) == {
            "TEMPLATE_ONLY": [template_only],
            "BOTH": [both],
            "PROJECT_ONLY": [project_only],
        }

    def test_a_placeholder_in_a_template_edit_is_configured(
        self, tmp_path: Path, raw_tree: Path
    ) -> None:
        old = tmp_path / "old"
        shutil.copytree(raw_tree, old)
        project = _configured_project(tmp_path, old, None, record=True)
        new = tmp_path / "new"
        shutil.copytree(old, new)
        (new / "docs/index.md").write_text(
            (old / "docs/index.md").read_text(encoding="utf-8") + "\nSee package_name.\n",
            encoding="utf-8",
        )
        _, prepared = _compare(project, old, new, tmp_path)
        text = (prepared.new_root / "docs/index.md").read_text(encoding="utf-8")
        assert "See zedpkg." in text
        assert "See package_name." not in text


class TestPyprojectMeaning:
    def _pair(self, tmp_path: Path, old_text: str, new_text: str) -> bool:
        left = _write(tmp_path, "a.toml", old_text)
        right = _write(tmp_path, "b.toml", new_text)
        return tw._pyproject_same(left, right)

    def test_reordered_lists_and_trailing_zeros_are_equal(self, tmp_path: Path) -> None:
        assert self._pair(
            tmp_path,
            '[project]\ndependencies = ["b>=15.0.0", "a>=2.0"]\n',
            '[project]\ndependencies = ["a>=2", "b>=15"]\n',
        )

    def test_a_real_version_change_is_not_equal(self, tmp_path: Path) -> None:
        assert not self._pair(
            tmp_path,
            '[project]\ndependencies = ["a>=2.1"]\n',
            '[project]\ndependencies = ["a>=2"]\n',
        )
        assert not self._pair(
            tmp_path,
            '[project]\ndependencies = ["a>=1.0.5"]\n',
            '[project]\ndependencies = ["a>=1.5"]\n',
        )

    def test_a_changed_key_is_not_equal(self, tmp_path: Path) -> None:
        assert not self._pair(tmp_path, '[project]\nname = "a"\n', '[project]\nname = "b"\n')


class TestResolveProjectValues:
    def _template(self, root: Path) -> Path:
        _write(root, "mkdocs.yml", "site_name: Package Name\n")
        _write(root, ".github/SECURITY.md", "Send an email to: security@example.com\n")
        return root

    def test_infer_from_line_reads_the_value_in_place(self, tmp_path: Path) -> None:
        template = _write(tmp_path, "t.md", "intro\nContact: <security@example.com> now\n")
        project = _write(tmp_path, "p.md", "intro\nContact: <me@corp.test> now\n")
        assert tw._infer_from_line(template, "security@example.com", project) == "me@corp.test"
        assert tw._infer_from_line(template, "absent-token", project) is None

    def test_values_are_inferred_without_a_record(self, tmp_path: Path) -> None:
        template = self._template(tmp_path / "template")
        project = tmp_path / "project"
        _write(project, "mkdocs.yml", "site_name: Shown Name\n")
        _write(project, ".github/SECURITY.md", "Send an email to: sec@corp.test\n")
        _write(
            project,
            "pyproject.toml",
            '[project]\nname = "my-dist"\ndescription = "Does it"\n'
            'authors = [{name = "Ann", email = "ann@corp.test"}]\n'
            '[project.urls]\nRepository = "https://github.com/owner/repo-x"\n',
        )
        values, missing = tw.resolve_project_values(project, template, package="mypkg")
        assert missing == []
        assert values == {
            "project_name": "Shown Name",
            "package_name": "mypkg",
            "pypi_name": "my-dist",
            "description": "Does it",
            "author_name": "Ann",
            "author_email": "ann@corp.test",
            "maintainer_email": "sec@corp.test",
            "github_user": "owner",
            "github_repo": "repo-x",
        }

    def test_the_record_wins_and_a_missing_package_directory_falls_back(
        self, tmp_path: Path
    ) -> None:
        template = self._template(tmp_path / "template")
        project = tmp_path / "project"
        _write(project, "pyproject.toml", '[project]\nname = "my-dist"\n')
        write_configured_values(project, {**VALUES, "pypi_name": "recorded-dist"})
        values, _ = tw.resolve_project_values(project, template, package="found")
        assert values["pypi_name"] == "recorded-dist"
        assert values["package_name"] == "found"  # src/zedpkg does not exist
        (project / "src" / "zedpkg").mkdir(parents=True)
        values, _ = tw.resolve_project_values(project, template, package="found")
        assert values["package_name"] == "zedpkg"

    @pytest.mark.parametrize("recorded", ["../outside", "a/b", ".", "not-a-name"])
    def test_a_recorded_package_that_is_not_a_name_is_ignored(
        self, tmp_path: Path, recorded: str
    ) -> None:
        """The package name becomes a path, so only a plain name is used."""
        template = self._template(tmp_path / "template")
        project = tmp_path / "project"
        _write(project, "pyproject.toml", '[project]\nname = "my-dist"\n')
        (project / "src" / "a" / "b").mkdir(parents=True)
        (project / "src" / "not-a-name").mkdir(parents=True)
        (tmp_path / "project" / "outside").mkdir(parents=True, exist_ok=True)
        write_configured_values(project, {**VALUES, "package_name": recorded})
        values, _ = tw.resolve_project_values(project, template, package="found")
        assert values["package_name"] == "found"

    @pytest.mark.parametrize("content", ['pypi_name = "x\n', 'pypi_name = "recorded-dist"\n'])
    def test_a_broken_or_partial_record_never_stops_the_check(
        self, tmp_path: Path, content: str
    ) -> None:
        template = self._template(tmp_path / "template")
        project = tmp_path / "project"
        _write(project, "pyproject.toml", '[project]\nname = "my-dist"\ndescription = "Does it"\n')
        _write(project, ".config/pyproject_template/configured.toml", content)
        values, missing = tw.resolve_project_values(project, template, package="mypkg")
        assert values["package_name"] == "mypkg"
        assert values["description"] == "Does it"  # inferred, value by value
        assert values["pypi_name"] == ("recorded-dist" if "recorded" in content else "my-dist")
        assert "package_name" not in missing

    def test_a_missing_value_is_named_and_its_placeholder_kept(
        self, tmp_path: Path, raw_tree: Path
    ) -> None:
        project = _configured_project(tmp_path, raw_tree, None, record=False)
        pyproject = project / "pyproject.toml"
        text = pyproject.read_text(encoding="utf-8").replace(
            "https://github.com/zeduser/zed-repo", "https://example.test/elsewhere"
        )
        pyproject.write_text(text, encoding="utf-8")
        with mock.patch.object(tw, "get_git_config", return_value=""):
            result, prepared = _compare(project, raw_tree, raw_tree, tmp_path)
        assert prepared.missing == ["github_user"]
        assert "github_user" not in prepared.values
        assert not result.is_empty()  # files that use it differ, and say so
        assert Group.TEMPLATE_ONLY.name not in _reported(result)


class TestPreparedTreesAreSafe:
    def test_a_symlink_in_the_download_is_never_written_through(self, tmp_path: Path) -> None:
        raw = tmp_path / "raw"
        _write(raw, "docs/index.md", "Package Name\n")
        outside = _write(tmp_path, "outside.md", "Package Name\n")
        try:
            (raw / "docs" / "link.md").symlink_to(outside)
        except OSError:
            pytest.skip("symlinks are not available here")
        project = tmp_path / "project"
        _write(project, "pyproject.toml", '[project]\nname = "x"\n')
        prepared = tw.prepare_trees(
            project, raw, raw, tmp_path / "compare", package=None, excludes=[]
        )
        assert outside.read_text(encoding="utf-8") == "Package Name\n"
        assert not (prepared.new_root / "docs" / "link.md").exists()
        assert (raw / "docs" / "link.md").is_symlink()


class TestConfigureFilesOnAnotherRoot:
    def test_changes_neither_the_working_directory_nor_the_project(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = tmp_path / "cwd"
        _write(elsewhere, "docs/keep.md", "package_name\n")
        target = tmp_path / "target"
        _write(target, "docs/page.md", "package_name by Your Name\n")
        _write(target, "src/package_name/__init__.py", "")
        _write(target, "pyproject.toml", '[project]\nname = "package_name"\n')
        monkeypatch.chdir(elsewhere)
        before = (elsewhere / "docs/keep.md").read_bytes()
        calls: list[object] = []
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))
        lines: list[str] = []
        configure_files(target, VALUES, reset_template_changelog=False, report=lines.append)
        assert calls == []
        assert Path.cwd() == elsewhere
        assert (elsewhere / "docs/keep.md").read_bytes() == before
        assert (target / "docs/page.md").read_text(encoding="utf-8") == "zedpkg by Ann Author\n"
        assert (target / "src" / "zedpkg" / "__init__.py").is_file()
        assert any("Updating" in line for line in lines)

"""Tests for the three-way comparison in ``three_way`` and ``check --three-way`` (#1488)."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest

from tools.pyproject_template import check_template_updates as ctu
from tools.pyproject_template import manage
from tools.pyproject_template import three_way as tw
from tools.pyproject_template.three_way import Group
from tools.pyproject_template.utils import find_extracted_template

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

    def test_the_default_is_off_and_none_resolves_to_it(self) -> None:
        assert manage.THREE_WAY_DEFAULT is False
        manager = mock.Mock()
        manager.template_state.commit = OLD_SHA
        with mock.patch.object(manage, "run_check_updates", return_value=1) as run:
            manage.action_check_updates(manager, False)
        assert run.call_args.kwargs["three_way"] is False
        with mock.patch.object(manage, "run_check_updates", return_value=1) as run:
            manage.action_check_updates(manager, False, three_way=True, show_project_changes=True)
        assert run.call_args.kwargs["three_way"] is True
        assert run.call_args.kwargs["show_project_changes"] is True

    def test_main_passes_the_flags_to_the_check(self) -> None:
        with (
            mock.patch.object(manage, "SettingsManager"),
            mock.patch.object(manage, "run_action", return_value=0) as run,
        ):
            manage.main(["check", "--three-way", "--show-project-changes"])
        assert run.call_args.kwargs["three_way"] is True
        assert run.call_args.kwargs["show_project_changes"] is True

"""Configuration writes LF on every OS (#1288, #1447).

A text-mode write turns ``\\n`` into ``\\r\\n`` on Windows, and ``.gitattributes``
asks for LF. These tests simulate that platform on any OS: ``Path.write_text``
and ``Path.open`` translate to CRLF whenever the caller leaves ``newline``
unset, so a writer that forgets ``newline="\\n"`` fails here on Linux too.
Template-owned: it targets code the wizards shed.
"""

from __future__ import annotations

from pathlib import Path
from typing import IO

import pytest

from tools.pyproject_template.settings import write_template_state
from tools.pyproject_template.utils import reset_changelog, update_file


@pytest.fixture
def windows_text_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make an unset ``newline`` write CRLF, as text mode does on Windows."""
    real_write_text = Path.write_text
    real_open = Path.open

    def write_text(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        return real_write_text(
            self,
            data,
            encoding=encoding,
            errors=errors,
            newline="\r\n" if newline is None else newline,
        )

    def open_(
        self: Path,
        mode: str = "r",
        buffering: int = -1,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> IO[str]:
        if "w" in mode and "b" not in mode and newline is None:
            newline = "\r\n"
        return real_open(self, mode, buffering, encoding, errors, newline)

    monkeypatch.setattr(Path, "write_text", write_text)
    monkeypatch.setattr(Path, "open", open_)


def test_simulation_converts_an_unset_newline(tmp_path: Path, windows_text_mode: None) -> None:
    """Guard the fixture: a plain write_text does come back as CRLF."""
    probe = tmp_path / "probe.txt"
    probe.write_text("a\nb\n", encoding="utf-8")
    assert probe.read_bytes() == b"a\r\nb\r\n"


def test_update_file_writes_lf(tmp_path: Path, windows_text_mode: None) -> None:
    target = tmp_path / "doc.md"
    target.write_bytes(b"name: package_name\nsecond line\n")
    update_file(target, {"package_name": "mytool"})
    assert target.read_bytes() == b"name: mytool\nsecond line\n"


def test_reset_changelog_writes_lf(tmp_path: Path, windows_text_mode: None) -> None:
    reset_changelog(tmp_path)
    data = (tmp_path / "CHANGELOG.md").read_bytes()
    assert data
    assert b"\r" not in data


def test_template_state_record_writes_lf(tmp_path: Path, windows_text_mode: None) -> None:
    write_template_state(tmp_path, "abc123", "2026-01-01")
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert written
    assert all(b"\r" not in p.read_bytes() for p in written)

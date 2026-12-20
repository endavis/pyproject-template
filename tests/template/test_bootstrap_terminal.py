"""Tests for bootstrap.py reading answers from a terminal when piped (#1450)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import bootstrap
from bootstrap import NO_TERMINAL_MESSAGE, ensure_terminal_stdin

REPO_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_PATH = REPO_ROOT / "bootstrap.py"


class TestEnsureTerminalStdin:
    """Unit tests for ensure_terminal_stdin."""

    def test_terminal_stdin_is_left_alone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A stdin that is already a terminal is not touched."""

        class FakeTty:
            def isatty(self) -> bool:
                return True

        def fail(*args: object, **kwargs: object) -> int:
            raise AssertionError("must not open /dev/tty")

        monkeypatch.setattr(sys, "stdin", FakeTty())
        monkeypatch.setattr(bootstrap.os, "open", fail)
        ensure_terminal_stdin()

    def test_windows_without_terminal_exits(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """On Windows there is no /dev/tty, so the script says how to run it."""
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
        monkeypatch.setattr(sys, "platform", "win32")
        with pytest.raises(SystemExit) as excinfo:
            ensure_terminal_stdin()
        assert excinfo.value.code == 1
        assert "python3 bootstrap.py" in capsys.readouterr().err

    def test_unopenable_dev_tty_exits(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A failed open of /dev/tty ends with the message, not a traceback."""

        def refuse(*args: object, **kwargs: object) -> int:
            raise OSError("no controlling terminal")

        monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(bootstrap.os, "open", refuse)
        with pytest.raises(SystemExit) as excinfo:
            ensure_terminal_stdin()
        assert excinfo.value.code == 1
        assert NO_TERMINAL_MESSAGE in capsys.readouterr().err


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="needs a POSIX session without a controlling terminal (start_new_session)",
)
def test_piped_script_without_terminal_prints_message(tmp_path: Path) -> None:
    """Piping the script with no terminal stops with the message before any download."""
    env = {**os.environ, "PYPROJECT_TEMPLATE_REF": "0" * 40}
    result = subprocess.run(
        [sys.executable, "-"],
        input=BOOTSTRAP_PATH.read_bytes(),
        capture_output=True,
        cwd=tmp_path,
        env=env,
        start_new_session=True,
        timeout=60,
        check=False,
    )
    stderr = result.stderr.decode()
    stdout = result.stdout.decode()
    assert result.returncode == 1
    assert "needs a terminal" in stderr
    assert "python3 bootstrap.py" in stderr
    assert "Traceback" not in stderr
    assert "Bootstrapping" not in stdout
    assert "Downloading" not in stdout
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="needs pty and a controlling terminal, which Windows does not have",
)
def test_piped_script_reads_answer_from_pty() -> None:
    """With a controlling terminal, a prompt is answered although stdin is a pipe."""
    import pty

    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
        "from bootstrap import ensure_terminal_stdin\n"
        "ensure_terminal_stdin()\n"
        "print('GOT:' + input().upper(), flush=True)\n"
    ).encode()

    pid, master = pty.fork()
    if pid == 0:  # pragma: no cover - runs in the child
        read_fd, write_fd = os.pipe()
        os.write(write_fd, script)
        os.close(write_fd)
        os.dup2(read_fd, 0)
        os.close(read_fd)
        os.execv(sys.executable, [sys.executable, "-"])

    os.write(master, b"hello\n")
    output = b""
    try:
        while True:
            chunk = os.read(master, 4096)
            if not chunk:
                break
            output += chunk
    except OSError:  # EIO once the child closes the terminal
        pass
    # Reap before closing the master: closing first hangs the child up.
    _, status = os.waitpid(pid, 0)
    os.close(master)
    assert b"GOT:HELLO" in output
    assert os.waitstatus_to_exitcode(status) == 0

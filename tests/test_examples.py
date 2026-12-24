"""Every script directly under ``examples/`` runs and exits zero.

A script that imports something the project no longer has, or calls a command it
lacks, fails here instead of going stale unnoticed (#1524). ``examples/api/`` is a
directory, not a script, and needs FastAPI, so the glob skips it.

The scripts run from a scratch directory, so nothing they write lands in the
repository. A project with no ``examples/`` directory, or none with scripts, skips.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"
SCRIPTS = sorted(EXAMPLES_DIR.glob("*.py")) if EXAMPLES_DIR.is_dir() else []


@pytest.mark.skipif(not SCRIPTS, reason="no scripts directly under examples/")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_example_script_exits_zero(script: Path, tmp_path: Path) -> None:
    """Run *script* from a temp directory and require exit code 0."""
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (
        f"{script.name} exited {result.returncode}\n"
        f"stdout:\n{result.stdout[-2000:]}\nstderr:\n{result.stderr[-2000:]}"
    )

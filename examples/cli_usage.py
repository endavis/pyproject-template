#!/usr/bin/env python3
"""CLI usage example for package_name.

Runs the installed ``package-name`` command with ``subprocess`` and prints what
it answers. Exits non-zero when a command does not behave as shown.
"""

import shutil
import subprocess
import sys
from pathlib import Path


def run(cli: str, *args: str, expect: int = 0) -> None:
    """Run ``cli`` with ``args``, print the result, and exit if the exit code differs."""
    result = subprocess.run([cli, *args], capture_output=True, text=True, timeout=60, check=False)
    print(f"$ package-name {' '.join(args)}  (exit {result.returncode})")
    print((result.stdout or result.stderr).rstrip())
    print()
    if result.returncode != expect:
        sys.exit(f"expected exit {expect}, got {result.returncode}")


def main() -> None:
    """Run the CLI examples."""
    # The console script sits next to this interpreter in its environment's
    # scripts directory; shutil.which also finds package-name.exe on Windows.
    cli = shutil.which("package-name", path=str(Path(sys.executable).parent))
    if cli is None:
        sys.exit("package-name is not installed in this environment; run 'doit install_dev'")

    run(cli, "--help")
    run(cli, "--version")
    run(cli, "greet")
    run(cli, "greet", "--name", "Python")
    run(cli, "greet", "--no-such-option", expect=2)  # an unknown option is a usage error


if __name__ == "__main__":
    main()

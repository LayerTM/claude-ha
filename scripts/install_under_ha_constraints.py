#!/usr/bin/env python3
"""Re-install requirement files under the installed Home Assistant's own pins.

Home Assistant states the exact versions of the packages it ships in the
`package_constraints.txt` of its own package. Installing a test harness resolves
those packages to whatever is newest, which can be a release Home Assistant has
not adopted (and the harness does not support). This script installs the given
requirement files under the INSTALLED Home Assistant's file, so tests run against
the set users run. No version is written here; a missing file or a failed install
fails the run.

Usage:
    python scripts/install_under_ha_constraints.py requirements_test.txt [...]
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys


def main(argv: list[str]) -> int:
    """Install each requirement file in ``argv`` under Home Assistant's pins."""
    if not argv:
        print("usage: install_under_ha_constraints.py <requirements file>...")
        return 2
    import homeassistant  # noqa: PLC0415 - the installed one is the source

    constraints = Path(homeassistant.__file__).with_name("package_constraints.txt")
    if not constraints.is_file():
        print(f"no constraints file at {constraints}", file=sys.stderr)
        return 1
    command = [sys.executable, "-m", "pip", "install", "-c", str(constraints)]
    for requirements in argv:
        command += ["-r", requirements]
    print(f"installing under {constraints}")
    return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

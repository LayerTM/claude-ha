#!/usr/bin/env python3
"""Re-install requirement files under the installed Home Assistant's own pins.

Home Assistant states the exact versions of the packages it ships in
`homeassistant/package_constraints.txt` of its release tag. Installing a test
harness resolves those packages to whatever is newest, which can be a release
Home Assistant has not adopted (and the harness does not support). This script
reads the INSTALLED Home Assistant version, fetches that tag's constraints and
installs the given requirement files under them, so tests run against the set
users run. No version is written here; a failed fetch or install fails the run.

Usage:
    python scripts/install_under_ha_constraints.py requirements_test.txt [...]
"""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.request import urlopen

URL = (
    "https://raw.githubusercontent.com/home-assistant/core/{tag}"
    "/homeassistant/package_constraints.txt"
)


def constraints_url() -> str:
    """Return the constraints URL of the installed Home Assistant's tag."""
    return URL.format(tag=version("homeassistant"))


def main(argv: list[str]) -> int:
    """Install each requirement file in ``argv`` under the tag's constraints."""
    if not argv:
        print("usage: install_under_ha_constraints.py <requirements file>...")
        return 2
    url = constraints_url()
    with urlopen(url, timeout=60) as response:
        body = response.read()
    with tempfile.TemporaryDirectory() as directory:
        constraints = Path(directory) / "package_constraints.txt"
        constraints.write_bytes(body)
        command = [sys.executable, "-m", "pip", "install", "-c", str(constraints)]
        for requirements in argv:
            command += ["-r", requirements]
        print(f"installing under {url}")
        return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

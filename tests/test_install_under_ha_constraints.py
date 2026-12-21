"""Tests for scripts/install_under_ha_constraints.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "install_under_ha_constraints.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("under_ha_constraints", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _load()


def test_url_names_the_installed_release() -> None:
    """The constraints come from the tag of the installed Home Assistant."""
    with patch.object(script, "version", return_value="2026.12.2"):
        assert script.constraints_url() == (
            "https://raw.githubusercontent.com/home-assistant/core/2026.12.2"
            "/homeassistant/package_constraints.txt"
        )


def test_installs_requirement_files_under_the_fetched_constraints() -> None:
    """Every file is installed with one constraint file holding the fetch."""
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b"habluetooth==7.2.1\n"
    seen: dict[str, str] = {}

    def call(command: list[str]) -> int:
        seen["constraints"] = Path(command[command.index("-c") + 1]).read_text()
        seen["command"] = " ".join(command[2:])
        return 0

    with (
        patch.object(script, "version", return_value="2026.12.2"),
        patch.object(script, "urlopen", return_value=response),
        patch.object(script.subprocess, "call", side_effect=call),
    ):
        assert script.main(["a.txt", "b.txt"]) == 0

    assert seen["constraints"] == "habluetooth==7.2.1\n"
    assert seen["command"].startswith("pip install -c ")
    assert seen["command"].endswith("-r a.txt -r b.txt")


def test_fetch_failure_fails() -> None:
    """A fetch that fails is not swallowed."""
    with (
        patch.object(script, "version", return_value="2026.12.2"),
        patch.object(script, "urlopen", side_effect=OSError("down")),
        pytest.raises(OSError),
    ):
        script.main(["a.txt"])


def test_requires_a_requirements_file(capsys: pytest.CaptureFixture[str]) -> None:
    """Without a file there is nothing to install."""
    assert script.main([]) == 2
    assert "usage" in capsys.readouterr().out

"""Tests for scripts/install_under_ha_constraints.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest

import homeassistant

SCRIPT = Path(__file__).parent.parent / "scripts" / "install_under_ha_constraints.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("under_ha_constraints", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _load()


def test_installs_under_the_installed_packages_own_constraints() -> None:
    """Every file is installed under the file Home Assistant ships."""
    commands: list[list[str]] = []
    with patch.object(
        script.subprocess, "call", side_effect=lambda c: commands.append(c) or 0
    ):
        assert script.main(["a.txt", "b.txt"]) == 0

    command = commands[0]
    constraints = Path(command[command.index("-c") + 1])
    assert constraints == Path(homeassistant.__file__).with_name(
        "package_constraints.txt"
    )
    assert constraints.is_file()
    assert command[-4:] == ["-r", "a.txt", "-r", "b.txt"]


def test_a_package_without_the_file_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is installed unconstrained."""
    with (
        patch.object(homeassistant, "__file__", str(tmp_path / "__init__.py")),
        patch.object(script.subprocess, "call") as call,
    ):
        assert script.main(["a.txt"]) == 1
    call.assert_not_called()
    assert "package_constraints.txt" in capsys.readouterr().err


def test_requires_a_requirements_file(capsys: pytest.CaptureFixture[str]) -> None:
    """Without a file there is nothing to install."""
    assert script.main([]) == 2
    assert "usage" in capsys.readouterr().out

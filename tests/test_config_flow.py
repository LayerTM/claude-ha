"""Tests for the Claude config flow (targets 100% coverage)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator, Mapping
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from aiohasupervisor import SupervisorServiceUnavailableError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.claude_ha import addon
from custom_components.claude_ha.const import (
    CONF_ADDON_SLUG,
    CONF_ENGINE,
    CONF_HOST,
    CONF_PORT,
    CONF_TOKEN,
    CONF_USE_ADDON,
    DOMAIN,
)
from custom_components.claude_ha.engines import CLAUDE, CODEX
from homeassistant.components.hassio import AddonError, AddonState
from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import translation
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .conftest import (
    TEST_BASE_URL,
    TEST_HOST,
    TEST_PORT,
    TEST_SLUG,
    TEST_TOKEN,
    make_addon_info,
)

OTHER_SLUG = "local_claude-code"


@pytest.fixture
def mock_on_supervisor() -> Generator[None]:
    """Report that HA runs on the Supervisor and the app slug resolves."""
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[TEST_SLUG],
        ),
    ):
        yield


async def _select_engine(
    hass: HomeAssistant, flow_id: str, engine: str = "claude"
) -> dict[str, Any]:
    """Submit the engine-picker step."""
    return await hass.config_entries.flow.async_configure(
        flow_id, {CONF_ENGINE: engine}
    )


async def _start_and_pick_engine(hass: HomeAssistant) -> dict[str, Any]:
    """Init a user-initiated flow and get past the engine step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "engine"
    return await _select_engine(hass, result["flow_id"])


def _discovery_info(
    token: str = TEST_TOKEN, slug: str = TEST_SLUG
) -> HassioServiceInfo:
    return HassioServiceInfo(
        config={CONF_HOST: TEST_HOST, CONF_PORT: TEST_PORT, CONF_TOKEN: token},
        name="Claude Code",
        slug=slug,
        uuid="1234",
    )


def _store_client(*, add_error: bool = False, reload_error: bool = False) -> MagicMock:
    """Build a Supervisor client mock with an awaitable store."""
    client = MagicMock()
    client.store.add_repository = AsyncMock(
        side_effect=RuntimeError("boom") if add_error else None
    )
    client.store.reload = AsyncMock(
        side_effect=RuntimeError("boom") if reload_error else None
    )
    return client


async def test_user_flow_not_hassio(hass: HomeAssistant) -> None:
    """Without the Supervisor, the flow aborts."""
    with patch("custom_components.claude_ha.config_flow.is_hassio", return_value=False):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_hassio"


async def test_user_flow_shows_engine_step_with_every_engine(
    hass: HomeAssistant,
) -> None:
    """The user-initiated flow asks which agent first, one option per engine row."""
    with patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "engine"
    ((_key, engine_selector),) = result["data_schema"].schema.items()
    assert engine_selector.config["options"] == [
        {"value": "claude", "label": "Claude"},
        {"value": "codex", "label": "Codex"},
    ]


async def test_user_flow_addon_not_found_offers_the_repository(
    hass: HomeAssistant,
) -> None:
    """No slug found for the chosen engine offers to add its repository."""
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
    ):
        result = await _start_and_pick_engine(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_repository"
    assert result["description_placeholders"] == {
        "addon": "Claude Code",
        "repository_url": CLAUDE.repository_url,
    }


async def test_user_flow_can_pick_codex(hass: HomeAssistant) -> None:
    """Picking Codex resolves to Codex's own identity, not Claude's."""
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await _select_engine(hass, result["flow_id"], "codex")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_repository"
    assert result["description_placeholders"] == {
        "addon": "Codex",
        "repository_url": CODEX.repository_url,
    }


async def test_add_repository_declined_aborts(hass: HomeAssistant) -> None:
    """Declining to add the repository aborts without touching the Supervisor."""
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": False}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "repository_not_added"


async def test_add_repository_confirmed_and_found_proceeds(
    hass: HomeAssistant,
    mock_addon_manager: MagicMock,
    mock_status: None,
    mock_setup_entry: MagicMock,
) -> None:
    """Confirming adds the repository, reloads the store, and re-resolves."""
    calls = 0

    async def _find_slugs(_hass: HomeAssistant, engine: Any = None) -> list[str]:
        nonlocal calls
        calls += 1
        return [] if calls == 1 else [TEST_SLUG]

    client = _store_client()
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            side_effect=_find_slugs,
        ),
        patch(
            "custom_components.claude_ha.config_flow.get_supervisor_client",
            return_value=client,
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["step_id"] == "on_supervisor"
    client.store.add_repository.assert_called_once()
    (added,) = client.store.add_repository.call_args[0]
    assert added.repository == CLAUDE.repository_url
    client.store.reload.assert_called_once()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ADDON_SLUG] == TEST_SLUG


async def test_add_repository_confirmed_still_empty_aborts(
    hass: HomeAssistant,
) -> None:
    """Still nothing found after adding the repository: addon_not_found."""
    client = _store_client()
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
        patch(
            "custom_components.claude_ha.config_flow.get_supervisor_client",
            return_value=client,
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_not_found"


async def test_add_repository_confirmed_finds_several_shows_pick_addon(
    hass: HomeAssistant,
) -> None:
    """Adding the repository can surface more than one candidate too."""
    calls = 0

    async def _find_slugs(_hass: HomeAssistant, engine: Any = None) -> list[str]:
        nonlocal calls
        calls += 1
        return [] if calls == 1 else [TEST_SLUG, OTHER_SLUG]

    client = _store_client()
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            side_effect=_find_slugs,
        ),
        patch(
            "custom_components.claude_ha.config_flow.get_supervisor_client",
            return_value=client,
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["step_id"] == "pick_addon"


async def test_add_repository_supervisor_error_aborts(hass: HomeAssistant) -> None:
    """A Supervisor error while adding the repository aborts cleanly."""
    client = _store_client(add_error=True)
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
        patch(
            "custom_components.claude_ha.config_flow.get_supervisor_client",
            return_value=client,
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_get_discovery_info_failed"


async def test_add_repository_reload_error_aborts(hass: HomeAssistant) -> None:
    """A Supervisor error while reloading the store aborts cleanly too."""
    client = _store_client(reload_error=True)
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        patch(
            "custom_components.claude_ha.config_flow.async_find_addon_slugs",
            return_value=[],
        ),
        patch(
            "custom_components.claude_ha.config_flow.get_supervisor_client",
            return_value=client,
        ),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_get_discovery_info_failed"


async def test_user_flow_addon_running(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """Happy path: the app is already running."""
    result = await _start_and_pick_engine(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "on_supervisor"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST: TEST_HOST,
        CONF_PORT: TEST_PORT,
        CONF_TOKEN: TEST_TOKEN,
        CONF_ADDON_SLUG: TEST_SLUG,
        CONF_ENGINE: "claude",
    }
    assert result["result"].unique_id == TEST_SLUG
    assert result["result"].minor_version == 2


async def test_user_flow_addon_required(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """Declining the app aborts the flow."""
    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_required"


async def test_user_flow_addon_info_failed(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """A Supervisor error while reading app info aborts."""
    mock_addon_manager.async_get_addon_info.side_effect = AddonError("boom")
    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_info_failed"


async def _advance_progress(hass: HomeAssistant, result: dict) -> dict:
    """Drive a progress flow to its terminal result.

    Instant mocks let ``async_block_till_done`` chain every progress step in one
    pass, after which the flow is gone; a slower mock pauses at each
    ``SHOW_PROGRESS`` and needs another ``async_configure``. This tolerates both.
    """
    from homeassistant.data_entry_flow import UnknownFlow

    for _ in range(8):
        if result["type"] not in (
            FlowResultType.SHOW_PROGRESS,
            FlowResultType.SHOW_PROGRESS_DONE,
        ):
            return result
        await hass.async_block_till_done()
        try:
            result = await hass.config_entries.flow.async_configure(result["flow_id"])
        except UnknownFlow:
            break
    return result


async def test_user_flow_installs_and_starts(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """A not-installed app is installed, started, then configured."""
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_INSTALLED
    )

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)

    mock_addon_manager.async_schedule_install_addon.assert_called_once()
    mock_addon_manager.async_schedule_start_addon.assert_called_once()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_user_flow_starts_stopped_addon(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """A stopped app is started, then configured."""
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_RUNNING
    )

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)

    mock_addon_manager.async_schedule_start_addon.assert_called_once()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_user_flow_install_fails(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """A failed install aborts."""
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_INSTALLED
    )
    mock_addon_manager.async_schedule_install_addon.side_effect = AddonError("nope")

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_install_failed"
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_user_flow_start_fails(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """A failed start aborts."""
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_RUNNING
    )
    mock_addon_manager.async_schedule_start_addon.side_effect = AddonError("nope")

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_start_failed"
    assert not hass.config_entries.async_entries(DOMAIN)


def _failing_then_done(
    failures: int,
) -> Callable[[], asyncio.Future[None]]:
    """Return a scheduled operation that Supervisor refuses as busy N times."""
    remaining = [failures]

    def _schedule() -> asyncio.Future[None]:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        if remaining[0]:
            remaining[0] -= 1
            err = AddonError("Failed: Supervisor is not ready")
            err.__cause__ = SupervisorServiceUnavailableError("not ready")
            future.set_exception(err)
        else:
            future.set_result(None)
        return future

    return _schedule


@pytest.mark.parametrize(
    ("state", "operation"),
    [
        (AddonState.NOT_INSTALLED, "async_schedule_install_addon"),
        (AddonState.NOT_RUNNING, "async_schedule_start_addon"),
    ],
)
async def test_user_flow_waits_out_a_busy_supervisor(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
    state: AddonState,
    operation: str,
) -> None:
    """A "not ready" that clears by itself does not end the setup."""
    monkeypatch.setattr(addon, "_BUSY_RETRY_INTERVAL", 0)
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(state)
    scheduled = getattr(mock_addon_manager, operation)
    scheduled.side_effect = _failing_then_done(2)

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    await _advance_progress(hass, result)

    assert scheduled.call_count == 3
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.parametrize(
    ("state", "operation", "reason"),
    [
        (
            AddonState.NOT_INSTALLED,
            "async_schedule_install_addon",
            "addon_install_failed",
        ),
        (AddonState.NOT_RUNNING, "async_schedule_start_addon", "addon_start_failed"),
    ],
)
async def test_user_flow_gives_up_on_a_busy_supervisor(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    state: AddonState,
    operation: str,
    reason: str,
) -> None:
    """A Supervisor busy past the bound ends with the same message as before."""
    monkeypatch.setattr(addon, "_BUSY_RETRY_INTERVAL", 0.01)
    monkeypatch.setattr(addon, "_BUSY_RETRY_SECONDS", 0.05)
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(state)
    scheduled = getattr(mock_addon_manager, operation)
    scheduled.side_effect = _failing_then_done(1000)

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert scheduled.call_count > 1


async def test_install_and_start_share_one_busy_budget(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One flow waits for a busy Supervisor on one budget, not one per step."""
    monkeypatch.setattr(addon, "_BUSY_RETRY_INTERVAL", 1 / 128)
    monkeypatch.setattr(addon, "_BUSY_RETRY_SECONDS", 5 / 128)
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_INSTALLED
    )
    install = mock_addon_manager.async_schedule_install_addon
    install.side_effect = _failing_then_done(4)
    start = mock_addon_manager.async_schedule_start_addon
    start.side_effect = _failing_then_done(1000)

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    result = await _advance_progress(hass, result)

    assert result["reason"] == "addon_start_failed"
    # The install took four of the five pauses, which leaves the start two tries.
    assert install.call_count == 5
    assert start.call_count == 2


async def test_user_flow_waits_out_a_busy_start_after_a_long_install(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The install takes its own time; only the busy pauses draw on the budget."""
    monkeypatch.setattr(addon, "_BUSY_RETRY_INTERVAL", 0)
    clock = hass.loop.time
    skipped = [0.0]
    monkeypatch.setattr(hass.loop, "time", lambda: clock() + skipped[0])
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_INSTALLED
    )
    installed = _failing_then_done(0)

    def _long_install() -> asyncio.Future[None]:
        skipped[0] += 90
        return installed()

    mock_addon_manager.async_schedule_install_addon.side_effect = _long_install
    start = mock_addon_manager.async_schedule_start_addon
    start.side_effect = _failing_then_done(2)

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    await _advance_progress(hass, result)

    assert start.call_count == 3
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_user_flow_cannot_connect(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    aioclient_mock,
) -> None:
    """A running app that fails the status check aborts."""
    aioclient_mock.get(f"{TEST_BASE_URL}/api/status", status=500)
    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_finish_options_fallback(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """When discovery info is empty, host/port/token come from app options."""
    mock_addon_manager.async_get_addon_discovery_info.return_value = {}
    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOKEN] == TEST_TOKEN


async def test_finish_discovery_info_failed(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """When neither discovery nor options provide a token, the flow aborts."""
    mock_addon_manager.async_get_addon_discovery_info.return_value = {}
    mock_addon_manager.async_get_addon_info.return_value = make_addon_info()
    mock_addon_manager.async_get_addon_info.return_value.options.clear()

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_get_discovery_info_failed"


async def test_finish_discovery_info_addon_error(
    hass: HomeAssistant, mock_on_supervisor: None, mock_addon_manager: MagicMock
) -> None:
    """A Supervisor error during the options fallback aborts."""
    mock_addon_manager.async_get_addon_discovery_info.side_effect = AddonError("x")
    mock_addon_manager.async_get_addon_info.side_effect = [
        make_addon_info(),
        AddonError("x"),
    ]

    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_get_discovery_info_failed"


async def test_discovery_flow(
    hass: HomeAssistant,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """App discovery skips the engine step and leads straight to confirm."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=_discovery_info()
    )
    assert result["type"] is FlowResultType.FORM
    # Discovery already knows the slug: no "which agent?" step is ever shown.
    assert result["step_id"] == "hassio_confirm"
    # The confirm title/description use {engine} and {addon}; guard both are filled.
    assert result["description_placeholders"]["addon"]
    assert result["description_placeholders"]["engine"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOKEN] == TEST_TOKEN
    assert result["result"].unique_id == TEST_SLUG


async def test_discovery_unsupported_addon(hass: HomeAssistant) -> None:
    """Discovery of an app no engine owns aborts."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=_discovery_info(slug="other_addon"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_addon"


async def test_discovery_updates_existing_entry(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A second discovery updates the token on the existing entry."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_HASSIO},
        data=_discovery_info(token="rotated-token"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_TOKEN] == "rotated-token"


async def test_user_flow_already_configured(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_on_supervisor: None,
    mock_addon_manager: MagicMock,
) -> None:
    """A second user-initiated setup aborts on the existing unique id."""
    mock_config_entry.add_to_hass(hass)
    result = await _start_and_pick_engine(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_ADDON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _on_supervisor_with(slugs: list[str]) -> Any:
    """Patch the app lookup to return ``slugs``."""
    return patch(
        "custom_components.claude_ha.config_flow.async_find_addon_slugs",
        return_value=slugs,
    )


async def test_user_flow_asks_which_addon(
    hass: HomeAssistant,
    mock_addon_manager: MagicMock,
    mock_status: None,
    mock_setup_entry: MagicMock,
) -> None:
    """Two unconfigured apps: the user picks one, it is the one set up."""
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG, OTHER_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "pick_addon"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"addon": OTHER_SLUG}
        )
        assert result["step_id"] == "on_supervisor"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_ADDON: True}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == OTHER_SLUG
    assert result["data"][CONF_ADDON_SLUG] == OTHER_SLUG


async def test_user_flow_skips_the_configured_addon(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_addon_manager: MagicMock,
    mock_status: None,
    mock_setup_entry: MagicMock,
) -> None:
    """Two apps, one already set up: the other is the only choice."""
    mock_config_entry.add_to_hass(hass)
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG, OTHER_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
        assert result["step_id"] == "on_supervisor"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_ADDON: True}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == OTHER_SLUG


async def test_user_flow_every_addon_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Several apps, all set up: nothing is left to add."""
    mock_config_entry.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, unique_id=OTHER_SLUG).add_to_hass(hass)
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG, OTHER_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def _placeholders_used_in(rendered: Mapping[str, str], *prefixes: str) -> set[str]:
    """Union of every ``{...}`` name in the rendered strings under ``prefixes``."""

    def _under_a_prefix(full_key: str) -> bool:
        return any(
            full_key == prefix or full_key.startswith(f"{prefix}.")
            for prefix in prefixes
        )

    found: set[str] = set()
    for full_key, text in rendered.items():
        if _under_a_prefix(full_key):
            found.update(_PLACEHOLDER_RE.findall(text))
    return found


async def test_step_placeholders_match_their_own_strings(
    hass: HomeAssistant,
    mock_addon_manager: MagicMock,
    mock_status: None,
) -> None:
    """Every step supplies exactly the placeholders its own strings ask for.

    Regression: 1.13.0 added ``{engine}`` to several step strings (title,
    description, data, data_description, progress) but updated only one of
    the steps that render them (``add_repository``). The others -- including
    ``hassio_confirm``, the one most installs actually see -- kept supplying
    only ``{addon}``, so Home Assistant's frontend rendered a raw formatjs
    MISSING_VALUE error instead of the step text. Reading this test's
    intent: temporarily drop ``"engine"`` from any one step's
    ``description_placeholders`` in config_flow.py and this test is the one
    that catches it, without a per-step assertion to remember to add.
    """
    rendered = await translation.async_get_translations(
        hass, "en", "config", {DOMAIN}, config_flow=True
    )

    def required(step_id: str, *, progress: bool = False) -> set[str]:
        prefixes = [f"component.claude_ha.config.step.{step_id}"]
        if progress:
            prefixes.append(f"component.claude_ha.config.progress.{step_id}")
        return _placeholders_used_in(rendered, *prefixes)

    def shown(result: dict[str, Any]) -> set[str]:
        return set(result.get("description_placeholders") or {})

    with patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["step_id"] == "engine"
    assert shown(result) == required("engine")

    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([]),
    ):
        result = await _start_and_pick_engine(hass)
    assert result["step_id"] == "add_repository"
    assert shown(result) == required("add_repository")

    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG, OTHER_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
    assert result["step_id"] == "pick_addon"
    assert shown(result) == required("pick_addon")

    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
    assert result["step_id"] == "on_supervisor"
    assert shown(result) == required("on_supervisor")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=_discovery_info(slug=TEST_SLUG)
    )
    assert result["step_id"] == "hassio_confirm"
    assert shown(result) == required("hassio_confirm")

    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_INSTALLED
    )
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([TEST_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_ADDON: True}
        )
        assert result["step_id"] == "install_addon"
        assert shown(result) == required("install_addon", progress=True)
        result = await _advance_progress(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    mock_addon_manager.async_get_addon_info.return_value = make_addon_info(
        AddonState.NOT_RUNNING
    )
    with (
        patch("custom_components.claude_ha.config_flow.is_hassio", return_value=True),
        _on_supervisor_with([OTHER_SLUG]),
    ):
        result = await _start_and_pick_engine(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_ADDON: True}
        )
        assert result["step_id"] == "start_addon"
        assert shown(result) == required("start_addon", progress=True)
        result = await _advance_progress(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY

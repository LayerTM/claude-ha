"""The area a conversation turn was spoken from, sent with its reads."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.claude_ha.const import DOMAIN
from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import (
    async_expose_entity,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.setup import async_setup_component

from .conftest import (
    ACCOUNT_LIMITS_PAYLOAD,
    LEGACY_STATUS_PAYLOAD,
    PROMPT_PAYLOAD,
    REQUEST_FIELDS,
    STATUS_PAYLOAD,
    TEST_BASE_URL,
    USAGE_PAYLOAD,
    setup_integration,
)

_URL = f"{TEST_BASE_URL}/api/prompt"
_ANNOUNCED = {**STATUS_PAYLOAD, "request_fields": [*REQUEST_FIELDS, "area"]}


async def _setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    status: dict[str, Any] = _ANNOUNCED,
    answer: dict[str, Any] = PROMPT_PAYLOAD,
) -> None:
    aioclient_mock.get(f"{TEST_BASE_URL}/api/status", json=status)
    aioclient_mock.get(f"{TEST_BASE_URL}/api/usage", json=USAGE_PAYLOAD)
    aioclient_mock.get(
        f"{TEST_BASE_URL}/api/account_limits", json=ACCOUNT_LIMITS_PAYLOAD
    )
    aioclient_mock.post(_URL, json=answer)
    await setup_integration(hass, entry)


async def _converse(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    *,
    satellite_id: str | None = None,
    device_id: str | None = None,
    text: str = "turn on the light",
) -> list[dict[str, Any]]:
    """Say ``text`` and return the bodies posted to the app."""
    agent_id = er.async_get(hass).async_get_entity_id(
        "conversation", DOMAIN, entry.entry_id
    )
    assert agent_id is not None
    await conversation.async_converse(
        hass,
        text,
        None,
        Context(user_id="u"),
        agent_id=agent_id,
        satellite_id=satellite_id,
        device_id=device_id,
    )
    return [c[2] for c in aioclient_mock.mock_calls if c[0] == "POST"]


def _area(hass: HomeAssistant, name: str) -> str:
    return ar.async_get(hass).async_create(name).id


def _device(hass: HomeAssistant, area: str | None, key: str = "sat") -> str:
    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=owner.entry_id, identifiers={("test", key)}
    )
    registry.async_update_device(device.id, area_id=area)
    return device.id


def _satellite(
    hass: HomeAssistant, area: str | None, device_id: str | None = None
) -> str:
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "assist_satellite",
        "test",
        "sat",
        device_id=device_id,
        original_name="Satellite",
    )
    registry.async_update_entity(entry.entity_id, area_id=area)
    return entry.entity_id


async def test_the_satellites_own_area_wins(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    await _setup(hass, mock_config_entry, aioclient_mock)
    device_id = _device(hass, _area(hass, "Hall"))
    satellite = _satellite(hass, _area(hass, "Kitchen"), device_id)
    body = (
        await _converse(
            hass,
            mock_config_entry,
            aioclient_mock,
            satellite_id=satellite,
            device_id=device_id,
        )
    )[-1]
    assert body["area"] == "Kitchen"
    assert body["prompt"] == "turn on the light"


@pytest.mark.parametrize("via", ["satellite", "device", "satellite_without_any"])
async def test_the_device_gives_the_area(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    via: str,
) -> None:
    """The satellite's device, or the device the turn came from."""
    await _setup(hass, mock_config_entry, aioclient_mock)
    device_id = _device(hass, _area(hass, "Office"))
    satellite = None
    if via == "satellite":
        satellite = _satellite(hass, None, device_id)
    elif via == "satellite_without_any":
        satellite = _satellite(hass, None)
    body = (
        await _converse(
            hass,
            mock_config_entry,
            aioclient_mock,
            satellite_id=satellite,
            device_id=None if via == "satellite" else device_id,
        )
    )[-1]
    assert body["area"] == "Office"


async def test_no_area_anywhere_sends_none(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    await _setup(hass, mock_config_entry, aioclient_mock)
    device_id = _device(hass, None)
    satellite = _satellite(hass, None, device_id)
    for kwargs in ({"satellite_id": satellite, "device_id": device_id}, {}):
        body = (await _converse(hass, mock_config_entry, aioclient_mock, **kwargs))[-1]
        assert "area" not in body


@pytest.mark.parametrize(
    "status",
    [STATUS_PAYLOAD, LEGACY_STATUS_PAYLOAD],
    ids=["not_listed", "no_list"],
)
async def test_an_app_that_does_not_list_area_is_not_sent_it(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    status: dict[str, Any],
) -> None:
    await _setup(hass, mock_config_entry, aioclient_mock, status)
    satellite = _satellite(hass, _area(hass, "Kitchen"))
    body = (
        await _converse(hass, mock_config_entry, aioclient_mock, satellite_id=satellite)
    )[-1]
    assert "area" not in body


@pytest.mark.parametrize(
    "name",
    [
        "x" * 81,
        "Kit\nchen",
        "Kit\tchen",
        "Kit\x07chen",
        "Kit\u2028chen",
        "\u200b\u202e",
    ],
    ids=["long", "newline", "tab", "control", "line_separator", "invisible"],
)
async def test_a_name_the_app_would_refuse_is_left_out(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    name: str,
) -> None:
    await _setup(hass, mock_config_entry, aioclient_mock)
    satellite = _satellite(hass, _area(hass, name))
    body = (
        await _converse(hass, mock_config_entry, aioclient_mock, satellite_id=satellite)
    )[-1]
    assert "area" not in body
    assert body["prompt"] == "turn on the light"


async def test_a_name_of_80_characters_is_sent(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    await _setup(hass, mock_config_entry, aioclient_mock)
    satellite = _satellite(hass, _area(hass, "😀" * 80))
    body = (
        await _converse(hass, mock_config_entry, aioclient_mock, satellite_id=satellite)
    )[-1]
    assert body["area"] == "😀" * 80


async def test_the_write_after_a_read_carries_no_area(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    hass.states.async_set("light.kitchen", "off")
    await async_setup_component(hass, "homeassistant", {})
    async_expose_entity(hass, "conversation", "light.kitchen", True)
    answer = {
        **PROMPT_PAYLOAD,
        "proposal": {
            "summary": "Turn on the light",
            "intents": [
                {"intent": "HassTurnOn", "targets": ["light.kitchen"], "risk": "low"}
            ],
            "risk": "low",
        },
    }
    await _setup(hass, mock_config_entry, aioclient_mock, answer=answer)
    satellite = _satellite(hass, _area(hass, "Kitchen"))
    read, write = (
        await _converse(hass, mock_config_entry, aioclient_mock, satellite_id=satellite)
    )[-2:]
    assert (read["mode"], read["area"]) == ("read", "Kitchen")
    assert write["mode"] == "write"
    assert "area" not in write


async def test_an_automation_change_read_carries_the_area(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other read of a turn: editing an existing automation."""
    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.find_automations",
        lambda hass, query: [SimpleNamespace(config_id="1", name="porch")],
    )
    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config",
        AsyncMock(return_value={"alias": "porch"}),
    )
    status = {
        **STATUS_PAYLOAD,
        "request_fields": [*REQUEST_FIELDS, "edit_automation", "area"],
    }
    await _setup(hass, mock_config_entry, aioclient_mock, status)
    satellite = _satellite(hass, _area(hass, "Kitchen"))
    body = (
        await _converse(
            hass,
            mock_config_entry,
            aioclient_mock,
            satellite_id=satellite,
            text="change my porch automation to run at ten",
        )
    )[-1]
    assert body["edit_automation"]
    assert body["area"] == "Kitchen"


async def test_a_web_answer_carries_no_area(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    status = {**STATUS_PAYLOAD, "request_fields": [*REQUEST_FIELDS, "web", "area"]}
    await _setup(hass, mock_config_entry, aioclient_mock, status)
    await hass.services.async_call(
        DOMAIN,
        "ask",
        {"prompt": "news?", "web": True},
        blocking=True,
        return_response=True,
    )
    body = [c[2] for c in aioclient_mock.mock_calls if c[0] == "POST"][-1]
    assert body["web"] is True
    assert "area" not in body

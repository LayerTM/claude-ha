"""The camera list offered to an app that announces ``cameras``."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.claude_ha.api import ClaudeClient
from custom_components.claude_ha.const import CONF_CAMERA_VISION, DOMAIN
from custom_components.claude_ha.engines import CLAUDE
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
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .conftest import (
    ACCOUNT_LIMITS_PAYLOAD,
    PROMPT_PAYLOAD,
    REQUEST_FIELDS,
    STATUS_PAYLOAD,
    TEST_BASE_URL,
    TEST_TOKEN,
    USAGE_PAYLOAD,
    setup_integration,
)

_URL = f"{TEST_BASE_URL}/api/prompt"
# No word of it is in the legacy cue list: the model decides whether to look.
_QUESTION = "Ist jemand im Hof?"


def _camera(
    hass: HomeAssistant, entity_id: str, name: str, *, exposed: bool = True
) -> None:
    hass.states.async_set(entity_id, "idle", {"friendly_name": name})
    async_expose_entity(hass, "conversation", entity_id, exposed)


async def _ask(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    text: str = _QUESTION,
    *,
    announced: bool = True,
    vision_on: bool = True,
) -> dict[str, Any]:
    """Ask the conversation agent and return the body it posted."""
    fields = [*REQUEST_FIELDS, "cameras"] if announced else REQUEST_FIELDS
    aioclient_mock.get(
        f"{TEST_BASE_URL}/api/status",
        json={**STATUS_PAYLOAD, "request_fields": fields},
    )
    aioclient_mock.get(f"{TEST_BASE_URL}/api/usage", json=USAGE_PAYLOAD)
    aioclient_mock.get(
        f"{TEST_BASE_URL}/api/account_limits", json=ACCOUNT_LIMITS_PAYLOAD
    )
    aioclient_mock.post(_URL, json=PROMPT_PAYLOAD)
    await setup_integration(hass, entry)
    if vision_on:
        hass.config_entries.async_update_entry(
            entry, options={CONF_CAMERA_VISION: True}
        )
    agent_id = er.async_get(hass).async_get_entity_id(
        "conversation", DOMAIN, entry.entry_id
    )
    assert agent_id is not None
    await conversation.async_converse(
        hass, text, None, Context(user_id="u"), agent_id=agent_id
    )
    return [c for c in aioclient_mock.mock_calls if c[0] == "POST"][-1][2]


async def test_a_question_without_cue_words_sends_every_exposed_camera(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """One entry per exposed camera, by name; an unexposed one is never in it."""
    _camera(hass, "camera.yard", "Hof")
    _camera(hass, "camera.door", "Eingang")
    _camera(hass, "camera.bedroom", "Schlafzimmer", exposed=False)

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [
        {"entity_id": "camera.door", "name": "Eingang"},
        {"entity_id": "camera.yard", "name": "Hof"},
    ]
    assert "image_entity" not in body


async def test_channels_collapse_and_carry_the_area_and_aliases(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A physical camera is one entry, named as a person names it."""
    mock_config_entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Front\nyard")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=mock_config_entry.entry_id,
        identifiers={(DOMAIN, "cam")},
    )
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    registry = er.async_get(hass)
    for channel in ("High", "Low"):
        entry = registry.async_get_or_create(
            "camera",
            "test",
            channel,
            device_id=device.id,
            suggested_object_id=f"yard_{channel.lower()}",
        )
        registry.async_update_entity(entry.entity_id, aliases=["Hof"])
        _camera(hass, entry.entity_id, f"G4 Instant {channel} Resolution Channel")

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [
        {
            "entity_id": "camera.yard_high",
            "name": "G4 Instant, Hof",
            "area": "Front yard",
        }
    ]


async def test_names_stay_one_line_within_the_bound(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """``name`` and ``area`` are one line of at most 80 characters."""
    mock_config_entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("a" * 100)
    entry = er.async_get(hass).async_get_or_create(
        "camera", "test", "long", suggested_object_id="long"
    )
    er.async_get(hass).async_update_entity(
        entry.entity_id, area_id=area.id, aliases=["b" * 100]
    )
    _camera(hass, entry.entity_id, "Front\n  door " + "x" * 100)

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [
        {
            "entity_id": "camera.long",
            "name": ("Front door " + "x" * 100)[:80],
            "area": "a" * 80,
        }
    ]


async def test_more_than_32_cameras_send_the_first_32_by_name(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The list is bounded, and the cut is logged once."""
    caplog.set_level(logging.DEBUG, logger="custom_components.claude_ha")
    for number in range(40):
        _camera(hass, f"camera.c{number}", f"Cam {39 - number:02}")

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert [camera["name"] for camera in body["cameras"]] == [
        f"Cam {number:02}" for number in range(32)
    ]
    assert len([r for r in caplog.records if "first 32" in r.message]) == 1


async def test_no_exposed_camera_sends_no_list(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An empty list is invalid, so the field is left out."""
    _camera(hass, "camera.bedroom", "Schlafzimmer", exposed=False)

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert "cameras" not in body
    assert "image_entity" not in body


async def test_an_app_without_the_field_still_gets_image_entity(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Updating the integration first loses no vision."""
    _camera(hass, "camera.door", "Eingang")

    body = await _ask(
        hass, mock_config_entry, aioclient_mock, "who's at the door?", announced=False
    )

    assert body["image_entity"] == "camera.door"
    assert "cameras" not in body


async def test_vision_off_sends_neither(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Vision is opt-in."""
    _camera(hass, "camera.door", "Eingang")

    body = await _ask(
        hass, mock_config_entry, aioclient_mock, "who's at the door?", vision_on=False
    )

    assert "cameras" not in body
    assert "image_entity" not in body


async def test_client_never_sends_the_list_to_an_app_without_the_field(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """An app that predates ``request_fields`` would refuse the unknown key."""
    aioclient_mock.post(_URL, json=PROMPT_PAYLOAD)
    client = ClaudeClient(
        async_get_clientsession(hass), TEST_BASE_URL, TEST_TOKEN, engine=CLAUDE
    )

    cameras = [{"entity_id": "camera.door", "name": "Eingang"}]
    async for _ in client.async_prompt_stream("hi", cameras=cameras):
        pass

    assert "cameras" not in aioclient_mock.mock_calls[0][2]


def _channel(
    hass: HomeAssistant,
    device_id: str,
    key: str,
    name: str,
    *,
    alias: str | None = None,
    exposed: bool = True,
) -> str:
    """Add one camera entity of a device."""
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "camera", "test", key, device_id=device_id, suggested_object_id=key
    )
    if alias is not None:
        registry.async_update_entity(entry.entity_id, aliases=[alias])
    _camera(hass, entry.entity_id, name, exposed=exposed)
    return entry.entity_id


def _device(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    entry.add_to_hass(hass)
    return (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, "cam")}
        )
        .id
    )


async def test_control_and_format_characters_never_reach_the_app(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """One bad label would make the app refuse the whole question."""
    mock_config_entry.add_to_hass(hass)
    areas = ar.async_get(hass)
    bad = areas.async_create("Por\x07ch")
    blank = areas.async_create("\ufeff\x00")
    registry = er.async_get(hass)
    for key, area, name, aliases in (
        ("door", bad, "Door\x00\x00", ["x\x00y", "\x1b"]),
        ("nameless", blank, "\ufeff", []),
    ):
        entry = registry.async_get_or_create(
            "camera", "test", key, suggested_object_id=key
        )
        registry.async_update_entity(entry.entity_id, area_id=area.id, aliases=aliases)
        _camera(hass, entry.entity_id, name)

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [
        {"entity_id": "camera.nameless", "name": "camera.nameless"},
        {"entity_id": "camera.door", "name": "Door, x y", "area": "Por ch"},
    ]


async def test_a_camera_the_app_would_refuse_is_left_out(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An object id over the app's bound costs that camera, not the list."""
    _camera(hass, "camera." + "a" * 121, "Aaa")
    _camera(hass, "camera." + "b" * 120, "Bbb")

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert [camera["name"] for camera in body["cameras"]] == ["Bbb"]


async def test_two_lenses_of_one_device_are_two_cameras(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Only channels with one name are one camera."""
    device = _device(hass, mock_config_entry)
    _channel(hass, device, "duo_0", "Duo Lens 0", alias="garden")
    _channel(hass, device, "duo_1", "Duo Lens 1", alias="driveway")

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert [camera["name"] for camera in body["cameras"]] == [
        "Duo Lens 0, garden",
        "Duo Lens 1, driveway",
    ]


async def test_aliases_of_every_exposed_channel_are_kept(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The channel that is not sent gives its aliases to the one that is."""
    device = _device(hass, mock_config_entry)
    _channel(hass, device, "y_high", "Yard High Resolution Channel", alias="lawn")
    _channel(hass, device, "y_low", "Yard Low Resolution Channel", alias="pool cam")
    _channel(
        hass,
        device,
        "y_medium",
        "Yard Medium Resolution Channel",
        alias="secret",
        exposed=False,
    )

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [
        {"entity_id": "camera.y_high", "name": "Yard, lawn, pool cam"}
    ]


async def test_exposure_is_applied_before_channels_collapse(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An unexposed preferred channel does not take the camera with it."""
    device = _device(hass, mock_config_entry)
    _channel(
        hass,
        device,
        "y_high",
        "Yard High Resolution Channel",
        alias="secret",
        exposed=False,
    )
    _channel(hass, device, "y_low", "Yard Low Resolution Channel", alias="pool cam")

    body = await _ask(hass, mock_config_entry, aioclient_mock)

    assert body["cameras"] == [{"entity_id": "camera.y_low", "name": "Yard, pool cam"}]


async def test_client_refuses_both_camera_fields(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The app takes one of them; the client sends nothing with both."""
    client = ClaudeClient(
        async_get_clientsession(hass), TEST_BASE_URL, TEST_TOKEN, engine=CLAUDE
    )
    stream = client.async_prompt_stream(
        "hi",
        image_entity="camera.door",
        cameras=[{"entity_id": "camera.door", "name": "Door"}],
    )

    with pytest.raises(ValueError, match="never both"):
        await anext(stream)

    assert not aioclient_mock.mock_calls

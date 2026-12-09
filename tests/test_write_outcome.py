"""A write is reported from what the home did, and a voice turn hears it.

The turns run the way an Assist pipeline runs them for a voice satellite: the
chat log is opened with the pipeline's delta listener, and what the satellite
says is worked out as ``homeassistant/components/assist_pipeline/
default_pipeline.py`` does — once the assistant's streamed text passes
``STREAM_RESPONSE_CHARS`` the text-to-speech engine speaks the streamed deltas,
otherwise the result's speech.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.claude_ha import outcome
from custom_components.claude_ha.const import CONF_AUTO_EXECUTE, DOMAIN
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er, intent

from .conftest import TEST_BASE_URL, get_chat_session, setup_integration

try:
    from homeassistant.components.assist_pipeline.default_pipeline import (
        STREAM_RESPONSE_CHARS,
    )
except ImportError:  # Home Assistant before 2026.12 kept the pipeline in one module.
    from homeassistant.components.assist_pipeline.pipeline import (
        STREAM_RESPONSE_CHARS,
    )

_URL = f"{TEST_BASE_URL}/api/prompt"
_NDJSON = {"Content-Type": "application/x-ndjson"}
_SATELLITE = "assist_satellite.hallway"

PORCH = "switch.front_porch"
DOOR_1 = "light.front_door_1"
DOOR_2 = "light.front_door_2"

# The model only proposes; what it streams reads like a question either way.
_STREAMED = (
    "I can turn off both front door lights once you confirm; "
    "the porch light is already off."
)


@pytest.fixture(autouse=True)
def short_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wait a moment, not seconds, for a target that never gets there."""
    monkeypatch.setattr(outcome, "SETTLE_SECONDS", 0.05)


def _lights(hass: HomeAssistant, *, door: str, porch: str) -> None:
    hass.states.async_set(PORCH, porch, {"friendly_name": "Front porch"})
    hass.states.async_set(DOOR_1, door, {"friendly_name": "Front door 1"})
    hass.states.async_set(DOOR_2, door, {"friendly_name": "Front door 2"})


def _read(summary: str, intents: list[dict[str, Any]], streamed: str) -> str:
    """Return a streamed read: the model's words as deltas, then its proposal."""
    lines = [{"type": "delta", "text": streamed}]
    lines.append(
        {
            "type": "done",
            "text": streamed,
            "proposal": {"summary": summary, "intents": intents},
            "tools_used": [],
            "truncated": False,
        }
    )
    return "".join(json.dumps(line) + "\n" for line in lines)


def _answer_ok(intents: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the app's answer when Home Assistant accepted every action."""
    actions = [
        {"intent": item["intent"], "target": target, "ok": True}
        for item in intents
        for target in item["targets"]
    ]
    return {
        "status": 200,
        "json": {
            "text": "",
            "proposal": None,
            "tools_used": sorted({item["intent"] for item in intents}),
            "truncated": False,
            "actions": actions,
        },
    }


def _app(
    aioclient_mock: AiohttpClientMocker,
    summary: str,
    intents: list[dict[str, Any]],
    home: Callable[[], None],
    streamed: str = _STREAMED,
) -> None:
    """Answer the read with a proposal; on the write, ``home`` acts, then ok."""

    async def _side_effect(
        method: str, url: str, data: dict
    ) -> AiohttpClientMockResponse:
        if data.get("mode") == "write":
            assert data["intents"] == intents
            home()
            return AiohttpClientMockResponse(method, url, **_answer_ok(intents))
        return AiohttpClientMockResponse(
            method, url, text=_read(summary, intents, streamed), headers=_NDJSON
        )

    aioclient_mock.post(_URL, side_effect=_side_effect)


def _agent(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "conversation", DOMAIN, entry.entry_id
    )
    assert entity_id is not None
    return entity_id


class Satellite:
    """A voice satellite's turns, as the Assist pipeline runs them."""

    def __init__(self, hass: HomeAssistant, agent_id: str) -> None:
        """Talk to ``agent_id`` in one pipeline conversation."""
        self.hass = hass
        self.agent_id = agent_id
        # A conversation id the pipeline already holds a session for; a fresh
        # ULID would be replaced, and the turn would run in another chat log.
        self.conversation_id = "hallway-satellite"
        self.context = Context()

    async def say(self, text: str) -> tuple[conversation.ConversationResult, str]:
        """Return the turn's result and what the satellite says aloud."""
        deltas: list[dict[str, Any]] = []
        user_input = conversation.ConversationInput(
            text=text,
            context=self.context,
            conversation_id=self.conversation_id,
            device_id=None,
            satellite_id=_SATELLITE,
            language="en",
            agent_id=self.agent_id,
        )
        with (
            get_chat_session(self.hass, self.conversation_id, self.context) as session,
            conversation.async_get_chat_log(
                self.hass,
                session,
                user_input,
                chat_log_delta_listener=lambda _log, delta: deltas.append(delta),
            ),
        ):
            result = await conversation.async_converse(
                self.hass,
                text,
                self.conversation_id,
                self.context,
                language="en",
                agent_id=self.agent_id,
                satellite_id=_SATELLITE,
            )
        return result, _aloud(deltas, result)


def _aloud(
    deltas: list[dict[str, Any]], result: conversation.ConversationResult
) -> str:
    """Return what the pipeline speaks for these assistant deltas and result."""
    spoken = ""
    role = None
    streamed_chars = 0
    for delta in deltas:
        if new_role := delta.get("role"):
            role = new_role
            if role == "assistant" and spoken and not spoken[-1].isspace():
                spoken += " "
        if role != "assistant":
            continue
        if content := delta.get("content"):
            spoken += content
            streamed_chars += len(content)
    if streamed_chars > STREAM_RESPONSE_CHARS:
        return spoken
    return str(result.response.speech["plain"]["speech"])


async def test_voice_auto_write_that_changed_nothing_is_not_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Accepted by Home Assistant but the lights stayed on: said, never "Done"."""
    _lights(hass, door="on", porch="off")
    intents = [{"intent": "HassTurnOff", "targets": [DOOR_1, DOOR_2], "risk": "low"}]
    _app(aioclient_mock, "Turn off both front door lights", intents, lambda: None)
    await setup_integration(hass, mock_config_entry)

    result, aloud = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "Front lights off"
    )

    speech = result.response.speech["plain"]["speech"]
    assert not speech.startswith("Done")
    assert speech == (
        "Not done: Turn off both front door lights. Failed: Front door 1 "
        "(did not turn off); Front door 2 (did not turn off)."
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR
    assert [target.id for target in result.response.failed_results] == [
        DOOR_1,
        DOOR_2,
    ]
    # The satellite already streamed the model's words; the verdict follows them.
    assert aloud == f"{_STREAMED} {speech}"


async def test_voice_on_then_off_reports_the_lights_that_stayed_on(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """On then off, but the lights only went on: the outcome names them."""
    _lights(hass, door="off", porch="off")
    targets = [PORCH, DOOR_1, DOOR_2]
    intents = [
        {"intent": "HassTurnOn", "targets": targets, "risk": "low"},
        {"intent": "HassTurnOff", "targets": targets, "risk": "low"},
    ]

    def _home() -> None:
        # What the issue measured: the porch went on then off, the two lights
        # took their commands out of order and ended on.
        hass.states.async_set(PORCH, "on", {"friendly_name": "Front porch"})
        hass.states.async_set(PORCH, "off", {"friendly_name": "Front porch"})
        hass.states.async_set(DOOR_1, "on", {"friendly_name": "Front door 1"})
        hass.states.async_set(DOOR_2, "on", {"friendly_name": "Front door 2"})

    # The model's summary ends with its own full stop; the reply does not repeat it.
    _app(aioclient_mock, "Turn the front lights on, then off.", intents, _home)
    await setup_integration(hass, mock_config_entry)

    result, aloud = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "Turn front door and front porch lights on and then turn them off"
    )

    speech = result.response.speech["plain"]["speech"]
    assert speech == (
        "Not done: Turn the front lights on, then off. Failed: Front door 1 "
        "(did not turn off); Front door 2 (did not turn off). "
        "Went through: Front porch."
    )
    assert [target.id for target in result.response.success_results] == [PORCH]
    assert aloud.endswith(speech)


async def test_write_waits_for_a_slow_device(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A device that follows after the answer still counts, every step in order."""
    monkeypatch.setattr(outcome, "SETTLE_SECONDS", 5)
    _lights(hass, door="off", porch="off")
    intents = [
        {"intent": "HassTurnOn", "targets": [DOOR_1], "risk": "low"},
        {"intent": "HassTurnOff", "targets": [DOOR_1], "risk": "low"},
    ]

    def _home() -> None:
        def _follow(state: str, delay: float) -> None:
            hass.loop.call_later(
                delay,
                lambda: hass.states.async_set(
                    DOOR_1, state, {"friendly_name": "Front door 1"}
                ),
            )

        _follow("on", 0.01)
        _follow("off", 0.02)

    _app(aioclient_mock, "Blink the front door light", intents, _home)
    await setup_integration(hass, mock_config_entry)

    result, _aloud_text = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "Blink the front door light"
    )

    assert result.response.speech["plain"]["speech"] == (
        "Done: Blink the front door light"
    )
    assert result.response.response_type is intent.IntentResponseType.ACTION_DONE
    assert [target.id for target in result.response.success_results] == [DOOR_1]


async def test_off_on_an_already_off_target_is_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A target already in the asked state is done without waiting for a change."""
    _lights(hass, door="off", porch="off")
    intents = [{"intent": "HassTurnOff", "targets": [DOOR_1], "risk": "low"}]
    _app(aioclient_mock, "Turn off the front door light", intents, lambda: None)
    await setup_integration(hass, mock_config_entry)

    result, _aloud_text = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "front door light off"
    )

    assert result.response.speech["plain"]["speech"] == (
        "Done: Turn off the front door light"
    )


async def test_target_without_an_on_off_state_keeps_home_assistants_answer(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A state that is not on/off (a cover) cannot be read as the outcome."""
    hass.states.async_set("cover.blind", "closed", {"device_class": "shade"})
    hass.states.async_set("light.front_door_1", "off")
    intents = [
        {"intent": "HassTurnOn", "targets": ["cover.blind"], "risk": "low"},
        {"intent": "HassLightSet", "targets": [DOOR_1], "risk": "low"},
    ]
    _app(aioclient_mock, "Open the blind", intents, lambda: None)
    await setup_integration(hass, mock_config_entry)

    result, _aloud_text = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "open the blind"
    )

    assert result.response.speech["plain"]["speech"] == "Done: Open the blind"


async def test_target_that_goes_away_is_not_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A target removed while the write runs never showed the asked state."""
    _lights(hass, door="on", porch="off")
    intents = [{"intent": "HassTurnOff", "targets": [DOOR_1], "risk": "low"}]
    _app(
        aioclient_mock,
        "Turn off the front door light",
        intents,
        lambda: hass.states.async_remove(DOOR_1),
    )
    await setup_integration(hass, mock_config_entry)

    result, _aloud_text = await Satellite(hass, _agent(hass, mock_config_entry)).say(
        "front door light off"
    )

    assert result.response.speech["plain"]["speech"] == (
        f"Not done: Turn off the front door light. Failed: {DOOR_1} (did not turn off)."
    )


async def test_voice_confirmation_asks_and_keeps_listening(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """With auto-execute off a satellite hears a question and can answer yes."""
    _lights(hass, door="on", porch="off")
    intents = [{"intent": "HassTurnOff", "targets": [DOOR_1, DOOR_2], "risk": "low"}]

    def _home() -> None:
        hass.states.async_set(DOOR_1, "off", {"friendly_name": "Front door 1"})
        hass.states.async_set(DOOR_2, "off", {"friendly_name": "Front door 2"})

    _app(aioclient_mock, "Turn off both front door lights", intents, _home)
    await setup_integration(hass, mock_config_entry)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_AUTO_EXECUTE: False}
    )
    satellite = Satellite(hass, _agent(hass, mock_config_entry))

    asked, aloud = await satellite.say("Front lights off")

    question = "Turn off both front door lights. Shall I go ahead, yes or no?"
    assert asked.response.speech["plain"]["speech"] == question
    assert aloud == f"{_STREAMED} {question}"
    assert asked.continue_conversation is True

    done, _aloud_text = await satellite.say("yes")

    assert done.response.speech["plain"]["speech"] == (
        "Done: Turn off both front door lights"
    )
    assert done.continue_conversation is False
    assert hass.states.get(DOOR_1).state == "off"


@pytest.mark.parametrize(
    "path",
    sorted(
        [
            *(Path(__file__).parents[1] / "custom_components" / DOMAIN).glob(
                "strings.json"
            ),
            *(Path(__file__).parents[1] / "custom_components" / DOMAIN).glob(
                "translations/*.json"
            ),
        ]
    ),
    ids=lambda path: path.name,
)
async def test_every_spoken_confirmation_keeps_the_satellite_listening(
    hass: HomeAssistant, path: Path
) -> None:
    """Each language's spoken confirmation is a question to Home Assistant.

    ``ChatLog.continue_conversation`` is what keeps a satellite listening after
    a reply; it is asked here, rather than its rule repeated.
    """
    message = json.loads(path.read_text(encoding="utf-8"))["exceptions"][
        "confirm_spoken"
    ]["message"]
    chat_log = conversation.ChatLog(hass, "confirmation")
    chat_log.async_add_assistant_content_without_tools(
        conversation.AssistantContent(
            agent_id="conversation.claude",
            content=message.format(summary="Turn off the light"),
        )
    )
    assert chat_log.continue_conversation

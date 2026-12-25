"""Tests for the Claude conversation agent."""

from __future__ import annotations

from datetime import timedelta
import json
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.claude_ha.api import (
    ClaudeAuthExpiredError,
    ClaudeError,
    Proposal,
)
from custom_components.claude_ha.confirm import CHAT_PENDING_TTL, DATA_PENDING_CHAT
from custom_components.claude_ha.const import (
    DOMAIN,
    HEADER_CALLER,
    ISSUE_SIGNIN_EXPIRED,
)
from custom_components.claude_ha.conversation import (
    _delete_query,
    _modify_query,
    _render_automation_draft,
    _render_proposal,
    _spoken_confirm,
)
from custom_components.claude_ha.engines import CLAUDE
from custom_components.claude_ha.issues import entry_issue_id
from custom_components.claude_ha.replies import Words
from homeassistant.components import conversation
from homeassistant.const import ATTR_SUPPORTED_FEATURES
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import (
    entity_registry as er,
    intent,
    issue_registry as ir,
    llm,
)

from .conftest import (
    LEGACY_STATUS_PAYLOAD,
    OWNER_CHECKED,
    PROMPT_PAYLOAD,
    TEST_BASE_URL,
    USAGE_PAYLOAD,
    assert_turn_of_other_user,
    get_chat_session,
    setup_integration,
)

# A voice satellite entity id — HA sets this on ConversationInput only for turns
# that arrive through an assist_satellite (audio in, TTS out).
VOICE_SATELLITE = "assist_satellite.kitchen"


_EN = Words({})


def _post_count(aioclient_mock: AiohttpClientMocker) -> int:
    """Return how many POSTs have been sent to the app so far."""
    return sum(1 for call in aioclient_mock.mock_calls if call[0] == "POST")


def _agent_id(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Return the entity id of this integration's conversation agent."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "conversation", DOMAIN, entry.entry_id
    )
    assert entity_id is not None
    return entity_id


async def test_conversation_reply(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    mock_prompt: None,
) -> None:
    """A chat turn forwards to the app and returns Claude's answer."""
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "How warm is the living room?",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )

    assert result.response.response_type is intent.IntentResponseType.ACTION_DONE
    assert "living room is 21" in result.response.speech["plain"]["speech"]


async def test_conversation_forwards_language(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The turn's language is forwarded so the app can localize its messages."""
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "ok", "proposal": None, "tools_used": [], "truncated": False},
    )
    await setup_integration(hass, mock_config_entry)

    await conversation.async_converse(
        hass,
        "what's the weather?",
        None,
        context=Context(),
        language="uk",
        agent_id=_agent_id(hass, mock_config_entry),
    )

    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert posts[-1][2]["language"] == "uk"


async def test_conversation_surfaces_proposal(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A proposal without a low-risk hint is surfaced and confirmed, not run."""
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "You asked me to turn off the heater.",
            "proposal": {
                "summary": "Turn off the heater",
                "intents": [
                    {"intent": "HassTurnOff", "targets": ["switch.heater"], "data": {}}
                ],
            },
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "turn off the heater",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    speech = result.response.speech["plain"]["speech"]
    assert "Turn off the heater" in speech
    assert "switch.heater" in speech
    assert "Confirm? (yes/no)" in speech


async def test_conversation_supported_languages(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
) -> None:
    """The agent advertises support for all languages."""
    from custom_components.claude_ha.conversation import ClaudeConversationEntity
    from homeassistant.const import MATCH_ALL

    await setup_integration(hass, mock_config_entry)
    entity = ClaudeConversationEntity(mock_config_entry.runtime_data.status)
    assert entity.supported_languages == MATCH_ALL


async def test_conversation_declares_control(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
) -> None:
    """The agent's state says it can control the home.

    The Assist dialog reads this attribute to decide whether to warn that the
    agent cannot control the home, and the pipeline reads it to decide which
    sentences it may still answer locally before the agent.
    """
    await setup_integration(hass, mock_config_entry)

    state = hass.states.get(_agent_id(hass, mock_config_entry))
    assert state is not None
    assert (
        state.attributes[ATTR_SUPPORTED_FEATURES]
        == conversation.ConversationEntityFeature.CONTROL
    )


def _local_attempt_failed(chat_log: conversation.ChatLog, agent_id: str) -> None:
    """Record a local intent that matched but found no target.

    With "Prefer handling commands locally", the Assist pipeline tries Home
    Assistant's own intents first, inside the same chat log, and the default
    agent records the call and its error result there before falling back to
    this agent.
    """
    tool_input = llm.ToolInput(
        tool_name="HassClimateGetTemperature",
        tool_args={"area": "bedroom"},
        external=True,
    )
    chat_log.async_add_assistant_content_without_tools(
        conversation.AssistantContent(
            agent_id=agent_id, content=None, tool_calls=[tool_input]
        )
    )
    failed = intent.IntentResponse(language="en")
    failed.async_set_error(
        intent.IntentResponseErrorCode.NO_VALID_TARGETS, "No area named bedroom"
    )
    # The result field is typed from Home Assistant 2026.10; older releases take
    # the bare response dict as ``tool_result``.
    if hasattr(llm, "ToolResult"):
        result: dict[str, Any] = {
            "result": llm.ToolResult(data=llm.IntentResponseDict(failed))
        }
    else:
        result = {"tool_result": llm.IntentResponseDict(failed)}
    chat_log.async_add_assistant_content_without_tools(
        conversation.ToolResultContent(
            agent_id=agent_id,
            tool_call_id=tool_input.id,
            tool_name=tool_input.tool_name,
            **result,
        )
    )


@pytest.mark.parametrize("body", ["deltas", "done_only", "json"])
async def test_answer_after_failed_local_intent_is_not_an_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    body: str,
) -> None:
    """Claude's answer is the turn's result, whatever local handling left behind.

    A failed local attempt must not turn Claude's answer into an error response
    (the Assist dialog shows an error response as a second, red bubble), in
    this turn or in a later turn of the same conversation. The app may
    stream deltas, stream only its final line, or answer with plain JSON.
    """
    done = json.dumps({"type": "done", **PROMPT_PAYLOAD}) + "\n"
    if body == "json":
        aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=PROMPT_PAYLOAD)
    else:
        deltas = (
            json.dumps({"type": "delta", "text": "The living "})
            + "\n"
            + json.dumps({"type": "delta", "text": "room is 21 °C."})
            + "\n"
        )
        aioclient_mock.post(
            f"{TEST_BASE_URL}/api/prompt",
            text=(deltas if body == "deltas" else "") + done,
            headers={"Content-Type": "application/x-ndjson"},
        )
    await setup_integration(hass, mock_config_entry)
    agent_id = _agent_id(hass, mock_config_entry)

    user_input = conversation.ConversationInput(
        text="What is the temperature in the bedroom?",
        context=Context(),
        conversation_id=None,
        device_id=None,
        satellite_id=None,
        language="en",
        agent_id=agent_id,
    )
    with (
        get_chat_session(hass, None, user_input.context) as session,
        conversation.async_get_chat_log(hass, session, user_input) as chat_log,
    ):
        _local_attempt_failed(chat_log, conversation.HOME_ASSISTANT_AGENT)
        result = await conversation.async_converse(
            hass,
            user_input.text,
            session.conversation_id,
            context=user_input.context,
            language="en",
            agent_id=agent_id,
        )

    assert result.response.response_type is intent.IntentResponseType.ACTION_DONE
    assert result.response.error_code is None
    assert result.response.speech["plain"]["speech"] == PROMPT_PAYLOAD["text"]

    later = await conversation.async_converse(
        hass,
        "And in the kitchen?",
        result.conversation_id,
        context=Context(),
        language="en",
        agent_id=agent_id,
    )
    assert later.response.response_type is intent.IntentResponseType.ACTION_DONE


async def test_conversation_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An app error is returned as an error response, not an exception."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", status=503)
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "hello",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR
    # Negative control: a failure that isn't an expired sign-in never raises it.
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, entry_issue_id(ISSUE_SIGNIN_EXPIRED, mock_config_entry.entry_id)
        )
        is None
    )


async def test_conversation_names_an_expired_signin_and_raises_the_repair(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A degraded read that ended auth-expired gets the sign-in sentence, and a repair.

    Not the app's own "couldn't finish that response" apology: the reason
    the wire carries is read before anything else in the body.
    """
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "Sorry — I couldn't finish that response.",
            "reason": "auth-expired",
            "proposal": None,
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "how warm is the living room?",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )

    assert result.response.response_type is intent.IntentResponseType.ERROR
    speech = result.response.speech["plain"]["speech"]
    assert "sign-in has expired" in speech
    assert "couldn't finish" not in speech
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, entry_issue_id(ISSUE_SIGNIN_EXPIRED, mock_config_entry.entry_id)
    )
    assert issue is not None
    assert issue.translation_placeholders == CLAUDE.placeholders
    assert issue.translation_key == "signin_expired"


async def test_conversation_names_a_refused_option_credential(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A read that ended auth-expired on the option-set credential says so."""
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "Sorry — I couldn't finish that response.",
            "reason": "auth-expired",
            "credential": "durable",
            "proposal": None,
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "how warm is the living room?",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )

    speech = result.response.speech["plain"]["speech"]
    assert "refused the OAuth token set in its options" in speech
    assert "sign-in has expired" not in speech
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, entry_issue_id(ISSUE_SIGNIN_EXPIRED, mock_config_entry.entry_id)
    )
    assert issue is not None
    assert issue.translation_key == "signin_expired_durable"


async def test_conversation_propagates_id_and_caller(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    mock_prompt: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The entity forwards the caller and reuses the conversation id."""
    await setup_integration(hass, mock_config_entry)
    agent = _agent_id(hass, mock_config_entry)

    first = await conversation.async_converse(
        hass, "hi", None, context=Context(user_id="user-42"), agent_id=agent
    )
    body = aioclient_mock.mock_calls[-1][2]
    headers = aioclient_mock.mock_calls[-1][3]
    assert body["conversation_id"] == first.conversation_id
    assert headers[HEADER_CALLER] == "user-42"

    await conversation.async_converse(
        hass,
        "and again",
        first.conversation_id,
        context=Context(user_id="user-42"),
        agent_id=agent,
    )
    assert aioclient_mock.mock_calls[-1][2]["conversation_id"] == first.conversation_id


def test_render_proposal_no_proposal() -> None:
    """With no proposal, the reply is Claude's text verbatim."""
    assert _render_proposal("just an answer", None, _EN) == "just an answer"


@pytest.mark.parametrize(
    ("text", "proposal", "expect_present", "expect_absent"),
    [
        (
            "answer",
            Proposal(summary="", intents=[]),
            ["answer"],
            ["Proposed:", "Affects:"],
        ),
        (
            "answer",
            Proposal(summary="Do X", intents=[{"intent": "HassX"}]),
            ["answer", "Proposed: Do X"],
            ["Affects:"],
        ),
        (
            "",
            Proposal(summary="Do X", intents=[{"targets": ["light.x"]}]),
            ["Proposed: Do X", "Affects: light.x"],
            [],
        ),
    ],
)
def test_render_proposal_variants(
    text: str,
    proposal: Proposal,
    expect_present: list[str],
    expect_absent: list[str],
) -> None:
    """Proposal rendering omits empty parts (no execute/disclaimer text)."""
    reply = _render_proposal(text, proposal, _EN)
    for fragment in expect_present:
        assert fragment in reply
    for fragment in expect_absent:
        assert fragment not in reply


def _mock_status(aioclient_mock: AiohttpClientMocker, version: str) -> None:
    """Register a pre-request_fields /api/status of ``version``, and /api/usage."""
    aioclient_mock.get(
        f"{TEST_BASE_URL}/api/status",
        json={**LEGACY_STATUS_PAYLOAD, "version": version},
    )
    aioclient_mock.get(f"{TEST_BASE_URL}/api/usage", json=USAGE_PAYLOAD)


@pytest.mark.parametrize(
    ("satellite_id", "expected"),
    [(VOICE_SATELLITE, "voice"), (None, "text")],
)
async def test_conversation_forwards_surface(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    satellite_id: str | None,
    expected: str,
) -> None:
    """A new-enough app gets surface=voice for satellite turns, text otherwise."""
    _mock_status(aioclient_mock, "1.28.0")
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "ok", "proposal": None, "tools_used": [], "truncated": False},
    )
    await setup_integration(hass, mock_config_entry)

    await conversation.async_converse(
        hass,
        "what's the weather?",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
        satellite_id=satellite_id,
    )

    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert posts[-1][2]["surface"] == expected


async def test_conversation_omits_surface_for_old_addon(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An app below 1.28.0 rejects unknown keys, so surface is never sent."""
    _mock_status(aioclient_mock, "1.27.9")
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "ok", "proposal": None, "tools_used": [], "truncated": False},
    )
    await setup_integration(hass, mock_config_entry)

    await conversation.async_converse(
        hass,
        "what's the weather?",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
        satellite_id=VOICE_SATELLITE,
    )

    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert "surface" not in posts[-1][2]


async def test_voice_confirmation_is_spoken_friendly(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A voice proposal is confirmed with a short spoken prompt, not markdown."""
    _mock_status(aioclient_mock, "1.28.0")
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "You asked me to turn off the heater.",
            "proposal": {
                "summary": "Turn off the heater",
                "intents": [
                    {"intent": "HassTurnOff", "targets": ["switch.heater"], "data": {}}
                ],
            },
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "turn off the heater",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
        satellite_id=VOICE_SATELLITE,
    )
    speech = result.response.speech["plain"]["speech"]
    assert "Shall I go ahead, yes or no?" in speech
    # None of the aloud-noisy affordances leak into a spoken turn.
    assert "Confirm? (yes/no)" not in speech
    assert "switch.heater" not in speech
    assert "Affects:" not in speech


def test_spoken_confirm_keeps_unstreamed_answer() -> None:
    """When the read hasn't streamed, the answer is kept before the confirm line."""
    assert _spoken_confirm("It is 21 degrees.", "Turn on the fan", _EN) == (
        "It is 21 degrees. Turn on the fan. Shall I go ahead, yes or no?"
    )
    assert (
        _spoken_confirm("", "Turn on the fan", _EN)
        == "Turn on the fan. Shall I go ahead, yes or no?"
    )


_DRAFT_BODY = {
    "text": "I drafted an automation for you.",
    "proposal": None,
    "automation": {
        "alias": "Morning greeting",
        "triggers": [{"trigger": "time", "at": "08:00:00"}],
        "actions": [{"action": "notify.notify", "data": {"message": "Good morning!"}}],
        "mode": "single",
    },
    "tools_used": [],
    "truncated": False,
}


async def _draft_then(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    second_text: str,
) -> conversation.ConversationResult:
    """Draft an automation (turn 1), then reply ``second_text`` (turn 2, same convo)."""
    agent = _agent_id(hass, entry)
    first = await conversation.async_converse(
        hass,
        "create an automation that greets me at 8am",
        None,
        context=Context(),
        agent_id=agent,
    )
    return await conversation.async_converse(
        hass, second_text, first.conversation_id, context=Context(), agent_id=agent
    )


async def test_automation_draft_shows_yaml_and_asks_confirm(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A drafted automation shows the YAML and asks to confirm — no write on turn 1."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_DRAFT_BODY)
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "create an automation that greets me at 8am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )

    speech = result.response.speech["plain"]["speech"]
    assert "Morning greeting" in speech
    assert "```yaml" in speech
    assert "notify.notify" in speech
    assert "Create it? (yes/no)" in speech
    # Drafting never writes: no write POST, and nothing is committed on this turn.
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert all(c[2].get("mode") != "write" for c in posts)


async def test_automation_draft_voice_asks_spoken_confirm(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """On voice, the draft asks a short spoken confirmation — no YAML read aloud."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_DRAFT_BODY)
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "create an automation that greets me at 8am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
        satellite_id=VOICE_SATELLITE,
    )

    speech = result.response.speech["plain"]["speech"]
    assert "```yaml" not in speech
    assert "Create automation Morning greeting" in speech
    assert "Shall I go ahead, yes or no?" in speech


async def test_automation_confirm_routes_to_commit(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirming a drafted automation runs the in-process commit and reports it."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_DRAFT_BODY)
    committed: list[dict] = []

    async def _fake_commit(_hass: HomeAssistant, automation: dict) -> str:
        committed.append(automation)
        return str(automation["alias"])

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_commit_automation", _fake_commit
    )
    await setup_integration(hass, mock_config_entry)

    result = await _draft_then(hass, mock_config_entry, "yes")

    assert committed and committed[0]["alias"] == "Morning greeting"
    assert (
        "Created automation: Morning greeting"
        in result.response.speech["plain"]["speech"]
    )


async def test_automation_commit_failure_is_a_clean_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected/failed commit returns a clean error response, never raises."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_DRAFT_BODY)

    async def _fake_commit(_hass: HomeAssistant, _automation: dict) -> str:
        raise ClaudeError("that automation isn't allowed")

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_commit_automation", _fake_commit
    )
    await setup_integration(hass, mock_config_entry)

    result = await _draft_then(hass, mock_config_entry, "yes")
    assert result.response.response_type is intent.IntentResponseType.ERROR


async def test_automation_decline_cancels_without_committing(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Declining a drafted automation cancels it and never calls the commit."""
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_DRAFT_BODY)

    async def _fail_commit(_hass: HomeAssistant, _automation: dict) -> str:
        raise AssertionError("commit must not run on decline")

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_commit_automation", _fail_commit
    )
    await setup_integration(hass, mock_config_entry)

    result = await _draft_then(hass, mock_config_entry, "no")
    assert "Cancelled" in result.response.speech["plain"]["speech"]


def test_render_automation_draft_includes_alias_and_yaml() -> None:
    """The render carries the alias lead-in and a faithful YAML block."""
    out = _render_automation_draft(
        "",
        {
            "alias": "X",
            "triggers": [{"trigger": "time", "at": "08:00:00"}],
            "actions": [{"action": "notify.notify"}],
        },
        _EN,
    )
    assert "draft automation — **X**" in out
    assert "```yaml" in out
    assert "trigger: time" in out  # yaml body rendered, keys not reordered


def test_render_automation_draft_keeps_prose_and_defaults_alias() -> None:
    """Prose is kept above the block; a missing alias falls back to 'automation'."""
    out = _render_automation_draft("Here you go.", {"triggers": [], "actions": []}, _EN)
    assert out.startswith("Here you go.")
    assert "**automation**" in out


def test_delete_query_detects_delete_requests() -> None:
    """The delete intercept fires only on a delete verb + 'automation', not a create."""
    q = _delete_query("delete my morning lights automation")
    assert q is not None and "morning" in q and "lights" in q and "delete" not in q
    assert "coffee" in (_delete_query("remove the automation named coffee") or "")
    # Ukrainian delete phrasing
    uk = _delete_query("видали автоматизацію ранкове світло")
    assert uk is not None and "ранкове" in uk
    # not a delete
    assert _delete_query("what's the weather?") is None  # no delete verb
    assert _delete_query("delete the kitchen light") is None  # no "automation"
    # a create verb wins even with a delete verb present
    assert _delete_query("create an automation to delete old logs") is None


async def _delete_turn(
    hass: HomeAssistant, entry: MockConfigEntry, text: str, conv_id: str | None = None
) -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, conv_id, context=Context(), agent_id=_agent_id(hass, entry)
    )


async def test_delete_flow_confirms_then_deletes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A delete request confirms the matched automation, then deletes it on 'yes'."""
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )
    deleted: list[str] = []

    async def _fake_delete(_hass: HomeAssistant, config_id: str) -> None:
        deleted.append(config_id)

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_delete_automation", _fake_delete
    )

    first = await _delete_turn(
        hass, mock_config_entry, "delete my morning lights automation"
    )
    assert (
        "Delete the automation 'Morning Lights'?"
        in first.response.speech["plain"]["speech"]
    )
    second = await _delete_turn(hass, mock_config_entry, "yes", first.conversation_id)
    assert deleted == ["id-m"]
    assert (
        "Deleted automation: Morning Lights"
        in second.response.speech["plain"]["speech"]
    )


async def test_delete_flow_ambiguous_asks_which(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_status: None
) -> None:
    """More than one match asks which one, and stores no pending delete."""
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.k", "on", {"id": "k", "friendly_name": "Kitchen Lights"}
    )
    hass.states.async_set(
        "automation.b", "on", {"id": "b", "friendly_name": "Bedroom Lights"}
    )

    result = await _delete_turn(hass, mock_config_entry, "delete the lights automation")
    speech = result.response.speech["plain"]["speech"]
    assert "which" in speech.lower()
    assert "Kitchen Lights" in speech and "Bedroom Lights" in speech


async def test_delete_flow_no_match(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_status: None
) -> None:
    """A delete request that matches nothing says so and does not act."""
    await setup_integration(hass, mock_config_entry)
    result = await _delete_turn(
        hass, mock_config_entry, "delete my nonexistent automation"
    )
    assert "couldn't find" in result.response.speech["plain"]["speech"]


async def test_delete_flow_decline_cancels(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Declining a delete cancels it and never calls the delete."""
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    async def _fail(_hass: HomeAssistant, _config_id: str) -> None:
        raise AssertionError("delete must not run on decline")

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_delete_automation", _fail
    )

    first = await _delete_turn(hass, mock_config_entry, "delete my morning automation")
    assert "Delete the automation" in first.response.speech["plain"]["speech"]
    second = await _delete_turn(hass, mock_config_entry, "no", first.conversation_id)
    assert "Cancelled" in second.response.speech["plain"]["speech"]


async def test_delete_flow_voice_uses_spoken_confirm(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_status: None
) -> None:
    """On voice, the delete confirmation is a short spoken prompt (no markdown)."""
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )
    result = await conversation.async_converse(
        hass,
        "delete my morning lights automation",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
        satellite_id=VOICE_SATELLITE,
    )
    speech = result.response.speech["plain"]["speech"]
    assert "Delete automation Morning Lights" in speech
    assert "Shall I go ahead, yes or no?" in speech


async def test_delete_commit_failure_is_a_clean_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure during the confirmed delete is a clean error response, not a raise."""
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    async def _boom(_hass: HomeAssistant, _config_id: str) -> None:
        raise ClaudeError("couldn't delete")

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_delete_automation", _boom
    )

    first = await _delete_turn(
        hass, mock_config_entry, "delete my morning lights automation"
    )
    result = await _delete_turn(hass, mock_config_entry, "yes", first.conversation_id)
    assert result.response.response_type is intent.IntentResponseType.ERROR


async def test_write_path_auth_expired_raises_the_repair_too(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write-side failure (not just a read) also names the sign-in and repairs it.

    ``_error`` is the single funnel every write call site in this module
    returns through, so one representative write (a confirmed delete) stands
    in for all of them.
    """
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    async def _expired(_hass: HomeAssistant, _config_id: str) -> None:
        # The real write path only ever gets this from the client, which
        # already names its own engine (api.py raises it with placeholders).
        raise ClaudeAuthExpiredError(
            "session expired", translation_placeholders=CLAUDE.placeholders
        )

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_delete_automation", _expired
    )

    first = await _delete_turn(
        hass, mock_config_entry, "delete my morning lights automation"
    )
    result = await _delete_turn(hass, mock_config_entry, "yes", first.conversation_id)

    assert result.response.response_type is intent.IntentResponseType.ERROR
    assert "sign-in has expired" in result.response.speech["plain"]["speech"]
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, entry_issue_id(ISSUE_SIGNIN_EXPIRED, mock_config_entry.entry_id)
        )
        is not None
    )


def test_modify_query_detects_and_extracts_target() -> None:
    """Modify detection fires on a modify verb + 'automation'; target is before it."""
    q = _modify_query("change my morning lights automation to 9am")
    assert q is not None and "morning" in q and "lights" in q and "9am" not in q
    assert _modify_query("update the kitchen automation to blue") is not None
    # not a modify
    assert _modify_query("what's the weather?") is None  # no modify verb
    assert _modify_query("change the thermostat") is None  # no "automation"
    assert _modify_query("create an automation to change the lights") is None  # create
    assert _modify_query("delete my morning automation") is None  # delete, not modify


_UPDATED_DRAFT = {
    "text": "Moved it to 9am.",
    "proposal": None,
    "automation": {
        "alias": "Morning Lights",
        "triggers": [{"trigger": "time", "at": "09:00:00"}],
        "actions": [{"action": "light.turn_on"}],
    },
    "tools_used": [],
    "truncated": False,
}


def _patch_modify(monkeypatch: pytest.MonkeyPatch, updates: list) -> None:
    async def _read(_hass: HomeAssistant, _cid: str) -> dict:
        return {"alias": "Morning Lights", "triggers": [], "actions": []}

    async def _update(_hass: HomeAssistant, config: dict, target_id: str) -> str:
        updates.append((target_id, config))
        return str(config["alias"])

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config", _read
    )
    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_update_automation", _update
    )


async def test_modify_flow_edits_then_updates(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A modify sends the target config to the model, confirms, then updates it."""
    _mock_status(aioclient_mock, "1.36.0")  # gate on
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_UPDATED_DRAFT)
    updates: list = []
    _patch_modify(monkeypatch, updates)
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )
    agent = _agent_id(hass, mock_config_entry)

    first = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=agent,
    )
    assert "Update it? (yes/no)" in first.response.speech["plain"]["speech"]
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert posts[-1][2].get("edit_automation") is not None  # real config was sent

    second = await conversation.async_converse(
        hass, "yes", first.conversation_id, context=Context(), agent_id=agent
    )
    assert updates and updates[0][0] == "id-m"  # updated the resolved target in place
    assert (
        "Updated automation: Morning Lights"
        in second.response.speech["plain"]["speech"]
    )


async def test_modify_reports_an_unreadable_store(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A store that can't be read says so, instead of "no such automation"."""
    _mock_status(aioclient_mock, "1.36.0")  # gate on

    async def _unreadable(_hass: HomeAssistant, _cid: str) -> dict:
        raise ClaudeError(
            "automations.yaml holds dict rather than a list",
            translation_key="automation_store_not_list",
            translation_placeholders={"path": "automations.yaml"},
        )

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config",
        _unreadable,
    )
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )

    assert result.response.error_code is intent.IntentResponseErrorCode.UNKNOWN
    assert result.response.speech["plain"]["speech"] == (
        "automations.yaml doesn't hold a list of automations, so editing it would "
        "discard what's there; nothing was changed."
    )


async def test_modify_not_intercepted_on_old_addon(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A pre-1.36.0 app makes a modify a normal read (no edit_automation)."""
    _mock_status(aioclient_mock, "1.14.0")
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "I can't modify yet.",
            "proposal": None,
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    speech = result.response.speech["plain"]["speech"]
    assert "Update it?" not in speech
    assert "I can't modify yet." in speech
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert "edit_automation" not in posts[-1][2]


async def test_modify_no_match(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A modify whose target matches nothing says so and never calls the model."""
    _mock_status(aioclient_mock, "1.36.0")
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "change my nonexistent automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert "couldn't find" in result.response.speech["plain"]["speech"]
    assert not [c for c in aioclient_mock.mock_calls if c[0] == "POST"]


async def test_modify_model_returns_no_config_shows_answer(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the model returns no updated config, its answer is shown; nothing is held."""
    _mock_status(aioclient_mock, "1.36.0")
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "Not sure what to change.",
            "proposal": None,
            "tools_used": [],
            "truncated": False,
        },
    )
    _patch_modify(monkeypatch, [])
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert "Not sure what to change." in result.response.speech["plain"]["speech"]


async def test_modify_ambiguous_asks_which(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A modify matching several automations asks which and never calls the model."""
    _mock_status(aioclient_mock, "1.36.0")
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.k", "on", {"id": "k", "friendly_name": "Kitchen Lights"}
    )
    hass.states.async_set(
        "automation.b", "on", {"id": "b", "friendly_name": "Bedroom Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change the lights automation to blue",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    speech = result.response.speech["plain"]["speech"]
    assert "which" in speech.lower()
    assert not [c for c in aioclient_mock.mock_calls if c[0] == "POST"]


async def test_modify_unreadable_target_config(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the target's config can't be read, say so; never call the model."""
    _mock_status(aioclient_mock, "1.36.0")

    async def _none(_hass: HomeAssistant, _cid: str) -> dict | None:
        return None

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config", _none
    )
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert "couldn't read" in result.response.speech["plain"]["speech"]


async def test_modify_read_error_is_clean(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing edit read is a clean error response, not a crash."""
    _mock_status(aioclient_mock, "1.36.0")
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", status=503)

    async def _read(_hass: HomeAssistant, _cid: str) -> dict:
        return {"alias": "Morning Lights", "triggers": [], "actions": []}

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config", _read
    )
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )

    result = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR


async def test_modify_update_failure_is_clean(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure during the confirmed update is a clean error response."""
    _mock_status(aioclient_mock, "1.36.0")
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_UPDATED_DRAFT)

    async def _read(_hass: HomeAssistant, _cid: str) -> dict:
        return {"alias": "Morning Lights", "triggers": [], "actions": []}

    async def _boom(_hass: HomeAssistant, _config: dict, _target: str) -> str:
        raise ClaudeError("couldn't update")

    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_read_automation_config", _read
    )
    monkeypatch.setattr(
        "custom_components.claude_ha.conversation.async_update_automation", _boom
    )
    await setup_integration(hass, mock_config_entry)
    hass.states.async_set(
        "automation.m", "on", {"id": "id-m", "friendly_name": "Morning Lights"}
    )
    agent = _agent_id(hass, mock_config_entry)

    first = await conversation.async_converse(
        hass,
        "change my morning lights automation to 9am",
        None,
        context=Context(),
        agent_id=agent,
    )
    result = await conversation.async_converse(
        hass, "yes", first.conversation_id, context=Context(), agent_id=agent
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR


async def test_held_action_needs_the_same_caller(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A yes from another caller sharing the conversation id runs nothing."""
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "I can unlock it.",
            "proposal": {
                "summary": "Unlock the front door",
                "intents": [
                    {"intent": "HassTurnOff", "targets": ["lock.front"], "data": {}}
                ],
            },
            "tools_used": [],
            "truncated": False,
        },
    )
    await setup_integration(hass, mock_config_entry)
    agent = _agent_id(hass, mock_config_entry)

    asked = await conversation.async_converse(
        hass, "unlock the door", "hall", Context(user_id="user-1"), agent_id=agent
    )
    assert "Confirm? (yes/no)" in asked.response.speech["plain"]["speech"]
    before = _post_count(aioclient_mock)
    other = await conversation.async_converse(
        hass, "yes", "hall", Context(user_id="user-2"), agent_id=agent
    )

    assert_turn_of_other_user(other, aioclient_mock, before)
    posts = [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert all(body["mode"] == "read" for body in posts)


async def test_other_callers_answer_leaves_the_hold_for_its_owner(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Another caller's yes does not consume the hold: its owner can still confirm."""
    proposal = {
        "text": "I can unlock it.",
        "proposal": {
            "summary": "Unlock the front door",
            "intents": [
                {"intent": "HassTurnOff", "targets": ["lock.front"], "data": {}}
            ],
        },
        "tools_used": [],
        "truncated": False,
    }
    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=proposal)
    await setup_integration(hass, mock_config_entry)
    agent = _agent_id(hass, mock_config_entry)

    await conversation.async_converse(
        hass, "unlock the door", "hall", Context(user_id="user-1"), agent_id=agent
    )
    # The other caller's turn is refused or a plain answer: it holds nothing.
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "Sure.", "tools_used": [], "truncated": False},
    )
    other = await conversation.async_converse(
        hass, "yes", "hall", Context(user_id="user-2"), agent_id=agent
    )
    assert_turn_of_other_user(other, aioclient_mock, 0)
    assert hass.data[DATA_PENDING_CHAT]["hall", "user-1"].caller == "user-1"

    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={
            "text": "Done.",
            "intents_results": [],
            "tools_used": [],
            "truncated": False,
        },
    )
    await conversation.async_converse(
        hass, "yes", "hall", Context(user_id="user-1"), agent_id=agent
    )
    posts = [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert [body["mode"] for body in posts] == ["write"]
    assert ("hall", "user-1") not in hass.data[DATA_PENDING_CHAT]


async def test_another_callers_proposal_does_not_replace_the_hold(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Another user's proposal in the conversation never replaces the owner's.

    From Home Assistant 2026.11 the other user's turn is refused, so only the
    owner holds a proposal; before, each user holds and confirms their own.
    """

    def _proposal(target: str) -> dict[str, Any]:
        return {
            "text": "I can do it.",
            "proposal": {
                "summary": f"Unlock {target}",
                "intents": [{"intent": "HassTurnOff", "targets": [target], "data": {}}],
            },
            "tools_used": [],
            "truncated": False,
        }

    await setup_integration(hass, mock_config_entry)
    agent = _agent_id(hass, mock_config_entry)
    for user, target in (("user-1", "lock.front"), ("user-2", "lock.back")):
        aioclient_mock.clear_requests()
        aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", json=_proposal(target))
        result = await conversation.async_converse(
            hass, "unlock", "hall", Context(user_id=user), agent_id=agent
        )
    assert_turn_of_other_user(result, aioclient_mock, 0)

    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "Done.", "tools_used": [], "truncated": False},
    )
    await conversation.async_converse(
        hass, "yes", "hall", Context(user_id="user-1"), agent_id=agent
    )
    posts = [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert [body["mode"] for body in posts] == ["write"]
    assert posts[0]["intents"][0]["targets"] == ["lock.front"]
    if OWNER_CHECKED:
        assert ("hall", "user-2") not in hass.data[DATA_PENDING_CHAT]
        return

    # Without the owner check user-2 holds a proposal too, and confirms only it.
    assert ("hall", "user-2") in hass.data[DATA_PENDING_CHAT]
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{TEST_BASE_URL}/api/prompt",
        json={"text": "Done.", "tools_used": [], "truncated": False},
    )
    await conversation.async_converse(
        hass, "yes", "hall", Context(user_id="user-2"), agent_id=agent
    )
    posts = [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]
    assert [body["mode"] for body in posts] == ["write"]
    assert posts[0]["intents"][0]["targets"] == ["lock.back"]
    assert not hass.data[DATA_PENDING_CHAT]


_WRITE_PROPOSAL = {
    "text": "ok",
    "proposal": {
        "summary": "Turn off the lamps",
        "intents": [
            {"intent": "HassTurnOff", "targets": ["light.a", "light.b"]},
        ],
    },
    "tools_used": [],
    "truncated": False,
}
_OK_A = {"intent": "HassTurnOff", "target": "light.a", "ok": True}
_FAILED_B = {
    "intent": "HassTurnOff",
    "target": "light.b",
    "ok": False,
    "error": "light.b is unavailable",
}


async def _confirmed_write(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    *,
    status: int,
    body: dict[str, Any],
    language: str = "en",
) -> conversation.ConversationResult:
    """Propose a sensitive write, answer yes, and return the turn that wrote."""

    async def _side_effect(
        method: str, url: str, data: dict
    ) -> AiohttpClientMockResponse:
        if data.get("mode") == "write":
            return AiohttpClientMockResponse(method, url, status=status, json=body)
        return AiohttpClientMockResponse(method, url, json=_WRITE_PROPOSAL)

    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", side_effect=_side_effect)
    await setup_integration(hass, entry)
    hass.states.async_set("light.b", "unavailable", {"friendly_name": "Desk lamp"})
    agent_id = _agent_id(hass, entry)
    first = await conversation.async_converse(
        hass,
        "turn off the lamps",
        None,
        context=Context(),
        agent_id=agent_id,
        language=language,
    )
    return await conversation.async_converse(
        hass,
        "yes",
        first.conversation_id,
        context=Context(),
        agent_id=agent_id,
        language=language,
    )


def _spoken(result: conversation.ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


async def test_confirmed_write_is_done_when_every_action_is_ok(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A write whose actions all report ok is answered Done."""
    result = await _confirmed_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        status=200,
        body={
            "text": "ok",
            "actions": [_OK_A, {**_OK_A, "target": "light.b"}],
        },
    )
    assert _spoken(result) == "Done: Turn off the lamps"


async def test_confirmed_write_names_the_failed_target(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A 502 action_failed is rendered from its actions, never as Done."""
    result = await _confirmed_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        status=502,
        body={
            "error": "an action failed",
            "code": "action_failed",
            "actions": [_OK_A, _FAILED_B],
        },
    )
    # The verdict comes from the actions, not the generic error answer.
    assert result.response.error_code is intent.IntentResponseErrorCode.FAILED_TO_HANDLE
    assert [target.id for target in result.response.failed_results] == ["light.b"]
    assert [target.id for target in result.response.success_results] == ["light.a"]
    assert _spoken(result) == (
        "Not done: Turn off the lamps. Failed: Desk lamp (light.b is unavailable). "
        "Went through: light.a."
    )


async def test_confirmed_write_with_a_failed_action_in_a_200_is_not_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The outcomes decide, even when the status says 200."""
    result = await _confirmed_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        status=200,
        body={
            "text": "ok",
            "actions": [{"intent": "HassTurnOff", "ok": False}, "junk"],
        },
    )
    assert _spoken(result) == "Not done: Turn off the lamps. Failed: the target."


async def test_confirmed_write_from_a_core_without_actions_keeps_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An older core sends no actions; its 200 reads as before."""
    result = await _confirmed_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        status=200,
        body={"text": "ok", "actions": "none"},
    )
    assert _spoken(result) == "Done: Turn off the lamps"


async def test_confirmed_write_other_5xx_stays_an_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A 502 that is not action_failed (a proxy, a restart) is still an error."""
    result = await _confirmed_write(
        hass, mock_config_entry, aioclient_mock, status=502, body={}
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR


async def test_action_failed_without_actions_is_an_error_not_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A coded failure that names nothing still never reads as Done."""
    result = await _confirmed_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        status=502,
        body={"code": "action_failed"},
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR
    assert "didn't go through" in _spoken(result)


async def _auto_write(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    write_response: Any,
) -> conversation.ConversationResult:
    """Converse a low-risk write whose auto-execute request is answered as given."""

    async def _side_effect(
        method: str, url: str, data: dict
    ) -> AiohttpClientMockResponse:
        if data.get("mode") == "write":
            if isinstance(write_response, Exception):
                raise write_response
            return AiohttpClientMockResponse(method, url, **write_response)
        proposal = {
            "summary": "Turn off the lamp",
            "intents": [
                {"intent": "HassTurnOff", "targets": ["light.b"], "risk": "low"}
            ],
        }
        return AiohttpClientMockResponse(
            method, url, json={**_WRITE_PROPOSAL, "proposal": proposal}
        )

    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", side_effect=_side_effect)
    await setup_integration(hass, mock_config_entry)
    return await conversation.async_converse(
        hass,
        "turn off the lamp",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )


async def test_auto_write_action_failed_without_actions_is_not_done(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A coded failure that names no action never reads as Done on the auto path."""
    result = await _auto_write(
        hass,
        mock_config_entry,
        aioclient_mock,
        {"status": 502, "json": {"code": "action_failed"}},
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR
    assert "didn't go through" in _spoken(result)


@pytest.mark.parametrize(
    "write_response",
    [
        aiohttp.ClientError("connection reset"),
        {"status": 504, "json": {}},
    ],
)
async def test_auto_write_with_unknown_outcome_does_not_offer_a_rerun(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    write_response: Any,
) -> None:
    """A lost answer is said as such; "yes" has nothing held to re-run."""
    result = await _auto_write(hass, mock_config_entry, aioclient_mock, write_response)
    spoken = _spoken(result)
    assert "couldn't confirm" in spoken
    assert "Turn off the lamp" in spoken
    assert "Confirm?" not in spoken
    assert not hass.data.get(DATA_PENDING_CHAT)


async def test_auto_write_names_the_failed_target(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An auto-executed write reports a failed action rather than asking again."""

    async def _side_effect(
        method: str, url: str, data: dict
    ) -> AiohttpClientMockResponse:
        if data.get("mode") == "write":
            return AiohttpClientMockResponse(
                method,
                url,
                status=502,
                json={"code": "action_failed", "actions": [_FAILED_B]},
            )
        proposal = {
            "summary": "Turn off the lamp",
            "intents": [
                {"intent": "HassTurnOff", "targets": ["light.b"], "risk": "low"}
            ],
        }
        return AiohttpClientMockResponse(
            method, url, json={**_WRITE_PROPOSAL, "proposal": proposal}
        )

    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", side_effect=_side_effect)
    await setup_integration(hass, mock_config_entry)

    result = await conversation.async_converse(
        hass,
        "turn off the lamp",
        None,
        context=Context(),
        agent_id=_agent_id(hass, mock_config_entry),
    )
    assert _spoken(result) == (
        "Not done: Turn off the lamp. Failed: light.b (light.b is unavailable)."
    )


async def _proposed_then_yes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    write_answers: list[tuple[int, dict[str, Any]]],
) -> tuple[list[dict], Any]:
    """Hold a sensitive write; return the writes sent and a way to say "yes"."""
    writes: list[dict] = []

    async def _side_effect(
        method: str, url: str, data: dict
    ) -> AiohttpClientMockResponse:
        if data.get("mode") != "write":
            return AiohttpClientMockResponse(method, url, json=_WRITE_PROPOSAL)
        writes.append(data)
        status, body = write_answers.pop(0)
        return AiohttpClientMockResponse(method, url, status=status, json=body)

    aioclient_mock.post(f"{TEST_BASE_URL}/api/prompt", side_effect=_side_effect)
    await setup_integration(hass, entry)
    agent_id = _agent_id(hass, entry)
    context = Context()
    first = await conversation.async_converse(
        hass, "turn off the lamps", None, context=context, agent_id=agent_id
    )

    async def _yes() -> conversation.ConversationResult:
        return await conversation.async_converse(
            hass, "yes", first.conversation_id, context=context, agent_id=agent_id
        )

    return writes, _yes


@pytest.mark.parametrize(
    ("status", "body"),
    [(429, {}), (503, {}), (429, {"code": "rate_limited"}), (503, {"code": "busy"})],
)
async def test_yes_refused_as_busy_is_kept_for_the_next_yes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    body: dict[str, Any],
) -> None:
    """A refusal before anything ran keeps the hold; the change then runs once."""
    writes, yes = await _proposed_then_yes(
        hass,
        mock_config_entry,
        aioclient_mock,
        [(status, body), (200, {"text": "ok"})],
    )

    refused = await yes()
    assert refused.response.response_type is intent.IntentResponseType.ERROR
    done = await yes()
    assert _spoken(done) == "Done: Turn off the lamps"
    assert [write["intents"] for write in writes] == [writes[0]["intents"]] * 2

    await yes()
    assert len(writes) == 2


async def test_yes_that_failed_after_the_start_does_not_keep_the_hold(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A change that may have run is never offered twice."""
    writes, yes = await _proposed_then_yes(
        hass, mock_config_entry, aioclient_mock, [(504, {})]
    )

    await yes()
    await yes()
    assert len(writes) == 1


async def test_a_kept_hold_expires_when_it_first_would(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_status: None,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Keeping the hold does not start its time again."""
    writes, yes = await _proposed_then_yes(
        hass, mock_config_entry, aioclient_mock, [(429, {})]
    )

    freezer.tick(CHAT_PENDING_TTL - timedelta(seconds=10))
    await yes()
    freezer.tick(timedelta(seconds=11))
    await yes()
    assert len(writes) == 1

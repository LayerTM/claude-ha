"""Conversation agent for Claude, backed by the Claude Code app.

Chat can ACT on Home Assistant: benign, model-low-risk actions run immediately;
anything the deterministic classifier (:mod:`.risk`) flags — or that the model
marks non-low, or that the user pinned as critical — is held and confirmed with a
plain yes/no. The confirmed write replays the exact validated intents, so it does
not depend on any model memory of what is being confirmed. The app's coarse
per-domain 403 is a backstop; Assist entity exposure is the outer ceiling.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
import re
from typing import Any, Final, Literal

import yaml

from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, intent, issue_registry as ir
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import (
    ActionOutcome,
    ClaudeActionFailedError,
    ClaudeAuthExpiredError,
    ClaudeConnectionError,
    ClaudeError,
    ClaudeRateLimitError,
    MemoryChange,
    MemoryItem,
    PromptResult,
    Proposal,
    StreamDelta,
    async_error_message,
)
from .automation_commit import (
    async_commit_automation,
    async_delete_automation,
    async_read_automation_config,
    async_update_automation,
    find_automations,
)
from .confirm import CHAT_PENDING_TTL, DATA_PENDING_CHAT, PendingProposal
from .const import (
    CONF_AUTO_EXECUTE,
    CONF_CAMERA_VISION,
    CONF_CRITICAL_ENTITIES,
    CONF_MEMORY,
    CONF_WEB,
    CONFIRMATION_AUTO,
    CONFIRMATION_CONFIRMED,
    DOMAIN,
    ISSUE_SIGNIN_EXPIRED,
    ISSUE_WEB_DISABLED,
    LOGGER,
    MODE_WRITE,
    SURFACE_TEXT,
    SURFACE_VOICE,
    refused_key,
)
from .coordinator import ClaudeConfigEntry, ClaudeStatusCoordinator
from .engines import engine_for_entry
from .entity import build_device_info
from .issues import async_clear_issues, async_raise_issue
from .memory import async_may_edit_household
from .outcome import WriteWatch
from .places import turn_area_name
from .replies import Words, async_words
from .risk import is_auto_ok
from .vision import list_cameras, resolve_camera
from .web import async_note_web_outcome

# Declared for the parallel-updates quality rule. Conversation turns are not
# entity state updates, so this does not gate them; the app owns concurrency
# control (it returns 503 when its own cap is reached).
PARALLEL_UPDATES = 0

# What a write says of a target that never showed the state it was asked for.
_NOT_REACHED: Final = {
    STATE_ON: "write_not_turned_on",
    STATE_OFF: "write_not_turned_off",
}

# Conservative yes/no vocabulary (case-insensitive, trimmed). Unknown => neither.
_AFFIRM = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "ok",
        "okay",
        "sure",
        "confirm",
        "do it",
        "go ahead",
        "так",
        "добре",
        "давай",
        "підтверджую",
    }
)
_DENY = frozenset({"no", "nope", "cancel", "stop", "don't", "ні", "скасуй", "відміна"})


def _decision(text: str, words: Words) -> bool | None:
    """Return True (affirm), False (deny) or None (neither) for a reply.

    The English words and the language's own (its ``confirm_yes`` / ``confirm_no``
    translation) count; nothing else does.
    """
    normalized = text.strip().lower()
    if normalized in _AFFIRM or normalized in words.vocabulary("confirm_yes"):
        return True
    if normalized in _DENY or normalized in words.vocabulary("confirm_no"):
        return False
    return None


def _surface(user_input: conversation.ConversationInput) -> str:
    """Whether this turn will be spoken aloud.

    HA only sets ``satellite_id`` when the turn comes through an assist_satellite
    (a voice satellite, VoIP, or the companion-app mic) — i.e. audio in, TTS out.
    Text chat leaves it None. That's the sole reliable "will be spoken" signal on
    ``ConversationInput``; the pipeline's TTS stage is not exposed to the agent.
    """
    return SURFACE_VOICE if user_input.satellite_id is not None else SURFACE_TEXT


# Delete-an-automation intent. Fires only when a delete verb AND the word
# "automation" both appear, so a normal chat turn is never intercepted. Multi-lingual
# (en/uk/pl). Mis-detection is safe: the target still fuzzy-matches (0 -> "none
# found") and the delete is always confirmed, so nothing is removed without a yes.
_DELETE_VERBS = frozenset(
    {
        "delete",
        "remove",
        "видали",
        "видалити",
        "видаліть",
        "прибери",
        "приберіть",
        "усунь",
        "usun",
        "usunąć",
        "skasuj",
        "skasować",
    }
)
_AUTOMATION_WORDS = ("automation", "автоматиз", "automatyzac")
# Create verbs: when present, "…automation that removes X" is a create request, not
# a delete — hand it to the model instead of intercepting it.
_CREATE_VERBS = frozenset(
    {
        "create",
        "add",
        "make",
        "setup",
        "створи",
        "створити",
        "додай",
        "stwórz",
        "utwórz",
    }
)


def _delete_query(text: str) -> str | None:
    """Return the target phrase if this asks to delete an automation, else None.

    The returned phrase has the delete verbs and the word "automation" stripped, so
    it is just the descriptor to match against existing automations (possibly empty,
    in which case the caller asks which one).
    """
    lowered = text.lower()
    words = re.findall(r"[^\W_]+", lowered, flags=re.UNICODE)
    if not any(word in _DELETE_VERBS for word in words):
        return None
    if any(word in _CREATE_VERBS for word in words):
        return None  # "create an automation that removes X" is a create, not a delete
    if not any(marker in lowered for marker in _AUTOMATION_WORDS):
        return None
    target = [
        word
        for word in words
        if word not in _DELETE_VERBS
        and not any(word.startswith(marker) for marker in _AUTOMATION_WORDS)
    ]
    return " ".join(target)


# Modify-an-automation intent, same shape as delete. Multi-lingual (en/uk/pl). The
# target is taken from the words BEFORE "automation" ("change my <target> automation
# to 9am"), so the trailing change text doesn't dilute the match.
_MODIFY_VERBS = frozenset(
    {
        "change",
        "update",
        "edit",
        "adjust",
        "modify",
        "rename",
        "зміни",
        "змінити",
        "онови",
        "оновити",
        "редагуй",
        "відредагуй",
        "zmień",
        "zmienić",
        "edytuj",
        "zaktualizuj",
    }
)


def _modify_query(text: str) -> str | None:
    """Return the target reference if this asks to modify an automation, else None.

    A create or delete verb wins (those are handled elsewhere / are not a modify).
    The target is the descriptor before the word "automation".
    """
    lowered = text.lower()
    words = re.findall(r"[^\W_]+", lowered, flags=re.UNICODE)
    if not any(word in _MODIFY_VERBS for word in words):
        return None
    if any(word in _CREATE_VERBS or word in _DELETE_VERBS for word in words):
        return None
    marker_index = next(
        (
            index
            for index, word in enumerate(words)
            if any(word.startswith(prefix) for prefix in _AUTOMATION_WORDS)
        ),
        None,
    )
    if marker_index is None:
        return None
    target = [word for word in words[:marker_index] if word not in _MODIFY_VERBS]
    return " ".join(target)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ClaudeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the conversation entity from a config entry."""
    entities: list[ClaudeConversationEntity] = [
        ClaudeConversationEntity(entry.runtime_data.status)
    ]
    registry = er.async_get(hass)
    web_unique_id = f"{entry.entry_id}_web"
    if entry.options.get(CONF_WEB, False):
        entities.append(ClaudeWebConversationEntity(entry.runtime_data.status))
    else:
        # Switched off: the agent is gone, not left behind as an unavailable one,
        # and the repair about its refused answers goes with it.
        async_clear_issues(hass, entry.entry_id, ISSUE_WEB_DISABLED)
        if (
            web_entity_id := registry.async_get_entity_id(
                "conversation", DOMAIN, web_unique_id
            )
        ) is not None:
            registry.async_remove(web_entity_id)
    async_add_entities(entities)


class ClaudeConversationEntity(conversation.ConversationEntity):
    """Forwards HA Assist messages to Claude and acts on its proposals."""

    _attr_has_entity_name = True
    _attr_name: str | None = None
    # The app can stream the answer as NDJSON deltas (>= 1.17.0); older
    # apps return a full JSON body, which the client yields as one result.
    _attr_supports_streaming = True
    # Claude acts on the home (auto-run or confirmed writes, automations). HA
    # reads this to drop the Assist dialog's "cannot control your home" warning;
    # with "prefer handling commands locally" it also stops answering state
    # questions locally and passes them on to this agent.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, coordinator: ClaudeStatusCoordinator) -> None:
        """Init from the runtime coordinator (which owns the API client)."""
        self.coordinator = coordinator
        entry = coordinator.config_entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = build_device_info(entry, coordinator.data)

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Claude handles any language, so match all."""
        return MATCH_ALL

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Answer, and act on the request — automatically or after confirmation."""
        hass = self.coordinator.hass
        entry = self.coordinator.config_entry
        conv_id = chat_log.conversation_id
        caller = user_input.context.user_id
        text = user_input.text
        words = await async_words(hass, user_input.language)
        pending_store: dict[tuple[str, str | None], PendingProposal] = (
            hass.data.setdefault(DATA_PENDING_CHAT, {})
        )

        # A. Resolve a confirmation that is pending for this conversation. Only the
        # caller it was held for, on this entry, can answer it: a conversation id
        # can be shared, and a yes from someone else is not that caller's yes.
        # The hold is keyed by caller too, so another caller's turn never sees,
        # replaces or discards it.
        resolved = await self._async_answer_hold(
            user_input, chat_log, pending_store, words
        )
        if resolved is not None:
            return resolved

        # A2. A "delete my <x> automation" request is handled locally against the
        # automation registry — it never goes to the model, and only ever removes
        # an unambiguous, user-confirmed target.
        delete_query = _delete_query(text)
        if delete_query is not None:
            return await self._handle_delete_request(
                user_input,
                chat_log,
                conv_id,
                pending_store,
                entry,
                caller,
                delete_query,
                words,
            )

        # A3. A "change my <x> automation ..." request: resolve the target locally,
        # then have the model edit its REAL config (only when the app supports it).
        modify_query = _modify_query(text)
        if (
            modify_query is not None
            and self.coordinator.client.supports_edit_automation
        ):
            return await self._handle_modify_request(
                user_input,
                chat_log,
                conv_id,
                pending_store,
                entry,
                caller,
                modify_query,
                words,
            )

        # B. Fresh read, streamed live into the chat log. When vision is enabled,
        # the model is told which Assist-exposed cameras it may look at.
        cameras, image_entity = self._vision_request(entry, text)
        try:
            result, streamed = await self._async_stream_read(
                user_input,
                chat_log,
                text,
                conv_id,
                caller,
                image_entity,
                cameras=cameras,
            )
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)

        # The model drafted an automation. Show it and hold it for a yes/no confirm;
        # the confirmed commit re-validates + allow-lists + writes it in-process.
        if result.automation is not None:
            automation = result.automation
            alias = _automation_alias(automation, words)
            pending_store[conv_id, user_input.context.user_id] = PendingProposal(
                entry_id=entry.entry_id,
                prompt=text,
                intents=[],
                caller=caller,
                summary=alias,
                expires_at=dt_util.utcnow() + CHAT_PENDING_TTL,
                automation=automation,
            )
            return await self._automation_confirm_reply(
                user_input,
                chat_log,
                automation,
                result.text,
                streamed,
                alias,
                words,
                note=self._dropped_memory_note(user_input, result, words),
            )

        proposal = result.proposal
        if proposal is None or not proposal.intents:
            return await self._plain_reply(
                user_input, chat_log, conv_id, pending_store, result, streamed, words
            )

        summary = proposal.summary.strip() or words("requested_change")

        # C/D. Auto-execute benign, model-low-risk actions.
        auto_execute = entry.options.get(CONF_AUTO_EXECUTE, True)
        critical = entry.options.get(CONF_CRITICAL_ENTITIES, [])
        if auto_execute and is_auto_ok(hass, proposal.intents, critical):
            written = await self._async_auto_write(
                user_input, chat_log, result, conv_id, proposal.intents, summary, words
            )
            if written is not None:
                return written

        # E. Hold the exact validated intents and ask for confirmation. The answer
        # already streamed, so append only the proposal + confirmation affordance.
        pending_store[conv_id, user_input.context.user_id] = PendingProposal(
            entry_id=entry.entry_id,
            prompt=text,
            intents=proposal.intents,
            caller=caller,
            summary=summary,
            expires_at=dt_util.utcnow() + CHAT_PENDING_TTL,
        )
        answer = "" if streamed else result.text
        note = self._dropped_memory_note(user_input, result, words)
        if _surface(user_input) == SURFACE_VOICE:
            # Spoken: drop the markdown proposal block, targets and "(yes/no)" —
            # all noise aloud — for one short, speakable confirmation.
            message = _spoken_confirm(answer, summary, words, note)
        else:
            proposed = _render_proposal(answer, proposal, words)
            message = f"{proposed}\n\n{words('confirm_ask')}".strip() + note
        return await self._reply(user_input, chat_log, message)

    def _vision_request(
        self, entry: ClaudeConfigEntry, text: str
    ) -> tuple[list[dict[str, str]] | None, str | None]:
        """Return a read's ``cameras`` and ``image_entity``; at most one is set."""
        if not entry.options.get(CONF_CAMERA_VISION, False):
            return None, None
        if self.coordinator.client.supports_cameras:
            return list_cameras(self.coordinator.hass), None
        # An app without ``cameras``: at most one camera, picked from the words.
        # Delete this branch once the minimum app version lists the field.
        return None, resolve_camera(self.coordinator.hass, text)

    async def _async_auto_write(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        read: PromptResult,
        conv_id: str,
        intents: list[dict[str, Any]],
        summary: str,
        words: Words,
    ) -> conversation.ConversationResult | None:
        """Run an auto-executable write; say what it did, or ``None`` to confirm.

        ``None`` is a refusal before anything ran (e.g. the app's 403
        backstop). A write that ran and failed is said, not asked again; so is one
        whose outcome is unknown (connection lost or timed out), because a held
        confirmation would run it twice. An ``action_failed`` that names no
        action is an error, never "Done".
        """
        note = self._dropped_memory_note(user_input, read, words)
        with WriteWatch(self.coordinator.hass, intents) as watch:
            try:
                written = await self.coordinator.client.async_prompt(
                    user_input.text,
                    mode=MODE_WRITE,
                    intents=intents,
                    confirmation=CONFIRMATION_AUTO,
                    conversation_id=conv_id,
                    caller=user_input.context.user_id,
                    language=user_input.language,
                    surface=_surface(user_input),
                )
            except ClaudeActionFailedError as err:
                if not err.actions:
                    return await self._error(user_input, chat_log, err)
                actions: list[ActionOutcome] | None = err.actions
            except ClaudeConnectionError:
                reply = words("write_unconfirmed", summary=summary)
                return await self._reply(user_input, chat_log, f"{reply}{note}")
            except ClaudeError:
                return None
            else:
                actions = written.actions
            return await self._written(
                user_input, chat_log, watch, intents, summary, words, actions, note
            )

    async def _async_stream_read(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
        conv_id: str,
        caller: str | None,
        image_entity: str | None,
        edit_automation: dict[str, Any] | None = None,
        cameras: list[dict[str, str]] | None = None,
    ) -> tuple[PromptResult, str]:
        """Stream a read into the chat log; return its result and what streamed.

        Text deltas are added live; the final ``PromptResult`` (carrying the
        proposal) is captured out of band. The streamed answer, as recorded in the
        chat log, is empty when the app answered with a plain JSON body (no
        deltas) so the caller records it.
        ``edit_automation`` (a target's current config) asks the model to edit it.
        """
        captured: dict[str, PromptResult] = {}
        streamed = ""

        async def _deltas() -> Any:
            started = False
            async for chunk in self.coordinator.client.async_prompt_stream(
                text,
                conversation_id=conv_id,
                caller=caller,
                image_entity=image_entity,
                language=user_input.language,
                surface=_surface(user_input),
                edit_automation=edit_automation,
                memory=self._memory_for_prompt(caller),
                cameras=cameras,
                area=turn_area_name(
                    self.coordinator.hass,
                    user_input.satellite_id,
                    user_input.device_id,
                ),
            ):
                if isinstance(chunk, PromptResult):
                    captured["result"] = chunk
                elif isinstance(chunk, StreamDelta) and chunk.text:
                    if not started:
                        yield {"role": "assistant"}
                        started = True
                    yield {"content": chunk.text}
            # A cut answer always ends with the app's explanation, whatever the
            # reason; without it the user sees only the half sentence.
            degraded = captured.get("result")
            if started and degraded is not None and degraded.degraded:
                yield {"content": f"\n\n{degraded.text}"}

        async for content in chat_log.async_add_delta_content_stream(
            user_input.agent_id, _deltas()
        ):
            if isinstance(content, conversation.AssistantContent):
                streamed = content.content or ""

        result = captured.get("result")
        if result is None:
            raise ClaudeError("The app returned no result", translation_key="no_result")
        return result, streamed

    def _dropped_memory_note(
        self,
        user_input: conversation.ConversationInput,
        result: PromptResult,
        words: Words,
    ) -> str:
        """Say that a memory suggestion beside an action was not kept.

        One yes never means two things, so the action takes the confirmation and
        the suggestion is dropped — said, not silent.
        """
        if result.memory_change is None or not self._memory_on:
            return ""
        separator = " " if _surface(user_input) == SURFACE_VOICE else "\n\n"
        return f"{separator}{words('memory_dropped')}"

    @property
    def _memory_on(self) -> bool:
        """Whether this entry keeps facts between conversations."""
        return bool(self.coordinator.config_entry.options.get(CONF_MEMORY, True))

    def _memory_for_prompt(self, caller: str | None) -> list[MemoryItem] | None:
        """Return the facts a read by ``caller`` carries, or None when off."""
        if not self._memory_on:
            return None
        return self.coordinator.config_entry.runtime_data.memory.for_prompt(caller)

    async def _plain_reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        conv_id: str,
        pending_store: dict[tuple[str, str | None], PendingProposal],
        result: PromptResult,
        streamed: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Answer a turn with no action: hold a suggested memory change, if any.

        A turn without a user (a voice satellite, an automation) reads the
        household's facts but never changes them: a spoken yes is not an identity.
        """
        if result.memory_change is not None and self._memory_on:
            if user_input.context.user_id is None:
                answer = "" if streamed else result.text
                message = f"{answer}\n\n{words('memory_needs_user')}".strip()
                return await self._reply(user_input, chat_log, message)
            return await self._memory_confirm_reply(
                user_input,
                chat_log,
                conv_id,
                pending_store,
                result.memory_change,
                result.text,
                streamed,
                words,
            )
        return await self._answer_reply(user_input, chat_log, result.text, streamed)

    async def _memory_confirm_reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        conv_id: str,
        pending_store: dict[tuple[str, str | None], PendingProposal],
        change: MemoryChange,
        text: str,
        streamed: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Hold a suggested memory change and ask to confirm — nothing is saved yet.

        Only ids of facts this caller can see are kept; a suggestion that is
        left with nothing to do is answered as a plain reply.
        """
        caller = user_input.context.user_id
        memory = self.coordinator.config_entry.runtime_data.memory
        household = await async_may_edit_household(self.hass, caller)
        visible = {
            fact.id: fact.text for fact in memory.editable(caller, household=household)
        }
        forget = tuple(fact_id for fact_id in change.forget if fact_id in visible)
        change = MemoryChange(change.remember, forget)
        if not change.remember and not change.forget:
            return await self._answer_reply(user_input, chat_log, text, streamed)
        answer = "" if streamed else text
        pending_store[conv_id, user_input.context.user_id] = PendingProposal(
            entry_id=self.coordinator.config_entry.entry_id,
            prompt=user_input.text,
            intents=[],
            caller=caller,
            summary="",
            expires_at=dt_util.utcnow() + CHAT_PENDING_TTL,
            memory_change=change,
        )
        lines = [words("remember_line", fact=fact) for fact in change.remember]
        lines += [
            words("forget_line", fact=visible[fact_id]) for fact_id in change.forget
        ]
        if _surface(user_input) == SURFACE_VOICE:
            # _spoken_confirm ends the summary with its own full stop.
            message = _spoken_confirm(
                answer, ". ".join(line.rstrip(".") for line in lines), words
            )
        else:
            parts = [answer.strip()] if answer.strip() else []
            parts.append("\n".join(lines))
            parts.append(words("confirm_ask"))
            message = "\n\n".join(parts)
        return await self._reply(user_input, chat_log, message)

    async def _async_apply_memory(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        change: MemoryChange,
        caller: str | None,
        words: Words,
    ) -> conversation.ConversationResult:
        """Save / remove the confirmed facts; a full or invalid set says why."""
        memory = self.coordinator.config_entry.runtime_data.memory
        household = await async_may_edit_household(self.hass, caller)
        removed = await memory.async_forget(change.forget, caller, household=household)
        lines = [words("forgot", fact=fact.text) for fact in removed]
        try:
            for text in change.remember:
                fact = await memory.async_remember(text, caller)
                lines.append(words("remembered", fact=fact.text))
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)
        return await self._reply(
            user_input, chat_log, "\n".join(lines) or words("write_done_bare")
        )

    async def _answer_reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
        streamed: str,
    ) -> conversation.ConversationResult:
        """Return a pure-answer turn (no proposal)."""
        if streamed:
            # The streamed deltas are already the assistant turn.
            return self._result(user_input, chat_log, streamed)
        return await self._reply(user_input, chat_log, text)

    async def _automation_confirm_reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        automation: dict[str, Any],
        text: str,
        streamed: str,
        alias: str,
        words: Words,
        update: bool = False,
        note: str = "",
    ) -> conversation.ConversationResult:
        """Show a drafted automation and ask to confirm — this never writes it.

        ``update`` is False for a new automation and True for a modify. Text
        turns get the exact config as a YAML block plus a yes/no question. Voice turns
        skip the YAML (noise aloud) for a short spoken confirmation. The write only
        happens on the next turn if the user confirms.
        """
        answer = "" if streamed else text
        if _surface(user_input) == SURFACE_VOICE:
            key = "automation_update_spoken" if update else "automation_create_spoken"
            message = _spoken_confirm(answer, words(key, alias=alias), words, note)
            return await self._reply(user_input, chat_log, message)
        block = _render_automation_draft(answer, automation, words)
        ask = words("automation_update_ask" if update else "automation_create_ask")
        return await self._reply(user_input, chat_log, f"{block}\n\n{ask}{note}")

    async def _async_commit_automation(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        automation: dict[str, Any],
        summary: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Commit a confirmed drafted automation; a rejection is a clean chat error."""
        try:
            await async_commit_automation(self.coordinator.hass, automation)
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)
        return await self._reply(
            user_input, chat_log, words("automation_created", summary=summary)
        )

    async def _handle_modify_request(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        conv_id: str,
        pending_store: dict[tuple[str, str | None], PendingProposal],
        entry: ClaudeConfigEntry,
        caller: str | None,
        query: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Resolve a modify target, have the model edit its config, hold to confirm."""
        hass = self.coordinator.hass
        matches = find_automations(hass, query)
        if not matches:
            return await self._reply(
                user_input, chat_log, words("automation_not_found")
            )
        if len(matches) > 1:
            names = ", ".join(f"'{match.name}'" for match in matches)
            return await self._reply(
                user_input, chat_log, words("automation_ambiguous", names=names)
            )
        target = matches[0]
        try:
            current = await async_read_automation_config(hass, target.config_id)
        except ClaudeError as err:
            # An unreadable store says why; it must not read as "no such automation".
            return await self._error(user_input, chat_log, err)
        if current is None:
            return await self._reply(
                user_input, chat_log, words("automation_unreadable")
            )
        try:
            result, streamed = await self._async_stream_read(
                user_input,
                chat_log,
                user_input.text,
                conv_id,
                caller,
                image_entity=None,
                edit_automation=current,
            )
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)
        if result.automation is None:
            # The model didn't return an updated config (e.g. it declined) — just
            # show its answer; nothing is held for confirmation.
            return await self._answer_reply(user_input, chat_log, result.text, streamed)
        updated = result.automation
        alias = _automation_alias(updated, words)
        pending_store[conv_id, user_input.context.user_id] = PendingProposal(
            entry_id=entry.entry_id,
            prompt=user_input.text,
            intents=[],
            caller=caller,
            summary=alias,
            expires_at=dt_util.utcnow() + CHAT_PENDING_TTL,
            automation=updated,
            update_target_id=target.config_id,
        )
        return await self._automation_confirm_reply(
            user_input,
            chat_log,
            updated,
            result.text,
            streamed,
            alias,
            words,
            update=True,
        )

    async def _async_update_automation(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        automation: dict[str, Any],
        target_id: str,
        summary: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Update a confirmed automation in place; a failure is a clean chat error."""
        try:
            await async_update_automation(self.coordinator.hass, automation, target_id)
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)
        return await self._reply(
            user_input, chat_log, words("automation_updated", summary=summary)
        )

    async def _async_answer_hold(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        pending_store: dict[tuple[str, str | None], PendingProposal],
        words: Words,
    ) -> conversation.ConversationResult | None:
        """Take this turn as the answer to a held change, if one is waiting.

        ``None`` means it is not one (nothing held, neither yes nor no, or
        expired). The hold is dropped before the change runs, and put back only
        when the app refused before running anything: a change that may have run
        is never offered twice.
        """
        key = (chat_log.conversation_id, user_input.context.user_id)
        pending = pending_store.get(key)
        entry_id = self.coordinator.config_entry.entry_id
        if pending is None or pending.entry_id != entry_id:
            return None
        del pending_store[key]
        try:
            return await self._resolve_pending(
                user_input, chat_log, user_input.text, pending, words
            )
        except ClaudeRateLimitError as err:
            # A proposal made meanwhile takes precedence.
            pending_store.setdefault(key, pending)
            return await self._error(user_input, chat_log, err)

    async def _resolve_pending(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
        pending: PendingProposal,
        words: Words,
    ) -> conversation.ConversationResult | None:
        """Act on a pending confirmation; return None to treat the turn as fresh.

        "Yes" runs the held action (delete / automation commit / entity write);
        "no" cancels; anything else (or an expired hold) falls through.
        """
        decision = _decision(text, words)
        if decision is True and pending.expires_at >= dt_util.utcnow():
            if pending.memory_change is not None:
                return await self._async_apply_memory(
                    user_input, chat_log, pending.memory_change, pending.caller, words
                )
            if pending.delete_automation_id is not None:
                return await self._async_delete_automation(
                    user_input,
                    chat_log,
                    pending.delete_automation_id,
                    pending.summary,
                    words,
                )
            if pending.automation is not None:
                if pending.update_target_id is not None:
                    return await self._async_update_automation(
                        user_input,
                        chat_log,
                        pending.automation,
                        pending.update_target_id,
                        pending.summary,
                        words,
                    )
                return await self._async_commit_automation(
                    user_input, chat_log, pending.automation, pending.summary, words
                )
            return await self._async_write(
                user_input,
                chat_log,
                pending.prompt,
                pending.intents,
                pending.summary,
                words,
            )
        if decision is False:
            return await self._reply(user_input, chat_log, words("cancelled"))
        return None

    async def _handle_delete_request(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        conv_id: str,
        pending_store: dict[tuple[str, str | None], PendingProposal],
        entry: ClaudeConfigEntry,
        caller: str | None,
        query: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Resolve a delete request: none -> say so, many -> ask, one -> confirm."""
        matches = find_automations(self.coordinator.hass, query)
        if not matches:
            return await self._reply(
                user_input, chat_log, words("automation_not_found")
            )
        if len(matches) > 1:
            names = ", ".join(f"'{match.name}'" for match in matches)
            return await self._reply(
                user_input, chat_log, words("automation_ambiguous", names=names)
            )
        match = matches[0]
        pending_store[conv_id, user_input.context.user_id] = PendingProposal(
            entry_id=entry.entry_id,
            prompt=user_input.text,
            intents=[],
            caller=caller,
            summary=match.name,
            expires_at=dt_util.utcnow() + CHAT_PENDING_TTL,
            delete_automation_id=match.config_id,
        )
        if _surface(user_input) == SURFACE_VOICE:
            message = _spoken_confirm(
                "", words("automation_delete_spoken", name=match.name), words
            )
        else:
            # Hassfest forbids quotes around a placeholder, so the code quotes the name.
            message = words("automation_delete_ask", name=f"'{match.name}'")
        return await self._reply(user_input, chat_log, message)

    async def _async_delete_automation(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        config_id: str,
        summary: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Delete a confirmed automation; a failure is a clean chat error."""
        try:
            await async_delete_automation(self.coordinator.hass, config_id)
        except ClaudeError as err:
            return await self._error(user_input, chat_log, err)
        return await self._reply(
            user_input, chat_log, words("automation_deleted", summary=summary)
        )

    async def _async_write(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        prompt: str,
        intents: list[dict[str, Any]],
        summary: str,
        words: Words,
    ) -> conversation.ConversationResult:
        """Run a confirmed write with the stored, validated intents."""
        with WriteWatch(self.coordinator.hass, intents) as watch:
            try:
                result = await self.coordinator.client.async_prompt(
                    prompt,
                    mode=MODE_WRITE,
                    intents=intents,
                    confirmation=CONFIRMATION_CONFIRMED,
                    conversation_id=chat_log.conversation_id,
                    caller=user_input.context.user_id,
                    language=user_input.language,
                    surface=_surface(user_input),
                )
            except ClaudeActionFailedError as err:
                if not err.actions:
                    return await self._error(user_input, chat_log, err)
                actions: list[ActionOutcome] | None = err.actions
            except ClaudeRateLimitError:
                raise
            except ClaudeError as err:
                return await self._error(user_input, chat_log, err)
            else:
                actions = result.actions
            return await self._written(
                user_input, chat_log, watch, intents, summary, words, actions
            )

    async def _written(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        watch: WriteWatch,
        intents: list[dict[str, Any]],
        summary: str,
        words: Words,
        actions: list[ActionOutcome] | None,
        note: str = "",
    ) -> conversation.ConversationResult:
        """Say what a write did, from the app's answer and the home's state."""
        observed = await watch.async_outcome(
            actions, intents, lambda state: words(_NOT_REACHED[state])
        )
        reply = _write_reply(self.coordinator.hass, words, summary, observed)
        return await self._reply(user_input, chat_log, f"{reply}{note}", observed)

    async def _reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
        actions: list[ActionOutcome] | None = None,
    ) -> conversation.ConversationResult:
        """Say a reply and build the result; ``actions`` are a write's outcomes."""
        await _say(user_input, chat_log, text)
        return self._result(user_input, chat_log, text, actions)

    def _result(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        speech: str,
        actions: list[ActionOutcome] | None = None,
    ) -> conversation.ConversationResult:
        """Build the turn's result from the answer this agent just recorded.

        Home Assistant's ``async_get_result_from_chat_log`` adopts the last intent
        result in the chat log since an LLM agent provided its prompt data. This
        agent never provides it (Claude runs in the app), so a local intent
        the Assist pipeline tried and failed before falling back here would make
        Claude's answer an error response.

        A write's result names its targets: the ones every action went through
        on as succeeded, the rest as failed, and a write with any failure is an
        error response, never ``action_done``.
        """
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(speech)
        if actions is not None:
            done, failed = _split_targets(actions)
            if failed:
                response.async_set_error(
                    intent.IntentResponseErrorCode.FAILED_TO_HANDLE, speech
                )
            response.async_set_results(
                success_results=[self._result_target(target) for target in done],
                failed_results=[self._result_target(target) for target in failed],
            )
        return conversation.ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=chat_log.continue_conversation,
        )

    def _result_target(self, target: str) -> intent.IntentResponseTarget:
        """Name one entity a write acted on, as an intent response does."""
        state = self.coordinator.hass.states.get(target)
        return intent.IntentResponseTarget(
            name=state.name if state is not None else target,
            type=intent.IntentResponseTargetType.ENTITY,
            id=target,
        )

    async def _error(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        err: ClaudeError,
    ) -> conversation.ConversationResult:
        """Answer with the error's translation in the conversation's language.

        The exception's own text is detail for the log and is never spoken. An
        expired sign-in also raises the repair here, right from the failing
        turn — faster than waiting for the next status poll (which raises the
        same issue independently; see :mod:`.health`).
        """
        LOGGER.debug("Chat turn failed (%s): %s", err.translation_key, err)
        if isinstance(err, ClaudeAuthExpiredError):
            entry = self.coordinator.config_entry
            engine = engine_for_entry(entry)
            assert engine is not None
            async_raise_issue(
                self.hass,
                entry.entry_id,
                ISSUE_SIGNIN_EXPIRED,
                severity=ir.IssueSeverity.ERROR,
                persistent=True,
                learn_more_url="https://github.com/LayerTM/claude-ha#health-checks",
                placeholders=engine.placeholders,
                translation_key=refused_key(ISSUE_SIGNIN_EXPIRED, err.credential),
            )
        message = await async_error_message(self.hass, user_input.language, err)
        await _say(user_input, chat_log, message)
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, message)
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id
        )


async def _say(
    user_input: conversation.ConversationInput,
    chat_log: conversation.ChatLog,
    text: str,
) -> None:
    """Add a reply to the chat log the way streamed text is added.

    An Assist pipeline whose text-to-speech takes streamed text speaks what
    reaches the chat log as deltas once the turn has streamed enough, and from
    then on nothing else: a reply added whole would be in the result but never
    heard. Sent as one more assistant message of deltas, it is spoken after
    the streamed answer, and it is the whole answer otherwise.
    """

    async def _deltas() -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
        yield {"role": "assistant"}
        yield {"content": text}

    async for _content in chat_log.async_add_delta_content_stream(
        user_input.agent_id, _deltas()
    ):
        pass


def _write_reply(
    hass: HomeAssistant,
    words: Words,
    summary: str,
    actions: list[ActionOutcome] | None,
) -> str:
    """Say what a write did: "Done" only when every action reported ok.

    The verdict is decided here, never by the model; only its words come from the
    conversation's language. A core that sends no ``actions`` (an older one) is
    taken at its 200, as before. Otherwise each failed action is named by its
    target's friendly name with the reason, and the targets every action went
    through on are named too.
    """
    failed = [action for action in actions or () if not action.ok]
    if not failed:
        return words("write_done", summary=summary)
    done, _failed_targets = _split_targets(actions or [])
    text = words(
        "write_not_done",
        summary=summary,
        failed="; ".join(_failure(hass, words, action) for action in failed),
    )
    if done:
        text += words(
            "write_went_through",
            went_through=", ".join(_target_name(hass, words, t) for t in done),
        )
    return f"{text}."


def _split_targets(actions: list[ActionOutcome]) -> tuple[list[str], list[str]]:
    """Return a write's targets: the ones every action went through on, the rest.

    Each target once, in the order its first action came.
    """
    failed = list(dict.fromkeys(a.target for a in actions if not a.ok))
    done = [t for t in dict.fromkeys(a.target for a in actions) if t not in failed]
    return done, failed


def _failure(hass: HomeAssistant, words: Words, action: ActionOutcome) -> str:
    """Name one failed action: its target, and the reason Home Assistant gave."""
    name = _target_name(hass, words, action.target)
    return f"{name} ({action.error})" if action.error else name


def _target_name(hass: HomeAssistant, words: Words, target: str) -> str:
    """Return the friendly name of an entity target, or the target as given."""
    state = hass.states.get(target)
    return state.name if state is not None else target or words("target_fallback")


def _spoken_confirm(answer: str, summary: str, words: Words, note: str = "") -> str:
    """Build a short, TTS-friendly confirmation (no markdown, targets or slashes).

    The read answer has usually already streamed (``answer`` empty then); when it
    hasn't, it is kept so the spoken turn still carries it. A ``note`` goes
    before the question: the question is said last, and a reply that ends in a
    question mark is what keeps a voice satellite listening for the answer
    (``ChatLog.continue_conversation``). Its yes pairs with :data:`_AFFIRM`.
    """
    parts = [part.strip() for part in (answer, note) if part.strip()]
    parts.append(words("confirm_spoken", summary=summary))
    return " ".join(parts)


def _render_proposal(text: str, proposal: Proposal | None, words: Words) -> str:
    """Combine Claude's answer with a described proposal (summary + targets)."""
    if proposal is None:
        return text
    lines = [text] if text else []
    summary = proposal.summary.strip()
    if summary:
        lines.append("\n" + words("proposed", summary=summary))
    targets = sorted({t for item in proposal.intents for t in item.get("targets", [])})
    if targets:
        lines.append(words("affects", targets=", ".join(targets)))
    return "\n".join(line for line in lines if line).strip()


def _automation_alias(automation: dict[str, Any], words: Words) -> str:
    """Return the drafted automation's display name, or a sane fallback."""
    fallback = words("automation_fallback")
    return str(automation.get("alias") or fallback).strip() or fallback


def _render_automation_draft(
    text: str, automation: dict[str, Any], words: Words
) -> str:
    """Render a drafted automation as a readable YAML block for review.

    Nothing is written by rendering; the caller owns the confirm question. ``text``
    (the model's plain-language summary) is kept above the block when present, e.g.
    on a non-streamed turn.
    """
    body = yaml.safe_dump(
        automation, sort_keys=False, default_flow_style=False, allow_unicode=True
    ).strip()
    parts = [text.strip()] if text.strip() else []
    parts.append(words("automation_draft", alias=_automation_alias(automation, words)))
    parts.append(f"```yaml\n{body}\n```")
    return "\n\n".join(parts)


class ClaudeWebConversationEntity(ClaudeConversationEntity):
    """A second Assist agent that answers from the web and does nothing else.

    It never sees the home, keeps no history or memory, never shows or runs a
    proposal and never confirms anything, whatever the "act automatically"
    option says: every turn is one web-only question and its text answer. The
    house agent never asks the web; this one never asks the house.
    """

    _attr_name = "(web)"
    # No CONTROL: it cannot act on the home, so Assist keeps its warning.
    _attr_supported_features = conversation.ConversationEntityFeature(0)
    _attr_supports_streaming = False

    def __init__(self, coordinator: ClaudeStatusCoordinator) -> None:
        """Init beside the house agent, with a unique id of its own."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_web"

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Answer one question from the web, as text."""
        entry = self.coordinator.config_entry
        engine = engine_for_entry(entry)
        assert engine is not None
        try:
            result = await self.coordinator.client.async_prompt_web(
                user_input.text,
                caller=user_input.context.user_id,
                language=user_input.language,
                surface=_surface(user_input),
            )
        except ClaudeError as err:
            async_note_web_outcome(self.hass, entry.entry_id, engine, err)
            return await self._error(user_input, chat_log, err)
        async_note_web_outcome(self.hass, entry.entry_id, engine, None)
        return await self._reply(user_input, chat_log, result.text)

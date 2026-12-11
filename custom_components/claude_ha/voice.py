"""One-click local voice: install Whisper + Piper and wire a Claude pipeline.

A polished, non-console version of the app's ``/ha-voice`` skill. For a chosen
language it installs and starts the official Whisper (STT) and Piper (TTS)
apps, waits for the Wyoming integration to discover them, and creates an Assist
pipeline whose conversation agent is this Claude agent.

The values that depend on the live Supervisor / Piper catalogue are isolated as
constants below so they are trivial to correct: the official app slugs, their
option keys, and a best-effort default Piper voice per language (override with the
service's ``tts_voice``). The Wyoming engine ids and the tts voice are otherwise
discovered from the running system rather than guessed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
import re
from typing import Any

from aiohasupervisor import SupervisorError, SupervisorServiceUnavailableError

from homeassistant.components.hassio import (
    AddonError,
    AddonState,
    get_supervisor_client,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import UnknownFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .addon import get_addon_manager
from .const import LOGGER

# assist_pipeline stores its data under ``hass.data[HassKey("assist_pipeline")]``.
# We use the plain domain string rather than importing the module so this
# integration does not hard-depend on assist_pipeline (an optional
# after-dependency that pulls in tts/mutagen); it is only touched at runtime.
ASSIST_PIPELINE_DATA = "assist_pipeline"

# Official Supervisor app slugs and the integration that discovers them.
WHISPER_ADDON_SLUG = "core_whisper"
PIPER_ADDON_SLUG = "core_piper"
WHISPER_ADDON_NAME = "Whisper"
PIPER_ADDON_NAME = "Piper"
WYOMING_PLATFORM = "wyoming"

# Best-effort default Piper voice per language — VERIFY against the live Piper
# catalogue, a wrong id stops Piper from starting. Override with ``tts_voice``.
LANGUAGE_VOICES: dict[str, str] = {
    "en": "en_US-lessac-medium",
    "de": "de_DE-thorsten-medium",
    "fr": "fr_FR-siwis-medium",
    "es": "es_ES-davefx-medium",
    "it": "it_IT-riccardo-x_low",
    "nl": "nl_NL-mls_5809-low",
    "pl": "pl_PL-gosia-medium",
    "pt": "pt_BR-faber-medium",
    "ru": "ru_RU-dmitri-medium",
    "uk": "uk_UA-ukrainian_tts-medium",
}

# How long to wait for Wyoming to discover a freshly-started app.
ENGINE_DISCOVERY_TIMEOUT = 90


@dataclass(slots=True)
class VoiceSetupResult:
    """What the voice setup achieved."""

    stt_engine: str | None
    tts_engine: str | None
    pipeline_id: str | None


# Wyoming's Supervisor-discovery flows for exactly the two apps set up here.
_OWN_DISCOVERY_SLUGS = frozenset({WHISPER_ADDON_SLUG, PIPER_ADDON_SLUG})

# The flow context carries the app only inside ``configuration_url``, whose
# path prefix Home Assistant renamed (``hassio/addon`` became ``config/app``
# in 2026.11); the stable part is the trailing ``/<slug>/info``.
_DISCOVERY_URL_SLUG = re.compile(r"^homeassistant://.+/(?P<slug>[^/]+)/info$")


def _addon_host(slug: str) -> str:
    """Return the hostname Supervisor gives an app on the internal network."""
    return slug.replace("_", "-")


async def _async_addon_hosts(hass: HomeAssistant, slug: str) -> frozenset[str]:
    """Return every address a Wyoming entry may use for an app.

    Discovery stores the app's hostname; an entry added by hand may hold its
    internal IP address instead, which Supervisor reports once it is installed.
    """
    hosts = {_addon_host(slug)}
    with suppress(SupervisorError):
        info = await get_supervisor_client(hass).addons.addon_info(slug)
        if info.ip_address:
            hosts.add(str(info.ip_address))
    return frozenset(host.lower() for host in hosts)


@callback
def default_voice(language: str) -> str | None:
    """Return the best-effort default Piper voice for a language, if known."""
    return LANGUAGE_VOICES.get(language)


# Supervisor answers 503 ("not ready, please try again later") to a start or
# install while it is booting, restoring a backup or migrating its database. It
# clears on its own, so the setup waits it out instead of failing at once.
_BUSY_RETRY_SECONDS = 60.0
_BUSY_RETRY_INTERVAL = 5.0


def _busy_deadline() -> float:
    """Return when one setup run stops waiting for a busy Supervisor."""
    return asyncio.get_running_loop().time() + _BUSY_RETRY_SECONDS


async def _async_when_supervisor_idle[T](
    call: Callable[[], Awaitable[T]], deadline: float
) -> T:
    """Await a Supervisor call, retrying while Supervisor reports it is busy.

    Only the 503 state is retried, until the run's shared ``deadline``; every
    other failure (a rejected option, a missing app, no space) and a Supervisor
    still busy at the deadline raise at once.
    """
    while True:
        try:
            return await call()
        except AddonError as err:
            busy = isinstance(err.__cause__, SupervisorServiceUnavailableError)
            if not busy or asyncio.get_running_loop().time() >= deadline:
                raise
        await asyncio.sleep(_BUSY_RETRY_INTERVAL)


async def _async_ensure_addon(
    hass: HomeAssistant,
    slug: str,
    name: str,
    options: dict[str, object],
    deadline: float,
) -> None:
    """Install (if needed), configure and start one Supervisor app."""
    manager = get_addon_manager(hass, slug, name)
    try:
        info = await manager.async_get_addon_info()
        if info.state is AddonState.NOT_INSTALLED:
            await _async_when_supervisor_idle(manager.async_install_addon, deadline)
            info = await manager.async_get_addon_info()
        # Supervisor validates the whole option set, and apps grow required
        # options over time, so change only ours on top of what is stored.
        await _async_when_supervisor_idle(
            lambda: manager.async_set_addon_options({**info.options, **options}),
            deadline,
        )
        info = await manager.async_get_addon_info()
        if info.state is not AddonState.RUNNING:
            await _async_when_supervisor_idle(manager.async_start_addon, deadline)
    except AddonError as err:
        raise HomeAssistantError(
            translation_domain="claude_ha",
            translation_key="voice_addon_failed",
            translation_placeholders={"addon": slug, "error": str(err)},
        ) from err


@callback
def _wyoming_entries(
    hass: HomeAssistant, hosts: frozenset[str]
) -> list[ConfigEntry[Any]]:
    """Return the Wyoming config entries for one app's (lower-case) addresses."""
    return [
        entry
        for entry in hass.config_entries.async_entries(WYOMING_PLATFORM)
        if str(entry.data.get(CONF_HOST, "")).lower() in hosts
    ]


def _discovery_slug_of(flow: Any) -> str | None:
    """Return the app slug a Wyoming discovery flow carries (None if none)."""
    url = str(flow["context"].get("configuration_url", ""))
    match = _DISCOVERY_URL_SLUG.match(url)
    return match["slug"] if match else None


@callback
def _own_discoveries(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Return the pending Wyoming discoveries of Whisper and Piper as (flow, slug)."""
    return [
        (flow["flow_id"], slug)
        for flow in hass.config_entries.flow.async_progress_by_handler(
            WYOMING_PLATFORM, match_context={"source": "hassio"}
        )
        if (slug := _discovery_slug_of(flow)) is not None
        and slug in _OWN_DISCOVERY_SLUGS
    ]


@callback
def _async_dismiss(hass: HomeAssistant, flow_id: str) -> None:
    """Dismiss a discovery prompt that is no longer needed."""
    with suppress(UnknownFlow):
        hass.config_entries.flow.async_abort(flow_id)


async def _async_confirm_discovery(
    hass: HomeAssistant, flow_id: str, claimed: set[str]
) -> None:
    """Confirm one Wyoming discovery flow if it is for Whisper or Piper.

    The action is the user's explicit request to wire these two apps, so the
    prompt Wyoming would otherwise show for them is answered here. Any other
    Wyoming flow, or any other app's, is left to the user. An app that
    already has an entry (under any address it is known by, looked up now: the
    app may have just been started) is never wired a second time, and its
    prompt is dismissed. While one discovery of an app is being confirmed,
    another (a stale one is left behind when an app is reinstalled) is kept
    until that confirmation succeeds, then dismissed — so a failed confirmation
    still leaves a prompt to retry from.
    """
    slug = dict(_own_discoveries(hass)).get(flow_id)
    if slug is None:
        return
    hosts = await _async_addon_hosts(hass, slug)
    # No await from here to the claim: two confirmations cannot both pass.
    if _wyoming_entries(hass, hosts):
        _async_dismiss(hass, flow_id)
        return
    if slug in claimed:
        return
    claimed.add(slug)
    try:
        await hass.config_entries.flow.async_configure(flow_id, {})
    except (UnknownFlow, HomeAssistantError) as err:
        claimed.discard(slug)
        LOGGER.warning("Could not confirm the Wyoming discovery: %s", err)
        return
    for other, other_slug in _own_discoveries(hass):
        if other != flow_id and other_slug == slug:
            _async_dismiss(hass, other)


@callback
def _wyoming_engine_ids(
    hass: HomeAssistant, domain: str, hosts: frozenset[str]
) -> set[str]:
    """Return the entity ids of an app's Wyoming engines in a domain (stt/tts)."""
    entry_ids = {entry.entry_id for entry in _wyoming_entries(hass, hosts)}
    return {
        entry.entity_id
        for entry in er.async_get(hass).entities.values()
        if entry.domain == domain
        and entry.platform == WYOMING_PLATFORM
        and entry.config_entry_id in entry_ids
    }


async def _async_wait_for_engine(
    hass: HomeAssistant, domain: str, name: str, hosts: frozenset[str]
) -> str | None:
    """Return an app's Wyoming engine, waiting (bounded) for its discovery.

    An engine that is already registered is returned at once. Otherwise this is
    driven by entity-registry updates (Wyoming registers the engine once the
    Supervisor discovery for the started app lands), so there is no polling.
    An entry the user disabled never registers one, so that is said at once.
    """
    entries = _wyoming_entries(hass, hosts)
    if entries and all(entry.disabled_by is not None for entry in entries):
        raise HomeAssistantError(
            translation_domain="claude_ha",
            translation_key="voice_engine_disabled",
            translation_placeholders={"addon": name},
        )
    appeared = asyncio.Event()

    @callback
    def _check(_event: object = None) -> None:
        if _wyoming_engine_ids(hass, domain, hosts):
            appeared.set()

    cancel = hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _check)
    try:
        _check()  # it may already be present
        async with asyncio.timeout(ENGINE_DISCOVERY_TIMEOUT):
            await appeared.wait()
    except TimeoutError:
        LOGGER.warning("Timed out waiting for the Wyoming %s engine", domain)
        return None
    finally:
        cancel()
    return sorted(_wyoming_engine_ids(hass, domain, hosts))[0]


async def _async_create_pipeline(
    hass: HomeAssistant,
    *,
    name: str,
    language: str,
    conversation_entity_id: str,
    stt_engine: str,
    tts_engine: str,
    tts_voice: str,
    pipeline_id: str | None,
) -> str | None:
    """Create the Assist pipeline wiring Claude + the engines, or re-wire ours.

    ``pipeline_id`` is the pipeline an earlier run created, remembered by the
    caller: it is updated in place, so running the action again never piles up a
    second one. Any other pipeline, even one with the same name, is not ours and
    is left alone.
    """
    pipeline_data: Any = hass.data.get(ASSIST_PIPELINE_DATA)
    if pipeline_data is None:
        LOGGER.warning("assist_pipeline is not set up; skipping pipeline creation")
        return None
    store = pipeline_data.pipeline_store
    settings = {
        "name": name,
        "conversation_engine": conversation_entity_id,
        "conversation_language": language,
        "language": language,
        "stt_engine": stt_engine,
        "stt_language": language,
        "tts_engine": tts_engine,
        "tts_language": language,
        "tts_voice": tts_voice,
        "wake_word_entity": None,
        "wake_word_id": None,
    }
    if pipeline_id is not None and pipeline_id in store.data:
        pipeline = await store.async_update_item(pipeline_id, settings)
    else:
        pipeline = await store.async_create_item(settings)
    return str(pipeline.id)


async def async_setup_voice_pipeline(
    hass: HomeAssistant,
    conversation_entity_id: str,
    *,
    language: str,
    whisper_model: str | None,
    piper_voice: str,
    pipeline_name: str,
    pipeline_id: str | None = None,
) -> VoiceSetupResult:
    """Install Whisper + Piper, discover their engines and build the pipeline.

    ``pipeline_id`` is the pipeline a previous call returned; it is re-wired
    instead of creating another.
    """
    # Answer the discovery prompts as they appear; keep a stored model unless
    # the caller named one.
    confirmations: set[asyncio.Task[None]] = set()
    seen: set[str] = set()
    claimed: set[str] = set()

    @callback
    def _on_flow(event: str, flow_id: str) -> None:
        if event == "added" and flow_id not in seen:
            seen.add(flow_id)
            task = hass.async_create_task(
                _async_confirm_discovery(hass, flow_id, claimed)
            )
            confirmations.add(task)
            task.add_done_callback(confirmations.discard)

    unsubscribe = hass.config_entries.flow.async_subscribe_flow(_on_flow)
    try:
        whisper_options: dict[str, object] = {"language": language}
        if whisper_model:
            whisper_options["model"] = whisper_model
        # One busy-Supervisor budget for the whole setup, both apps included.
        deadline = _busy_deadline()
        await _async_ensure_addon(
            hass, WHISPER_ADDON_SLUG, WHISPER_ADDON_NAME, whisper_options, deadline
        )
        await _async_ensure_addon(
            hass,
            PIPER_ADDON_SLUG,
            PIPER_ADDON_NAME,
            {"voice": piper_voice},
            deadline,
        )
        # A prompt left over from an earlier attempt is already pending.
        for flow in hass.config_entries.flow.async_progress_by_handler(
            WYOMING_PLATFORM, match_context={"source": "hassio"}
        ):
            _on_flow("added", flow["flow_id"])

        stt_engine = await _async_wait_for_engine(
            hass,
            "stt",
            WHISPER_ADDON_NAME,
            await _async_addon_hosts(hass, WHISPER_ADDON_SLUG),
        )
        tts_engine = await _async_wait_for_engine(
            hass,
            "tts",
            PIPER_ADDON_NAME,
            await _async_addon_hosts(hass, PIPER_ADDON_SLUG),
        )
    finally:
        unsubscribe()
        if confirmations:
            await asyncio.gather(*confirmations)

    created_id: str | None = None
    if stt_engine is not None and tts_engine is not None:
        created_id = await _async_create_pipeline(
            hass,
            name=pipeline_name,
            language=language,
            conversation_entity_id=conversation_entity_id,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
            tts_voice=piper_voice,
            pipeline_id=pipeline_id,
        )
    return VoiceSetupResult(stt_engine, tts_engine, created_id)

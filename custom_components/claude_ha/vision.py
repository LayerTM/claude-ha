"""Say which cameras Claude may look at.

Vision is opt-in and privacy-bounded: only a camera exposed to Assist is ever
named to the app — the same ceiling as everything else Claude can see. The
integration passes entity ids, names and areas; the app fetches and downscales
any snapshot itself.

An app that lists ``cameras`` is offered every such camera and the model decides
whether to look (:func:`list_cameras`). An older app takes one camera per
request, so :func:`resolve_camera` has to pick it from the words of the message.
"""

from __future__ import annotations

import re
import unicodedata

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)

from .const import (
    ASSIST_ASSISTANT,
    LOGGER,
    MAX_CAMERA_LABEL_CHARS,
    MAX_CAMERAS,
)

# Separators and punctuation are ignored when matching a camera label to the message,
# so an area named "Frontyard" matches the spoken "front yard" (and "front-yard").
_SEPARATORS = re.compile(r"[\W_]+")
# UniFi-style friendly names embed the location in parentheses ("G4 Instant (Front
# Yard) High Resolution Channel"); that inner text is its own candidate label.
_PARENTHETICAL = re.compile(r"\(([^)]+)\)")


def _normalize(text: str) -> str:
    """Lowercase and drop separators/punctuation for separator-insensitive matching."""
    return _SEPARATORS.sub("", text.lower())


# Message must clearly ask to look before a snapshot is ever attached (cost,
# latency, privacy). Kept small and multilingual; matched as lowercase substrings.
_VISUAL_CUES = (
    "camera",
    "see ",
    "look",
    "watch",
    "snapshot",
    "who is at",
    "who's at",
    "whos at",
    "what's at",
    "whats at",
    "at the door",
    "at the front door",
    "камер",
    "подивись",
    "подивися",
    "хто там",
    "хто біля",
    "біля дверей",
    "на порозі",
)


@callback
def _is_visual(text: str) -> bool:
    """Return True if the message clearly asks to look at something."""
    lowered = text.lower()
    return any(cue in lowered for cue in _VISUAL_CUES)


# The camera ids the app accepts in ``cameras``.
_APP_CAMERA_ID = re.compile(r"camera\.[a-z0-9_]{1,120}")

# A physical camera (UniFi Protect etc.) exposes several channels, each labelled
# "<location> High/Medium/Low Resolution Channel". Users say the location, so we also
# match the label with this channel suffix stripped ("… High …Channel" → "front yard").
_CHANNEL_SUFFIXES = (
    "high resolution channel",
    "medium resolution channel",
    "low resolution channel",
    "resolution channel",
    "channel",
)


@callback
def _strip_channel_suffix(name: str) -> str:
    """Drop a trailing camera-channel suffix so a location label matches a mention."""
    for suffix in _CHANNEL_SUFFIXES:
        if name.lower().endswith(suffix):
            return name[: -len(suffix)].strip()
    return name


@callback
def _camera_place(
    hass: HomeAssistant, entity_id: str
) -> tuple[er.RegistryEntry | None, str, ar.AreaEntry | None]:
    """Return a camera's registry entry, device name and area.

    The entity's own area wins; the device's applies when it has none.
    """
    entry = er.async_get(hass).async_get(entity_id)
    device = None
    if entry is not None and entry.device_id is not None:
        device = dr.async_get(hass).async_get(entry.device_id)
    area_id = entry.area_id if entry is not None else None
    if area_id is None and device is not None:
        area_id = device.area_id
    area = None if area_id is None else ar.async_get(hass).async_get_area(area_id)
    device_name = "" if device is None else device.name_by_user or device.name or ""
    return entry, device_name, area


@callback
def _camera_names(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return the lowercase labels a user might call a camera by.

    Covers what people actually say: the entity's friendly name and registered
    Assist aliases, its device name, and its area/floor — because a user names a
    camera by its location ("Front yard") far more than by its model ("G4 Instant")
    or entity_id. Assist exposure is enforced by the caller, not here.
    """
    names: list[str] = []
    if (state := hass.states.get(entity_id)) is not None:
        names.append(state.name.lower())

    entry, device_name, area = _camera_place(hass, entity_id)
    if entry is not None:
        # aliases may hold a COMPUTED_NAME sentinel (the friendly name, already
        # captured via state.name); keep only the user's explicit string aliases.
        names.extend(alias.lower() for alias in entry.aliases if isinstance(alias, str))
    names.append(device_name.lower())

    if area is not None:
        names.append(area.name.lower())
        if area.floor_id is not None and (
            floor := fr.async_get(hass).async_get_floor(area.floor_id)
        ):
            names.append(floor.name.lower())

    # Also match each label with a camera-channel suffix stripped, so "Front yard"
    # resolves a "Front Yard High Resolution Channel" entity, plus any parenthetical
    # location a long friendly name embeds.
    resolved: list[str] = []
    for name in names:
        if not name:
            continue
        resolved.append(name)
        stripped = _strip_channel_suffix(name)
        if stripped and stripped != name:
            resolved.append(stripped)
        resolved.extend(_PARENTHETICAL.findall(name))
    return list(dict.fromkeys(resolved))


@callback
def _prefer_high_res(hass: HomeAssistant, entity_ids: list[str]) -> str:
    """Pick the high-resolution channel among channels of one camera (best source)."""
    for entity_id in sorted(entity_ids):
        state = hass.states.get(entity_id)
        if state is not None and "high" in state.name.lower():
            return entity_id
    return sorted(entity_ids)[0]


@callback
def _dedupe_channels(hass: HomeAssistant, entity_ids: list[str]) -> list[str]:
    """Collapse channels of the SAME physical camera to one (they share a device).

    Two exposed channels of one camera are not a real ambiguity — they show the
    same view — so they should resolve, not trip the never-guess guard.
    """
    registry = er.async_get(hass)
    by_device: dict[str, list[str]] = {}
    result: list[str] = []
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        device_id = entry.device_id if entry is not None else None
        if device_id is None:
            result.append(entity_id)
        else:
            by_device.setdefault(device_id, []).append(entity_id)
    result.extend(_prefer_high_res(hass, group) for group in by_device.values())
    return result


@callback
def _name_matches(hass: HomeAssistant, entity_id: str, normalized_text: str) -> bool:
    """Return True if a camera label appears in the message (ignoring separators)."""
    for name in _camera_names(hass, entity_id):
        candidate = _normalize(name)
        if candidate and candidate in normalized_text:
            return True
    return False


@callback
def _exposed_cameras(hass: HomeAssistant) -> list[str]:
    """Return the cameras exposed to Assist: the ceiling of what may be seen."""
    return [
        entity_id
        for entity_id in hass.states.async_entity_ids("camera")
        if async_should_expose(hass, ASSIST_ASSISTANT, entity_id)
    ]


@callback
def _clean(text: str) -> str:
    """Return ``text`` as one line without control or format characters."""
    return " ".join(
        "".join(
            " " if unicodedata.category(char) in ("Cc", "Cf") else char for char in text
        ).split()
    )


@callback
def _one_line(text: str) -> str:
    """Clean a camera label and cut it to the length it may have."""
    return _clean(text)[:MAX_CAMERA_LABEL_CHARS].rstrip()


@callback
def _channel_name(hass: HomeAssistant, entity_id: str) -> str:
    """Return a camera's friendly name without its channel suffix."""
    state = hass.states.get(entity_id)
    friendly = _clean(state.name) if state is not None else ""
    return _strip_channel_suffix(friendly) or friendly


@callback
def _group_channels(hass: HomeAssistant, entity_ids: list[str]) -> list[list[str]]:
    """Group the channels of one physical camera: same device and same name.

    A device can carry several lenses; their names differ, so each stays a
    camera of its own.
    """
    registry = er.async_get(hass)
    groups: dict[tuple[str, str], list[str]] = {}
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        if entry is None or entry.device_id is None:
            key = (entity_id, "")
        else:
            key = (entry.device_id, _channel_name(hass, entity_id).casefold())
        groups.setdefault(key, []).append(entity_id)
    return list(groups.values())


@callback
def _camera_ref(hass: HomeAssistant, channels: list[str]) -> dict[str, str]:
    """Describe one camera as a person would: its name, aliases and area.

    ``channels`` are its exposed channels; one is sent, with the aliases of all.
    """
    entity_id = _prefer_high_res(hass, channels)
    _entry, _device_name, area = _camera_place(hass, entity_id)
    name = _one_line(_channel_name(hass, entity_id) or entity_id)
    aliases = {
        _clean(alias)
        for channel in channels
        if (entry := _camera_place(hass, channel)[0]) is not None
        for alias in entry.aliases
        if isinstance(alias, str)
    }
    for alias in sorted(aliases - {""}):
        longer = f"{name}, {alias}"
        if len(longer) <= MAX_CAMERA_LABEL_CHARS:
            name = longer
    ref = {"entity_id": entity_id, "name": name}
    if area is not None and (label := _one_line(area.name)):
        ref["area"] = label
    return ref


@callback
def list_cameras(hass: HomeAssistant) -> list[dict[str, str]]:
    """Return the cameras to offer the app: one per physical camera, by name."""
    # The app refuses the whole request over one id it does not take.
    accepted = [
        entity_id
        for entity_id in _exposed_cameras(hass)
        if _APP_CAMERA_ID.fullmatch(entity_id)
    ]
    cameras = sorted(
        (_camera_ref(hass, group) for group in _group_channels(hass, accepted)),
        key=lambda ref: (ref["name"].casefold(), ref["entity_id"]),
    )
    if len(cameras) > MAX_CAMERAS:
        LOGGER.debug(
            "%d cameras are exposed; sending the first %d by name",
            len(cameras),
            MAX_CAMERAS,
        )
    return cameras[:MAX_CAMERAS]


# Everything below that picks a camera from the words of a message serves only an
# app that does not list ``cameras``. Delete it (the cue words, the name matching
# and ``resolve_camera``) once the minimum app version has that field.
@callback
def resolve_camera(hass: HomeAssistant, text: str) -> str | None:
    """Return the one Assist-exposed camera the message refers to, else None.

    None means "don't attach an image": the message isn't visual, no camera is
    exposed, or the choice is ambiguous (never guess between distinct cameras).
    """
    if not _is_visual(text):
        return None
    exposed = _exposed_cameras(hass)
    if not exposed:
        return None

    normalized = _normalize(text)
    named = [
        entity_id for entity_id in exposed if _name_matches(hass, entity_id, normalized)
    ]
    if named:
        # Several matches that are all channels of ONE camera resolve to one; matches
        # across distinct cameras stay ambiguous (never guess).
        collapsed = _dedupe_channels(hass, named)
        result = collapsed[0] if len(collapsed) == 1 else None
    elif len(exposed) == 1:
        result = exposed[0]
    else:
        result = None
    LOGGER.debug(
        "resolve_camera(%r): exposed=%d named=%s -> %s",
        text,
        len(exposed),
        named,
        result,
    )
    return result

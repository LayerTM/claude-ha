"""Where things are in the home: the area of an entity, and of a turn."""

from __future__ import annotations

import unicodedata

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)

from .const import MAX_AREA_CHARS


@callback
def entity_place(
    hass: HomeAssistant, entity_id: str
) -> tuple[er.RegistryEntry | None, dr.AnyDeviceEntry | None, ar.AreaEntry | None]:
    """Return an entity's registry entry, device and area.

    The entity's own area wins; the device's applies when it has none.
    """
    entry = er.async_get(hass).async_get(entity_id)
    device = None
    if entry is not None and entry.device_id is not None:
        device = dr.async_get(hass).async_get(entry.device_id)
    area_id = entry.area_id if entry is not None else None
    if area_id is None and device is not None:
        area_id = device.area_id
    return entry, device, _area(hass, area_id)


@callback
def turn_area_name(
    hass: HomeAssistant, satellite_id: str | None, device_id: str | None
) -> str | None:
    """Return the name of the area a turn was spoken from, if it can be sent.

    The satellite's area (its own, else its device's), else the area of the
    device the turn came from. A name the app would refuse the request over
    is not returned.
    """
    area = None
    if satellite_id is not None:
        area = entity_place(hass, satellite_id)[2]
    if area is None and device_id is not None:
        device = dr.async_get(hass).async_get(device_id)
        area = None if device is None else _area(hass, device.area_id)
    if area is None or not _accepted(area.name):
        return None
    return area.name


@callback
def _area(hass: HomeAssistant, area_id: str | None) -> ar.AreaEntry | None:
    return None if area_id is None else ar.async_get(hass).async_get_area(area_id)


def _accepted(name: str) -> bool:
    """Whether the app takes ``name``: one line, short enough, something visible."""
    if len(name) > MAX_AREA_CHARS:
        return False
    categories = [unicodedata.category(char) for char in name]
    if any(category in ("Cc", "Zl", "Zp") for category in categories):
        return False
    return any(category not in ("Cf", "Cs", "Zs") for category in categories)

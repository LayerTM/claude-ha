"""The account-limit sensors follow the subscription's windows."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.claude_ha import sensor as sensor_module
from custom_components.claude_ha.api import _parse_limits
from custom_components.claude_ha.const import (
    CONF_ADDON_SLUG,
    CONF_ENGINE,
    CONF_HOST,
    CONF_PORT,
    CONF_TOKEN,
    DOMAIN,
    LIMIT_ABSENT_GRACE,
    LIMIT_ABSENT_READS,
    USAGE_SCAN_INTERVAL,
)
from custom_components.claude_ha.sensor import _is_limit_stem
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    entity_registry as er,
    label_registry as lr,
)

from .conftest import (
    STATUS_PAYLOAD,
    TEST_BASE_URL,
    TEST_HOST,
    TEST_PORT,
    TEST_TOKEN,
    USAGE_PAYLOAD,
    setup_integration,
)
from .test_account_limits import (
    LIMITS_URL,
    PACKAGE_LOGGER,
    SCOPED_LIMIT,
    SESSION_LIMIT,
    _entity_id,
    _limits,
)

WEEKLY_LIMIT = {
    "kind": "weekly_all",
    "percent": 82,
    "severity": "warning",
    "resets_at": "2026-09-16T13:00:00+00:00",
    "model": None,
}
# Codex reports a window per bucket; a bucket is a model-bearing limit of any kind.
CODEX_BUCKET = {**SCOPED_LIMIT, "kind": "weekly", "model": "Bucket"}

# Stems per shape, per engine: 5h+weekly, weekly only, weekly+per-model, none.
CLAUDE_SHAPES: dict[str, tuple[list[dict[str, Any]], set[str]]] = {
    "five_hour_and_weekly": (
        [SESSION_LIMIT, WEEKLY_LIMIT],
        {"session_limit", "weekly_limit"},
    ),
    "weekly_only": ([WEEKLY_LIMIT], {"weekly_limit"}),
    "weekly_and_model": (
        [WEEKLY_LIMIT, SCOPED_LIMIT],
        {"weekly_limit", "weekly_limit_fable"},
    ),
    "none": ([], set()),
}
CODEX_SHAPES: dict[str, tuple[list[dict[str, Any]], set[str]]] = {
    "five_hour_and_weekly": CLAUDE_SHAPES["five_hour_and_weekly"],
    "weekly_only": CLAUDE_SHAPES["weekly_only"],
    "weekly_and_model": (
        [WEEKLY_LIMIT, CODEX_BUCKET],
        {"weekly_limit", "limit_weekly_bucket"},
    ),
    "none": ([], set()),
}
ALL_STEMS = {
    "session_limit",
    "weekly_limit",
    "weekly_limit_fable",
    "limit_weekly_bucket",
}


def _serve(
    mock: AiohttpClientMocker,
    engine: str,
    payload: dict[str, Any] | None = None,
    *,
    status: int = 200,
) -> None:
    """Answer the app endpoints as ``engine``, with the given limits response."""
    mock.clear_requests()
    mock.get(f"{TEST_BASE_URL}/api/status", json={**STATUS_PAYLOAD, "engine": engine})
    mock.get(f"{TEST_BASE_URL}/api/usage", json=USAGE_PAYLOAD)
    if status == 200:
        mock.get(LIMITS_URL, json=payload)
    else:
        mock.get(LIMITS_URL, status=status, json={"error": "unavailable"})


async def _poll_after(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: float
) -> None:
    """Move ``minutes`` forward, run the poll that falls due, and let it settle."""
    freezer.tick(timedelta(minutes=minutes, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the next regular poll."""
    await _poll_after(hass, freezer, USAGE_SCAN_INTERVAL / 60)


def _registered(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    """Return the limit stems registered for the entry."""
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_"
    return {
        e.unique_id.removeprefix(prefix)
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if _is_limit_stem(e.unique_id.removeprefix(prefix))
    }


def _entry(engine: str) -> MockConfigEntry:
    """Return a config entry of one engine."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=engine,
        unique_id=f"slug-{engine}",
        version=1,
        minor_version=2,
        data={
            CONF_HOST: TEST_HOST,
            CONF_PORT: TEST_PORT,
            CONF_TOKEN: TEST_TOKEN,
            CONF_ADDON_SLUG: f"slug-{engine}",
            CONF_ENGINE: engine,
        },
    )
    return entry


@pytest.fixture(params=["claude", "codex"])
def engine(request: pytest.FixtureRequest) -> str:
    """Both engines share the sensor code; every behaviour is proven for both."""
    return str(request.param)


def _shapes(engine: str) -> dict[str, tuple[list[dict[str, Any]], set[str]]]:
    return CLAUDE_SHAPES if engine == "claude" else CODEX_SHAPES


@pytest.mark.parametrize("start", list(CLAUDE_SHAPES))
@pytest.mark.parametrize("nxt", list(CLAUDE_SHAPES))
async def test_every_transition_of_the_plan(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    engine: str,
    start: str,
    nxt: str,
) -> None:
    """Any plan to any plan: new kinds at once, gone kinds after the grace."""
    shapes = _shapes(engine)
    start_payload, start_stems = shapes[start]
    next_payload, next_stems = shapes[nxt]
    entry = _entry(engine)
    caplog.set_level(logging.INFO, logger=PACKAGE_LOGGER)

    _serve(aioclient_mock, engine, _limits(*start_payload))
    await setup_integration(hass, entry)
    assert _registered(hass, entry) == start_stems
    ids = {s: _entity_id(hass, entry, s) for s in start_stems}
    for stem in start_stems:
        assert hass.states.get(ids[stem]).state != STATE_UNAVAILABLE
        assert f"Account limit {stem} is reported" in caplog.text

    # The next plan: a new kind exists at once, a gone kind is kept during the grace.
    gone = start_stems - next_stems
    _serve(aioclient_mock, engine, _limits(*next_payload))
    await _poll(hass, freezer)  # absent read 1
    assert _registered(hass, entry) == start_stems | next_stems
    for stem in next_stems:
        assert hass.states.get(_entity_id(hass, entry, stem)).state != (
            STATE_UNAVAILABLE
        )
    for stem in gone:
        assert hass.states.get(ids[stem]).state == STATE_UNAVAILABLE
        assert f"Account limit {stem} is no longer reported" in caplog.text

    await _poll(hass, freezer)  # absent read 2
    # A failed read neither counts nor resets the count.
    _serve(aioclient_mock, engine, status=503)
    await _poll(hass, freezer)
    assert _registered(hass, entry) == start_stems | next_stems
    _serve(aioclient_mock, engine, _limits(*next_payload))
    await _poll(hass, freezer)  # absent read 3, only ~20 minutes in
    assert _registered(hass, entry) == start_stems | next_stems
    await _poll_after(hass, freezer, 30)  # read 4, ~50 minutes: grace not over
    assert _registered(hass, entry) == start_stems | next_stems

    await _poll_after(hass, freezer, 15)  # past 60 minutes: removed
    assert _registered(hass, entry) == next_stems
    for stem in gone:
        assert hass.states.get(ids[stem]) is None
        assert f"Account limit {stem} stayed absent" in caplog.text
    for stem in next_stems:
        assert hass.states.get(_entity_id(hass, entry, stem)) is not None

    # The plan goes back: the same sensors are created again under the same ids.
    _serve(aioclient_mock, engine, _limits(*start_payload))
    await _poll(hass, freezer)
    assert _registered(hass, entry) == start_stems | next_stems
    for stem in gone:
        assert _entity_id(hass, entry, stem) == ids[stem]
        assert hass.states.get(ids[stem]).state != STATE_UNAVAILABLE


async def test_a_restored_dead_sensor_is_removed_one_grace_after_restart(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    engine: str,
) -> None:
    """A sensor left in the registry for a window the account lacks goes away."""
    entry = _entry(engine)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_session_limit",
        config_entry=entry,
        suggested_object_id="claude_code_session_limit",
    )
    caplog.set_level(logging.INFO, logger=PACKAGE_LOGGER)

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    assert registry.async_get(stale.entity_id) is not None

    for _ in range(LIMIT_ABSENT_READS):
        await _poll(hass, freezer)
    assert registry.async_get(stale.entity_id) is not None
    await _poll_after(hass, freezer, LIMIT_ABSENT_GRACE.total_seconds() / 60)

    assert registry.async_get(stale.entity_id) is None
    assert hass.states.get(stale.entity_id) is None
    assert _registered(hass, entry) == {"weekly_limit"}
    assert "Account limit session_limit stayed absent" in caplog.text


async def test_removal_needs_both_the_reads_and_the_time(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    engine: str,
) -> None:
    """One late poll is one read; many quick reads are not an hour."""
    entry = _entry(engine)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    await _poll(hass, freezer)  # read 1
    await _poll_after(hass, freezer, 24 * 60)  # read 2, a day later
    assert "session_limit" in _registered(hass, entry)
    await _poll(hass, freezer)  # read 3: the time is long over, the reads are met
    assert "session_limit" not in _registered(hass, entry)


async def test_a_kind_that_returns_restarts_its_count(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    engine: str,
) -> None:
    """A kind seen again is not owed removal for its earlier absence."""
    entry = _entry(engine)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    before = _entity_id(hass, entry, "session_limit")

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await _poll(hass, freezer)
    assert hass.states.get(before).state != STATE_UNAVAILABLE

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    await _poll_after(hass, freezer, 70)  # one fresh read, long after the first
    assert "session_limit" in _registered(hass, entry)


async def test_other_entities_are_never_touched(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    engine: str,
) -> None:
    """A removal runs, and takes only this entry's own absent limit sensor."""
    entry = _entry(engine)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    # A second entry of the integration (not loaded, so nothing syncs it) owns
    # its own session sensor, as does an entity of another domain.
    second = _entry(engine)
    second.add_to_hass(hass)
    other = MockConfigEntry(domain="other_domain", unique_id="other")
    other.add_to_hass(hass)
    registry = er.async_get(hass)
    sibling = registry.async_get_or_create(
        "sensor", DOMAIN, f"{second.entry_id}_session_limit", config_entry=second
    )
    foreign = registry.async_get_or_create(
        "sensor", "other_domain", f"{entry.entry_id}_session_limit", config_entry=other
    )
    own_session = _entity_id(hass, entry, "session_limit")
    own_others = {
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.entity_id != own_session
    }
    assert own_others

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    for _ in range(LIMIT_ABSENT_READS + 1):
        await _poll(hass, freezer)
    await _poll_after(hass, freezer, LIMIT_ABSENT_GRACE.total_seconds() / 60)

    assert registry.async_get(own_session) is None
    assert registry.async_get(sibling.entity_id) is not None
    assert registry.async_get(foreign.entity_id) is not None
    assert own_others <= {
        e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


async def test_a_kind_back_within_the_grace_is_logged(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    engine: str,
) -> None:
    """A kind that returns inside the grace says so."""
    entry = _entry(engine)
    caplog.set_level(logging.INFO, logger=PACKAGE_LOGGER)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    await _poll(hass, freezer)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await _poll(hass, freezer)
    assert "Account limit session_limit is reported again" in caplog.text


async def test_the_grace_ignores_a_wall_clock_jump(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
    engine: str,
) -> None:
    """A wall-clock leap does not shorten the grace; the monotonic clock rules."""
    entry = _entry(engine)
    ticks = [0.0]
    monkeypatch.setattr(sensor_module, "_monotonic", lambda: ticks[0])
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    for _ in range(LIMIT_ABSENT_READS):
        await _poll_after(hass, freezer, 24 * 60)  # wall clock leaps a day per read
    assert "session_limit" in _registered(hass, entry)
    ticks[0] = LIMIT_ABSENT_GRACE.total_seconds()
    await _poll(hass, freezer)
    assert "session_limit" not in _registered(hass, entry)


async def test_only_the_entries_own_limit_sensors_are_limit_stems(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    engine: str,
) -> None:
    """Every non-limit sensor the entry registers is outside the limit stems."""
    entry = _entry(engine)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_"
    stems = {
        e.unique_id.removeprefix(prefix)
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "sensor"
    }
    limit = {s for s in stems if _is_limit_stem(s)}
    assert limit == {"session_limit", "weekly_limit"}
    assert stems - limit


async def test_a_recreated_sensor_keeps_what_the_user_set(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    engine: str,
) -> None:
    """Measure what the registry restores when a removed sensor is created again."""
    entry = _entry(engine)
    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await setup_integration(hass, entry)
    registry = er.async_get(hass)
    area = ar.async_get(hass).async_create("Office")
    label = lr.async_get(hass).async_create("Mine")
    eid = _entity_id(hass, entry, "session_limit")
    registry.async_update_entity(
        eid,
        new_entity_id="sensor.my_five_hour",
        name="My five hour",
        icon="mdi:star",
        area_id=area.id,
        labels={label.label_id},
        hidden_by=er.RegistryEntryHider.USER,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    before = registry.async_get("sensor.my_five_hour")

    _serve(aioclient_mock, engine, _limits(WEEKLY_LIMIT))
    for _ in range(LIMIT_ABSENT_READS + 1):
        await _poll(hass, freezer)
    await _poll_after(hass, freezer, LIMIT_ABSENT_GRACE.total_seconds() / 60)
    assert registry.async_get("sensor.my_five_hour") is None

    _serve(aioclient_mock, engine, _limits(SESSION_LIMIT, WEEKLY_LIMIT))
    await _poll(hass, freezer)
    after = registry.async_get(
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_session_limit"
        )
    )
    kept = {
        "entity_id": (before.entity_id, after.entity_id),
        "name": (before.name, after.name),
        "icon": (before.icon, after.icon),
        "area_id": (before.area_id, after.area_id),
        "labels": (before.labels, after.labels),
        "hidden_by": (before.hidden_by, after.hidden_by),
        "disabled_by": (before.disabled_by, after.disabled_by),
    }
    assert all(was == now for was, now in kept.values())


def test_the_parser_says_why_it_drops_a_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every dropped item is logged with its kind and the reason."""
    caplog.set_level(logging.DEBUG, logger=PACKAGE_LOGGER)

    limits = _parse_limits(
        [
            "not a dict",
            {"kind": "session", "percent": "x"},
            {"kind": "", "percent": 5, "model": "M"},
            SESSION_LIMIT,
        ]
    )

    assert [limit.kind for limit in limits] == ["session"]
    assert "not an object" in caplog.text
    assert "kind='session' model=None: unusable percentage" in caplog.text
    assert "kind='' model='M': unusable kind" in caplog.text

"""Sensors for the Claude for Home Assistant integration."""

from __future__ import annotations

from datetime import datetime
import logging
import time
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util, slugify

from .api import AccountLimit
from .const import (
    CHAT_HEALTH_DEGRADED_RATE,
    DOMAIN,
    LIMIT_ABSENT_GRACE,
    LIMIT_ABSENT_READS,
    LIMIT_KIND_SESSION,
    LIMIT_KIND_WEEKLY_ALL,
    LIMIT_KIND_WEEKLY_SCOPED,
    STATUS_CLAUDE_VERSION,
    STATUS_ENGINE,
    STATUS_ENGINE_VERSION,
    STATUS_HA_MCP,
    STATUS_HA_MCP_CONNECTED,
    STATUS_MODEL,
    STATUS_VERSION,
)
from .coordinator import (
    ClaudeAccountLimitsCoordinator,
    ClaudeConfigEntry,
    ClaudeStatusCoordinator,
    ClaudeUsageCoordinator,
)
from .entity import build_device_info
from .health import evaluate as evaluate_health

_LOGGER = logging.getLogger(__name__)

# Read-only sensors fed by coordinators; no outbound writes to serialize.
PARALLEL_UPDATES = 0

# Possible states of the status sensor (SensorDeviceClass.ENUM).
STATE_READY = "ready"
STATE_INITIALIZING = "initializing"

# Possible states of the chat-health sensor (soft indicator, not a repair).
STATE_CHAT_OK = "ok"
STATE_CHAT_DEGRADED = "degraded"

# Fraction of the daily budget at which the soft "near the cap" flag trips.
_NEAR_CAP_FRACTION = 0.9


def _as_utc(epoch_ms: int | None) -> datetime | None:
    """Render a contract epoch-ms timestamp as a UTC datetime attribute."""
    return None if epoch_ms is None else dt_util.utc_from_timestamp(epoch_ms / 1000)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ClaudeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the status, usage and account-limit sensors from a config entry."""
    data = entry.runtime_data
    async_add_entities(
        [
            ClaudeStatusSensor(data.status),
            ClaudeChatHealthSensor(data.status),
            ClaudeBudgetSensor(data.status),
            ClaudeUsageSensor(data.usage),
            ClaudeCostSensor(data.usage),
        ]
    )
    _async_add_account_limits(data.limits, async_add_entities)


@callback
def _async_add_account_limits(
    coordinator: ClaudeAccountLimitsCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Keep one sensor per limit the account reports, following its plan.

    The set is not fixed: a subscription with a five-hour window, one with only
    a weekly window, and one with per-model weekly windows report different
    kinds, and an account's kinds change when its plan does. The entities are
    built from the data rather than from a hardcoded list, so an account with no
    limits at all (an API-key app) gets none. A kind that stops being reported is
    removed once it has stayed away long enough (see ``_AccountLimitSync``).
    """
    sync = _AccountLimitSync(coordinator, async_add_entities)
    coordinator.config_entry.async_on_unload(
        coordinator.async_add_listener(sync.async_update)
    )
    sync.async_update()


class _AccountLimitSync:
    """Create limit sensors as kinds appear and remove them once a kind is gone.

    A kind absent from successful reads is removed from the entity registry after
    ``LIMIT_ABSENT_READS`` consecutive reads AND ``LIMIT_ABSENT_GRACE`` of time,
    both, so one glitch or one quick poll never removes a sensor. A failed read
    neither counts nor resets the count. The count is in memory: after a restart
    it starts again, so an entity restored for a kind the account no longer has
    is removed one grace later. A kind that comes back is created again from the
    same unique id, so its entity id and the dashboards that use it return.
    """

    def __init__(
        self,
        coordinator: ClaudeAccountLimitsCoordinator,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        """Init tracking for one config entry's limit sensors."""
        self._coordinator = coordinator
        self._async_add_entities = async_add_entities
        self._entry = coordinator.config_entry
        self._known: set[str] = set()
        self._absent: dict[str, tuple[int, float]] = {}

    def _registered_stems(self) -> set[str]:
        """Return the limit stems this entry has in the entity registry."""
        prefix = f"{self._entry.entry_id}_"
        registry = er.async_get(self._coordinator.hass)
        return {
            entity.unique_id.removeprefix(prefix)
            for entity in er.async_entries_for_config_entry(
                registry, self._entry.entry_id
            )
            if entity.domain == "sensor"
            and entity.unique_id.startswith(prefix)
            and _is_limit_stem(entity.unique_id.removeprefix(prefix))
        }

    @callback
    def async_update(self) -> None:
        """Apply one successful read: add new kinds, age or remove absent ones."""
        coordinator = self._coordinator
        result = coordinator.data
        if not coordinator.last_update_success or result is None:
            return
        # Keyed by the same identity the unique id is built from: upstream may
        # change a model's capitalisation, and two spellings that slug to one id
        # are one sensor, not a second entity claiming an id that is taken.
        present = {_limit_key(limit): limit for limit in result.limits}
        new = [limit for stem, limit in present.items() if stem not in self._known]
        for limit in new:
            self._known.add(_limit_key(limit))
            _LOGGER.info(
                "Account limit %s is reported; adding its sensor", _limit_key(limit)
            )
        if new:
            self._async_add_entities(
                ClaudeAccountLimitSensor(coordinator, limit) for limit in new
            )
        for stem in present:
            if stem in self._absent:
                del self._absent[stem]
                _LOGGER.info(
                    "Account limit %s is reported again; its sensor is kept", stem
                )
        now = _monotonic()
        for stem in (self._known | self._registered_stems()) - present.keys():
            reads, since = self._absent.get(stem, (0, now))
            reads += 1
            self._absent[stem] = (reads, since)
            if reads == 1:
                _LOGGER.info(
                    "Account limit %s is no longer reported; its sensor is removed"
                    " after %d reads over %d minutes if it stays away",
                    stem,
                    LIMIT_ABSENT_READS,
                    LIMIT_ABSENT_GRACE.total_seconds() // 60,
                )
            if (
                reads >= LIMIT_ABSENT_READS
                and now - since >= LIMIT_ABSENT_GRACE.total_seconds()
            ):
                self._async_remove(stem)

    def _async_remove(self, stem: str) -> None:
        """Remove one absent kind's entity so a later return creates it afresh."""
        registry = er.async_get(self._coordinator.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{self._entry.entry_id}_{stem}"
        )
        if entity_id is not None:
            registry.async_remove(entity_id)
        self._known.discard(stem)
        del self._absent[stem]
        _LOGGER.info("Account limit %s stayed absent; its sensor was removed", stem)


def _monotonic() -> float:
    """Return a clock a wall-clock jump cannot move, for the absence grace."""
    return time.monotonic()


def _is_limit_stem(stem: str) -> bool:
    """Return whether a unique-id stem belongs to an account-limit sensor.

    The shapes ``_limit_identity`` builds; no other sensor of the entry has one.
    """
    return stem in ("session_limit", "weekly_limit") or stem.startswith(
        ("weekly_limit_", "limit_")
    )


def _limit_key(limit: AccountLimit) -> str:
    """Return the identity a limit is tracked by: the stem of its unique id."""
    return _limit_identity(limit)[0]


def _limit_identity(limit: AccountLimit) -> tuple[str, str, dict[str, str]]:
    """Return one limit's unique-id stem, translation key and name placeholders.

    The three kinds the contract names get their own names; anything else is
    still shown, named by what it says about itself, because a kind or model
    that appears upstream must not go silently missing here.
    """
    model_slug = f"_{slugify(limit.model)}" if limit.model else ""
    if limit.model is None:
        if limit.kind == LIMIT_KIND_SESSION:
            return "session_limit", "session_limit", {}
        if limit.kind == LIMIT_KIND_WEEKLY_ALL:
            return "weekly_limit", "weekly_limit", {}
        return f"limit_{slugify(limit.kind)}", "other_limit", {"kind": limit.kind}
    if limit.kind == LIMIT_KIND_WEEKLY_SCOPED:
        return (
            f"weekly_limit{model_slug}",
            "weekly_limit_model",
            {"model": limit.model},
        )
    return (
        f"limit_{slugify(limit.kind)}{model_slug}",
        "other_limit_model",
        {"kind": limit.kind, "model": limit.model},
    )


class ClaudeAccountLimitSensor(
    CoordinatorEntity[ClaudeAccountLimitsCoordinator], SensorEntity
):
    """How much of one of the ACCOUNT's rate limits is used.

    Account-wide: every machine and every session signed in to the same account,
    not just this app's own use, which is what the usage sensors report.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(
        self, coordinator: ClaudeAccountLimitsCoordinator, limit: AccountLimit
    ) -> None:
        """Init from the account-limits coordinator and the limit it reports."""
        super().__init__(coordinator)
        stem, self._attr_translation_key, placeholders = _limit_identity(limit)
        self._key = stem
        if placeholders:
            self._attr_translation_placeholders = placeholders
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{stem}"
        self._attr_device_info = build_device_info(entry)

    @property
    def _limit(self) -> AccountLimit | None:
        """Return this sensor's limit in the latest report, if it is still there.

        A sensor is only ever created from a report, and a coordinator never
        forgets the last one, so there is always a report to look in.
        """
        return next(
            (
                item
                for item in self.coordinator.data.limits
                if _limit_key(item) == self._key
            ),
            None,
        )

    @property
    def available(self) -> bool:
        """Unavailable while the account stops reporting this particular limit."""
        return super().available and self._limit is not None

    @property
    def native_value(self) -> int | None:
        """Percentage of this limit already used."""
        limit = self._limit
        return limit.percent if limit is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose when the limit resets, its severity and which limit this is."""
        limit = self._limit
        if limit is None:
            return {}
        attributes: dict[str, Any] = {
            "kind": limit.kind,
            "severity": limit.severity,
            "resets_at": limit.resets_at,
        }
        if limit.model is not None:
            attributes["model"] = limit.model
        return attributes


class ClaudeStatusSensor(CoordinatorEntity[ClaudeStatusCoordinator], SensorEntity):
    """Reports whether the app is ready, plus version/model attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: ClaudeStatusCoordinator) -> None:
        """Init from the status coordinator."""
        super().__init__(coordinator)
        self._attr_options = [STATE_READY, STATE_INITIALIZING]
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._attr_device_info = build_device_info(entry, coordinator.data)

    @property
    def native_value(self) -> str:
        """Return whether the app reports itself ready."""
        return STATE_READY if self.coordinator.data.ready else STATE_INITIALIZING

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose versions, model, HA-MCP flags and the current health summary."""
        data = self.coordinator.data
        report = evaluate_health(self.hass, data)
        return {
            STATUS_VERSION: data.version,
            STATUS_CLAUDE_VERSION: data.claude_version,
            STATUS_ENGINE: data.engine,
            STATUS_ENGINE_VERSION: data.engine_version,
            STATUS_MODEL: data.model,
            STATUS_HA_MCP: data.ha_mcp,
            STATUS_HA_MCP_CONNECTED: data.ha_mcp_connected,
            "health": report.problem or "ok",
            "exposed_to_assist": report.exposed_to_assist,
        }


class ClaudeChatHealthSensor(CoordinatorEntity[ClaudeStatusCoordinator], SensorEntity):
    """Soft indicator of recent chat reliability (degraded vs recovered reads).

    A glanceable diagnostic — never a repair — surfacing the app's rolling
    chat-health summary. ``degraded`` counts reads that failed even after a retry;
    ``recovered`` counts reads a retry rescued (a success, so it stays "ok").

    The state asks one question — are the failures still current? — and reads
    whichever evidence the app offers: an unbroken run of failures right now,
    the failure RATE across the window, a clean run of successes that outlasts the
    failures before it, and how long ago the last failure was. Never "a failure
    exists": the app trims its window by count, never by age, so a single blip
    used to pin the sensor to "degraded" until fifty further chats pushed it out.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "chat_health"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: ClaudeStatusCoordinator) -> None:
        """Init from the status coordinator."""
        super().__init__(coordinator)
        self._attr_options = [STATE_CHAT_OK, STATE_CHAT_DEGRADED]
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_chat_health"
        self._attr_device_info = build_device_info(entry)

    @property
    def available(self) -> bool:
        """Unavailable when the app reports no readable chat health.

        Two causes, and the second is the one worth knowing while debugging: an
        app older than 1.20.0 doesn't send the block at all, and a block whose
        counts can't be read is dropped rather than defaulted, because a count
        defaulted to zero would read as "no failures".
        """
        data = self.coordinator.data
        return super().available and data is not None and data.chat_health is not None

    @property
    def native_value(self) -> str | None:
        """Degraded while the failures look current, cleared once they don't.

        Two clauses raise it and two clear it, and each rests on a different
        field, so an app that reports fewer of them still gets a sound answer
        from the rest. An app older than 1.49.0 reports neither run counter nor
        stamps and is judged on the rate alone; absence never clears a warning,
        and never invents one.

        **Raising.** A run of failures right now is an outage whatever the rate
        says — a rate over a count-trimmed window cannot see a fresh outage until
        it has diluted that window. Otherwise the rate itself: frequency is what
        says a problem is real, and it stays the necessary condition for the
        slower path, because one fresh failure the app already retried is
        exactly the blip this sensor stopped shouting about.

        **Clearing.** A clean run that outlasts the failures behind it has
        demonstrated recovery; a last failure past the staleness horizon has aged
        out. Neither can clear a live run of failures, because both are checked
        after it.
        """
        health = self.coordinator.data.chat_health
        if health is None:
            return None
        stale = health.is_failure_stale(dt_util.utcnow())
        if health.is_outage_run and not stale:
            return STATE_CHAT_DEGRADED
        if health.failure_rate < CHAT_HEALTH_DEGRADED_RATE:
            return STATE_CHAT_OK
        if health.has_recovered or stale:
            return STATE_CHAT_OK
        return STATE_CHAT_DEGRADED

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the counts, the rate the state turns on, and the window's clock.

        The timestamps are ``None`` on an app older than 1.49.0, and on history
        it wrote before it started stamping. ``window_dated`` says how many runs
        those two stamps were taken from, which is what makes them readable: equal
        to ``recent`` they span the window, at 1 they are a single instant printed
        twice, and ``None`` means an app older than 1.55.0 that does not say.
        """
        health = self.coordinator.data.chat_health
        if health is None:
            return {}
        return {
            "recent": health.recent,
            "recent_ok": health.recent - health.degraded,
            "degraded": health.degraded,
            "recovered": health.recovered,
            "failure_rate": round(health.failure_rate, 3),
            "consecutive_ok": health.consecutive_ok,
            "consecutive_failed": health.consecutive_failed,
            "last_reason": health.last_reason,
            "last_failure": _as_utc(health.last_failure_ts),
            "window_from": _as_utc(health.window_from_ts),
            "window_to": _as_utc(health.window_to_ts),
            "window_dated": health.window_dated,
        }


class ClaudeBudgetSensor(CoordinatorEntity[ClaudeStatusCoordinator], SensorEntity):
    """Today's spend against the app's daily budget, with a soft near-cap flag.

    A diagnostic dollar sensor — never a repair. The value is today's spend;
    attributes carry the cap, remaining, fraction used and a ``near_cap`` flag. An
    unlimited cap (limit 0) leaves the cap-derived attributes null; an app that
    reports no budget leaves the sensor unavailable.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "budget"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "USD"

    def __init__(self, coordinator: ClaudeStatusCoordinator) -> None:
        """Init from the status coordinator."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_budget"
        self._attr_device_info = build_device_info(entry)

    @property
    def available(self) -> bool:
        """Unavailable on apps that don't report a budget (< 1.21.0)."""
        data = self.coordinator.data
        return super().available and data is not None and data.budget is not None

    @property
    def native_value(self) -> float | None:
        """Today's spend in USD."""
        budget = self.coordinator.data.budget
        return budget.spent if budget is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Cap, remaining, fraction used and the soft near-cap flag."""
        budget = self.coordinator.data.budget
        if budget is None:
            return {}
        limited = budget.limit > 0
        return {
            "limit": budget.limit,
            "remaining": budget.limit - budget.spent if limited else None,
            "fraction_used": budget.spent / budget.limit if limited else None,
            "near_cap": limited and budget.spent >= _NEAR_CAP_FRACTION * budget.limit,
        }


class ClaudeUsageSensor(CoordinatorEntity[ClaudeUsageCoordinator], SensorEntity):
    """Today's Claude token usage, with the full report as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "usage"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = "tokens"

    def __init__(self, coordinator: ClaudeUsageCoordinator) -> None:
        """Init from the usage coordinator."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_usage"
        self._attr_device_info = build_device_info(entry)

    @property
    def native_value(self) -> int | None:
        """Return today's input + output tokens."""
        return self.coordinator.data.today_tokens if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the full usage report."""
        return self.coordinator.data.report if self.coordinator.data else {}


class ClaudeCostSensor(CoordinatorEntity[ClaudeUsageCoordinator], SensorEntity):
    """Total prompt-API dollar cost (interactive-console usage is tokens only)."""

    _attr_has_entity_name = True
    _attr_translation_key = "prompt_api_cost"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "USD"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator: ClaudeUsageCoordinator) -> None:
        """Init from the usage coordinator."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_prompt_api_cost"
        self._attr_device_info = build_device_info(entry)

    @property
    def native_value(self) -> float | None:
        """Return the total prompt-API cost in USD."""
        return self.coordinator.data.cost_total if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose today's prompt-API cost alongside the total."""
        data = self.coordinator.data
        return {"today": data.cost_today if data else None}

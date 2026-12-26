"""Supervisor app management for the companion apps.

The app slug is repository-prefixed and varies per install, so it is resolved
at runtime (from discovery, or by matching each engine's slug suffix against the
installed/store app lists) rather than hardcoded. More than one app can
match (e.g. a store build and a local build), so lookups return every match and
the caller decides; nothing here picks one silently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime

from aiohasupervisor import SupervisorServiceUnavailableError

from homeassistant.components.hassio import (
    AddonError,
    AddonManager,
    AddonState,
    get_addons_info,
    get_supervisor_client,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import (
    ADDON_OUTAGE_GRACE,
    DOMAIN,
    ISSUE_ADDON_NOT_INSTALLED,
    ISSUE_ADDON_NOT_RUNNING,
    LOGGER,
)
from .engines import Engine, engine_for_slug
from .issues import async_clear_issues, async_raise_issue

DATA_ADDON_MANAGERS = f"{DOMAIN}_addon_managers"
DATA_ADDON_WATCHES = f"{DOMAIN}_addon_watches"


# Supervisor answers 503 ("not ready, please try again later") to a start or
# install while it is booting, restoring a backup or migrating its database. It
# clears on its own, so the setup waits it out instead of failing at once.
_BUSY_RETRY_SECONDS = 60.0
_BUSY_RETRY_INTERVAL = 5.0


class BusyBudget:
    """How long one setup run may still wait for a busy Supervisor.

    Only the pauses after a "busy" answer draw on it: the time an install, an
    option write or a start takes costs nothing.
    """

    def __init__(self) -> None:
        """Start with the whole budget."""
        self._left = _BUSY_RETRY_SECONDS

    async def async_call[T](self, call: Callable[[], Awaitable[T]]) -> T:
        """Await a Supervisor call, retrying while Supervisor reports it is busy.

        Only the 503 state is retried; every other failure (a rejected option, a
        missing app, no space) and a Supervisor still busy when the budget is
        spent raise at once.
        """
        while True:
            try:
                return await call()
            except AddonError as err:
                busy = isinstance(err.__cause__, SupervisorServiceUnavailableError)
                if not busy or self._left <= 0:
                    raise
            self._left -= _BUSY_RETRY_INTERVAL
            await asyncio.sleep(_BUSY_RETRY_INTERVAL)


@callback
def get_addon_manager(
    hass: HomeAssistant, slug: str, name: str | None = None
) -> AddonManager:
    """Return a cached :class:`AddonManager` for an app slug.

    Cached per slug in ``hass.data`` (rather than via ``@singleton``) because the
    slug is only known at runtime. An engine's app (from discovery or a
    lookup) is named by its engine; any other app (Whisper, Piper) must be
    named by the caller.
    """
    managers: dict[str, AddonManager] = hass.data.setdefault(DATA_ADDON_MANAGERS, {})
    if slug not in managers:
        managers[slug] = AddonManager(
            hass, LOGGER, name or _engine(slug).addon_name, slug
        )
    return managers[slug]


def _engine(slug: str) -> Engine:
    """Return the engine of a slug already known to be an engine's app."""
    engine = engine_for_slug(slug)
    assert engine is not None
    return engine


async def async_find_addon_slugs(
    hass: HomeAssistant, engine: Engine | None = None
) -> list[str]:
    """Return every slug a companion app could have, sorted.

    ``engine`` narrows the search to that engine's app only; the default
    ``None`` matches any engine's app.

    Installed apps win (the common case: the user installed the app,
    which then advertised itself via discovery); only when none is installed
    is the app store searched, so the config flow can offer to install one.
    """
    installed = _find_installed(hass, engine)
    if installed:
        return installed
    return await _find_in_store(hass, engine)


def _matches(slug: str, engine: Engine | None) -> bool:
    """Whether ``slug`` is an app of ``engine`` (any engine if ``None``)."""
    found = engine_for_slug(slug)
    if engine is None:
        return found is not None
    return found == engine


@callback
def _find_installed(hass: HomeAssistant, engine: Engine | None = None) -> list[str]:
    """Match the slug suffix against installed apps (sync Supervisor cache)."""
    try:
        addons = get_addons_info(hass)
    except Exception:  # noqa: BLE001 - Supervisor data may not be loaded yet
        return []
    if not addons:
        return []
    return sorted(slug for slug in addons if _matches(slug, engine))


async def _find_in_store(
    hass: HomeAssistant, engine: Engine | None = None
) -> list[str]:
    """Match the slug suffix against store apps that are not yet installed."""
    client = get_supervisor_client(hass)
    try:
        store_addons = await client.store.addons_list()
    except Exception:  # noqa: BLE001 - store may be unavailable
        return []
    return sorted(
        addon.slug
        for addon in store_addons
        if not addon.installed and _matches(addon.slug, engine)
    )


@callback
def get_addon_watch(hass: HomeAssistant, entry_id: str, slug: str) -> AddonWatch:
    """Return the entry's app watch, kept across setup retries and reloads.

    An outage that starts while the entry is still retrying its setup must be
    timed from its first sighting, so the watch outlives any one setup attempt.
    """
    watches: dict[str, AddonWatch] = hass.data.setdefault(DATA_ADDON_WATCHES, {})
    if entry_id not in watches:
        watches[entry_id] = AddonWatch(hass, entry_id, slug)
    return watches[entry_id]


@callback
def async_drop_addon_watch(hass: HomeAssistant, entry_id: str) -> None:
    """Forget a removed entry's watch."""
    hass.data.get(DATA_ADDON_WATCHES, {}).pop(entry_id, None)


@callback
def async_create_addon_issue(
    hass: HomeAssistant, entry_id: str, issue: str, slug: str, *, fixable: bool
) -> None:
    """Raise one entry's repair issue for its missing/stopped app."""
    engine = _engine(slug)
    async_raise_issue(
        hass,
        entry_id,
        issue,
        severity=ir.IssueSeverity.ERROR,
        fixable=fixable,
        placeholders={
            "engine": engine.name,
            "addon": engine.addon_name,
            "addon_slug": slug,
        },
        data={"addon_slug": slug},
    )


@callback
def async_clear_addon_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Remove one entry's app availability repair issues."""
    async_clear_issues(
        hass, entry_id, ISSUE_ADDON_NOT_RUNNING, ISSUE_ADDON_NOT_INSTALLED
    )


class AddonWatch:
    """Tell an expected app restart apart from an outage.

    An update, a restart from the app page and a host reboot all leave the
    app's API refusing connections for a few seconds; that is a normal event,
    not an error. While the Supervisor still manages the app, a failed poll
    is therefore reported once at INFO and the entities just go unavailable. If
    the app has not answered for :data:`ADDON_OUTAGE_GRACE`, it is an outage:
    one WARNING, plus a repair offering to start it when it is not running.

    The setup of an entry reports a stopped app here too, rather than
    starting it: the Supervisor starts the app itself (at boot, right after
    Core), and one the user stopped stays stopped until the repair is used.

    One watch is shared by setup and every poller of an entry, so the INFO, the
    WARNING and the repair are emitted once per outage, not once per caller.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str, slug: str | None) -> None:
        """Watch entry ``entry_id``'s app ``slug``; ``None`` without Supervisor."""
        self._hass = hass
        self._entry_id = entry_id
        self._slug = slug
        self._down_since: datetime | None = None
        self._outage_reported = False

    @property
    def _engine(self) -> Engine:
        """The watched app's engine (only asked once a slug is known)."""
        assert self._slug is not None
        return _engine(self._slug)

    @property
    def in_grace(self) -> bool:
        """Whether a failure is inside the expected-restart window."""
        return self._down_since is not None and not self._outage_reported

    async def async_unreachable(self) -> bool:
        """Record a failed poll; return ``True`` if it is an expected restart.

        ``False`` means the Supervisor cannot vouch for the app (no
        Supervisor, its info is unreadable, or the app is gone), and the
        failure must be reported as an error by the caller as usual.
        """
        if self._slug is None:
            return False
        try:
            info = await get_addon_manager(
                self._hass, self._slug
            ).async_get_addon_info()
        except AddonError:
            return False
        if info.state is AddonState.NOT_INSTALLED:
            return False
        self.async_down(info.state)
        return True

    @callback
    def async_down(self, state: AddonState) -> None:
        """Record that the app is not answering, in Supervisor ``state``."""
        now = dt_util.utcnow()
        if self._down_since is None:
            self._down_since = now
            engine = self._engine
            LOGGER.info(
                "The %s app is not answering (Supervisor state: %s); %s "
                "is unavailable until it is back",
                engine.addon_name,
                state.value,
                engine.name,
            )
        elif not self._outage_reported and now - self._down_since >= ADDON_OUTAGE_GRACE:
            self._outage_reported = True
            self._report_outage(state)

    @callback
    def async_reachable(self) -> None:
        """Record a successful poll, closing any restart window or outage."""
        if self._down_since is None:
            return
        if self._outage_reported:
            async_clear_addon_issues(self._hass, self._entry_id)
        self._down_since = None
        self._outage_reported = False

    def _report_outage(self, state: AddonState) -> None:
        """Surface an app that stayed unreachable past the grace period."""
        assert self._slug is not None
        engine = self._engine
        minutes = int(ADDON_OUTAGE_GRACE.total_seconds() // 60)
        if state is AddonState.RUNNING:
            LOGGER.warning(
                "The %s app is running but its API has not answered for %d "
                "minutes; check the app log",
                engine.addon_name,
                minutes,
            )
            return
        LOGGER.warning(
            "The %s app has not been running for %d minutes (Supervisor "
            "state: %s); %s is unavailable until it is started",
            engine.addon_name,
            minutes,
            state.value,
            engine.name,
        )
        async_create_addon_issue(
            self._hass,
            self._entry_id,
            ISSUE_ADDON_NOT_RUNNING,
            self._slug,
            fixable=True,
        )

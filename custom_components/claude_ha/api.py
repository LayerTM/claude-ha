"""HTTP client for the Claude Code app's bearer-authenticated prompt server.

This is the CLIENT half of the HTTP contract with the Claude Code app. The app
(repo ``LayerTM/ClaudeInHA``) implements the matching server on an internal-only
port. The two repos are developed independently and connect ONLY through that
contract, so keep request/response shapes here in lockstep with it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
import json
import logging
import math
import re
from typing import Any, Final, NoReturn, TypedDict
import unicodedata

from aiohttp import ClientError, ClientResponse, ClientSession
from awesomeversion import AwesomeVersion, AwesomeVersionException

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.generated.languages import LANGUAGES
from homeassistant.helpers import translation
from homeassistant.util import dt as dt_util
from homeassistant.util.language import matches as language_matches

from .const import (
    ACTION_ERROR,
    ACTION_INTENT,
    ACTION_OK,
    ACTION_TARGET,
    ADDON_MIN_EDIT_VERSION,
    ADDON_MIN_SURFACE_VERSION,
    API_ACCOUNT_LIMITS,
    API_PROMPT,
    API_STATUS,
    API_USAGE,
    AUTH_SINCE,
    AUTH_STATE,
    CHAT_HEALTH_OUTAGE_RUN,
    CHAT_HEALTH_STALE_FAILURE_S,
    CONTENT_TYPE_NDJSON,
    DOMAIN,
    ERROR_CODE,
    ERROR_CODE_ACTION_FAILED,
    ERROR_CREDENTIAL,
    ERROR_FIELD,
    ERROR_LIMIT_BYTES,
    HEADER_CALLER,
    LIMIT_KIND,
    LIMIT_MODEL,
    LIMIT_PERCENT,
    LIMIT_RESETS_AT,
    LIMIT_SEVERITY,
    LIMITS_FETCHED_AT,
    LIMITS_LIST,
    LIMITS_MODE,
    LOGGER,
    MAX_FACT_CHARS,
    MAX_FORGET_PER_TURN,
    MAX_REMEMBER_PER_TURN,
    MODE_READ,
    MODE_WRITE,
    PROPOSAL_INTENTS,
    PROPOSAL_SUMMARY,
    REASON_AUTH_EXPIRED,
    REQUEST_AREA,
    REQUEST_CAMERAS,
    REQUEST_CONFIRMATION,
    REQUEST_CONVERSATION_ID,
    REQUEST_EDIT_AUTOMATION,
    REQUEST_IMAGE_ENTITY,
    REQUEST_INTENTS,
    REQUEST_LANGUAGE,
    REQUEST_MEMORY,
    REQUEST_STREAM,
    REQUEST_SURFACE,
    REQUEST_TIMEOUT,
    REQUEST_WEB,
    RESP_ACTIONS,
    RESP_AUTOMATION,
    RESP_DEGRADED,
    RESP_MEMORY_CHANGE,
    RESP_PROPOSAL,
    RESP_REASON,
    RESP_TEXT,
    RESP_TOOLS_USED,
    RESP_TRUNCATED,
    STATUS_ALERTS,
    STATUS_AUTH,
    STATUS_BUDGET,
    STATUS_CHAT_HEALTH,
    STATUS_CLAUDE_VERSION,
    STATUS_ENGINE,
    STATUS_ENGINE_VERSION,
    STATUS_HA_MCP,
    STATUS_HA_MCP_AUTH,
    STATUS_HA_MCP_CONNECTED,
    STATUS_MODEL,
    STATUS_PROMPT_MAX_BYTES,
    STATUS_PROMPT_TIMEOUT_MS,
    STATUS_READY,
    STATUS_REQUEST_FIELDS,
    STATUS_TIMEOUT,
    STATUS_VERSION,
    STREAM_ERROR,
    STREAM_KIND,
    STREAM_KIND_DELTA,
    STREAM_KIND_DONE,
    STREAM_KIND_ERROR,
    TIMEOUT_MARGIN,
    refused_key,
)
from .engines import LEGACY_ENGINE, Engine

_LOGGER = logging.getLogger(__name__)

# The English text of the ``unknown`` exception translation, for when no
# translation can be loaded (a test holds the two equal).
GENERIC_ERROR_MESSAGE: Final = "Unexpected error talking to the app."


class ClaudeError(HomeAssistantError):
    """An error of this integration that a user may be shown.

    What a user reads is always the translation of ``translation_key`` (the
    class default, or one given for the raise), filled with
    ``translation_placeholders``. ``message`` is detail for the log only: it
    is what ``str()`` returns, and it is never shown in chat.
    """

    translation_key = "unknown"

    def __init__(
        self,
        message: str | None = None,
        *,
        translation_key: str | None = None,
        translation_placeholders: dict[str, str] | None = None,
    ) -> None:
        """Init with log detail and the translation a user is shown."""
        super().__init__(
            *(() if message is None else (message,)),
            translation_domain=DOMAIN,
            translation_key=translation_key or self.translation_key,
            translation_placeholders=translation_placeholders,
        )


async def async_exception_texts(hass: HomeAssistant, language: str) -> dict[str, str]:
    """Return the integration's ``exceptions`` translations for ``language``.

    A regional code (``de-CH``) is read as the closest language Home Assistant
    ships (``de``); Home Assistant falls back to English for a language without a
    translation. Translations that cannot be loaded give an empty mapping, so
    callers fall back to their own English text rather than failing the turn.
    """
    closest = language_matches(language, LANGUAGES)
    try:
        return await translation.async_get_translations(
            hass, closest[0] if closest else language, "exceptions", {DOMAIN}
        )
    except Exception:  # noqa: BLE001 - a failed turn must still get an answer
        LOGGER.exception("Could not load the error messages for %s", language)
        return {}


def exception_text(
    texts: dict[str, str], key: str | None, default: str, **placeholders: str
) -> str:
    """Render the ``exceptions.<key>.message`` template with ``placeholders``.

    A missing template, or one that cannot be rendered, gives ``default`` (itself
    a template, rendered the same way), so a turn is never answered with a raw key
    or a ``{placeholder}``.
    """
    for template in (texts.get(_exception_key(key)), default):
        if template is not None:
            with suppress(KeyError, IndexError, ValueError):
                return template.format(**placeholders)
    return default


async def async_error_message(
    hass: HomeAssistant, language: str, err: ClaudeError
) -> str:
    """Return what ``err`` says to a user, in ``language``; never raises.

    A key or placeholder that cannot be rendered gives the generic message, and
    translations that cannot be loaded at all give :data:`GENERIC_ERROR_MESSAGE`,
    so a failure is never answered with a raw key, a template or a traceback.
    """
    texts = await async_exception_texts(hass, language)
    generic = exception_text(texts, ClaudeError.translation_key, GENERIC_ERROR_MESSAGE)
    return exception_text(
        texts,
        err.translation_key,
        generic,
        **(err.translation_placeholders or {}),
    )


def _exception_key(translation_key: str | None) -> str:
    return f"component.{DOMAIN}.exceptions.{translation_key}.message"


class ClaudeConnectionError(ClaudeError):
    """The app prompt server is unreachable, timed out, or is busy."""

    translation_key = "cannot_connect"


# The percentage scale of GET /api/account_limits (contract §3b): anything
# outside it is a value this integration cannot stand behind, not a reading.
PERCENT_MIN: Final = 0
PERCENT_MAX: Final = 100


class ClaudeNotFoundError(ClaudeError):
    """The app answered 404: it has no such endpoint (an older app).

    Distinct from a generic failure because a missing endpoint is not a fault —
    the caller reports it by going unavailable rather than by logging an error.
    """


class ClaudeAuthError(ClaudeError):
    """The shared bearer token was rejected (401) or the source was blocked (403)."""

    translation_key = "auth_error"


class ClaudeAuthExpiredError(ClaudeError):
    """The engine's own sign-in to its model provider is no longer accepted.

    Distinct from :class:`ClaudeAuthError`, which is the bearer token between
    this integration and the app. Never retried — a human must sign in
    again — and raised from either wire shape the app uses for it: a
    degraded read's ``reason`` (handled in :func:`_parse_prompt_result`) or a
    write's coded error (handled through ``_ERROR_CODES`` below).
    """

    translation_key = "auth_expired"

    def __init__(
        self,
        message: str | None = None,
        *,
        credential: object = None,
        translation_placeholders: dict[str, str] | None = None,
    ) -> None:
        """Init with the credential the app says was refused, if it says."""
        super().__init__(
            message,
            translation_key=refused_key(self.translation_key, credential),
            translation_placeholders=translation_placeholders,
        )
        self.credential = credential


class ClaudeRateLimitError(ClaudeError):
    """The app rate-limited or shed the request (429/503)."""

    translation_key = "rate_limited"


class ClaudeRequestError(ClaudeError):
    """The request was rejected as invalid before Claude ran (e.g. 413 too large)."""

    translation_key = "request_rejected"


class ClaudePromptTooLargeError(ClaudeRequestError, ServiceValidationError):
    """The prompt is longer than the app accepts; the caller must shorten it."""

    translation_key = "prompt_too_large"


class ClaudeWebDisabledError(ClaudeError, ServiceValidationError):
    """The app refused a web answer: its web option is off (403 ``web_disabled``)."""

    translation_key = "web_disabled"


class ClaudeWebUnsupportedError(ClaudeError, ServiceValidationError):
    """The app cannot answer from the web (501, or it does not list the field)."""

    translation_key = "web_unsupported"


class ClaudeActionFailedError(ClaudeError):
    """A write ran and at least one of its actions failed (502 ``action_failed``).

    ``actions`` is each action's outcome, so a caller can name what failed; it is
    empty when the answer carried none, and the translation then says so.
    """

    translation_key = "action_failed"

    def __init__(self, message: str, actions: list[ActionOutcome]) -> None:
        """Init with log detail and the outcomes the app reported."""
        super().__init__(message)
        self.actions = actions


class ClaudeEngineMismatchError(ClaudeError):
    """The app runs a different engine than the client was made for."""

    translation_key = "engine_mismatch"

    def __init__(self, reported: str) -> None:
        """Init with the engine the app reported."""
        super().__init__(f"The app runs engine {reported!r}")
        self.reported = reported


@dataclass(slots=True)
class Proposal:
    """A state change Claude proposes but does not perform in read mode."""

    summary: str
    intents: list[dict[str, Any]] = field(default_factory=list)


class MemoryItem(TypedDict):
    """A fact as sent to the app: its id and its text."""

    id: str
    text: str


@dataclass(slots=True, frozen=True)
class MemoryChange:
    """What a chat turn asks to change: facts to add, ids to remove."""

    remember: tuple[str, ...]
    forget: tuple[str, ...]


def normalize_fact(text: object) -> str | None:
    """Return ``text`` as a storable fact, or None if it is not one.

    Whitespace (line breaks included) collapses to single spaces, so a fact is
    always one line; any other control or format character makes it invalid.
    """
    if not isinstance(text, str):
        return None
    normalized = " ".join(text.split())
    if not normalized or len(normalized) > MAX_FACT_CHARS:
        return None
    if any(unicodedata.category(char).startswith("C") for char in normalized):
        return None
    return normalized


def parse_memory_change(raw: object) -> MemoryChange | None:
    """Validate the app's ``memory_change``; None when it asks for nothing.

    The app bounds it too; anything outside the bounds here is dropped, not
    trusted. Ids are checked against the turn's own facts when applied.
    """
    if not isinstance(raw, dict):
        return None
    remember_raw = raw.get("remember")
    forget_raw = raw.get("forget")
    remember: list[str] = []
    if isinstance(remember_raw, list):
        for item in remember_raw[:MAX_REMEMBER_PER_TURN]:
            fact = normalize_fact(item)
            if fact is not None and fact not in remember:
                remember.append(fact)
    forget: list[str] = []
    if isinstance(forget_raw, list):
        for item in forget_raw[:MAX_FORGET_PER_TURN]:
            if isinstance(item, str) and item and item not in forget:
                forget.append(item)
    if not remember and not forget:
        return None
    return MemoryChange(tuple(remember), tuple(forget))


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    """What Home Assistant answered to one intent on one target of a write."""

    intent: str
    target: str
    ok: bool
    error: str | None = None


def parse_actions(raw: Any) -> list[ActionOutcome] | None:
    """Return the per-action outcomes of a write answer, or ``None`` if it has none.

    ``None`` is an answer without ``actions`` (an older core); an empty list is
    never returned, because a write with no outcome says nothing either way.
    An entry counts as done only when it says ``ok: true`` itself.
    """
    if not isinstance(raw, list):
        return None
    outcomes = [
        ActionOutcome(
            intent=str(item.get(ACTION_INTENT, "")),
            target=str(item.get(ACTION_TARGET, "")),
            ok=item.get(ACTION_OK) is True,
            error=str(item[ACTION_ERROR]) if item.get(ACTION_ERROR) else None,
        )
        for item in raw
        if isinstance(item, dict)
    ]
    return outcomes or None


@dataclass(slots=True)
class PromptResult:
    """Parsed 200 response of ``POST /api/prompt``."""

    text: str
    proposal: Proposal | None
    tools_used: list[str]
    truncated: bool
    automation: dict[str, Any] | None = None
    memory_change: MemoryChange | None = None
    actions: list[ActionOutcome] | None = None
    degraded: bool = False


@dataclass(slots=True)
class StreamDelta:
    """An incremental chunk of answer text from a streaming read."""

    text: str


@dataclass(slots=True)
class ChatHealth:
    """Rolling chat-reliability summary from ``/api/status`` (app >= 1.20.0).

    The timestamps are epoch milliseconds and arrive with app 1.49.0; ``None``
    means UNKNOWN, either because the app is older or because the entry was
    written before it started stamping. ``consecutive_ok`` arrives in the same
    version but is counted by entry order rather than by clock, so it is a plain
    number even on unstamped history — ``None`` here only ever means "older app".

    ``window_dated`` (app >= 1.55.0) says how many of the ``recent`` runs
    carried a stamp, and so how much of the window the two timestamps actually
    span: 1 means they are one instant repeated rather than a range, and a value
    equal to ``recent`` means the whole window. ``None`` on an older app —
    which is not the same as 0, and is why the two are kept apart here.

    The app trims this window by count (cap 50), never by age — deciding what
    counts as healthy is deliberately left to this side.

    ``degraded`` and ``recovered`` are disjoint subsets of ``recent`` (a recovered
    read is a success), so ``recent - degraded`` is the window's success count.
    """

    recent: int
    degraded: int
    recovered: int
    last_reason: str | None
    last_failure_ts: int | None = None
    window_from_ts: int | None = None
    window_to_ts: int | None = None
    consecutive_ok: int | None = None
    consecutive_failed: int | None = None
    window_dated: int | None = None

    @property
    def failure_rate(self) -> float:
        """Share of the window that failed even after a retry; 0.0 on an empty one."""
        return self.degraded / self.recent if self.recent > 0 else 0.0

    @property
    def has_recovered(self) -> bool:
        """Whether the clean run since the last failure outlasts the failures.

        The evidence-shaped answer to "is this still happening", and the one that
        rescues what no rate can: a window still carrying the failure count of an
        outage that has visibly ended. Two clauses, each a different fact.

        **The clean run is longer than the failures behind it.** Strictly longer.
        Without it, an almost-entirely-failed window is cleared by the single
        success it happens to contain — 49 failures and one success — and a rescue
        that overrules the clauses able to raise a warning has to rest on more than
        one observation. It is a floor that scales with the window rather than a
        number someone picked, and it also disposes of the empty window and of the
        all-failed window for free, since neither has any clean run at all.

        **The count does not exceed the successes that exist.** ``consecutive_ok``
        cannot be larger than ``recent - degraded`` while the app counts
        correctly, so on valid input this clause never fires; it is here for
        invalid input, where it refuses a count that is too high, and a nonsensical
        ``degraded > recent`` whose success count goes negative. Unreachable on
        valid input is not dead code, and this is the only clause standing between
        a miscounting app and a cleared warning — ``4/4/5``, ``4/4/99`` and
        ``10/2/99`` all read as recovered without it.

        This second clause used to be written as ``==``, and the app's owner
        measured on a live install what that cost: equality demands that EVERY
        success in the window came after the last failure, which is only true of a
        monotone window — in practice, a nearly-new install. On the case this
        rescue exists for, an outage that ended after ten failures with fifteen
        clean chats since, equality reported not-recovered and the sensor stayed
        red until the six-hour timer, which is the complaint this whole rule was
        written to fix, in a new shape. Relaxing it to the bound it was always
        meant to be changes no hostile case: fourteen accumulated over review,
        including every miscount family, read identically.
        """
        if self.consecutive_ok is None:
            return False
        return (
            self.consecutive_ok > self.degraded
            and self.consecutive_ok <= self.recent - self.degraded
        )

    @property
    def is_outage_run(self) -> bool:
        """Whether the newest runs are an unbroken run of failures, not a blip.

        The only signal here that can RAISE the state on its own. Everything else
        is a rate over a count-trimmed window, which by construction cannot see a
        fresh outage until it has diluted that window — five failures deep in a
        full one. A run of failures is blind to how often the install fails and
        sensitive to whether it is failing right now, which is the opposite blind
        spot, so the two together cover each other.

        ``None`` on an app older than 1.49.0, which raises nothing early — the
        same fail-closed direction as every other missing field, since absence
        neither clears a warning nor invents one.

        This is counted by entry ORDER, so it works on history an older app
        wrote without timestamps — which is its whole value right after an update,
        when no stamp exists yet and the staleness rescue is unavailable in
        principle. It also means a run can be raised on entries whose age is
        unknown, and an unknown age is deliberately not stale, so that state has
        no time-based exit: it clears when a chat next succeeds, not on a timer.
        Kept that way on purpose. The alternative — treating an unknown age as
        aged-out — would fail open on exactly the case this clause exists to
        catch, and the exit costs one successful chat.

        Note the deliberate asymmetry, because it looks like a bug from outside:
        three failures to raise, one success to release. A sensor answering "is
        chat failing NOW" should be quick to warn and quick to forgive, so the
        state can legitimately move on consecutive chats. Every such transition
        follows a real chat outcome; none is a spurious toggle.
        """
        return (
            self.consecutive_failed is not None
            and self.consecutive_failed >= CHAT_HEALTH_OUTAGE_RUN
        )

    def is_failure_stale(self, now: datetime) -> bool:
        """Whether the last recorded failure is too old to count against health.

        An unknown timestamp is NOT stale: an app older than 1.49.0 stamps
        nothing, and a missing stamp must never clear a warning on its own.
        """
        if self.last_failure_ts is None:
            return False
        return (
            now.timestamp() - self.last_failure_ts / 1000 > CHAT_HEALTH_STALE_FAILURE_S
        )


@dataclass(slots=True)
class Budget:
    """Daily spend cap from ``/api/status`` (app >= 1.21.0); limit 0 = unlimited."""

    limit: float
    spent: float


@dataclass(slots=True)
class AlertItem:
    """One active proactive-alert anomaly from ``/api/status`` (app >= 1.39.0).

    ``line`` is the user's own home-entity string (e.g. "Offline: Router"); it is
    home data the user already sees in HA, NOT chat content.
    """

    key: str
    critical: bool
    line: str


@dataclass(slots=True)
class Alerts:
    """Active proactive-alert set from ``/api/status`` (app >= 1.39.0).

    ``None`` (rather than an instance) both when an older app omits the field and
    when the app reports ``null`` (proactive_alerts off or not yet ticked); either
    way the alerts binary sensor is unavailable.
    """

    active: int
    critical: int
    items: list[AlertItem]


@dataclass(slots=True, frozen=True)
class AuthState:
    """The engine's sign-in state, from the status block's ``auth``.

    ``state`` is an open token (today "ok"/"expired"/"unknown") read as-is, the
    same policy as :data:`AccountLimit.kind` — an app sending a state this
    version does not recognise is still carried rather than dropped, it simply
    matches neither raise nor clear below. ``since`` is when it became true, or
    ``None`` when the app doesn't stamp it.
    """

    state: str
    since: datetime | None = None
    # Which credential the app says is the one in question (``CREDENTIAL_*``),
    # or ``None`` when it does not say.
    credential: str | None = None


@dataclass(slots=True)
class StatusResult:
    """Parsed 200 response of ``GET /api/status``."""

    ready: bool
    version: str | None
    claude_version: str | None
    model: str | None
    ha_mcp: bool | None
    ha_mcp_connected: bool | None
    # The defaults are what an app that predates these fields means.
    engine: str = LEGACY_ENGINE.key
    engine_version: str | None = None
    # ``None``: the app predates the list (see ``ClaudeClient.accepts``).
    request_fields: frozenset[str] | None = None
    # ``None``: the app predates the field; the prompt is not checked locally.
    prompt_max_bytes: int | None = None
    chat_health: ChatHealth | None = None
    prompt_timeout_ms: int | None = None
    budget: Budget | None = None
    alerts: Alerts | None = None
    # ``None``: the app predates it, or sends nothing readable -> unknown, no repair.
    auth: AuthState | None = None
    # Whether Home Assistant accepts the app's token on MCP, read as an open token
    # ("ok"/"unauthorized"/"unreachable"). ``None``: absent, null or unreadable.
    ha_mcp_auth: str | None = None


@dataclass(slots=True)
class UsageResult:
    """Parsed 200 response of ``GET /api/usage`` (contract §3a)."""

    today_tokens: int
    cost_today: float
    cost_total: float
    report: dict[str, Any]


@dataclass(slots=True, frozen=True)
class AccountLimit:
    """One rate-limit bucket of the whole account (contract §3b)."""

    kind: str
    percent: int
    severity: str | None
    resets_at: datetime | None
    model: str | None


@dataclass(slots=True)
class AccountLimitsResult:
    """Parsed 200 response of ``GET /api/account_limits`` (contract §3b).

    ``limits`` is empty for an API-key account (``mode`` ``api_key``): the
    upstream buckets are OAuth-only, so such an account genuinely has none. That
    is a fact about the account, not a failure, and carries no error at all.
    """

    mode: str | None
    fetched_at: datetime | None
    limits: tuple[AccountLimit, ...]
    report: dict[str, Any]


class ClaudeClient:
    """Thin async client over the app's internal prompt server."""

    def __init__(
        self, session: ClientSession, base_url: str, token: str, engine: Engine
    ) -> None:
        """Store the session, the app's address and token, and its engine."""
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._engine = engine
        self._read_timeout = float(REQUEST_TIMEOUT)
        self._addon_version: str | None = None
        self._request_fields: frozenset[str] | None = None
        self._prompt_max_bytes: int | None = None
        # The engine the app last reported when it was not ours, until a
        # status reports ours again (see ``_ensure_identity``).
        self._foreign_engine: str | None = None

    @property
    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    @property
    def read_timeout(self) -> float:
        """The current prompt-read wall-clock (tracks the app's budget)."""
        return self._read_timeout

    def _addon_at_least(self, min_version: str) -> bool:
        """Whether the last-observed app version is >= ``min_version``.

        Absent/unparseable version -> False.
        """
        if self._addon_version is None:
            return False
        try:
            return AwesomeVersion(self._addon_version) >= min_version
        except AwesomeVersionException:
            return False

    def accepts(
        self,
        field: str,
        legacy_min_version: str | None = None,
        *,
        listed_only: bool = False,
    ) -> bool:
        """Whether the app accepts optional request field ``field``.

        The app rejects a request with a key it does not know (400), so an
        optional field is only put on the wire when it is accepted. An app
        that reports ``request_fields`` says so itself. One that predates the
        list is a Claude app, and for it the field's first accepting version
        decides: ``legacy_min_version``, or ``None`` for a field every such
        app accepts. A ``listed_only`` field is newer than the list, so no
        such app accepts it.
        """
        if self._request_fields is not None:
            return field in self._request_fields
        if listed_only:
            return False
        return legacy_min_version is None or self._addon_at_least(legacy_min_version)

    @property
    def supports_memory(self) -> bool:
        """Whether the connected app accepts remembered facts."""
        return self.accepts(REQUEST_MEMORY, listed_only=True)

    @property
    def supports_cameras(self) -> bool:
        """Whether the connected app lists ``cameras`` among its request fields."""
        return self.accepts(REQUEST_CAMERAS, listed_only=True)

    @property
    def supports_area(self) -> bool:
        """Whether the connected app lists ``area`` among its request fields."""
        return self.accepts(REQUEST_AREA, listed_only=True)

    @property
    def supports_web(self) -> bool:
        """Whether the connected app lists web answers among its request fields."""
        return self.accepts(REQUEST_WEB, listed_only=True)

    @property
    def supports_edit_automation(self) -> bool:
        """Whether the connected app accepts ``edit_automation``."""
        return self.accepts(REQUEST_EDIT_AUTOMATION, ADDON_MIN_EDIT_VERSION)

    def note_status(self, status: StatusResult) -> None:
        """Record what the last ``/api/status`` said the app accepts."""
        self._addon_version = status.version
        self._request_fields = status.request_fields
        self._prompt_max_bytes = status.prompt_max_bytes

    def _check_prompt(self, prompt: str) -> None:
        """Refuse a prompt longer than the app's published limit, before sending.

        The app refuses it too, with the same limit; checking here only saves
        the round trip. Without a published limit, the app's answer decides.
        """
        limit = self._prompt_max_bytes
        if limit is not None and len(prompt.encode("utf-8")) > limit:
            raise ClaudePromptTooLargeError(
                f"Prompt over {limit} bytes",
                translation_placeholders={"max_bytes": str(limit)},
            )

    def note_prompt_timeout(self, prompt_timeout_ms: int | None) -> None:
        """Track the app's prompt budget so our wall-clock stays just above it.

        Keeps the read timeout at ``max(REQUEST_TIMEOUT, budget + margin)`` so the
        app's graceful timeout answer always lands before the client gives up,
        even if the user raises the app's prompt timeout. Falls back to the floor
        when the app doesn't report a budget.
        """
        if prompt_timeout_ms is None:
            self._read_timeout = float(REQUEST_TIMEOUT)
        else:
            self._read_timeout = max(
                float(REQUEST_TIMEOUT), prompt_timeout_ms / 1000 + TIMEOUT_MARGIN
            )

    async def async_get_status(self) -> StatusResult:
        """Fetch app readiness/versions (contract §3).

        Raises :class:`ClaudeEngineMismatchError` when the app runs another
        engine than this client's: nothing it reports is this entry's.
        """
        data = await self._request("GET", API_STATUS, timeout_s=STATUS_TIMEOUT)
        engine = data.get(STATUS_ENGINE, LEGACY_ENGINE.key)
        if engine != self._engine.key:
            self._foreign_engine = str(engine)
            raise ClaudeEngineMismatchError(self._foreign_engine)
        self._foreign_engine = None
        ha_mcp = data.get(STATUS_HA_MCP)
        connected = data.get(STATUS_HA_MCP_CONNECTED)
        chat_health = _parse_chat_health(data.get(STATUS_CHAT_HEALTH))
        prompt_timeout_ms = _non_negative_int(data.get(STATUS_PROMPT_TIMEOUT_MS))
        budget = _parse_budget(data.get(STATUS_BUDGET))
        alerts = _parse_alerts(data.get(STATUS_ALERTS))
        auth = _parse_auth(data.get(STATUS_AUTH))
        return StatusResult(
            ready=bool(data.get(STATUS_READY, False)),
            version=data.get(STATUS_VERSION),
            claude_version=data.get(STATUS_CLAUDE_VERSION),
            engine=engine,
            engine_version=data.get(STATUS_ENGINE_VERSION),
            request_fields=_parse_request_fields(data),
            prompt_max_bytes=_positive_int(data.get(STATUS_PROMPT_MAX_BYTES)),
            model=data.get(STATUS_MODEL),
            ha_mcp=None if ha_mcp is None else bool(ha_mcp),
            ha_mcp_connected=None if connected is None else bool(connected),
            chat_health=chat_health,
            prompt_timeout_ms=prompt_timeout_ms,
            budget=budget,
            alerts=alerts,
            auth=auth,
            ha_mcp_auth=_parse_text(data.get(STATUS_HA_MCP_AUTH)),
        )

    async def async_get_usage(self) -> UsageResult:
        """Fetch token/cost usage (contract §3a)."""
        data = await self._request("GET", API_USAGE, timeout_s=STATUS_TIMEOUT)
        today = data.get("tokens", {}).get("today", {})
        cost = data.get("prompt_api_cost_usd", {})
        return UsageResult(
            today_tokens=int(today.get("input", 0)) + int(today.get("output", 0)),
            cost_today=float(cost.get("today", 0.0)),
            cost_total=float(cost.get("total", 0.0)),
            report=data,
        )

    async def async_get_account_limits(self) -> AccountLimitsResult:
        """Fetch the account's rate-limit utilisation (contract §3b)."""
        data = await self._request("GET", API_ACCOUNT_LIMITS, timeout_s=STATUS_TIMEOUT)
        return AccountLimitsResult(
            mode=data.get(LIMITS_MODE),
            fetched_at=_parse_instant(data.get(LIMITS_FETCHED_AT)),
            limits=_parse_limits(data.get(LIMITS_LIST)),
            report=data,
        )

    def _put(
        self,
        payload: dict[str, object],
        field: str,
        value: object,
        legacy_min_version: str | None = None,
    ) -> None:
        """Put optional ``field`` into ``payload`` if it has a value and is accepted."""
        if value is not None and self.accepts(field, legacy_min_version):
            payload[field] = value

    async def async_prompt(
        self,
        prompt: str,
        *,
        mode: str = MODE_READ,
        conversation_id: str | None = None,
        caller: str | None = None,
        intents: list[dict[str, Any]] | None = None,
        confirmation: str | None = None,
        image_entity: str | None = None,
        language: str | None = None,
        surface: str | None = None,
    ) -> PromptResult:
        """Send a prompt to Claude and return the structured result (contract §2).

        ``intents`` (the user-confirmed proposal intents) and ``confirmation``
        ("auto"/"confirmed") are sent only for ``mode="write"``, never for read.
        ``image_entity`` (an Assist-exposed camera) is a read-only visual hint.
        ``language`` (the HA conversation language) lets the app localize its
        server-authored messages; additive, ignored by older apps.
        Each optional field is sent only if the app accepts it (see
        :meth:`accepts`).
        """
        self._check_prompt(prompt)
        payload: dict[str, object] = {"prompt": prompt, "mode": mode}
        self._put(payload, REQUEST_CONVERSATION_ID, conversation_id)
        self._put(payload, REQUEST_LANGUAGE, language)
        self._put(payload, REQUEST_SURFACE, surface, ADDON_MIN_SURFACE_VERSION)
        if mode == MODE_WRITE:
            self._put(payload, REQUEST_INTENTS, intents or [])
            self._put(payload, REQUEST_CONFIRMATION, confirmation)
        else:
            self._put(payload, REQUEST_IMAGE_ENTITY, image_entity)
        headers = self._auth_headers
        if caller:
            headers[HEADER_CALLER] = caller

        data = await self._request(
            "POST",
            API_PROMPT,
            json=payload,
            headers=headers,
            timeout_s=self._read_timeout,
        )
        return _parse_prompt_result(data, self._engine)

    async def async_prompt_web(
        self,
        prompt: str,
        *,
        caller: str | None = None,
        language: str | None = None,
        surface: str | None = None,
    ) -> PromptResult:
        """Ask for an answer from the web alone and keep nothing but its text.

        The request carries only the prompt, ``language`` and ``surface``: no
        conversation, intents, image or memory. An app that does not list
        the ``web`` field is never sent the request, which it would otherwise
        answer from the home.
        """
        self._check_prompt(prompt)
        if not self.supports_web:
            raise ClaudeWebUnsupportedError("The app does not list the web field")
        payload: dict[str, object] = {
            "prompt": prompt,
            "mode": MODE_READ,
            REQUEST_WEB: True,
        }
        self._put(payload, REQUEST_LANGUAGE, language)
        self._put(payload, REQUEST_SURFACE, surface, ADDON_MIN_SURFACE_VERSION)
        headers = self._auth_headers
        if caller:
            headers[HEADER_CALLER] = caller
        try:
            data = await self._request(
                "POST",
                API_PROMPT,
                json=payload,
                headers=headers,
                timeout_s=self._read_timeout,
            )
        except ClaudeRequestError as err:
            raise ClaudeRequestError(str(err), translation_key="web_rejected") from err
        result = _parse_prompt_result(data, self._engine)
        # Answer-only: whatever else the answer carried is not this turn's to act on.
        return PromptResult(
            text=result.text,
            proposal=None,
            tools_used=[],
            truncated=result.truncated,
            degraded=result.degraded,
        )

    async def async_prompt_stream(  # noqa: PLR0913 - a keyword per request field
        self,
        prompt: str,
        *,
        conversation_id: str | None = None,
        caller: str | None = None,
        image_entity: str | None = None,
        language: str | None = None,
        surface: str | None = None,
        edit_automation: dict[str, Any] | None = None,
        memory: list[MemoryItem] | None = None,
        cameras: list[dict[str, str]] | None = None,
        area: str | None = None,
    ) -> AsyncIterator[StreamDelta | PromptResult]:
        """Stream a read: yield text deltas, then one final ``PromptResult``.

        Requests the app's NDJSON stream (app >= 1.17.0). An app that
        can't stream answers a normal JSON body instead — detected by
        Content-Type — so a single ``PromptResult`` is yielded and no deltas.
        Streaming is read-only (contract §2). The last item is always the
        authoritative ``PromptResult`` (its proposal drives auto/confirm).
        ``edit_automation`` is the current config of an automation to modify.
        ``memory`` is the remembered facts to send (only when non-empty).
        ``cameras`` are the cameras the model may look at; an empty list is not
        sent. Passing it together with ``image_entity`` raises ``ValueError``.
        ``area`` is the name of the area the request was spoken from.
        Each optional field is sent only if the app accepts it (see
        :meth:`accepts`).
        """
        if image_entity is not None and cameras is not None:
            raise ValueError("image_entity and cameras are never both sent")
        self._check_prompt(prompt)
        payload: dict[str, object] = {"prompt": prompt, "mode": MODE_READ}
        self._put(payload, REQUEST_STREAM, True)
        self._put(payload, REQUEST_CONVERSATION_ID, conversation_id)
        self._put(payload, REQUEST_IMAGE_ENTITY, image_entity)
        self._put(payload, REQUEST_LANGUAGE, language)
        self._put(payload, REQUEST_SURFACE, surface, ADDON_MIN_SURFACE_VERSION)
        self._put(
            payload, REQUEST_EDIT_AUTOMATION, edit_automation, ADDON_MIN_EDIT_VERSION
        )
        # An empty list still says "this client keeps facts", so the model may
        # suggest the first one; only an absent key means it may not.
        if memory is not None and self.supports_memory:
            payload[REQUEST_MEMORY] = memory
        if cameras and self.supports_cameras:
            payload[REQUEST_CAMERAS] = cameras
        if area is not None and self.supports_area:
            payload[REQUEST_AREA] = area
        headers = self._auth_headers
        if caller:
            headers[HEADER_CALLER] = caller

        self._ensure_identity(API_PROMPT)
        url = f"{self._base_url}{API_PROMPT}"
        try:
            async with (
                asyncio.timeout(self._read_timeout),
                self._session.request(
                    "POST", url, json=payload, headers=headers
                ) as resp,
            ):
                if resp.status >= HTTPStatus.BAD_REQUEST:
                    await _raise_for_answer(resp, self._engine)
                content_type = resp.headers.get("Content-Type", "")
                if CONTENT_TYPE_NDJSON not in content_type:
                    data = await resp.json(content_type=None) or {}
                    yield _parse_prompt_result(data, self._engine)
                    return
                async for chunk in _iter_ndjson(resp.content, self._engine):
                    yield chunk
        except TimeoutError as err:
            raise ClaudeConnectionError("Timed out talking to the app") from err
        except ClientError as err:
            raise ClaudeConnectionError(str(err)) from err

    def _ensure_identity(self, path: str) -> None:
        """Refuse every request but the status check to another engine's app.

        Once a status poll has found another engine, nothing else is sent to the
        app (no prompt, no write, no usage read) until a poll finds this
        client's engine again. Every caller of the client is covered here, not
        only the ones that look at the status coordinator.
        """
        if self._foreign_engine is not None and path != API_STATUS:
            raise ClaudeEngineMismatchError(self._foreign_engine)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        timeout_s: float,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Perform one request, mapping transport/HTTP failures to typed errors."""
        self._ensure_identity(path)
        url = f"{self._base_url}{path}"
        try:
            async with (
                asyncio.timeout(timeout_s),
                self._session.request(
                    method,
                    url,
                    json=json,
                    headers=headers or self._auth_headers,
                ) as resp,
            ):
                if resp.status >= HTTPStatus.BAD_REQUEST:
                    await _raise_for_answer(resp, self._engine)
                return await resp.json(content_type=None) or {}
        except TimeoutError as err:
            raise ClaudeConnectionError("Timed out talking to the app") from err
        except ClientError as err:
            raise ClaudeConnectionError(str(err)) from err


# Largest integer Home Assistant's JSON encoder will carry in a state attribute;
# the next value up raises `TypeError: Integer exceeds 64-bit range` in the
# recorder and on the websocket, after the state has already been set. Measured
# against `homeassistant.helpers.json.json_bytes`, not assumed.
_MAX_JSON_INT: Final = 2**64 - 1


def _parse_chat_health(raw: Any) -> ChatHealth | None:
    """Build a ``ChatHealth`` from the status block, or ``None`` if it says nothing.

    The three counts decide the sensor's state, so a block whose counts cannot be
    read is worth less than no block at all: ``None`` leaves the sensor
    unavailable, which is honest, where defaulting them to zero would read as "no
    failures" — the one answer that must never be invented. Malformed values are
    also how the poll used to die: ``int(None)`` and ``int("abc")`` raise
    ``TypeError``/``ValueError``, neither a ``ClaudeError``, so the coordinator
    could not catch them and every status entity went unavailable each minute.
    """
    if not isinstance(raw, dict):
        return None
    recent = _non_negative_int(raw.get("recent", 0))
    degraded = _non_negative_int(raw.get("degraded", 0))
    recovered = _non_negative_int(raw.get("recovered", 0))
    if recent is None or degraded is None or recovered is None:
        return None
    return ChatHealth(
        recent=recent,
        degraded=degraded,
        recovered=recovered,
        last_reason=raw.get("last_reason"),
        last_failure_ts=_epoch_ms(raw.get("last_failure_ts")),
        window_from_ts=_epoch_ms(raw.get("window_from_ts")),
        window_to_ts=_epoch_ms(raw.get("window_to_ts")),
        consecutive_ok=_non_negative_int(raw.get("consecutive_ok")),
        consecutive_failed=_non_negative_int(raw.get("consecutive_failed")),
        window_dated=_non_negative_int(raw.get("window_dated")),
    )


def _parse_limits(raw: Any) -> tuple[AccountLimit, ...]:
    """Read the limits array, dropping any entry that cannot be read.

    Same rule as ``_parse_budget``: an entry whose kind or percentage is unusable
    is dropped rather than defaulted, because every default available here is a
    claim about how much of the account's allowance is already gone, and 0 is the
    one answer that must never be invented. A dropped entry leaves its own sensor
    unavailable while the others keep updating.
    """
    if not isinstance(raw, list):
        return ()
    limits: list[AccountLimit] = []
    for item in raw:
        if not isinstance(item, dict):
            _LOGGER.debug("Dropping a limit entry that is not an object: %r", item)
            continue
        kind = item.get(LIMIT_KIND)
        percent = _percent(item.get(LIMIT_PERCENT))
        if not isinstance(kind, str) or not kind or percent is None:
            _LOGGER.debug(
                "Dropping limit kind=%r model=%r: %s",
                kind,
                item.get(LIMIT_MODEL),
                "unusable kind"
                if not isinstance(kind, str) or not kind
                else "unusable percentage",
            )
            continue
        severity = item.get(LIMIT_SEVERITY)
        model = item.get(LIMIT_MODEL)
        limits.append(
            AccountLimit(
                kind=kind,
                percent=percent,
                severity=severity if isinstance(severity, str) else None,
                resets_at=_parse_instant(item.get(LIMIT_RESETS_AT)),
                model=model if isinstance(model, str) and model else None,
            )
        )
    return tuple(limits)


def _percent(raw: Any) -> int | None:
    """Read a percentage of the scale below, or ``None`` if it cannot be trusted."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    value = int(raw)
    return value if PERCENT_MIN <= value <= PERCENT_MAX else None


def _parse_instant(raw: Any) -> datetime | None:
    """Read an ISO-8601 instant, or ``None`` when absent or unreadable."""
    return dt_util.parse_datetime(raw) if isinstance(raw, str) else None


def _parse_budget(raw: Any) -> Budget | None:
    """Build a ``Budget`` from the status block, or ``None`` if it says nothing.

    Same rule as ``_parse_chat_health``: an amount that cannot be read is worth
    less than no block at all, because every default available here is itself a
    claim. Limit 0 means UNLIMITED in this contract, so falling back to it would
    turn an unreadable cap into "spend anything" — measured before this guard,
    ``limit: Infinity`` parsed cleanly and left the sensor reporting 0% of an
    infinite budget used, with nothing raised and nothing logged. A spent of 0
    would be the same invention in the other direction. ``None`` leaves the
    sensor unavailable, which is honest.
    """
    if not isinstance(raw, dict):
        return None
    limit = _non_negative_amount(raw.get("limit", 0.0))
    spent = _non_negative_amount(raw.get("spent", 0.0))
    if limit is None or spent is None:
        return None
    return Budget(limit=limit, spent=spent)


def _parse_alerts(raw: Any) -> Alerts | None:
    """Build an ``Alerts`` from the status block, or ``None`` if it says nothing.

    A count that cannot be read must not become 0: ``active: 0`` is the binary
    sensor's "all clear", the one answer that must never be invented. Reading it
    was also how the poll died — ``int(None)`` and ``int("abc")`` raise
    ``TypeError``/``ValueError`` and ``int(inf)`` raises ``OverflowError``, none
    of them a ``ClaudeError``, so the coordinator could not catch them and every
    status entity went unavailable once a minute.

    ``items`` is guarded separately because it fails separately: a non-list is
    not a bad count, it is nothing to iterate, and ``items: null`` raised
    ``TypeError`` out of the comprehension while both counts were perfectly
    readable. The alert set is then honestly empty rather than absent, since the
    counts still say what the app found.
    """
    if not isinstance(raw, dict):
        return None
    active = _non_negative_int(raw.get("active", 0))
    critical = _non_negative_int(raw.get("critical", 0))
    if active is None or critical is None:
        return None
    raw_items = raw.get("items", [])
    return Alerts(
        active=active,
        critical=critical,
        items=[
            AlertItem(
                key=str(item.get("key", "")),
                critical=bool(item.get("critical", False)),
                line=str(item.get("line", "")),
            )
            for item in (raw_items if isinstance(raw_items, list) else [])
            if isinstance(item, dict)
        ],
    )


def _parse_text(raw: Any) -> str | None:
    """Return a non-empty string as-is, anything else as ``None`` (= unknown)."""
    return raw if isinstance(raw, str) and raw else None


def _parse_auth(raw: Any) -> AuthState | None:
    """Build an ``AuthState`` from the status block, or ``None`` if it says nothing.

    Unlike the counters above, there is no wrong default to avoid inventing: a
    missing or unreadable ``state`` means exactly "no evidence", which is the
    same thing an absent block means, so both collapse to the same ``None`` —
    the one case that raises no repair and clears none either.
    """
    if not isinstance(raw, dict):
        return None
    state = raw.get(AUTH_STATE)
    if not isinstance(state, str) or not state:
        return None
    return AuthState(
        state=state,
        since=_parse_instant(raw.get(AUTH_SINCE)),
        credential=_parse_text(raw.get(ERROR_CREDENTIAL)),
    )


def _non_negative_amount(raw: Any) -> float | None:
    """Coerce a contract amount to a float, or ``None`` when it says nothing.

    The float sibling of ``_non_negative_int``, and it decides validity the same
    way: by performing the conversion the caller needs rather than predicting
    which values survive it. stdlib ``json`` — what aiohttp decodes with in
    production — accepts ``Infinity``, ``NaN`` and an arbitrarily long integer
    literal, and each reaches a different end. ``float(inf)`` does not raise at
    all, which is the dangerous one; ``float(int("9" * 400))`` raises
    ``OverflowError``; and only a finite value can be divided in
    ``fraction_used`` or published as a state attribute.

    No ceiling is needed above finiteness, unlike the integer helper: every
    finite float encodes, and it is the INTEGER that Home Assistant's encoder
    stops at ``2**64 - 1``.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        value = float(raw)
    except OverflowError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _epoch_ms(raw: Any) -> int | None:
    """Coerce a contract timestamp to epoch ms, or ``None`` when it says nothing.

    The contract spells ``null`` as UNKNOWN — never "now", never 0 — so anything
    that isn't a positive whole millisecond reads as unknown. That direction is
    deliberate: an unknown timestamp leaves the failure counting against health,
    while a 0 taken at face value would date it to 1970 and silently clear the
    warning.

    The test is applied to the TRUNCATED value, not the raw one. Testing the raw
    value first let anything in ``(0, 1)`` pass ``> 0`` and then truncate to
    exactly the 0 being guarded against — the one direction this must never fail
    in.

    Validity is decided by performing the conversion the caller needs, rather than
    by predicting which values survive it. stdlib ``json`` — which aiohttp decodes
    with — accepts both ``Infinity`` and an arbitrarily long integer literal, and
    each of those crashes a different step: ``int(inf)`` raises ``OverflowError``,
    and so does ``math.isfinite`` on an int too large to become a float, which is
    how the guard that closed the first case reintroduced it. Neither is a
    ``ClaudeError``, so either would escape the coordinator and take every status
    entity unavailable once a minute.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        value = int(raw)
        if value <= 0:
            return None
        dt_util.utc_from_timestamp(value / 1000)
    except OverflowError, OSError, ValueError:
        return None
    return value


def _parse_request_fields(data: dict[str, Any]) -> frozenset[str] | None:
    """Read ``request_fields``; ``None`` only when the app does not report it.

    A value that is not a list of strings accepts nothing: sending a field the
    app may reject would fail the request, while withholding one only loses
    that field's refinement.
    """
    if STATUS_REQUEST_FIELDS not in data:
        return None
    raw = data[STATUS_REQUEST_FIELDS]
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        return frozenset()
    return frozenset(raw)


def _positive_int(raw: Any) -> int | None:
    """Return a size limit the app states if it is above zero, else ``None``."""
    value = _non_negative_int(raw)
    return value if value else None


def _non_negative_int(raw: Any) -> int | None:
    """Coerce a contract whole number to an int, or ``None`` when it says nothing.

    Absent means an app that does not report the field yet. Anything else that
    isn't a non-negative number is read as unknown, which withholds the recovery
    rescue rather than granting it on a value nobody can explain.

    Three families of field share it: the chat-health counts, the alert counts,
    and ``prompt_timeout_ms``. The last is not published anywhere, but it is
    DIVIDED — ``note_prompt_timeout`` sits outside the coordinator's ``try``, and
    an over-64-bit millisecond count raises ``OverflowError`` on ``/ 1000`` there,
    where nothing would catch it. The publication ceiling below happens to bound
    that too. ``True`` is rejected with the rest of the non-numbers: it passed the
    old ``isinstance(raw, (int, float))`` guard and read as a 1 ms budget.

    The sign is tested BEFORE truncation, unlike ``_epoch_ms``: ``int(-0.5)`` is
    ``0``, and 0 is a claim here — "the newest run failed" — not an absence.

    Validity is again decided by what the value has to survive downstream, and a
    count has two such steps rather than one. It is divided, in ``failure_rate``:
    stdlib ``json`` parses a 400-digit literal into an exact ``int``, which
    survives every type check here and then raises ``OverflowError`` there. And it
    is PUBLISHED, as a state attribute: Home Assistant's JSON encoder carries
    integers up to ``2**64 - 1`` and refuses the next one, which fails later still
    — in the recorder and on the websocket, after the state has already been set.

    Both bounds come from the consumers rather than from a number someone picked,
    which is the only reason either can be defended. Neither is reachable for a
    window the app caps at 50 runs; they are here because every earlier version
    of this guard predicted which values would survive a later step, and each
    prediction missed a family.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        if not math.isfinite(float(raw)) or raw < 0:
            return None
    except OverflowError:
        return None
    value = int(raw)
    return value if value <= _MAX_JSON_INT else None


# UTF-16 surrogates: JSON's ``\uXXXX`` escapes can carry them, and Python keeps
# each one as its own code point instead of pairing them.
_SURROGATES: Final = re.compile("[\ud800-\udfff]")


def _valid_unicode(text: str) -> str:
    """Return ``text`` with surrogate pairs joined and lone surrogates replaced.

    A string holding a surrogate cannot be encoded as UTF-8; once one reaches
    the state machine, every state dump and ``/api/states`` call fails. A pair
    becomes the character it encodes; a lone half becomes U+FFFD.
    """
    if _SURROGATES.search(text) is None:
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _valid_json(value: Any) -> Any:
    """Return decoded JSON with every string in it (keys too) made valid Unicode."""
    if isinstance(value, str):
        return _valid_unicode(value)
    if isinstance(value, list):
        return [_valid_json(item) for item in value]
    if isinstance(value, dict):
        return {_valid_json(key): _valid_json(item) for key, item in value.items()}
    return value


def _parse_prompt_result(data: dict[str, Any], engine: Engine) -> PromptResult:
    """Build a ``PromptResult`` from a 200 body or a stream's ``done`` object.

    A read is still answered 200 (or ``done``) when the engine's sign-in has
    expired — the app cannot retry it into success, so it reports the
    outcome rather than failing the transport. ``reason`` carries that outcome
    the same way ``chat_health.last_reason`` does; this is the one place a
    read is checked for it, so every caller gets the same typed error instead
    of the app's own apology text. ``engine`` is the caller's own, so the
    raised error already names its own sign-in fix.
    """
    data = _valid_json(data)
    if data.get(RESP_REASON) == REASON_AUTH_EXPIRED:
        raise ClaudeAuthExpiredError(
            f"run ended reason={REASON_AUTH_EXPIRED}",
            credential=data.get(ERROR_CREDENTIAL),
            translation_placeholders=engine.placeholders,
        )
    proposal_raw = data.get(RESP_PROPOSAL)
    proposal: Proposal | None = None
    if isinstance(proposal_raw, dict):
        # A summary is a phrase the replies put inside a sentence ("Done: …",
        # "… Shall I go ahead?"), so a full stop of its own would be doubled.
        proposal = Proposal(
            summary=str(proposal_raw.get(PROPOSAL_SUMMARY, "")).strip().rstrip("."),
            intents=list(proposal_raw.get(PROPOSAL_INTENTS, []) or []),
        )
    automation_raw = data.get(RESP_AUTOMATION)
    automation = automation_raw if isinstance(automation_raw, dict) else None
    return PromptResult(
        text=str(data.get(RESP_TEXT, "")),
        proposal=proposal,
        tools_used=list(data.get(RESP_TOOLS_USED, []) or []),
        truncated=bool(data.get(RESP_TRUNCATED, False)),
        automation=automation,
        memory_change=parse_memory_change(data.get(RESP_MEMORY_CHANGE)),
        actions=parse_actions(data.get(RESP_ACTIONS)),
        degraded=data.get(RESP_DEGRADED) is True,
    )


async def _iter_ndjson(
    stream: AsyncIterable[bytes], engine: Engine
) -> AsyncIterator[StreamDelta | PromptResult]:
    """Yield deltas then the final result from an NDJSON stream (contract §2).

    A delta may end in the first half of a surrogate pair whose second half
    opens the next delta; that half is held back and joined to the next one, so
    every yielded text is valid Unicode on its own and so is their join.
    """
    held = ""
    async for raw in stream:
        line = raw.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as err:
            raise ClaudeConnectionError("Malformed stream from the app") from err
        kind = event.get(STREAM_KIND)
        if kind == STREAM_KIND_DELTA:
            text = held + str(event.get(RESP_TEXT, ""))
            held = ""
            if text and "\ud800" <= text[-1] <= "\udbff":
                text, held = text[:-1], text[-1]
            yield StreamDelta(_valid_unicode(text))
        elif kind == STREAM_KIND_DONE:
            if held:
                yield StreamDelta(_valid_unicode(held))
            yield _parse_prompt_result(event, engine)
            return
        elif kind == STREAM_KIND_ERROR:
            event = _valid_json(event)
            raise _coded_error(event, engine=engine) or ClaudeConnectionError(
                str(event.get(STREAM_ERROR, "stream error"))
            )
    raise ClaudeConnectionError("Stream ended without a final result")


# The app's error ``code`` → the error that carries its meaning for callers,
# and the translation a user reads. The error class keeps today's behaviour per
# kind (a quiet coordinator error, a retry); the key says what to do about it.
_ERROR_CODES: Final[Mapping[str, tuple[type[ClaudeError], str]]] = {
    "unauthorized": (ClaudeAuthError, "auth_error"),
    "forbidden": (ClaudeAuthError, "auth_error"),
    "invalid_json": (ClaudeRequestError, "request_rejected"),
    "invalid_body": (ClaudeRequestError, "request_rejected"),
    "invalid_intents": (ClaudeRequestError, "request_rejected"),
    "unknown_field": (ClaudeRequestError, "request_field_rejected"),
    "invalid_field": (ClaudeRequestError, "request_field_rejected"),
    "mode_mismatch": (ClaudeRequestError, "request_field_rejected"),
    "web_disabled": (ClaudeWebDisabledError, "web_disabled"),
    "web_unsupported": (ClaudeWebUnsupportedError, "web_unsupported"),
    "prompt_too_large": (ClaudePromptTooLargeError, "prompt_too_large"),
    "body_too_large": (ClaudeRequestError, "request_too_large"),
    "confirmation_required": (ClaudeRequestError, "confirmation_required"),
    "rate_limited": (ClaudeRateLimitError, "rate_limited"),
    "busy": (ClaudeRateLimitError, "rate_limited"),
    "auth_expired": (ClaudeAuthExpiredError, "auth_expired"),
    "write_unavailable": (ClaudeError, "write_unavailable"),
    "timeout": (ClaudeConnectionError, "addon_timeout"),
    "internal": (ClaudeError, "unknown"),
    "usage_unavailable": (ClaudeRateLimitError, "unknown"),
    "limits_unavailable": (ClaudeRateLimitError, "unknown"),
    "not_found": (ClaudeNotFoundError, "unknown"),
}
# ``action_failed`` is not in the table: it carries the outcomes, so
# :func:`_coded_error` builds its error itself.

# What a translation needs from the answer: key → (answer field, placeholder).
_ERROR_PLACEHOLDERS: Final[Mapping[str, tuple[str, str]]] = {
    "request_field_rejected": (ERROR_FIELD, "field"),
    "prompt_too_large": (ERROR_LIMIT_BYTES, "max_bytes"),
    "request_too_large": (ERROR_LIMIT_BYTES, "max_bytes"),
}


async def _raise_for_answer(resp: ClientResponse, engine: Engine) -> NoReturn:
    """Raise the error an app's failed HTTP answer describes."""
    try:
        body = await resp.json(content_type=None)
    except ClientError, ValueError:
        body = None
    raise _coded_error(body, resp.status, engine=engine) or _status_error(resp.status)


def _coded_error(
    body: Any, status: int | None = None, *, engine: Engine
) -> ClaudeError | None:
    """Return the error a coded answer names, or ``None`` if it names none usable.

    ``None`` covers an app that predates codes, a code this version does not
    know, and a code without the value its message needs; the caller then falls
    back to what it knew before codes existed. ``engine`` is the caller's own,
    named by ``auth_expired``'s placeholders (the only code that needs it).
    """
    if not isinstance(body, dict):
        return None
    code = body.get(ERROR_CODE)
    if code == ERROR_CODE_ACTION_FAILED:
        return ClaudeActionFailedError(
            f"{status or 'stream'} {code}",
            parse_actions(body.get(RESP_ACTIONS)) or [],
        )
    if code not in _ERROR_CODES:
        return None
    error, key = _ERROR_CODES[body[ERROR_CODE]]
    if error is ClaudeAuthExpiredError:
        return ClaudeAuthExpiredError(
            f"{status or 'stream'} {code}",
            credential=body.get(ERROR_CREDENTIAL),
            translation_placeholders=engine.placeholders,
        )
    placeholders: dict[str, str] | None = None
    if key in _ERROR_PLACEHOLDERS:
        field, name = _ERROR_PLACEHOLDERS[key]
        value = body.get(field)
        if field == ERROR_LIMIT_BYTES:
            value = _positive_int(value)
        if not isinstance(value, (str, int)) or value == "":
            return None
        placeholders = {name: str(value)}
    return error(
        f"{status or 'stream'} {code}",
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _status_error(status: int) -> ClaudeError:
    """Return the error an HTTP status means (contract §2), without a code."""
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return ClaudeAuthError()
    if status in (HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE):
        return ClaudeRateLimitError()
    if status == HTTPStatus.NOT_FOUND:
        return ClaudeNotFoundError()
    if status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE:
        # Too large, but without a code the answer does not say which limit.
        return ClaudeRequestError(
            f"HTTP {status}", translation_key="request_too_large_unsized"
        )
    if status == HTTPStatus.BAD_REQUEST:
        return ClaudeRequestError()
    if status == HTTPStatus.GATEWAY_TIMEOUT:
        return ClaudeConnectionError(f"HTTP {status}", translation_key="addon_timeout")
    if status == HTTPStatus.BAD_GATEWAY:
        # What a proxy answers while the app is down or restarting.
        return ClaudeConnectionError(f"HTTP {status}")
    return ClaudeError()

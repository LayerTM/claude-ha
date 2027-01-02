"""Constants for the Claude for Home Assistant integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "claude_ha"
LOGGER: Final = logging.getLogger(__package__)

# Minor version of the config entry. 2: the entry stores CONF_ENGINE.
CONFIG_ENTRY_MINOR_VERSION: Final = 2

# Config-entry data keys.
CONF_ADDON_SLUG: Final = "addon_slug"
# The engine the entry's app runs; a key of ``engines.ENGINES``.
CONF_ENGINE: Final = "engine"
CONF_HOST: Final = "host"
CONF_PORT: Final = "port"
CONF_TOKEN: Final = "token"
CONF_USE_ADDON: Final = "use_addon"
CONF_VOICE_PIPELINE_ID: Final = "voice_pipeline_id"

# Options (additive; not part of the config-entry data schema).
CONF_CRITICAL_ENTITIES: Final = "critical_entities"
CONF_AUTO_EXECUTE: Final = "auto_execute"
# Camera vision (app >= 1.17.0): opt-in, off by default because a snapshot is
# more sensitive than state. Only ever an Assist-exposed camera is sent.
CONF_CAMERA_VISION: Final = "camera_vision"
# Memory between conversations: on by default, because nothing is stored without
# the user's own ask and yes (see memory.py); off sends no facts and offers none.
CONF_MEMORY: Final = "memory"
# Web answers: off by default. On, a second Assist agent answers from the web
# alone (no home data, no actions); the house agent never asks the web.
CONF_WEB: Final = "web_answers"

# Default prompt-server port (contract §4; bound 0.0.0.0, not published to host).
DEFAULT_PORT: Final = 8126

# The app option that holds the shared bearer token in the discovery-less
# fallback path (contract §1).
ADDON_OPTION_API_TOKEN: Final = "api_token"

# --- App HTTP contract -----------------------------------------------------
API_PROMPT: Final = "/api/prompt"
API_STATUS: Final = "/api/status"
API_USAGE: Final = "/api/usage"
API_ACCOUNT_LIMITS: Final = "/api/account_limits"

HEADER_CALLER: Final = "X-Claude-Caller"

# Request modes for POST /api/prompt.
MODE_READ: Final = "read"
MODE_WRITE: Final = "write"
MODES: Final = (MODE_READ, MODE_WRITE)

# Contract §2: `mode:"write"` MUST carry the user-confirmed proposal intents
# (echoed verbatim from a prior read-mode proposal), at most this many, and they
# are forbidden for `mode:"read"`.
MAX_WRITE_INTENTS: Final = 5

# Write confirmation levels (contract, app >= 1.8.0). "auto" is refused by the
# app's coarse domain backstop for inherently critical domains.
CONFIRMATION_AUTO: Final = "auto"
CONFIRMATION_CONFIRMED: Final = "confirmed"

# Per-intent risk hint carried on a proposal (untrusted model output; a hint,
# never the sole gate). Absent => treat as sensitive.
INTENT_RISK: Final = "risk"
RISK_LOW: Final = "low"
RISK_SENSITIVE: Final = "sensitive"

# Error answer keys of the prompt server (core API 3): a stable ``code``, the
# request ``field`` at fault and the exceeded ``limit_bytes``, when they apply.
ERROR_CODE: Final = "code"
ERROR_FIELD: Final = "field"
# Which credential an auth-expired answer says was refused: "durable" is the
# one set in the app's options; anything else (or absent) is the sign-in.
ERROR_CREDENTIAL: Final = "credential"
CREDENTIAL_DURABLE: Final = "durable"


def refused_key(key: str, credential: object) -> str:
    """Return the translation key to show for ``key`` given the refused credential.

    The one place that turns the app's ``credential`` into text: the option-set
    credential gets the ``<key>_durable`` variant, anything else (absent, the
    sign-in, a value this version does not know) keeps ``key``.
    """
    return f"{key}_durable" if credential == CREDENTIAL_DURABLE else key


ERROR_LIMIT_BYTES: Final = "limit_bytes"

# POST /api/prompt 200-response keys.
RESP_TEXT: Final = "text"
RESP_PROPOSAL: Final = "proposal"
RESP_TOOLS_USED: Final = "tools_used"
RESP_TRUNCATED: Final = "truncated"
RESP_DEGRADED: Final = "degraded"
PROPOSAL_SUMMARY: Final = "summary"
PROPOSAL_INTENTS: Final = "intents"
# Optional model-drafted automation config (app >= 1.34.0): a full HA automation
# dict (alias/triggers/conditions/actions/mode) on a read where the user asked to
# create one. OMITTED when there's no draft (absent-not-null), so key on presence.
# The integration only DISPLAYS the draft; committing it (after a confirmation) is a
# later capability that re-validates and writes it in-process — the app never
# writes it.
RESP_AUTOMATION: Final = "automation"
# Optional {remember: [text], forget: [id]} when this turn requests to
# remember or forget something; a suggestion the user still confirms.
RESP_MEMORY_CHANGE: Final = "memory_change"
# Optional per-action outcomes of a write (core >= 0.10.0): [{intent, target, ok,
# error?}], one per intent x target, Home Assistant's own answer to each. Also
# carried by the 502 ``action_failed`` answer. Absent on an older core, whose
# 200 then means "accepted", not "every action succeeded".
RESP_ACTIONS: Final = "actions"
ACTION_INTENT: Final = "intent"
ACTION_TARGET: Final = "target"
ACTION_OK: Final = "ok"
ACTION_ERROR: Final = "error"
ERROR_CODE_ACTION_FAILED: Final = "action_failed"
# Optional reason token on a degraded read's 200 body (or its streaming `done`
# line): the same token ``chat_health.last_reason`` uses. A sign-in the engine
# no longer accepts is "auth-expired" — never retried (one engine call, not
# two). Absent on an app that predates it.
RESP_REASON: Final = "reason"
REASON_AUTH_EXPIRED: Final = "auth-expired"

# POST /api/prompt request keys every app accepts (besides "prompt"/"mode").
REQUEST_CONVERSATION_ID: Final = "conversation_id"
REQUEST_INTENTS: Final = "intents"
REQUEST_CONFIRMATION: Final = "confirmation"

# Streaming read (app >= 1.17.0): opt-in via this request field; the app
# answers application/x-ndjson (one JSON object per line) or, when it can't
# stream, a normal JSON body — the client branches on the response Content-Type.
REQUEST_STREAM: Final = "stream"
CONTENT_TYPE_NDJSON: Final = "application/x-ndjson"
STREAM_KIND: Final = "type"
STREAM_KIND_DELTA: Final = "delta"
STREAM_KIND_DONE: Final = "done"
STREAM_KIND_ERROR: Final = "error"
STREAM_ERROR: Final = "error"

# Optional camera snapshot for a read (app >= 1.17.0): a camera entity_id the
# app fetches, downscales and lets Claude see. Only ever an Assist-exposed
# camera; the integration passes the entity_id, never a path.
REQUEST_IMAGE_ENTITY: Final = "image_entity"
# The cameras the model may look at, [{entity_id, name, area?}], on reads only and
# never together with image_entity. Listed only, like memory: an app that takes it
# says so in STATUS_REQUEST_FIELDS. The bounds are the contract's.
REQUEST_CAMERAS: Final = "cameras"
MAX_CAMERAS: Final = 32
MAX_CAMERA_LABEL_CHARS: Final = 80
# Name of the area a read was spoken from (listed only, reads only; never with
# web). One line, at most this many characters, or the app refuses the request.
REQUEST_AREA: Final = "area"
MAX_AREA_CHARS: Final = 80
# Optional HA conversation language (e.g. "uk"/"en"/"pl") so the app can localize
# its server-authored messages (the degraded-read apology, the budget notice). Purely
# additive: an app that doesn't read it — or a missing value — falls back to English.
REQUEST_LANGUAGE: Final = "language"
# Optional surface hint (app >= 1.28.0): "voice" when the turn will be spoken aloud
# by text-to-speech, else "text". On "voice" the app tells the model to keep the
# answer to one short, plain, speakable sentence. Unlike the older additive fields, a
# pre-1.28.0 app validates request keys against an allowlist and 400s on an unknown
# one, so the client only sends this when the app is new enough (see below).
REQUEST_SURFACE: Final = "surface"
SURFACE_VOICE: Final = "voice"
SURFACE_TEXT: Final = "text"
# First app version that accepts REQUEST_SURFACE. Used only for an app that
# does not report STATUS_REQUEST_FIELDS (see below); request fields added from now
# on are gated by that list alone and get no version here.
ADDON_MIN_SURFACE_VERSION: Final = "1.28.0"
# Optional current config of the automation the user asked to modify (app >=
# 1.36.0). When present, the app tells the model to edit THIS config per the
# request and return the full updated automation in the `automation` response field.
# Send-gated on the version below, like REQUEST_SURFACE.
REQUEST_EDIT_AUTOMATION: Final = "edit_automation"
ADDON_MIN_EDIT_VERSION: Final = "1.36.0"
# Optional remembered facts, [{id, text}], on reads only. Gated by
# STATUS_REQUEST_FIELDS alone: no app that predates the list accepts it.
REQUEST_MEMORY: Final = "memory"
# Web answer (listed only, like memory): an answer-only read that sees no home
# data and acts on nothing. Sent alone: never with memory, history, an image or
# an automation to edit.
REQUEST_WEB: Final = "web"
# The longest fact, in characters, after whitespace is collapsed, and the most
# facts one chat turn may ask to remember / forget (the contract's bounds).
MAX_FACT_CHARS: Final = 200
# The id shape the app accepts for a fact; it refuses the whole read otherwise.
MEMORY_ID_PATTERN: Final = r"[A-Za-z0-9_-]{1,32}"
MAX_REMEMBER_PER_TURN: Final = 3
MAX_FORGET_PER_TURN: Final = 20

# GET /api/status 200-response keys.
STATUS_READY: Final = "ready"
STATUS_VERSION: Final = "version"
STATUS_CLAUDE_VERSION: Final = "claude_version"
# The engine the app runs (a key of ``engines.ENGINES``) and that engine's CLI
# version. Absent on apps that predate them, which all run Claude.
STATUS_ENGINE: Final = "engine"
STATUS_ENGINE_VERSION: Final = "engine_version"
# Every request field POST /api/prompt accepts, from the same allowlist the app
# validates against. An empty list means none. Absent on apps that predate it:
# for those the ADDON_MIN_*_VERSION rules above say what is accepted.
STATUS_REQUEST_FIELDS: Final = "request_fields"
STATUS_MODEL: Final = "model"
STATUS_HA_MCP: Final = "ha_mcp"
# Whether the LAST chat read actually reached the HA MCP server (app >= 1.14.0;
# null until the first read). Distinct from ha_mcp, which only says a config exists.
STATUS_HA_MCP_CONNECTED: Final = "ha_mcp_connected"
# Whether Home Assistant accepts the app's token on its MCP endpoint: "ok",
# "unauthorized" (401/403: unknown/revoked token, or a non-admin token while the MCP
# Server requires an administrator), "unreachable" (no answer ABOUT the token; not a
# token problem) or null (no token / nothing answered yet). Absent on older apps.
STATUS_HA_MCP_AUTH: Final = "ha_mcp_auth"
MCP_AUTH_UNAUTHORIZED: Final = "unauthorized"
# Rolling chat-reliability summary (app >= 1.20.0): {recent, degraded, recovered,
# last_reason}. last_reason is a reason TOKEN from the runner's enum, never prompt
# content. Absent on older apps (the chat-health sensor is then unavailable).
# App >= 1.49.0 stamps each entry and adds {last_failure_ts, window_from_ts,
# window_to_ts} in epoch MILLISECONDS, where null means UNKNOWN (history written by
# an older app is kept, unstamped) — never "now" and never 0. The same version
# adds consecutive_ok: successful runs recorded AFTER the last failure, counted by
# entry order rather than by clock, so it is a plain number even on unstamped
# history — never null, and simply absent on an older app. consecutive_failed is
# its mirror (failures since the last success); the two are never both non-zero,
# because the newest run is either a success or it isn't.
STATUS_CHAT_HEALTH: Final = "chat_health"
# The app's whole-request prompt budget in ms (app >= 1.21.0). The client keeps
# its wall-clock just above this so the app's graceful timeout answer always lands.
STATUS_PROMPT_TIMEOUT_MS: Final = "prompt_timeout_ms"
# The largest prompt POST /api/prompt accepts, in UTF-8 bytes, from the constant the
# app checks against. Absent on apps that predate it: no local check then.
STATUS_PROMPT_MAX_BYTES: Final = "prompt_max_bytes"
# Daily spend cap (app >= 1.21.0): {limit, spent} in USD; limit 0 means unlimited.
STATUS_BUDGET: Final = "budget"
# Active proactive-alert set (app >= 1.39.0): {active, critical, items} where each
# item is {key, critical, line}, or null when proactive_alerts has never run. Absent
# on older apps (the alerts binary sensor is then unavailable). items/line carry
# the user's OWN home entity names and readings — home data, not chat content.
STATUS_ALERTS: Final = "alerts"
# The engine's sign-in state: {state: "ok"|"expired"|"unknown", since}. Computed
# by the app without a model call and persisted across its restarts; "since" is
# ISO-8601 or null. Absent on an app that predates it -> treat as unknown (no
# repair raised from it).
STATUS_AUTH: Final = "auth"
AUTH_STATE: Final = "state"
AUTH_SINCE: Final = "since"
AUTH_STATE_OK: Final = "ok"
AUTH_STATE_EXPIRED: Final = "expired"
AUTH_STATE_UNKNOWN: Final = "unknown"

# GET /api/account_limits 200-response keys (account-wide rate-limit utilisation).
# These figures are the ACCOUNT's, across every machine and session signed in to it
# — not this app's own use, which is what /api/usage reports.
LIMITS_MODE: Final = "mode"
LIMITS_FETCHED_AT: Final = "fetched_at"
LIMITS_LIST: Final = "limits"
# An app authenticated with an API key answers mode "api_key" and an EMPTY list:
# such an account has no rate-limit buckets upstream. That is a fact about the
# account, not a failure, so the integration creates no limit entities for it.
LIMITS_MODE_API_KEY: Final = "api_key"
# Per-limit keys. percent is 0-100; severity is a free token (normal, warning, …);
# resets_at is ISO-8601; model is the scoped model's display name, or null.
LIMIT_KIND: Final = "kind"
LIMIT_PERCENT: Final = "percent"
LIMIT_SEVERITY: Final = "severity"
LIMIT_RESETS_AT: Final = "resets_at"
LIMIT_MODEL: Final = "model"
# The kinds the contract names today. The list is NOT closed — new kinds and new
# scoped models appear upstream, so anything else is still shown, named by itself.
# A limit kind absent from successful reads loses its sensor only after BOTH this
# many consecutive reads and this much time, so one glitch or one quick poll
# never removes it.
LIMIT_ABSENT_READS: Final = 3
LIMIT_ABSENT_GRACE: Final = timedelta(minutes=60)
LIMIT_KIND_SESSION: Final = "session"
LIMIT_KIND_WEEKLY_ALL: Final = "weekly_all"
LIMIT_KIND_WEEKLY_SCOPED: Final = "weekly_scoped"

# --- Chat-health thresholds -------------------------------------------------
# The app trims its chat-health window by COUNT (cap 50), never by age, and
# says so deliberately: it reports what happened and when, and leaves "what counts
# as healthy" to the consumer — these two constants are that judgement.
#
# Share of the window that must have failed (after a retry) before the sensor reads
# degraded — read as "one chat in ten or more is still failing"; the comparison is
# `>=`, so exactly one in ten raises it. The old rule —
# any failure at all — pinned the sensor to degraded until 50 further chats pushed
# the blip out, which on a quiet install is days.
#
# The rate is the NECESSARY condition; recovery and staleness below can only ever
# clear a warning, never raise one. That asymmetry is the design — frequency says a
# problem is real, recency only says it is current — but it puts the whole weight
# of raising the alarm on this one number, so it is calibrated for sensitivity
# rather than for patience: an old isolated failure is now caught by the two
# rescues, and no longer needs a lenient threshold to stay quiet. At 0.2 a steady
# one-in-six failure rate read "ok" forever, and a total outage needed ten
# consecutive failures to show up in a full 50-chat window; at 0.1 those become
# degraded and five.
#
CHAT_HEALTH_DEGRADED_RATE: Final = 0.1
# Failures in a row that mean an outage rather than a coincidence, whatever the
# rate says (app >= 1.49.0). This is the ONE signal that raises the state
# early: a rate over a count-trimmed window cannot see a fresh outage until it has
# diluted the window, which in a full 50-chat window is five failures deep.
#
# Three is a judgement, and what follows is the measurement it rests on rather
# than the intuition it used to. The only regime where this clause decides
# anything is BELOW the rate threshold — above it the rate has already fired and
# the run merely gets there sooner. So the false-alarm question is: how often does
# a merely-flaky install produce a trailing run of three by chance?
#
# Simulated, 200k windows of 50 at each rate. The last two rows rest on a few
# dozen events in 200k trials, so read them as orders of magnitude, not as
# figures — only the top row is precise at this sample size:
#
#   fail rate   P(trailing run >= 2)   P(trailing run >= 3)
#   0.50                    ~24.9%                 ~12.5%    <- rate already fires
#   0.10                     ~1%                    ~0.1%    <- at the threshold
#   0.05                     ~0.2%                  ~0.02%   <- run is the only signal
#   0.02                     ~0.04%                 <0.01%
#
# Two would also be defensible; it costs roughly an order of magnitude more false
# alarms in that regime. One is not: a single isolated failure is the complaint
# this whole rule exists to stop shouting about.
#
# The earlier justification here claimed an install failing every second chat
# "almost never" produces three in a row. That is false for a random process —
# 12.49% above — and true only of a DETERMINISTIC alternating pattern, whose
# trailing run is 1 at every period and phase. The conclusion survived; the reason
# given for it did not.
CHAT_HEALTH_OUTAGE_RUN: Final = 3
# How old the last recorded failure must be before it stops counting against health,
# whatever the rate. Needs `last_failure_ts` (app >= 1.49.0); an unstamped window
# falls back to the rate alone, so a MISSING stamp can never clear a warning by
# itself.
CHAT_HEALTH_STALE_FAILURE_S: Final = 6 * 60 * 60

# --- Timings ----------------------------------------------------------------
# How long the integration waits for a single Claude answer (a full agentic run
# in the app can take a while). Must stay ABOVE the app's whole-request
# budget (`CLAUDE_PROMPT_TIMEOUT_MS`, default 120s — retry runs on the remaining
# budget, not a fresh one, so the ceiling is 120s not 2x) so the app's graceful
# terminal `done` on a timed-out read always arrives before we abort; otherwise the
# user gets a hard timeout instead of the friendly degraded message (app >=1.18.0).
# If the app timeout is raised, raise this to match (budget + ~15s headroom).
# Floor value; the client tracks the app's reported `prompt_timeout_ms` and uses
# max(REQUEST_TIMEOUT, that + TIMEOUT_MARGIN) so its graceful answer always lands.
REQUEST_TIMEOUT: Final = 135
# Headroom (seconds) the client keeps above the app's prompt budget.
TIMEOUT_MARGIN: Final = 15
# Shorter timeout for the lightweight status poll.
STATUS_TIMEOUT: Final = 15
# Coordinator poll interval for the status sensor.
SCAN_INTERVAL: Final = 60
# Consecutive status polls that must agree the app can't reach the HA MCP
# before we raise ISSUE_MCP_UNREACHABLE. The app's ha_mcp_connected can read
# false for a single poll on a transient (e.g. a state-free chat turn just after a
# restart) even though MCP works; debouncing across polls stops that flap from
# flashing a scary repair. At SCAN_INTERVAL each extra count is ~1 min of delay
# for a genuine outage, so keep this small. Only the connected-signal path is
# debounced — a genuinely-unloaded mcp_server (a hard local fact) still fires now.
MCP_UNREACHABLE_DEBOUNCE_POLLS: Final = 2
# How long the app may stay unreachable before it counts as an outage rather
# than a restart. An update or a restart takes seconds, but the app is allowed
# up to 5 minutes to stop (its `timeout` in config.yaml), so the window covers a
# slow stop plus the start that follows it.
ADDON_OUTAGE_GRACE: Final = timedelta(minutes=10)
# Seconds between polls while a restart is in progress, so the entities come
# back within seconds of the app answering rather than a full SCAN_INTERVAL.
ADDON_RESTART_RETRY: Final = 10
# The usage report is cached by the app and heavy to build, so poll it slowly
# (contract §3a: no more than ~every 5 minutes).
USAGE_SCAN_INTERVAL: Final = 300

# --- Services ---------------------------------------------------------------
SERVICE_ASK: Final = "ask"
SERVICE_SETUP_VOICE: Final = "setup_voice"
SERVICE_REMEMBER: Final = "remember"
SERVICE_FORGET: Final = "forget"
SERVICE_LIST_MEMORY: Final = "list_memory"
ATTR_CONFIG_ENTRY: Final = "config_entry"
ATTR_PROMPT: Final = "prompt"
ATTR_MODE: Final = "mode"
ATTR_INTENTS: Final = "intents"
ATTR_NOTIFY: Final = "notify"
ATTR_WEB: Final = "web"
ATTR_LANGUAGE: Final = "language"
ATTR_STT_MODEL: Final = "stt_model"
ATTR_TTS_VOICE: Final = "tts_voice"
ATTR_PIPELINE_NAME: Final = "pipeline_name"
ATTR_TEXT: Final = "text"
ATTR_HOUSEHOLD: Final = "household"
ATTR_FACT_IDS: Final = "fact_ids"
ATTR_ALL: Final = "all"

# Event fired after a confirmed write executes (for automations/logbook).
EVENT_ACTION_EXECUTED: Final = f"{DOMAIN}_action_executed"

# --- Repair issues ----------------------------------------------------------
ISSUE_ADDON_NOT_RUNNING: Final = "addon_not_running"
ISSUE_ADDON_NOT_INSTALLED: Final = "addon_not_installed"
# The app reports a different engine than the entry was created for.
ISSUE_ENGINE_MISMATCH: Final = "engine_mismatch"
# The app's usage history was reset (its cache lost or unreadable); raised
# once per distinct ``history_since`` so a later reset re-notifies.
ISSUE_USAGE_HISTORY_RESET: Final = "usage_history_reset"
# A web answer was refused because the app's web option is off.
ISSUE_WEB_DISABLED: Final = "web_disabled"
# Health-check issues: the chat can reach the app but can't see/act on the home.
ISSUE_NOT_LOGGED_IN: Final = "not_logged_in"
ISSUE_NO_HA_TOKEN: Final = "no_ha_token"
ISSUE_MCP_UNREACHABLE: Final = "mcp_unreachable"
# Home Assistant answered the app's token with 401/403 on the MCP endpoint.
ISSUE_MCP_UNAUTHORIZED: Final = "mcp_unauthorized"
ISSUE_NO_EXPOSED_ENTITIES: Final = "no_exposed_entities"
# Camera vision is on but no camera is exposed to Assist, so the feature is inert
# (HA hides cameras from Assist by default as security devices). Independent advisory.
ISSUE_CAMERA_VISION_NO_CAMERAS: Final = "camera_vision_no_cameras"
# The engine's sign-in to its model provider has expired (distinct from
# ISSUE_NOT_LOGGED_IN, which is the app's OWN bearer token to this
# integration). Raised the moment a run reports it, or from the status poll;
# cleared once the app reports the sign-in state ok again. Independent
# advisory, like the camera one above.
ISSUE_SIGNIN_EXPIRED: Final = "signin_expired"
# Health issues cleared together on unload.
HEALTH_ISSUES: Final = (
    ISSUE_NOT_LOGGED_IN,
    ISSUE_NO_HA_TOKEN,
    ISSUE_MCP_UNREACHABLE,
    ISSUE_MCP_UNAUTHORIZED,
    ISSUE_NO_EXPOSED_ENTITIES,
    ISSUE_CAMERA_VISION_NO_CAMERAS,
    ISSUE_SIGNIN_EXPIRED,
)

# The Model Context Protocol Server integration Claude reads the home through.
MCP_SERVER_DOMAIN: Final = "mcp_server"
# The Assist assistant key entity exposure is scoped to.
ASSIST_ASSISTANT: Final = "conversation"
# Tiny read used to populate ha_mcp_connected on an explicit health probe.
HEALTH_PROBE_PROMPT: Final = "ping"

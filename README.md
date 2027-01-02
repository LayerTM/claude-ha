<div align="center">

<img src="custom_components/claude_ha/brand/icon@2x.png" alt="AI Agent" width="160">

# Claude for Home Assistant

**Chat with Claude from Home Assistant Assist, and call it from your automations** —
powered by the companion Claude Code app (a Home Assistant app, formerly called an add-on)
running on your own hardware.
Requires **Home Assistant OS or Supervised**. Home Assistant lists the
integration as **AI Agent**.

<!-- release & platform -->
[![release](https://img.shields.io/github/v/release/LayerTM/claude-ha?sort=semver&display_name=tag&color=41BDF5)](https://github.com/LayerTM/claude-ha/releases)
[![release date](https://img.shields.io/github/release-date/LayerTM/claude-ha?color=41BDF5)](https://github.com/LayerTM/claude-ha/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/default)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.7%2B-41BDF5?logo=home-assistant&logoColor=white)](https://www.home-assistant.io/)
[![Python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<!-- quality & tooling -->
[![quality scale: platinum](https://img.shields.io/badge/quality%20scale-platinum-8A2BE2)](custom_components/claude_ha/quality_scale.yaml)
[![coverage: 100%](https://img.shields.io/badge/coverage-100%25-brightgreen)](.github/workflows/tests.yml)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](.pre-commit-config.yaml)

<!-- CI status (one per workflow) -->
[![hassfest](https://github.com/LayerTM/claude-ha/actions/workflows/hassfest.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/hassfest.yml)
[![hacs](https://github.com/LayerTM/claude-ha/actions/workflows/hacs.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/hacs.yml)
[![lint](https://github.com/LayerTM/claude-ha/actions/workflows/lint.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/lint.yml)
[![tests](https://github.com/LayerTM/claude-ha/actions/workflows/tests.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/tests.yml)
[![secret-scan](https://github.com/LayerTM/claude-ha/actions/workflows/secret-scan.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/secret-scan.yml)
[![hygiene](https://github.com/LayerTM/claude-ha/actions/workflows/hygiene.yml/badge.svg)](https://github.com/LayerTM/claude-ha/actions/workflows/hygiene.yml)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/layertme)

</div>

---

`claude_ha` exposes Claude to Home Assistant itself. It talks to Claude through
the [Claude Code app](https://github.com/LayerTM/ClaudeInHA) over Home
Assistant's internal network — the app holds the login and runs Claude, while
this integration is a thin, secure client. **Nothing here calls the Anthropic
cloud directly.**

| | |
|---|---|
| 💬 **Conversation agent** | Talk to Claude from HA Assist — replies stream in live, it acts on benign requests immediately and confirms important ones (judged per action). |
| 🧠 **Memory between conversations** | Ask it to remember a fact ("my room is the office") and it keeps it for later conversations — saved only after your yes. |
| 🌐 **Web answers** | Optionally, a separate "(web)" Assist agent answers from the web alone — no view of your home, no actions. Off by default. |
| 👁️ **Camera vision** | Optionally, a visual question ("who's at the door?") lets Claude look at an Assist-exposed camera. Off by default. |
| 🗨️ **Dashboard chat card** | A bundled Lovelace card to chat with Claude and Apply/Dismiss its suggestions. |
| ⚙️ **`claude_ha.ask` action** | Send a prompt to Claude from automations, optionally confirming changes via a phone notification. |
| 📟 **Sensors** | App readiness, active model, and Claude token usage + prompt-API cost. |
| 🩺 **Health checks** | Detects the "chat can't see your home" gaps and raises a repair with the exact fix. |
| 🎙️ **Local voice one-click** | `claude_ha.setup_voice` installs Whisper + Piper and builds an Assist pipeline for your language. |
| 🔒 **Secure by design** | Read-only by default, bearer-token auth, scoped writes, no cloud calls. |
| 🚀 **Zero-touch setup** | Discovered, installed and started for you via the Supervisor. |

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Security model](#security-model)
- [How data is updated](#how-data-is-updated)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [Removal](#removal)
- [Development](#development)
- [License](#license)

## How it works

```text
HA Assist ─┐
           ├─► claude_ha (this integration) ──HTTP + bearer──► Claude Code app ──► Claude
Automation ┘        conversation entity                        (own agentic loop,
                    claude_ha.ask action                         scoped HA access)
```

The integration and the app are separate projects that connect through a
small, versioned HTTP contract (a bearer-authenticated prompt server on the
app's internal port). The connection details — host, port and a shared token —
are handed to the integration automatically through Supervisor discovery, so
there is nothing to type in.

## Requirements

- Home Assistant OS or Supervised (the integration manages a Supervisor app).
- One companion app for the AI agent you want to talk to — Home Assistant
  doesn't ship either. Add the repository URL of the one you want once, then
  install the app from the App store:
  - [Claude Code](https://github.com/LayerTM/ClaudeInHA) —
    `https://github.com/LayerTM/ClaudeInHA`
  - [Codex](https://github.com/LayerTM/CodexInHA) —
    `https://github.com/LayerTM/CodexInHA`

  To add a repository by hand: **Settings → Apps → Install app**, then **⋮**
  (top right) → **Repositories**, paste the URL and select **Add**. Open the
  app in the App store, select **Install**, then **Start**. To keep it one click
  away, turn on **Show in sidebar** on the app's **Info** tab; **Open Web UI**
  is there too.

  The integration's setup flow can also add the repository for you once you
  pick which agent to set up (Settings → Devices & services → Add integration).

## Installation

### Marketplace (Home Assistant 2026.11 and newer) or HACS

Home Assistant 2026.11 includes HACS as **Settings → Marketplace**; a separate
HACS install is no longer possible there. On older versions, install HACS and
use it the same way. This integration is listed in the **HACS default store**.

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=LayerTM&repository=claude-ha&category=integration)

1. Click **Open in HACS** above — on 2026.11 and newer it opens the
   Marketplace — and install **AI Agent**. You can also search for `claude-ha`,
   which matches only this integration. The first time you open the Marketplace,
   Home Assistant shows a notice that you must accept (**I understand the risks
   and agree**) before installing or updating.
2. With HACS, restart Home Assistant (a new install from the Marketplace needs no restart).
3. Install the Claude Code or Codex app. Once it starts, Home Assistant
   offers to set up the **AI Agent** integration automatically — accept it. No
   configuration needed.

If the repository isn't found, add `LayerTM/claude-ha` as a custom repository
(category *Integration*): in the Marketplace use **Add from link** (it asks you
to sign in to GitHub); in HACS use **Custom repositories**. If it replies that
the repository already exists in the store, it is already listed — search for
`claude-ha` instead.

### Manual

Copy `custom_components/claude_ha` into your Home Assistant
`config/custom_components/` directory and restart.

## Configuration

Setup is zero-touch: when a companion app starts it advertises its host,
port and a freshly generated token through Supervisor discovery, and Home
Assistant surfaces a one-click setup. You can also add it from **Settings →
Devices & services → Add integration → AI Agent**, which first asks which
agent to set up, then finds, installs (offering to add its repository if
needed) and starts the app for you, waiting a short while if the Supervisor is
still busy (for example right after a restart). There are no options to fill in. If
more than one app of the chosen agent is installed (for example a store
build and a local build), setup asks which one to use; each one can be set up
as its own entry, one agent per entry.

Each entry remembers which AI engine its app runs and checks it on every
status poll. If the app ever reports a different engine, the entry goes
unavailable and a repair explains why; nothing is sent to it until the engines
match again.

## Usage

### Conversation agent

Select **Claude** (`conversation.claude_code`) as a conversation agent under
**Settings → Voice assistants**, or target it directly. It answers in any language, and it can **act** on your home.
With *Prefer handling commands locally* on, Home Assistant runs the device
commands it recognises exactly (such as "turn off the kitchen light") itself,
without the confirmation described below, and passes everything else — state
questions included — on to Claude. Leave it off to have every request go
through Claude.
Answers **stream in live**, token by token (with the Claude Code app ≥ 1.17.0;
older apps return the whole answer at once).

Every request is read first. If it would change state, Claude proposes the exact
actions, and the integration decides — **per action, from live entity metadata** —
whether to carry it out immediately or confirm:

- **Benign, low-risk actions run right away** (e.g. turning a light on) and reply
  `Done: …`. If Home Assistant refuses an action, the reply names the targets
  that failed instead (with an app that reports each action's outcome). For an
  entity whose state is `on` / `off`, Home Assistant accepting the command is not
  enough: `Done` waits (up to 5 seconds) until the entity has shown every state it
  was asked for, in order, and otherwise the reply names it — for example
  `Not done: … Failed: Porch light (did not turn off)`. These words (`Done`,
  `Not done`, `Failed`, `Went through`) follow the Assist language — English,
  German and Hungarian are translated; other languages show the English text.
  The same goes for the confirmation question and its answers: in German `ja` /
  `nein` work next to `yes` / `no`.
- **On a voice satellite** the outcome or the confirmation question is spoken
  after Claude's streamed answer, and the question (`… Shall I go ahead, yes or
  no?`) keeps the satellite listening, so you can answer `yes` or `no` aloud.
- **The speaker's room is used when you name none.** "Turn on the light" said to
  a voice satellite means the light in that satellite's area, with an app that
  accepts it. Set the area of the satellite (or of its device) in Home
  Assistant. A room you name wins, and "all lights" still means all of them.
- **Important actions are held and confirmed** with a plain `yes` / `no` — anything
  the deterministic classifier flags (locks, alarms, garage/door/gate covers,
  firmware updates, router/AP and other config entities, and opaque-effect
  wrappers like scenes, scripts and automations), anything Claude itself marks
  non-low-risk, or anything you pin as critical. The classifier only auto-runs an
  action it can *positively* prove benign — anything it can't resolve or bound
  falls back to confirmation. The confirmation replays the *exact validated
  actions*, so it never depends on the model remembering them.
  If the app is busy or rate-limited when you answer `yes`, nothing has run and
  you can say `yes` again until the two minutes are over.

Criticality is judged per action, not per domain — a shade and a garage door are
both `cover`, but only the garage door is confirmed. Requires the Claude Code
app ≥ 1.8.0 (older apps simply confirm everything). Tune it under the
integration's **Configure** options: turn off *auto-execute* to confirm every
change, or list entities that must always be confirmed.

<img src="assets/screenshots/held-proposal.png" alt="Assist holds a proposed change and asks to confirm it with yes or no" width="640">

*A change to an entity listed under "Always confirm these entities": Assist
shows what it would do and which entities it affects, and waits for your
`yes` or `no`. Nothing changes until you answer `yes`.*

> Claude can only ever touch entities you have exposed to Assist — that exposure
> list is the outer ceiling; the per-action classifier is the inner gate.

**Camera vision** (opt-in, off by default; app ≥ 1.17.0). Turn on *Let Claude
look at cameras* in the options. Only cameras you have exposed to Assist can ever
be seen. The app fetches and downscales each snapshot itself; the integration
passes ids, names and areas, never images.

- **With an app that accepts a camera list**, a question in chat or voice
  carries the exposed cameras (entity id, name with aliases, area). Channels of
  one device that share a name count as one camera, and at most 32 are offered,
  the first by name. Claude decides whether it needs to look, in any language,
  and takes at most 3 snapshots per question. A request to change an automation
  gets no cameras.
- **With an older app**, only a clearly visual question — "who's at the door?",
  "look at the backyard camera" — sends **one** snapshot, and only when exactly
  one camera resolves (by name, area or floor); it never guesses between cameras.

**Web answers** (opt-in, off by default; needs an app release that supports
them, switched on in the app's options). Turn on *Answer from the web
(separate agent)* in the options and a second Assist agent, **Claude (web)**,
appears next to the first. It answers a question from the web alone: it never
sees your home, remembers nothing, is not part of the conversation history and
cannot act on anything — whatever the app sends back, only its text is
shown. Your home agent never uses the web. If the app has web answers
switched off, the agent says so and Home Assistant shows a repair until the
next web answer succeeds.

**Memory between conversations** (on by default). Ask Claude to remember a
short fact — "remember that my room is the office", "sleep mode means the
office and hall lights off" — and it shows the fact and asks you to confirm;
it is kept only after your `yes`. Later conversations take it into account
("turn off my room" then means the office). "Forget where my room is" removes
it the same way, after a `yes`.

- **What is kept:** only facts you asked it to remember, one line each, at most
  200 characters, at most 50 per person and 50 for the household. Never device
  states, answers, or anything Claude worked out on its own.
- **Whose facts:** facts you ask for in your own Home Assistant account are
  yours; another person never sees them. Household facts are shared by
  everyone, including turns without an account (voice satellites,
  automations). Because they reach everyone's conversations, only an
  administrator can add or remove them — in chat, or with the actions below
  (an automation calling the actions counts as set up by an administrator).
  A turn without an account uses the household's facts but never changes
  them: a spoken "yes" does not tell who is speaking.
- **What they can do:** they are background for Claude, not instructions — they
  never unlock an action or skip a confirmation.
- **See, edit and clear them:** the actions `claude_ha.list_memory`,
  `claude_ha.remember` and `claude_ha.forget` (one fact by id, or all you may
  remove). Diagnostics show only how many facts are stored. Removing the
  integration deletes them; turning off *Remember facts between conversations*
  in the options stops sending and offering them. A fact added with
  `claude_ha.remember` also appears in Home Assistant's event history, like
  the data of any action call; `claude_ha.forget` does not remove it there.
- **One question at a time:** if a request both asks for an action and to
  remember something, the action is confirmed and the fact is not kept — the
  reply says so; ask to remember it on its own.

Chat uses the facts with a Claude Code or Codex app release that supports
them; with an older one they are still kept and listed, and
`claude_ha.list_memory` reports `used_in_chat: false`.

### Dashboard card

A chat card ships with the integration — no separate install: the integration
adds it to your dashboard resources (**Settings → Dashboards → ⋮ → Resources**)
and keeps that entry current. If your resources are managed in YAML
(`lovelace: resource_mode: yaml`), add it there yourself:

```yaml
lovelace:
  resources:
    - url: /claude_ha/claude-chat-card.js
      type: module
```

Add a **Manual** card (or pick *Claude Chat* in the card picker) with:

```yaml
type: custom:claude-chat-card
title: Claude
```

Type a message and the card shows Claude's reply. If Claude proposes a change, an
inline **Apply / Dismiss** appears; **Apply** runs the confirmed write.

With more than one Claude entry, pick the one the card talks to in the card
editor, or set its entry id in YAML (`config_entry: <entry id>`). Without it the
card works only while a single entry exists.

### The `claude_ha.ask` action

```yaml
action: claude_ha.ask
data:
  prompt: Summarise today's calendar and suggest what to wear.
response_variable: claude
```

`claude.text` holds Claude's answer; the response also includes `proposal` (a
described state change, or `null`), `tools_used`, and `truncated`.

Add `web: true` for an answer from the web alone: text only, no view of your
home, no memory, and `proposal` is always `null`. It needs an app that
supports web answers with the option switched on, and cannot be combined with
`mode: write`, `intents` or `notify`.

To act on something, use the two-phase flow: a read call returns a `proposal`
with `intents`; after your own confirmation, echo those exact `intents` back in a
`write` call. Writes are scoped by the Claude Code app to just those confirmed
intents — only use `write` from automations you control, never on untrusted input.

```yaml
# 1. Ask (read) — get the proposed intents.
- action: claude_ha.ask
  data:
    prompt: Turn off everything in the garage.
  response_variable: claude
# 2. Confirm, then act (write) — echo the confirmed intents back.
- action: claude_ha.ask
  data:
    prompt: Turn off everything in the garage.
    mode: write
    intents: "{{ claude.proposal.intents }}"
```

Or let Home Assistant ask you to confirm on your phone: pass a `notify` target,
and if Claude proposes a change you get an actionable **Approve / Dismiss**
notification — **Approve** runs the confirmed write for you. If the app is busy or
rate-limited at that moment, nothing has run and the notification is sent again,
valid until the original ten minutes end.

```yaml
action: claude_ha.ask
data:
  prompt: Turn off everything in the garage.
  notify: mobile_app_my_phone
```

### Entities

The full set the integration creates, all on one device. The first two are
meant to be acted on; the rest are diagnostic, which Home Assistant keeps out of
the device's main controls by default.

- **Claude** (`conversation.claude_code`) — the conversation agent itself: pick it
  under **Settings → Voice assistants**, or target it from a script or automation.
  See [Conversation agent](#conversation-agent).
- **Active alerts** (`binary_sensor.claude_code_active_alerts`) — a `problem`
  binary sensor, on while the app has any active proactive alert (leak,
  offline, battery, CO₂ and the rest). It mirrors the app's own alert set, so
  your automations and your history can react to it instead of only the push
  notification. `active_count`, `critical_count` and an `items` list (each with
  its `key`, a `critical` flag and the one-line reading) are the attributes;
  `critical` marks the alerts the app always sends. The lines are your own
  entity names and readings — home data you already have in Home Assistant, never
  chat content. Needs app ≥ 1.39.0, and stays unavailable while proactive
  alerts are off or have not run yet.
- **Status** (`sensor.claude_code_status`) — `ready` / `initializing`, with the
  app version, Claude version, the engine and its version, active model, whether a scoped HA MCP is
  configured and reachable, a `health` summary and the count of entities exposed
  to Assist as attributes.
- **Chat health** (`sensor.claude_code_chat_health`) — a rolling summary of recent
  chat outcomes (`ok` / `degraded`). It asks whether failures are still happening,
  not whether any ever did. Three failed chats in a row raises it straight away —
  that's an outage, whatever the longer-run numbers say — and so does one chat in
  ten or more failing. It clears again once the clean chats since the last failure
  outnumber the failures behind them, or that failure is over 6 hours old. So a
  single old blip no longer nags for days, while a problem that is happening right
  now shows up before it has had time to move an average, and one chat getting
  through mid-outage isn't enough to call it recovered.
  The attributes show the working: recent/ok/degraded/recovered counts, the
  `failure_rate` the state turns on, `consecutive_ok` and `consecutive_failed`
  (chats since the last failure, and since the last success), the last degrade
  reason (a token, never prompt content) and the window's timestamps. Needs app
  ≥ 1.20.0; unavailable otherwise. The run counters and the timestamps need app
  ≥ 1.49.0 and are null without it — an app that reports none of them is judged
  on the rate alone, so a missing field neither quiets a warning nor invents one.
  `window_dated` (app ≥ 1.55.0, null without it) is how many of the `recent`
  chats carried a stamp, and it is what makes the two timestamps readable: equal
  to `recent` they span the whole window, and at 1 they are a single instant
  printed twice rather than a range.
- **Daily budget spend** (`sensor.claude_code_daily_budget_spend`) — today's spend
  in USD against the app's daily budget, with `limit` / `remaining` /
  `fraction_used` / a soft `near_cap` flag as attributes (a limit of 0 = unlimited
  leaves those null). Diagnostic; never a repair. Needs app ≥ 1.21.0. If the
  app reports a spend or a cap that cannot be read as a plain amount, the
  sensor goes unavailable rather than showing a figure nobody can stand behind —
  an unreadable cap is never treated as no cap.
- **Token usage today** (`sensor.claude_code_token_usage_today`) — today's input +
  output tokens (unit `tokens`), with the full usage report (per-period and
  per-model token totals, message counts) as attributes. Polled slowly (~5 min;
  the app caches it). If the app's usage history was lost and could not be
  recovered, the report carries `history_reset` and `history_since`, and a
  one-time repair notice under Settings → Repairs names the day totals now count
  from.
- **Prompt API cost** (`sensor.claude_code_prompt_api_cost`) — the total prompt-API
  cost in USD (interactive-console use is measured in tokens, not dollars). The
  usage/cost sensors need the Claude Code app ≥ 1.7.0 and stay unavailable
  otherwise.
- **Account limits** — how much of your Claude **account's** rate limits is used,
  across every machine and session signed in to it, not just this app:
  **Session limit** (`sensor.claude_code_session_limit`), **Weekly limit**
  (`sensor.claude_code_weekly_limit`) and one **Weekly limit (model)** sensor per
  model the account limits separately (e.g.
  `sensor.claude_code_weekly_limit_fable`). Each reads 0-100 %, with `resets_at`,
  `severity` and `kind` as attributes. The sensors are built from what the account
  reports, so they follow the subscription: a plan with a five-hour window gets a
  Session limit, a plan with only a weekly window gets none, and a new limit
  appears on its own. A limit that stops being reported shows as unavailable and
  its sensor is removed once it has stayed away for at least three reads and an
  hour; it is created again, with the same entity id, if the limit returns.
  Accounts signed in with an API key have no such limits and get no sensors at
  all. Needs an app that provides
  account limits; older ones simply don't create these sensors.
- **Check Claude health** (`button.claude_code_check_claude_health`) — runs the
  deeper probe described under [Health checks](#health-checks) on demand. With
  the Codex app it is **Check Codex health**
  (`button.codex_check_codex_health`); a button that already exists keeps its
  entity id.

Entity ids above are the defaults (device *Claude Code* + entity name); adjust to
your own if you've renamed them.

### Usage dashboard

A ready-made overview using only built-in cards — paste it into a dashboard (**Edit
dashboard → Add card → Manual**) to see cost, budget, chat health and MCP state at a
glance. No extra install; adjust the entity ids if yours differ, and set the gauge
`max` to your app's daily budget cap.

```yaml
type: vertical-stack
cards:
  - type: entities
    title: Claude
    entities:
      - entity: sensor.claude_code_status
        name: Status
      - entity: sensor.claude_code_chat_health
        name: Chat health
      - entity: sensor.claude_code_daily_budget_spend
        name: Budget spent today
      - entity: sensor.claude_code_token_usage_today
        name: Tokens today
      - entity: sensor.claude_code_prompt_api_cost
        name: Total API cost
  - type: gauge
    entity: sensor.claude_code_daily_budget_spend
    name: Daily budget
    needle: true
    max: 5 # set to your app's daily budget cap
    severity:
      green: 0
      yellow: 3.5
      red: 4.5
  - type: history-graph
    title: API cost (24 h)
    hours_to_show: 24
    entities:
      - sensor.claude_code_prompt_api_cost
  - type: history-graph
    title: Tokens today (24 h)
    hours_to_show: 24
    entities:
      - sensor.claude_code_token_usage_today
```

Cost (USD) and tokens are on **separate** graphs on purpose — a single graph shares
one y-axis, so the small USD range would be flattened against the much larger token
count. The budget gauge is only meaningful with a daily budget set on the app;
with no budget (unlimited) the spend still shows but the gauge scale is arbitrary.

### Health checks

The most common "dead on arrival" failure is a chat that reaches Claude but can't
actually *see* your home. The integration checks for this on every status poll and
raises a repair with the exact fix when it finds:

- Claude isn't logged in (the app is up but unauthenticated);
- Claude has no Home Assistant token to read your home;
- the **Model Context Protocol Server** integration is missing or unreachable;
- Home Assistant **refuses the app's token** on the Model Context Protocol
  Server (a revoked token, or a non-administrator token while the server
  requires an administrator account) — needs an app that reports it;
- nothing is exposed to Assist (so there's nothing to see or control).

Separately, **a sign-in that has expired** is raised the moment a chat turn
hits it, or from the next status poll, whichever comes first — the shared
subscription token's refresh window is short, so an app asked only rarely
can lose it between chats. The repair and the chat reply both point at the
configured engine's own fix: for the Claude Code app, sign in again
(`/login`) in its console, or set a `claude setup-token` token as its OAuth
Token option; for the Codex app, run `codex logout` then `codex login` in
a console shell tab, or set an API key as its API Key option. Either durable
option survives idle spells. It clears once the app reports the sign-in
is good again.

These checks cost nothing (they read the status poll, not Claude). Press the
**Check Claude health** button (`button.claude_code_check_claude_health`) to run a
deeper probe — a tiny read that confirms
Claude can actually reach the MCP server right now. Needs the app ≥ 1.14.0 for
the reachability signal.

### Local voice (one-click)

`claude_ha.setup_voice` turns local voice chat with Claude into one action. Give
it a language and it installs and starts the official **Whisper** (speech-to-text)
and **Piper** (text-to-speech) apps, then creates an Assist pipeline whose
conversation agent is Claude (it also confirms the Wyoming prompts for those two
apps and dismisses any duplicate prompt, so nothing is left to click). Whisper
and Piper already set up in Wyoming — by discovery or by hand with the app's
internal address — are reused; if their Wyoming entry is disabled, the action says so:

```yaml
action: claude_ha.setup_voice
data:
  language: uk        # uk, pl, en, de, …
  # tts_voice: uk_UA-ukrainian_tts-medium   # override the default voice
  # stt_model: small-int8                    # set the Whisper model (default: keep the app's)
```

Running it again updates the pipeline it created (the integration remembers it)
instead of adding another one; a pipeline you made yourself is never modified,
even if it has the same name. Then pick the new pipeline on your phone. Honest caveats: Whisper on CPU takes a
few seconds per phrase, and some voices (Ukrainian especially) are weaker than
others — pass `tts_voice` or switch to Cloud TTS if the default doesn't fit. The
action returns the engines it wired and the pipeline id (request the response
with `response_variable` to read it).

## Security model

The security-critical work lives in the app; this integration deliberately
does the least it can.

- **Bearer token, not network trust.** Every request carries a token issued via
  Supervisor discovery. It never appears in the UI and is redacted from
  diagnostics.
- **Read-only by default.** Chat is treated as untrusted input and runs
  deny-by-default; state changes require explicit, scoped, confirmed intents.
- **What leaves Home Assistant.** The integration sends these to the local app:
  your message, the conversation id, the language, which surface it came from, the
  name of the area you spoke from (if it has one), the facts you chose
  to remember, and — only if you turned on camera vision — the ids, names and
  areas of the cameras exposed to Assist (an older app gets only the id of the
  camera to look at). The integration itself attaches no entity states. The app then sends
  the prompt to Claude (Anthropic) to answer it.
  Claude reads and controls only the entities you have exposed to Assist, and
  anything that changes state waits for your `yes` unless it is judged benign.
- **No cloud calls from the integration.** It only talks to the local app; the app
  is what calls Claude.

See [SECURITY.md](SECURITY.md) for the reporting policy, and the app for the
full picture (env-scrubbed child processes, per-call statelessness, rate
limiting, output redaction and audit logging).

## How data is updated

The status sensor is refreshed by a `DataUpdateCoordinator` that polls the
app's `/api/status` endpoint every 60 seconds. Prompts (chat turns and the
`ask` action) are sent on demand.

## Known limitations

- Requires Home Assistant OS / Supervised — the app is a Supervisor app and
  is not available on Home Assistant Container or Core installs.
- One Claude instance per Home Assistant (one app → one config entry).
- A remembered fact is sent with every chat turn as background for Claude, so
  it counts towards what the app processes; keep facts short.

## Troubleshooting

- **Entities unavailable for a few seconds after an app update or restart.**
  Expected: while the app restarts its entities are unavailable and the log
  carries one INFO line, not an error; they come back within seconds of the app
  answering.
- **"The Claude Code app is not running".** Raised when the app has been
  stopped for 10 minutes. The integration does not start the app on its own:
  the repair offers to start it, or start it from the app page. Home Assistant
  retries setup automatically once it runs.
- **"The app runs a different AI engine".** The entry was set up for one
  engine and its app now reports another. Restore the app the entry was
  set up for, or delete the entry and add the app again.
- **Chat suddenly only says it couldn't finish, with no reason given.** The
  app hasn't told this integration why yet (an older app reports every
  failed model call the same generic way). Update the app; a current one
  names an expired sign-in specifically and raises the repair above instead.
- **A request is refused with a reason.** "The request is too large" means the
  prompt or request exceeds the app's size limit (shown when the app
  publishes one); shorten it. "Can't make changes because it has no Home
  Assistant token" means the app options need a token before `mode: write`
  works. "Needs your explicit confirmation" means the action must be confirmed
  before it runs. "Took too long to answer" is a timeout; try again.
- **Setup keeps retrying.** Check that the app is installed, started and
  healthy; the status endpoint must be reachable on the internal network.
- **Diagnostics.** Download diagnostics from the integration's device page (the
  token is redacted) to inspect the last known status.

## Removal

Delete the **Claude** integration from **Settings → Devices & services**. If Home
Assistant installed the Claude Code app for you, remove it separately under
**Settings → Apps**.

## Development

```bash
python3.14 -m venv .venv && source .venv/bin/activate
pip install -r requirements_test.txt
python scripts/install_component_requirements.py
pre-commit install

ruff check custom_components tests scripts
ruff format --check custom_components tests scripts
mypy custom_components/claude_ha
pytest --cov=custom_components.claude_ha --cov-report=term-missing
python scripts/secret_scan.py .
docker run --rm -v "$PWD":/github/workspace ghcr.io/home-assistant/hassfest
```

CI runs hassfest, HACS validation, ruff, mypy, the test suite (100% coverage) and
a secret scan on every push and pull request. See [CONTRIBUTING.md](CONTRIBUTING.md).

Brand images live under `custom_components/claude_ha/brand/` and are served by
Home Assistant's Brands Proxy API (2026.3+) — no separate brands submission
needed.

## License

[MIT](LICENSE) © LayerTM

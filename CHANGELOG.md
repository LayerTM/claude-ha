# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- A request spoken to a voice satellite now says which area it came from, so
  "turn on the light" can mean the light in that room. It is the satellite's
  area, else its device's, and is sent only to an app that accepts it, with
  reads only: never with a web answer or with an action. An area name over 80
  characters is not sent.

## [1.20.1] - 2026-12-27

### Fixed

- A "yes" answered with "busy" or "rate limited" is no longer lost: nothing ran,
  so the change stays held until its original two minutes end and the next "yes"
  runs it. After any other error it is dropped as before.
- An **Approve** on a phone notification answered with "busy" or "rate limited"
  is no longer lost: the notification is sent again and the change stays held
  until its original ten minutes end. After any other error it is dropped as
  before.
- Adding the integration while the Supervisor is busy (for example right after
  a restart) waits for it, for up to a minute, when installing and starting the
  app, instead of failing at once on "not ready".
- `claude_ha.setup_voice` also waits for a busy Supervisor after a long app
  install: the minute counts only the time spent waiting, not the time an install
  or a start takes.

## [1.20.0] - 2026-12-24

### Changed

- Camera vision no longer guesses from the words whether a question needs a
  camera. With an app that accepts a camera list, chat and voice questions offer
  the cameras exposed to Assist (at most 32) and Claude decides whether to look,
  at most 3 snapshots per question, so a question in any language can use them.
  Automation edits get none. Older apps behave as before.

## [1.19.1] - 2026-12-17

### Fixed

- `claude_ha.setup_voice` waits (up to a minute) for a busy Supervisor — one that
  is still starting, restoring a backup or migrating — instead of failing at
  once when it answers "not ready, please try again later" (#131).

## [1.19.0] - 2026-12-10

### Fixed

- The account-limit sensors follow the subscription's windows, for Claude and
  Codex alike. A plan without a five-hour window (weekly only) no longer keeps a
  Session limit sensor that stays unavailable forever: a limit that stays absent
  from successful reads for at least three reads and an hour has its sensor
  removed, and it is created again with the same entity id if the limit returns.
  A failed read neither counts nor resets the wait. The integration now logs when
  a limit appears, goes absent and is removed, and, at debug level, why a limit
  entry in a report was dropped (#128).

## [1.18.2] - 2026-12-09

### Fixed

- A write is reported `Done` only when the home shows it. Home Assistant answers
  an action once the command is accepted, before a device has followed it, so a
  light that ignored a command, or took two commands sent back to back out of
  order, was still reported `Done`. Now an entity whose state is `on` / `off` must
  show every state it was asked for, in order, within 5 seconds; otherwise the
  reply is `Not done` and names it (`did not turn on` / `did not turn off`). The
  conversation result lists the targets that succeeded and failed, and a write
  with a failure is an error response instead of `action_done` (#126).
- On a voice satellite, the outcome of an action and the confirmation question are
  spoken. Once Claude's answer had streamed to the speaker, the reply that
  followed it was in the result but never said aloud (#126).
- A spoken confirmation is now a question (`… Shall I go ahead, yes or no?`), so a
  voice satellite keeps listening for the answer; before, it stopped listening
  and the held action could not be confirmed by voice (#126).
- A proposal whose summary ends with a full stop no longer gets a second one in
  the replies and the phone notification (`… then off.. Failed: …`).

## [1.18.1] - 2026-11-26

### Fixed

- The health button of a Codex entry is named **Check Codex health** instead of
  **Check Claude health**. Claude entries are unchanged. An existing button keeps
  its entity id, so automations and dashboards keep working; a newly added Codex
  entry gets `button.codex_check_codex_health`.

## [1.18.0] - 2026-11-26

### Added

- Hungarian reply words: the agent's own proposal, confirmation question, done,
  cancelled, memory and automation lines are available in Hungarian, including the
  spoken yes/no vocabulary (`igen` / `nem`), so a Hungarian Assist pipeline no
  longer gets English confirmations. Thanks to @marcello-star (#113).

### Changed

- Tested against Home Assistant 2026.11, where a conversation belongs to the user
  who started it: Home Assistant refuses another user's turn in that conversation
  before it reaches the agent. On older releases the agent still keeps each user's
  pending confirmation to themselves, so one user's "yes" never confirms another's.

### Documentation

- The install instructions cover the Marketplace built into Home Assistant 2026.11, next to HACS for older versions.

## [1.17.4] - 2026-11-12

### Fixed

- When the app reports that the credential set in its own options (the OAuth token or
  API key) was refused, the error now says so and suggests checking, replacing or
  removing it, instead of advising to sign in again or set an API key. The same text
  is used in chat, in the service error and in the sign-in repairs. Apps that do not
  report which credential was refused keep the previous message.

## [1.17.3] - 2026-11-10

### Fixed

- Voice setup (`claude_ha.setup_voice`) works on Home Assistant 2026.11 again. Home
  Assistant renamed add-ons to apps and changed the link its Whisper and Piper
  discovery prompts carry, so the action no longer recognised them and voice setup
  timed out. The action now identifies the two apps from the app name in that link,
  whichever form Home Assistant uses, so older versions keep working.

## [1.17.2] - 2026-11-06

### Fixed

- The sentences the agent writes itself are now in the Assist language instead of
  English: the verdict of an action (`Done` / `Not done` / `Failed` / `Went through`),
  the proposal and its confirmation question, "Cancelled.", the remember / forget
  confirmations, and the automation create / update / delete prompts. Text-to-speech
  therefore no longer reads English words in other languages. German is included; a
  regional code such as `de-CH` uses its base language, and any other language keeps
  the English text. Whether an action counts as done is still decided by Home
  Assistant's own result.
- Confirming and cancelling accepts the language's own words next to the English
  ones: in German `ja` and `nein` (English `yes`, `ok`, `no` keep working).

## [1.17.1] - 2026-10-29

### Fixed

- Two overlapping `claude_ha.setup_voice` runs no longer collide: they now run one
  after the other, so the second finds the engines installed and re-wires the
  pipeline the first created instead of failing with "already installed".

### Changed

- Every message, repair, setup step and action description now says "app" instead of
  "add-on", matching what Home Assistant calls them. Entity, device and action
  identifiers are unchanged; the device model reads "Claude Code app".

## [1.17.0] - 2026-10-23

### Added

- Web answers: a separate, opt-in "(web)" Assist agent (option *Answer from the
  web (separate agent)*, off by default) and `web: true` on `claude_ha.ask`
  answer from the web alone — text only, no view of the home, no memory, no
  proposals, never confirmed or executed. The home agent never uses the web.
  Needs an add-on release that supports web answers, switched on in its
  options; when it is off the agent says so and a repair appears until the next
  web answer succeeds. `claude_ha.ask` with `web: true` reports a switched-off
  or unsupported web option as a validation error that says what to change in
  the add-on.

## [1.16.0] - 2026-10-22

### Added

- Memory between conversations: ask the agent to remember a short fact ("my
  room is the office") and later conversations take it into account. A fact is
  kept only after you confirm it, per Home Assistant user, with a shared
  household set that only an administrator changes. New actions `claude_ha.remember`,
  `claude_ha.forget` and `claude_ha.list_memory`; diagnostics show counts only;
  removing the integration deletes the facts. On by default (option *Remember
  facts between conversations*). Chat uses the facts with an add-on release that
  supports them.

### Fixed

- A streamed answer that the add-on cut short now ends with the add-on's
  explanation, after the text already shown, instead of stopping mid-sentence.
- `claude_ha.setup_voice` reports `created_pipeline: false` when it re-wired
  the pipeline it had already created.
- A confirmed or automatic change no longer answers "Done" when Home Assistant
  refused it. With an add-on release that reports each action's outcome, the
  reply says "Done" only when every action went through; otherwise it names
  the targets that failed, with Home Assistant's reason, and the ones that
  worked. Older add-ons keep the previous reply.
- An automatic change whose result could not be read back (connection lost or
  timed out) now says it could not confirm what happened instead of asking
  "Confirm?", since a "yes" would have run every action again.
- A failure that names no action is reported as an error, never as "Done".
- A "yes" from someone else in a shared conversation no longer discards the
  confirmation held for another user; it stays pending until its owner answers.
  Each user's held confirmation is kept separately, so a proposal made by
  someone else in the same conversation no longer replaces it.
- Running `claude_ha.setup_voice` again no longer adds another pipeline. The
  pipeline it created is remembered and updated in place with the current
  engines and voice. A pipeline you made yourself is never modified, even if it
  has the same name.
- `claude_ha.setup_voice` dismisses a Wyoming discovery prompt it does not
  need (for an add-on that is already set up, or a second prompt for the same
  add-on), so no stale "Discovered" card is left behind.
- `claude_ha.setup_voice` recognises a Wyoming entry added by hand with the
  Whisper or Piper add-on's internal IP address, instead of adding a second
  entry for the same add-on.
- `claude_ha.setup_voice` reports a disabled Wyoming entry for Whisper or Piper
  at once, instead of waiting 90 seconds and creating no pipeline.
- A held confirmation (a proposed action, an automation, or a fact to remember)
  can only be answered by the user it was held for. Before, another caller using
  the same conversation id could confirm it.
- The README no longer says chat cannot confirm a proposed change: chat asks
  for a `yes` / `no` before important actions.

## [1.15.0] - 2026-10-16

### Added

- A repair when Home Assistant refuses the add-on's token on the Model Context
  Protocol Server (a revoked token, or a non-administrator token while the server
  requires an administrator). It appears from the add-on's status as soon as the
  add-on reports it, without waiting for a chat, and clears when Home Assistant
  accepts the token again. Needs an add-on that reports `ha_mcp_auth`.

### Fixed

- `claude_ha.setup_voice` no longer fails with "Unknown error" while installing
  the Whisper and Piper add-ons, and no longer overwrites their other required
  options (Whisper rejected the partial set with a missing `custom_model_type`).
- `claude_ha.setup_voice` keeps the Whisper model already set on the add-on
  unless `stt_model` is given, instead of replacing it with `small-int8`.
- `claude_ha.setup_voice` confirms the Wyoming discovery prompts for the Whisper
  and Piper add-ons it sets up, so the pipeline is created without waiting for
  the prompts to be confirmed by hand.
- `claude_ha.setup_voice` run again when Whisper and Piper are already set up now
  reuses them and creates the pipeline at once, instead of waiting for engines that
  are already there and returning nothing.
- `claude_ha.setup_voice` no longer leaves two Wyoming entries for one add-on, for
  example after Piper is uninstalled and installed again.

### Changed

- `claude_ha.ask` and `claude_ha.setup_voice` return their response when one is
  requested but no longer require it, so callers that cannot ask for a response
  (for example MCP clients) can use them.
- The integration type-checks against Home Assistant 2026.10 (probatio-typed
  schemas, `RepairsFlowResult`). No behaviour change.

## [1.14.0] - 2026-10-09

### Fixed

- **A Codex add-on's expired sign-in pointed at Claude's fix.** The repair
  issue and the chat reply for an expired or missing sign-in named `/login`
  and `claude setup-token` regardless of which add-on raised them, which sent
  a Codex user a fix that cannot work for Codex. Each engine's own renewal
  commands (from its add-on's docs) are now a property of the engine, and
  every sign-in string reads them through a placeholder instead of naming an
  engine's command directly.

### Added

- **A repair and a clear chat reply for an expired Claude sign-in.** The
  shared subscription token's refresh window is short, so an add-on asked
  only rarely could lose its sign-in between chats with no visible cause: chat
  just answered "couldn't finish that response" and nothing in Home Assistant
  said to sign in again. Needs an add-on new enough to name the failure; an
  older one still falls back to the generic answer. A current add-on now
  raises **"Claude's sign-in has expired"** (a persistent repair naming the
  fix) the moment a chat turn hits it, or from the next status poll,
  whichever is first, and clears it once signed in again; Assist answers with
  the same fix instead of the generic apology; the chat-health sensor's
  `last_reason` attribute can now also read `auth-expired`.

## [1.13.2] - 2026-09-24

### Fixed

- **An emoji in a streamed reply could break Home Assistant's state API until
  a restart.** The add-on can split an emoji between two stream chunks, as the
  two halves of a UTF-16 surrogate pair. Each half then reached the reply as a
  character of its own, and a string holding one cannot be encoded as UTF-8.
  Once such a reply landed in an entity's state or attributes (for example
  through a template sensor), every `/api/states` call and every state-restore
  save failed with `surrogates not allowed` until Home Assistant restarted.
  The integration now holds back a trailing half until the next chunk
  completes it. Every string in the add-on's answer (the streamed chunks, the
  final reply, a proposal and its targets, an automation draft, an error
  message) has its pairs joined, and any lone half left gets U+FFFD in its
  place.

## [1.13.1] - 2026-09-18

### Fixed

- **Several setup-flow steps rendered a translation error instead of their
  text.** Since 1.13.0 the discovery-confirm, manual-setup, and add-on-picker
  steps' strings use `{engine}` and/or `{addon}`, but the config flow only
  ever filled in `{addon}` where it filled in anything at all — the manual
  "set it up using the add-on?" and add-on-picker steps supplied no
  placeholders whatsoever, and the two install/start progress dialogs missed
  `{addon}` too. Anyone completing setup for any agent, by any path, saw a raw
  `Translation [formatjs Error: MISSING_VALUE] ...` string somewhere instead
  of that step's text. The flow itself still worked; only the shown text was
  broken.

## [1.13.0] - 2026-09-18

### Added

- **Codex is now a supported agent, alongside Claude.** The setup flow (Settings
  → Devices & services → Add integration → AI Agent) first asks which agent to
  set up, and offers to add the chosen agent's add-on repository to your add-on
  store when it isn't installed yet. Automatic add-on discovery (the zero-touch
  path most installs use) is unchanged. Each config entry still talks to one
  add-on running one engine; add both to talk to both.
- **A lost usage history is announced, once.** If the add-on's usage cache was
  lost and could not be recovered, the usage sensor's `history_reset` and
  `history_since` attributes say so, and a one-time repair notice under
  Settings → Repairs tells the day totals now count from. A later, separate
  loss raises the notice again even if the earlier one was dismissed.

## [1.12.0] - 2026-09-17

### Changed

- **A rejected request says why.** With an add-on that reports error codes, a
  refused chat turn or `claude_ha.ask` call names the cause instead of a generic
  "rejected as invalid". The possible causes are: a prompt or request over its
  size limit, with the limit; a request field the add-on refused; an action that
  needs explicit confirmation; changes being unavailable because the add-on has
  no Home Assistant token; or the add-on taking too long. A timeout or a
  confirmation request is no longer reported as an unreachable add-on or an
  outdated token.
- **Prompts over the add-on's limit are refused before sending.** The limit is
  the one the add-on publishes. An add-on that does not publish one still
  receives the prompt and answers for it.

## [1.11.2] - 2026-09-17

### Fixed

- **A request the add-on refuses as too large says so.** Instead of "rejected
  as invalid", the reply is that the request is too large for the add-on.

## [1.11.1] - 2026-09-17

### Fixed

- **Chat errors are shown as their message, not as internal text.** When a
  chat turn fails, the reply is the error's translated message in the
  conversation's language (English where no translation exists), never the
  technical text of the failure. A refused automation still says why, naming
  the action or entity involved. Error messages no longer name a specific AI
  engine.

## [1.11.0] - 2026-09-17

### Added

- **Each entry checks the AI engine of its add-on.** The engine is stored with
  the entry (existing entries are migrated as Claude) and compared with the one
  the add-on reports on every status poll. A different engine makes the entry
  unavailable and raises a repair, and nothing else is sent to that add-on
  (chat, actions, usage) until it reports the entry's engine again. The status
  sensor shows the engine and its version.

### Changed

- **The integration is listed as "AI Agent"**, with a new icon for the light
  and dark themes. The domain, actions, entity ids and the device of an
  existing entry are unchanged.
- **Optional request fields follow what the add-on says it accepts.** An
  add-on that reports its accepted request fields gets exactly those; an
  older add-on keeps getting the fields its version is known to accept.

## [1.10.0] - 2026-09-16

### Added

- **The chat card can target a specific entry.** A `config_entry` option, with a
  picker in the card editor, chooses which entry the card talks to. Without it
  the card behaves as before while a single entry exists. An applied
  suggestion always goes back to the entry that made it, and changing the
  target starts a fresh conversation.

### Fixed

- **Several entries no longer interfere with each other.** With more than one
  entry set up, a healthy entry used to clear another entry's repairs, and
  unloading one entry removed the others' repairs too. Each entry now raises and
  clears only its own repairs, and removing an entry removes its repairs.
- **The chat card no longer fails with "Custom element doesn't exist" on a
  slow first load.** The card was loaded next to the frontend instead of by it,
  and when it arrived before the frontend's own code it was registered where
  dashboards do not look. It is now a dashboard resource, added and kept
  current by the integration and removed with it; with resources managed in
  YAML, list it there (see the README).
- **Setup no longer picks an add-on silently.** When more than one Claude Code
  add-on is available, setup asks which one to use instead of taking the first
  it finds; an add-on that is already set up is skipped.

## [1.9.2] - 2026-09-15

### Fixed

- **Claude's answer no longer appears twice, the second time as an error.**
  With *Prefer handling commands locally* on, Home Assistant first tries its own
  intents, and when one matched but found nothing to act on (for example "what
  is the temperature in the bedroom?" with no thermostat there), Claude's answer
  came back marked as that failed attempt's error: the Assist dialog showed it a
  second time in red, and every later answer in the same conversation did the
  same. Claude's answer is now always its own, successful response.

## [1.9.1] - 2026-09-15

### Fixed

- **Assist no longer says Claude cannot control your home.** The conversation
  agent now declares that it controls devices, so the Assist dialog drops its
  "This assistant cannot control your home" warning. With *Prefer handling
  commands locally* turned on in a voice assistant, Home Assistant now passes
  state questions such as "are any lights on?" and media searches on to Claude
  instead of answering them itself; device commands it recognises exactly are
  still run locally, as before.

## [1.9.0] - 2026-09-14

### Added

- **Account-wide limit sensors.** New sensors show how much of your Claude
  account's rate limits is used — the whole account, every machine and session
  signed in to it, not just this add-on's own work: **Session limit**, **Weekly
  limit**, and one sensor per model the account limits separately. Each reads a
  percentage with `resets_at`, `severity` and `kind` attributes. They are built
  from what the account reports, so a limit that appears upstream shows up on its
  own and one that stops being reported goes unavailable instead of vanishing.
  Accounts signed in with an API key have no such limits and get no sensors at
  all; an add-on without the endpoint creates none either, quietly.

## [1.8.0] - 2026-09-11

### Added

- **Chat health now says how much of its window the timestamps cover.** The
  `window_dated` attribute is the number of recent chats that carried a stamp,
  which is what tells a range apart from a single instant printed twice: equal to
  `recent` the two ends span the whole window, at 1 they are one moment. Needs
  add-on 1.55.0; on anything older the attribute is null rather than a made-up
  zero, since zero would mean the add-on stamped nothing.

### Changed

- **The integration no longer starts the Claude Code add-on itself.** When Home
  Assistant starts and the add-on is not running, setup now waits and retries
  instead of starting it. At boot the Supervisor starts the add-on right after
  Home Assistant, and starting it from setup raced that: the Supervisor logged
  that the add-on was already running, and a "not running" repair appeared for a
  few seconds on every restart. An add-on you stopped now stays stopped across
  Home Assistant restarts; if it is still down after 10 minutes, the "add-on is
  not running" repair appears and offers to start it.
- The project version now has a single source. `pyproject.toml` reads it from
  `custom_components/claude_ha/manifest.json` — the file Home Assistant itself
  loads it from — instead of carrying its own copy to be bumped by hand beside
  it. A test fails if a literal version reappears or the two stop agreeing.

### Fixed

- **An add-on restart no longer logs an error.** Updating or restarting the
  Claude Code add-on leaves its API refusing connections
  for a few seconds, and the next status poll used to log
  `Error fetching claude_ha_status data: Cannot connect to host …`. While the
  Supervisor still manages the add-on, that window now logs one INFO line, the
  entities go unavailable, and they are polled every 10 seconds until the add-on
  answers, so they come back within seconds instead of after the next minute's
  poll. An add-on that stays unreachable for 10 minutes is an outage: one
  WARNING, plus the "add-on is not running" repair when it is stopped. Failures
  the Supervisor cannot vouch for (no Supervisor, add-on removed, an HTTP error
  from the add-on) are still reported as errors.

### Documentation

- The README now lists every entity the integration creates, not just the
  sensors. The **Active alerts** binary sensor was missing entirely, and the
  conversation agent and the **Check Claude health** button were described in
  prose without their entity ids.

## [1.7.2] - 2026-09-09

### Fixed

- **A malformed daily budget no longer reads as an unlimited one.** If the add-on
  reported a spend cap that is not a plain number — including an infinite one —
  the budget sensor accepted it and reported 0% of it used, so it could never
  warn again. It now goes unavailable instead: an unreadable cap is not the same
  as no cap, and a limit of 0 already means unlimited here.
- **A malformed status field no longer takes every Claude entity offline.** A
  null, a text value or an out-of-range number in the budget, the active-alert
  counts or the add-on's prompt timeout raised out of the status poll, once a
  minute, leaving every sensor unavailable until the add-on sent something
  readable. Each block is now read on its own: the one that cannot be read is
  dropped, its entity is honestly unavailable, and the rest keep updating. An
  unreadable alert count in particular is no longer shown as zero, which used to
  read as "all clear".

## [1.7.1] - 2026-09-08

### Fixed

- **Creating or deleting an automation can no longer damage `automations.yaml`.**
  Two cases, both of which used to end with the file in a worse state than the
  chat said it was in. If the file held something other than a list of
  automations — hand-edited into a mapping, or left half-written by another
  tool — it was read as *empty*, and the next automation Claude saved replaced
  the whole file with that one entry, reporting success. It is now refused by
  name, and nothing is written. And if the reload that follows a save failed,
  the chat said the automation had not been saved while the edited file stayed
  on disk, ready to take effect at the next restart; the file is now put back
  byte for byte — line endings included — and a delete that fails to reload
  likewise leaves both the file and the automation's entity untouched. If
  something else wrote the file in the meantime (Home Assistant's own automation
  editor, or a person with an editor open), the rollback stands down and says so
  rather than overwriting that; and if it cannot put the file back at all, it
  says that too instead of claiming nothing happened.

## [1.7.0] - 2026-09-04

### Fixed

- **Chat health no longer cries wolf over one old failure.** The sensor used to
  read `degraded` if the add-on's rolling window held *any* failed chat, and that
  window is trimmed by count (the last 50 chats), never by age — so on a quiet
  install a single blip could keep the sensor red for days. It now reads
  `degraded` on three failed chats in a row, or when one chat in ten or more is
  failing; and clears again once the clean chats since the last failure outnumber
  the failures behind them, or that failure is over 6 hours old. One failure 19 hours ago with 37 clean chats since now reads `ok`, with the
  detail still in the attributes — while a fault that keeps recurring stays
  visible instead of being averaged away.

### Added

- **A live outage shows up immediately.** Three failed chats in a row now reads
  `degraded` on its own, without waiting for the failure rate to climb. A rate
  measured over the last 50 chats can't see a fresh outage until it has diluted
  that window — on a quiet install, potentially days.
- **Chat health shows its working.** New attributes: `recent_ok`, `failure_rate`,
  and — from add-on 1.49.0 — `consecutive_ok` / `consecutive_failed` (chats since
  the last failure, and since the last success) plus `last_failure`,
  `window_from` and `window_to`, so you can see *when* the trouble was, not just
  that there was some. On an older add-on those are null and the sensor judges on
  the rate alone; a missing field neither clears a warning nor invents one.

## [1.6.1] - 2026-08-01

### Changed

- **Installing no longer needs a custom repository.** The integration is listed in
  the HACS **default** store, so the documented install path is now the *Open in
  HACS* button (or a search for `claude-ha` — searching *Claude* alone turns up
  several similarly-named integrations). A freshly listed repository takes a few
  hours to reach every HACS install; until it does, the button still works, and
  adding `LayerTM/claude-ha` as a custom repository remains documented as a last
  resort. Existing installs are unaffected. The README also now states the Home
  Assistant OS / Supervised requirement up front, and spells out that the
  companion add-on still has to be added to the add-on store by repository.
  No functional change.

## [1.6.0] - 2026-07-12

### Added

- **An "Active alerts" binary sensor.** When the Claude Code add-on's proactive
  alerts are enabled, the integration now exposes a `problem` binary sensor that is
  **on** whenever any alert is active (a water leak, a device or your internet
  gateway offline, low battery, high CO2, …) and **off** when all is clear, so your
  own automations and dashboards can react to it — not just the push notification.
  Its attributes carry the active count, how many are critical, and the full list of
  current alerts. The sensor stays unavailable on add-on versions that don't report
  alerts and while proactive alerts are turned off, so nothing changes until the
  feature is in use.

## [1.5.0] - 2026-07-10

### Changed

- **Automations Claude creates or edits are bounded by what they *actuate*, not
  just the service name.** The safety check now inspects each action's target and
  data: an automation may only act on your own entities in the safe domains
  (lights, switches, covers, climate, media players, locks, notifications, helpers,
  …), no matter how the action is phrased. Reaching outside that set — e.g. a scene
  that disarms an alarm, or targeting a whole area/device (which could include a
  lock) — is refused. Targeting must name specific entities (not an area, device,
  floor, label, template, or "all"). As a result, activating or applying scenes now
  works whenever the scene only touches safe entities, and the internal list of
  hard-blocked services shrank because the general rule now covers those cases.
  Behaviour for everyday automations (turn a light on at sunset, notify at 8am) is
  unchanged.

## [1.4.0] - 2026-07-10

### Added

- **Change an existing automation by describing it.** Say *"change my morning-lights
  automation to 9am"* and Claude edits **that** automation — it's given the real
  automation's current configuration, so it changes only what you asked and keeps
  the rest. It shows the updated version, asks you to confirm, and on "yes" updates
  it in place (same automation, same id — no duplicate). If more than one automation
  matches it asks which; if none match it says so. The updated config goes through
  the same safety checks as a newly created one. Needs the Claude add-on ≥ 1.36.0;
  with an older add-on a change request is answered normally instead.

## [1.3.0] - 2026-07-10

### Added

- **Delete an automation by describing it.** Say *"delete my morning-lights
  automation"* and Claude finds the matching automation, asks you to confirm, and
  removes it. If more than one automation matches it asks which one; if none match
  it says so — it never removes something you didn't confirm. Works in English,
  Ukrainian and Polish. No add-on update needed.

## [1.2.0] - 2026-07-09

### Added

- **Create automations by describing them, with a confirmation.** Ask Claude to
  create an automation and it drafts the config, shows it to you, and — when you
  reply "yes" — creates it in Home Assistant (voice gets a short spoken "…say yes
  to confirm"). Before anything is written, the draft is re-validated against Home
  Assistant's own automation schema and passed through a strict safety allow-list:
  it may only call everyday device, helper and notify services, and any draft that
  reaches for a shell command, a script runtime, a templated service name, a way to
  reproduce arbitrary entity states across other domains, or any service outside
  that set is refused — not created. Nothing is written unless the whole draft
  passes. Needs the Claude add-on ≥ 1.34.0.

## [1.1.1] - 2026-07-09

### Fixed

- **CI type-check (mypy strict) on 1.1.0.** The automation-draft rendering added in
  1.1.0 tripped strict typing: PyYAML had no type stubs, and the drafted-config
  argument wasn't narrowed from `dict | None` at the call boundary. Added the
  `types-PyYAML` stub to the test requirements and narrowed the value before use.
  No behavior change; internal only.

## [1.1.0] - 2026-07-09

### Added

- **Describe an automation in words and see it drafted (preview).** Ask Claude to
  create an automation ("create an automation that turns on the porch light at
  sunset") and it now drafts the full Home Assistant config and shows it to you as
  a YAML block you can read or copy — read-only, nothing is written yet. On voice
  the reply stays a short spoken summary (the YAML isn't read aloud). Needs the
  Claude add-on ≥ 1.34.0; with an older add-on nothing changes. Committing a draft
  with a confirmation is coming in a later release.

## [1.0.1] - 2026-07-09

### Fixed

- **Usage dashboard: the cost history was unreadable.** The example plotted API
  cost (USD, ~0–5) and token usage (thousands–millions) on one history graph;
  because a graph shares a single y-axis, the cost line was flattened to the
  bottom and effectively invisible. Cost and tokens are now split into two graphs,
  each auto-scaling to its own range. Also documented that the budget gauge is only
  meaningful when a daily budget is set on the add-on. Docs-only; re-copy the
  dashboard YAML from the README if you added it.

## [1.0.0] - 2026-07-09

First stable release. The integration has been in daily live use and is
feature-complete across chat, voice, camera vision, health checks and usage
reporting, at Home Assistant's **platinum** quality scale with 100% test
coverage. 1.0.0 marks the public surface below as stable — future changes keep it
backward-compatible or land in a new major.

### Stable surface

- **Conversation agent** — Claude as an Assist conversation entity that can read
  and (with confirmation) act on Home Assistant; benign low-risk actions run
  immediately, everything else is held for a plain yes/no confirmation.
- **Voice** — concise, spoken-friendly replies on voice turns (one short sentence,
  no markdown), with a one-click local Whisper + Piper Assist pipeline setup.
- **Camera vision** — Claude can look at an Assist-exposed camera a question
  clearly refers to.
- **Sensors** — Status, Chat health, Daily budget spend, Token usage today and
  Prompt API cost, plus a ready-made built-in-card **usage dashboard** (see the
  README).
- **Health checks & repairs** — proactive detection of the "chat can't see your
  home" failures, each with an actionable repair.
- **The `claude_ha.ask` action** and the shipped Claude chat card.

### Added

- **Usage dashboard** — a copy-paste Lovelace overview (cost, budget gauge, chat
  health, MCP state, token/cost history) built entirely from Home Assistant's
  built-in cards; no custom resource to install. Documented in the README.

### Documentation

- The Sensors section now lists all five sensors with their entity ids and the
  add-on version each needs.

## [0.1.17] - 2026-07-09

### Changed

- **The "Model Context Protocol Server unreachable" repair no longer flashes on a
  brief transient.** The add-on's connectivity signal can momentarily read
  "disconnected" for a single status poll (e.g. on a chat turn right after a
  restart) even though it is working. The integration now waits for two
  consecutive polls to agree before raising that repair, so a one-off blip no
  longer pops a scary error that then clears itself. A genuinely missing Model
  Context Protocol Server integration is still reported immediately — only the
  transient blip is debounced. (Defense-in-depth on top of the add-on's own
  root-cause fix in 1.30.0; no add-on update is required for this change.)

## [0.1.16] - 2026-07-09

### Added

- **Voice replies are now concise.** When a turn arrives by voice (a voice
  satellite, the companion-app microphone, or VoIP — anything Home Assistant
  will speak back through text-to-speech), the integration now tells the add-on
  the turn is spoken, so Claude answers in one short, natural sentence instead of
  a paragraph with markdown, lists or URLs that sound like noise aloud. Typed
  chat is unchanged. Voice confirmations were shortened to match — instead of a
  multi-line proposal ending in "Confirm? (yes/no)", a spoken turn now asks a
  brief "…Say yes to confirm." This needs the Claude add-on at version 1.28.0 or
  newer; with an older add-on the integration stays on its previous behaviour.

## [0.1.15] - 2026-07-05

### Fixed

- **No more spurious "Camera vision is on, but no cameras are exposed" repair right
  after a restart.** Like the earlier Model-Context-Protocol-Server case, the
  camera-exposure guard was evaluating before Home Assistant finished loading the
  camera entities, so it briefly saw zero exposed cameras and raised a repair that
  then cleared itself. It now waits until Home Assistant has fully started before
  concluding no cameras are exposed.

### Fixed

- **Camera vision now matches a camera's location even when the spelling differs
  by a space, hyphen or case.** A camera in an area named "Frontyard" was not
  matched when you said "front yard" (and, with two channels exposed, vision
  silently answered from state instead of looking). Matching is now
  separator-insensitive on both sides ("Frontyard" = "front yard" = "front-yard"),
  and a location embedded in parentheses in a long name (e.g. "G4 Instant (Front
  Yard) High Resolution Channel") is matched too. The exposed-only ceiling and the
  never-guess-between-cameras rule are unchanged. Resolving now also logs at debug
  level to make future diagnosis easy.

### Added

- **A "Daily budget spend" diagnostic sensor.** With a recent add-on (≥ 1.21.0)
  that reports a daily spend cap, `sensor.*_budget` shows today's spend, with the
  cap, remaining, fraction used and a soft "near the cap" flag as attributes — a
  glanceable indicator, never a repair. An unlimited cap leaves the cap-derived
  attributes empty; older add-ons leave the sensor unavailable.

### Changed

- **The request timeout now follows the add-on's own budget.** Instead of a fixed
  135 s, the client reads the add-on's reported prompt timeout (add-on ≥ 1.21.0)
  and keeps its own wall-clock a margin above it, so if you raise the add-on's
  timeout, a slow answer still arrives instead of being cut off client-side. It
  never drops below the 135 s floor, and falls back to it on older add-ons.

## [0.1.12] - 2026-07-05

### Fixed

- **Multi-channel cameras no longer confuse camera vision.** A UniFi-style camera
  exposes several channels (high/medium) of the same physical camera. If you
  exposed more than one, a visual question matched them all and the "never guess
  between cameras" rule declined — so nothing was sent. Channels of the *same*
  camera are now collapsed to one (the high-resolution one), so it resolves;
  genuinely different cameras still stay ambiguous.
- **Cameras named "… Resolution Channel" now match by location.** A camera whose
  name carries a channel suffix (e.g. "Front Yard High Resolution Channel") is now
  matched when you just say its location ("Front yard"), by also matching the name
  with that channel suffix stripped.

### Added

- **A "Chat health" diagnostic sensor.** When paired with a recent add-on
  (≥ 1.20.0), a new `sensor.*_chat_health` shows `ok` / `degraded` at a glance and
  carries the rolling counts as attributes — `recent`, `degraded` (reads that
  failed even after a retry), `recovered` (reads a retry quietly rescued), and
  `last_reason` (a short failure-reason token, never your prompt text). It's a soft
  indicator, deliberately **not** a repair, so occasional transient blips don't
  nag you. On older add-ons that don't report it, the sensor stays unavailable.

## [0.1.10] - 2026-07-05

### Added

- **A repair now tells you when camera vision is on but no camera is visible to
  Claude.** Home Assistant hides cameras from Assist by default (they count as
  security devices), so turning on "Let Claude look at cameras" did nothing until
  you also exposed a camera — with no hint why. The integration now raises a
  guided repair when vision is enabled but zero cameras are exposed to Assist,
  pointing you to the expose page. It clears itself once you expose one.

### Fixed

- **No more spurious "Claude can't reach the Model Context Protocol Server" repair
  right after a restart.** The health check treated the `mcp_server` integration
  as missing while Home Assistant was still starting it up, flashing a repair that
  cleared itself moments later. It now waits until Home Assistant has fully started
  before concluding the server is genuinely missing.

### Added

- **The conversation language is now sent to the add-on** (additive `language`
  field on `/api/prompt`, from `user_input.language`) so the add-on can localize
  its own server-authored messages — the "couldn't finish that response" apology
  and the daily-budget notice — to the user's language instead of always English.
  Backward-compatible: an add-on that doesn't use it simply ignores it, and a
  missing language falls back to English (needs the matching add-on release to see
  a localized message).

## [0.1.8] - 2026-07-05

### Fixed

- **Camera vision now recognises the camera by its location.** A visual question
  that named a camera by its **device name** or a registered **Assist alias**
  (e.g. "look at the Front yard camera") resolved to nothing, so no snapshot was
  ever sent — camera name matching only considered the entity's friendly name,
  area and floor. It now also matches the device name and the user's explicit
  aliases (English and Ukrainian). The Assist-exposed-only ceiling and the
  never-guess-between-cameras rule are unchanged. Confirmed against live Home
  Assistant; no add-on update required (works with add-on ≥ 1.17.0).
- **Request timeout raised 120 s → 135 s** so a read that the add-on (≥ 1.18.0)
  gracefully recovers or degrades right at its own 120 s budget delivers its
  friendly answer instead of being cut off by a client-side timeout. Normal reads
  finish well under this; the change only affects the rare at-the-ceiling case.

## [0.1.7] - 2026-07-04

### Added

- **Streaming replies**: the conversation agent now streams Claude's answer token
  by token instead of waiting for the whole response (add-on ≥ 1.17.0, NDJSON).
  Older add-ons that return a single JSON body still work — the client detects
  the response type. The hybrid auto/confirm behaviour is unchanged.
- **Camera vision** (opt-in, off by default; add-on ≥ 1.17.0): a new *Let Claude
  look at cameras* option. A clearly visual question sends one snapshot of an
  Assist-exposed camera to Claude, resolved by name/area/floor; ambiguous cases
  never guess. The integration passes only the camera entity id.

### Security

- A camera snapshot is only ever sent for a camera exposed to Assist
  (`async_should_expose`), only when vision is enabled and exactly one camera
  resolves. Streaming remains read-only; writes are never streamed.

## [0.1.6] - 2026-07-04

### Added

- **Health checks**: the integration now detects the "chat can't see your home"
  gaps — Claude not logged in, no HA token, the Model Context Protocol Server
  integration missing/unreachable, or nothing exposed to Assist — and raises a
  repair with the exact fix. Evaluated on each status poll (no Claude cost); the
  new **Check Claude health** button runs a deeper reachability probe. The status
  sensor gains `health`, `ha_mcp_connected` and `exposed_to_assist` attributes.
  Reachability needs the Claude Code add-on ≥ 1.14.0.
- **Local voice one-click**: a `claude_ha.setup_voice` action that installs and
  starts the Whisper (STT) and Piper (TTS) add-ons for a chosen language and
  creates an Assist pipeline wired to the Claude conversation agent.

## [0.1.5] - 2026-07-04

### Added

- **The conversation agent now acts on Home Assistant** (needs the Claude Code
  add-on ≥ 1.8.0): benign, low-risk actions run immediately; important ones are
  held and confirmed with a plain yes/no. Criticality is judged per action from
  live entity metadata (`risk.py`) — the model's risk hint is only advisory.
- Options flow: *auto-execute* toggle and an *always-confirm entities* list.
- `confirmation` ("auto"/"confirmed") on the client's write call.

### Security

- Auto-execution requires BOTH the model's `risk == "low"` AND the deterministic
  classifier clearing every target; confirmed writes replay only the stored,
  validated intents, never the new chat text.
- The classifier fails closed: it auto-runs only actions it can positively prove
  benign. A cover's device class is resolved from live state as well as the
  registry (registry-less garage doors are still caught); opaque-effect wrappers
  (scene/script/automation) always confirm; intents with empty targets or
  entity-routing `data` slots are never auto-executed; and malformed
  model-supplied intents are treated as critical instead of raising.

## [0.1.4] - 2026-07-03

### Fixed

- The discovered-add-on confirm step no longer renders a `{addon}` placeholder
  error — the add-on name is now passed as a `description_placeholders` value
  (previously only the flow title had it, so the step description was unfilled).

## [0.1.3] - 2026-07-03

### Added

- **Usage sensors** (needs the Claude Code add-on ≥ 1.7.0): *Token usage today*
  (input + output tokens, with the full `/api/usage` report as attributes) and
  *Prompt API cost* (total USD). Backed by a separate slow (~5 min) coordinator.
- `ha_mcp` attribute on the status sensor (from `/api/status`).

## [0.1.2] - 2026-07-03

### Added

- Bundled Lovelace **chat card** (`custom:claude-chat-card`), served by the
  integration itself — chat with Claude and Apply/Dismiss its proposals inline.
- Optional `notify` field on `claude_ha.ask`: when Claude proposes a change, send
  an actionable **Approve / Dismiss** mobile notification; Approve runs the
  confirmed write (with the proposal's intents) and logs it to the logbook.

## [0.1.1] - 2026-07-03

### Changed

- Split CI into per-workflow files (hassfest, hacs, lint, tests, secret-scan),
  each with least-privilege permissions.
- Reworked the README badge set and brand assets; added community health files
  (security policy, contributing guide, code of conduct, issue/PR templates,
  Dependabot).

## [0.1.0] - 2026-07-03

Initial release.

### Added

- Conversation agent (`conversation.claude_code`) that forwards HA Assist
  messages to Claude via the Claude Code add-on, running read-only and surfacing
  proposed state changes without executing them.
- `claude_ha.ask` action returning Claude's answer plus any proposal, the tools
  it used, and whether output was truncated; opt-in `write` mode that requires
  the user-confirmed intents echoed from a prior read-mode proposal.
- Status sensor exposing add-on readiness, add-on/Claude versions and the active
  model.
- Zero-touch setup via Supervisor discovery, with config-flow install/start of
  the add-on and a repair issue + fix flow when it is stopped.
- Diagnostics (bearer token redacted) and locally bundled brand assets.
- Full test suite (100% coverage), strict typing, and CI running hassfest, HACS
  validation, ruff, mypy, pytest and a secret scan.

[Unreleased]: https://github.com/LayerTM/claude-ha/compare/v1.20.1...HEAD
[1.20.1]: https://github.com/LayerTM/claude-ha/compare/v1.20.0...v1.20.1
[1.20.0]: https://github.com/LayerTM/claude-ha/compare/v1.19.1...v1.20.0
[1.19.1]: https://github.com/LayerTM/claude-ha/compare/v1.19.0...v1.19.1
[1.19.0]: https://github.com/LayerTM/claude-ha/compare/v1.18.2...v1.19.0
[1.18.2]: https://github.com/LayerTM/claude-ha/compare/v1.18.1...v1.18.2
[1.18.1]: https://github.com/LayerTM/claude-ha/compare/v1.18.0...v1.18.1
[1.18.0]: https://github.com/LayerTM/claude-ha/compare/v1.17.4...v1.18.0
[1.17.4]: https://github.com/LayerTM/claude-ha/compare/v1.17.3...v1.17.4
[1.17.3]: https://github.com/LayerTM/claude-ha/compare/v1.17.2...v1.17.3
[1.17.2]: https://github.com/LayerTM/claude-ha/compare/v1.17.1...v1.17.2
[1.17.1]: https://github.com/LayerTM/claude-ha/compare/v1.17.0...v1.17.1
[1.17.0]: https://github.com/LayerTM/claude-ha/compare/v1.16.0...v1.17.0
[1.16.0]: https://github.com/LayerTM/claude-ha/compare/v1.15.0...v1.16.0
[1.15.0]: https://github.com/LayerTM/claude-ha/compare/v1.14.0...v1.15.0
[1.14.0]: https://github.com/LayerTM/claude-ha/compare/v1.13.2...v1.14.0
[1.13.2]: https://github.com/LayerTM/claude-ha/compare/v1.13.1...v1.13.2
[1.13.1]: https://github.com/LayerTM/claude-ha/compare/v1.13.0...v1.13.1
[1.13.0]: https://github.com/LayerTM/claude-ha/compare/v1.12.0...v1.13.0
[1.12.0]: https://github.com/LayerTM/claude-ha/compare/v1.11.2...v1.12.0
[1.11.2]: https://github.com/LayerTM/claude-ha/compare/v1.11.1...v1.11.2
[1.11.1]: https://github.com/LayerTM/claude-ha/compare/v1.11.0...v1.11.1
[1.11.0]: https://github.com/LayerTM/claude-ha/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/LayerTM/claude-ha/compare/v1.9.2...v1.10.0
[1.9.2]: https://github.com/LayerTM/claude-ha/compare/v1.9.1...v1.9.2
[1.9.1]: https://github.com/LayerTM/claude-ha/compare/v1.9.0...v1.9.1
[1.9.0]: https://github.com/LayerTM/claude-ha/compare/v1.8.0...v1.9.0
[1.8.0]: https://github.com/LayerTM/claude-ha/compare/v1.7.2...v1.8.0
[1.7.2]: https://github.com/LayerTM/claude-ha/compare/v1.7.1...v1.7.2
[1.7.1]: https://github.com/LayerTM/claude-ha/compare/v1.7.0...v1.7.1
[1.7.0]: https://github.com/LayerTM/claude-ha/compare/v1.6.1...v1.7.0
[1.6.1]: https://github.com/LayerTM/claude-ha/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/LayerTM/claude-ha/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/LayerTM/claude-ha/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/LayerTM/claude-ha/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/LayerTM/claude-ha/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/LayerTM/claude-ha/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/LayerTM/claude-ha/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/LayerTM/claude-ha/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/LayerTM/claude-ha/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/LayerTM/claude-ha/compare/v0.1.17...v1.0.0
[0.1.17]: https://github.com/LayerTM/claude-ha/compare/v0.1.16...v0.1.17
[0.1.16]: https://github.com/LayerTM/claude-ha/compare/v0.1.15...v0.1.16
[0.1.15]: https://github.com/LayerTM/claude-ha/compare/v0.1.12...v0.1.15
[0.1.12]: https://github.com/LayerTM/claude-ha/compare/v0.1.10...v0.1.12
[0.1.10]: https://github.com/LayerTM/claude-ha/compare/v0.1.8...v0.1.10
[0.1.8]: https://github.com/LayerTM/claude-ha/compare/v0.1.7...v0.1.8
[0.1.7]: https://github.com/LayerTM/claude-ha/compare/v0.1.6...v0.1.7
[0.1.6]: https://github.com/LayerTM/claude-ha/compare/v0.1.5...v0.1.6
[0.1.5]: https://github.com/LayerTM/claude-ha/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/LayerTM/claude-ha/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/LayerTM/claude-ha/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/LayerTM/claude-ha/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/LayerTM/claude-ha/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/LayerTM/claude-ha/releases/tag/v0.1.0

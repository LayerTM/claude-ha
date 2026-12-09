"""What a write did to the home, read from the home's own state.

Home Assistant answers an intent once its service call is under way: it waits
a fraction of a second for the call to raise and then lets it finish in the
background (``ServiceIntentHandler``'s ``service_timeout``). So an action the
app reports as ``ok`` was accepted, not necessarily carried out — a device can
drop the command, or take two commands sent back to back out of order.

For a target whose state is on/off and that a write only turns on and off,
the state itself is the outcome. :class:`WriteWatch` follows those targets
from before the write is sent, and an action counts as done once its target
has shown every state asked of it, in the order asked. A target that has not
within :data:`SETTLE_SECONDS` of the answer is reported as not done, whatever
Home Assistant answered. Any other target keeps Home Assistant's answer: its
state does not say whether the action happened.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import replace
from types import TracebackType
from typing import Any, Final, Self

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import intent
from homeassistant.helpers.event import async_track_state_change_event

from .api import ActionOutcome

# The state each on/off intent leaves its target in.
EXPECTED_STATE: Final = {
    intent.INTENT_TURN_ON: STATE_ON,
    intent.INTENT_TURN_OFF: STATE_OFF,
}
# How long after the write's answer a target may take to show its state.
SETTLE_SECONDS = 5.0


class WriteWatch:
    """Follow the on/off targets of one write, from before it is sent."""

    def __init__(self, hass: HomeAssistant, intents: Iterable[dict[str, Any]]) -> None:
        """Note what each followable target is asked to become, in order."""
        self._hass = hass
        steps: dict[str, list[str]] = {}
        unfollowable: set[str] = set()
        for item in intents:
            expected = EXPECTED_STATE.get(str(item.get("intent")))
            for target in item.get("targets", []):
                if expected is None:
                    unfollowable.add(target)
                else:
                    steps.setdefault(target, []).append(expected)
        self._expected: dict[str, list[str]] = {}
        self._seen: dict[str, list[str | None]] = {}
        for target, asked in steps.items():
            state = hass.states.get(target)
            if target in unfollowable or state is None:
                continue
            if state.state not in (STATE_ON, STATE_OFF):
                continue
            self._expected[target] = asked
            self._seen[target] = [state.state]
        self._changed = asyncio.Event()
        self._unsubscribe: Callable[[], None] | None = None

    def __enter__(self) -> Self:
        """Start following the targets."""
        if self._expected:
            self._unsubscribe = async_track_state_change_event(
                self._hass, list(self._expected), self._on_change
            )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop following the targets."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        """Record a target's new state."""
        new_state = event.data["new_state"]
        self._seen[event.data["entity_id"]].append(
            None if new_state is None else new_state.state
        )
        self._changed.set()

    def _reached(self, target: str) -> bool:
        """Whether the target has shown every state asked of it, in order."""
        asked = self._expected[target]
        shown = 0
        for state in self._seen[target]:
            if shown < len(asked) and state == asked[shown]:
                shown += 1
        return shown == len(asked)

    async def async_outcome(
        self,
        actions: list[ActionOutcome] | None,
        intents: Iterable[dict[str, Any]],
        not_reached: Callable[[str], str],
    ) -> list[ActionOutcome]:
        """Return the write's actions with what the home showed applied.

        ``actions`` is the app's answer; ``None`` (a core that does not list
        them) is taken as every intent on every target accepted. The last
        accepted action on a target that never showed its asked states fails
        with ``not_reached(<the state it should have ended in>)``.
        """
        if actions is None:
            actions = [
                ActionOutcome(intent=str(item.get("intent")), target=target, ok=True)
                for item in intents
                for target in item.get("targets", [])
            ]
        failed = {action.target for action in actions if not action.ok}
        waiting = [target for target in self._expected if target not in failed]
        await self._settle(waiting)
        missed = {target for target in waiting if not self._reached(target)}
        last = {action.target: index for index, action in enumerate(actions)}
        return [
            replace(
                action,
                ok=False,
                error=not_reached(self._expected[action.target][-1]),
            )
            if action.target in missed and last[action.target] == index
            else action
            for index, action in enumerate(actions)
        ]

    async def _settle(self, targets: list[str]) -> None:
        """Wait until every target has reached its states, or the time is up."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SETTLE_SECONDS
        while not all(self._reached(target) for target in targets):
            self._changed.clear()
            try:
                async with asyncio.timeout_at(deadline):
                    await self._changed.wait()
            except TimeoutError:
                return

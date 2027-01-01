"""Command-gated execution for planned Dreame room dispatches."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .audit import async_call_robot_service
from .const import companion_entity_id
from .dispatch_plan import DispatchServiceCall, build_dispatch_plan
from .queue_core import (
    DispatchTracking,
    QueueError,
    QueueState,
    complete_current_room,
    current_item,
)
from .reconcile_core import Observation, room_key, unwashed_area
from .runtime import HaDreameRuntimeData
from .runtime_observation import normalize_signal, read_wash_settings
from .wash_policy import may_skip_dock


def current_room_dispatch_plan(
    hass: HomeAssistant,
    runtime_data: HaDreameRuntimeData,
    state: QueueState,
    retry_count: int = 0,
) -> tuple[DispatchServiceCall, ...]:
    """Plan the dispatch of a state's current room for the robot's observed mode."""
    item = current_item(state)
    if item is None:
        raise HomeAssistantError("No current room to dispatch")
    mode_state = hass.states.get(
        companion_entity_id(runtime_data.vacuum_entity_id, "select", "cleaning_mode")
    )
    try:
        return build_dispatch_plan(
            item,
            vacuum_entity_id=runtime_data.vacuum_entity_id,
            current_cleaning_mode=mode_state.state if mode_state is not None else None,
            retry_count=retry_count,
        )
    except QueueError as err:
        raise HomeAssistantError(str(err)) from err


def next_item_may_follow(
    hass: HomeAssistant,
    runtime_data: HaDreameRuntimeData,
    observation: Observation,
) -> bool:
    """Return whether the next item can be sent when the current one is done, without docking."""
    state = runtime_data.queue_state
    if state.dispatch is None:
        return False
    next_state = complete_current_room(state)
    next_item = current_item(next_state)
    if next_item is None:
        return False
    try:
        plan = current_room_dispatch_plan(hass, runtime_data, next_state)
    except HomeAssistantError:
        return False
    # Changing the cleaning mode or stored room settings is left for the dock.
    if len(plan) != 1:
        return False
    mode = hass.states.get(
        companion_entity_id(runtime_data.vacuum_entity_id, "select", "cleaning_mode")
    )
    return may_skip_dock(
        normalize_signal(mode.state if mode is not None else ""),
        read_wash_settings(hass, runtime_data.vacuum_entity_id),
        unwashed_area(observation, state.dispatch),
        next_item,
    )


async def async_dispatch_current_room(
    hass: HomeAssistant,
    runtime_data: HaDreameRuntimeData,
    next_state: QueueState,
    retry_count: int = 0,
    *,
    plan: tuple[DispatchServiceCall, ...] | None = None,
) -> None:
    """Publish next_state with fresh dispatch tracking, then dispatch its current room.

    Service handlers and state observers can run synchronously while the command is in
    flight. Publishing first keeps them from attributing fresh robot activity to the room
    that just finished. A rejected command restores the previous queue state.
    Callers that must validate before sending another command pass a plan built earlier.
    """
    if plan is None:
        plan = current_room_dispatch_plan(hass, runtime_data, next_state, retry_count)

    # A retry continues the same attempt: the robot may be on its way, so its room now says
    # nothing new about where it started.
    first_dispatch = next_state.dispatch if retry_count else None
    observation = runtime_data.observe(hass)
    start_room = room_key(observation) if first_dispatch is None else first_dispatch.start_room
    previous_queue_state = runtime_data.queue_state
    previous_dispatch = previous_queue_state.dispatch
    runtime_data.set_queue_state(
        replace(
            next_state,
            dispatch=DispatchTracking(
                last_command_at=datetime.now(UTC),
                dispatch_retry_count=retry_count,
                start_room=start_room,
                # The robot may still be out with a used mop; a wash resets this.
                unwashed_area_before=(
                    0
                    if previous_dispatch is None
                    else unwashed_area(observation, previous_dispatch)
                ),
            ),
        )
    )
    try:
        for planned_call in plan:
            await async_call_robot_service(
                hass,
                runtime_data,
                planned_call.domain,
                planned_call.service,
                dict(planned_call.data),
            )
    except Exception:
        runtime_data.set_queue_state(previous_queue_state)
        raise

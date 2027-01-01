"""Command-gated execution for planned Dreame room dispatches."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .audit import async_call_robot_service
from .const import companion_entity_id
from .dispatch_plan import DispatchServiceCall, build_room_dispatch_plan
from .queue_core import DispatchTracking, QueueError, QueueState, current_item
from .reconcile_core import room_key
from .runtime import HaDreameRuntimeData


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
        return build_room_dispatch_plan(
            item,
            vacuum_entity_id=runtime_data.vacuum_entity_id,
            current_cleaning_mode=mode_state.state if mode_state is not None else None,
            retry_count=retry_count,
        )
    except QueueError as err:
        raise HomeAssistantError(str(err)) from err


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
    start_room = (
        room_key(runtime_data.observe(hass))
        if first_dispatch is None
        else first_dispatch.start_room
    )
    previous_queue_state = runtime_data.queue_state
    runtime_data.set_queue_state(
        replace(
            next_state,
            dispatch=DispatchTracking(
                last_command_at=datetime.now(UTC),
                dispatch_retry_count=retry_count,
                start_room=start_room,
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

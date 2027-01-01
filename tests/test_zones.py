"""Tests for free rectangles on the map as queue items."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json

import pytest
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from custom_components.ha_dreame.const import DOMAIN, DREAME_VACUUM_DOMAIN
from custom_components.ha_dreame.dispatch_plan import DispatchServiceCall, build_dispatch_plan
from custom_components.ha_dreame.queue_core import (
    DispatchTracking,
    InvalidOperation,
    InvalidQueueData,
    QueueItem,
    add_room,
    add_zone,
    new_state,
    queue_state_from_dict,
    queue_state_to_dict,
    start_run,
)
from custom_components.ha_dreame.reconcile_core import Decision, Observation, decide

from .helpers import mock_entry, register_entity, set_dispatch

ZONE = (-1500, 200, 500, 1800)
NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def _zone_item(**changes: object) -> QueueItem:
    return replace(
        QueueItem(item_id="zone-1", room_id=None, room_name="Zone in Hall", zone=ZONE), **changes
    )


# ---------------------------------------------------------------- queue core


def test_add_zone_appends_a_pending_item_that_inherits_overrides() -> None:
    """Test a zone joins the queue like a room."""
    state = add_room(new_state(), room_id=1, room_name="Kitchen", overrides={"repeats": 2})

    state = add_zone(state, zone=ZONE, zone_name="Zone in Hall")

    item = state.items[-1]
    assert (item.room_id, item.room_name, item.zone) == (None, "Zone in Hall", ZONE)
    assert (item.status, item.overrides) == ("pending", {"repeats": 2})
    assert state.items[0].zone is None


def test_add_zone_sorts_its_corners() -> None:
    """Test a zone drawn from any corner is stored the same way."""
    state = add_zone(new_state(), zone=(500, 1800, -1500, 200), zone_name="Zone")

    assert state.items[0].zone == ZONE


@pytest.mark.parametrize("zone", [(0, 0, 100, 2000), (0, 0, 2000, 100), (5, 5, 5, 5)])
def test_add_zone_rejects_a_zone_the_robot_would_refuse(zone: tuple[int, int, int, int]) -> None:
    """Test a too small zone is refused when added, not when its turn comes."""
    with pytest.raises(InvalidOperation, match="Zone is too small"):
        add_zone(new_state(), zone=zone, zone_name="Zone")


def test_zone_round_trips_through_stored_data() -> None:
    """Test a queued zone survives a restart."""
    state = start_run(
        add_room(add_zone(new_state(), zone=ZONE, zone_name="Zone"), room_id=1, room_name="Kitchen")
    )

    stored = json.loads(json.dumps(queue_state_to_dict(state)))

    assert queue_state_from_dict(stored) == state


def test_queue_stored_before_zones_still_loads() -> None:
    """Test room items saved by an older version read as rooms."""
    state = add_room(new_state(), room_id=1, room_name="Kitchen")
    stored = queue_state_to_dict(state)
    del stored["items"][0]["zone"]

    assert queue_state_from_dict(stored) == state


@pytest.mark.parametrize("zone", [None, [1, 2, 3], [1, 2, 3, "4"], [1, 2, 3, True], "zone"])
def test_stored_item_without_room_or_valid_zone_is_rejected(zone: object) -> None:
    """Test damaged stored zones do not become queue items."""
    stored = queue_state_to_dict(add_zone(new_state(), zone=ZONE, zone_name="Zone"))
    stored["items"][0]["zone"] = zone

    with pytest.raises(InvalidQueueData):
        queue_state_from_dict(stored)


# ------------------------------------------------------------------ dispatch


def test_zone_dispatch_calls_clean_zone_with_its_overrides() -> None:
    """Test a zone is sent as coordinates with the same overrides as a room."""
    item = _zone_item(overrides={"suction_level": 1, "water_volume": 3, "repeats": 2})

    assert build_dispatch_plan(item, vacuum_entity_id="vacuum.robot") == (
        DispatchServiceCall(
            domain=DREAME_VACUUM_DOMAIN,
            service="vacuum_clean_zone",
            data={
                "entity_id": "vacuum.robot",
                "zone": list(ZONE),
                "repeats": 2,
                "suction_level": 1,
                "water_volume": 3,
            },
        ),
    )


def test_zone_dispatch_switches_cleaning_mode_first() -> None:
    """Test a zone also leaves a mode that an earlier app run set."""
    plan = build_dispatch_plan(
        _zone_item(), vacuum_entity_id="vacuum.robot", current_cleaning_mode="mopping"
    )

    assert [call.service for call in plan] == ["select_option", "vacuum_clean_zone"]


def test_zone_dispatch_skips_per_room_custom_cleaning() -> None:
    """Test advanced overrides inherited from a room, which are stored per segment, are left out."""
    plan = build_dispatch_plan(
        _zone_item(overrides={"cleaning_route": 2, "wetness_level": 20}),
        vacuum_entity_id="vacuum.robot",
    )

    assert [call.service for call in plan] == ["vacuum_clean_zone"]


# ----------------------------------------------------------------- reconcile


def _decide(seconds: float = 60, *, tracking: dict | None = None, **observed: object) -> Decision:
    values: dict = {
        "vacuum_state": "cleaning",
        "task_status": "zone_cleaning",
        "observed_room_id": 3,
        "observed_room_name": "Dining Room",
        "cleaning_progress": 40,
        **observed,
    }
    return decide(
        Observation(**values),
        _zone_item(status="running"),
        DispatchTracking(
            last_command_at=NOW,
            **{
                "task_status_cleared_since_dispatch": True,
                "start_room": "hall",
                **(tracking or {}),
            },
        ),
        seconds,
    )


def test_zone_is_confirmed_by_the_task_and_not_by_the_room() -> None:
    """Test zone cleaning in any room confirms the zone."""
    decision = _decide()

    assert decision.action == "hold"
    assert decision.tracking.active_room_confirmed_since_dispatch is True


def test_zone_is_not_confirmed_right_after_dispatch() -> None:
    """Test the status dreame_vacuum sets itself when it sends the command is not evidence."""
    decision = _decide(5)

    assert decision.action == "hold"
    assert decision.tracking.active_room_confirmed_since_dispatch is False


def test_confirmed_zone_completes() -> None:
    """Test a finished zone advances the queue wherever the robot then is."""
    decision = _decide(
        vacuum_state="docked",
        task_status="completed",
        tracking={"active_room_confirmed_since_dispatch": True},
    )

    assert decision.action == "complete"


def test_replayed_completion_right_after_dispatch_does_not_complete_a_zone() -> None:
    """Test the previous task's completion cannot finish a zone that has just been sent."""
    assert _decide(5, vacuum_state="docked", task_status="completed").action == "hold"


def test_completion_without_zone_cleaning_is_not_credited() -> None:
    """Test a zone the robot never reported cleaning needs attention."""
    decision = _decide(vacuum_state="docked", task_status="completed")

    assert decision.action == "fail"
    assert decision.fail_reason == "task_completed_unconfirmed_zone:observed_completed"


def test_room_cleaning_while_a_zone_is_expected_is_retried() -> None:
    """Test another kind of task is wrong even in the room the robot started from."""
    decision = _decide(task_status="room_cleaning", observed_room_name="Hall", observed_room_id=7)

    assert decision.action == "retry"


@pytest.mark.parametrize("task", ["zone_cleaning_paused", "zone_mopping_paused"])
def test_paused_zone_waits(task: str) -> None:
    """Test a paused zone waits for the user like a paused room."""
    decision = _decide(task_status=task, vacuum_state="paused")

    assert decision.reasons == ("vacuum_paused_waiting",)


def test_zone_waits_during_dock_prep() -> None:
    """Test washing the mop before a zone neither confirms nor retries it."""
    decision = _decide(is_dock_prep_state=True)

    assert decision.action == "hold"
    assert decision.tracking.active_room_confirmed_since_dispatch is False


# ------------------------------------------------------------ Home Assistant


async def _setup(hass: HomeAssistant):
    vacuum = register_entity(hass, "vacuum.robot")
    entry = mock_entry({"vacuum_entity_id": vacuum}, options={"allow_robot_commands": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _call(hass: HomeAssistant, entry, service: str, **data: object) -> dict:
    return await hass.services.async_call(
        DOMAIN,
        service,
        {"config_entry_id": entry.entry_id, **data},
        blocking=True,
        return_response=True,
    )


@pytest.mark.usefixtures("mock_dreame_vacuum_dependency")
async def test_zone_between_two_rooms_runs_through_the_queue(hass: HomeAssistant) -> None:
    """Test room, zone and room are dispatched in order through the public services."""
    sent: list[object] = []

    async def _record(call: ServiceCall) -> None:
        sent.append(call.data.get("segments") or call.data["zone"])

    hass.services.async_register(DREAME_VACUUM_DOMAIN, "vacuum_clean_segment", _record)
    hass.services.async_register(DREAME_VACUUM_DOMAIN, "vacuum_clean_zone", _record)
    entry = await _setup(hass)
    runtime = entry.runtime_data
    hass.states.async_set("vacuum.robot", "docked")
    hass.states.async_set("sensor.robot_task_status", "completed")

    await _call(hass, entry, "add_queue_room", room_id=1, room_name="Kitchen")
    response = await _call(
        hass, entry, "add_queue_zone", zone=[500, 1800, -1500, 200], zone_name="Zone in Hall"
    )
    await _call(hass, entry, "add_queue_room", room_id=2, room_name="Hall")
    snapshot = response["queue_items"][-1]
    assert (snapshot["room_id"], snapshot["room_name"], snapshot["zone"]) == (
        None,
        "Zone in Hall",
        list(ZONE),
    )
    assert response["queue_items"][0]["zone"] is None

    await _call(hass, entry, "start_queue")
    for task, room in (("room_cleaning", "Kitchen"), ("zone_cleaning", "Pantry")):
        hass.states.async_set("vacuum.robot", "cleaning")
        hass.states.async_set("sensor.robot_task_status", task)
        await hass.async_block_till_done()
        dispatch = runtime.queue_state.dispatch
        set_dispatch(
            runtime,
            replace(dispatch, last_command_at=dispatch.last_command_at - timedelta(minutes=5)),
        )
        hass.states.async_set("sensor.robot_current_room", room)
        await hass.async_block_till_done()
        hass.states.async_set("vacuum.robot", "returning")
        hass.states.async_set("sensor.robot_task_status", "completed")
        await hass.async_block_till_done()

    assert sent == [[1], list(ZONE), [2]]
    assert [item.status for item in runtime.queue_state.items] == [
        "completed",
        "completed",
        "running",
    ]


@pytest.mark.usefixtures("mock_dreame_vacuum_dependency")
async def test_add_queue_zone_rejects_bad_input(hass: HomeAssistant) -> None:
    """Test bad zones never reach the queue."""
    entry = await _setup(hass)

    with pytest.raises(vol.Invalid):
        await _call(hass, entry, "add_queue_zone", zone=[1, 2, 3], zone_name="Zone")
    with pytest.raises(vol.Invalid):
        await _call(hass, entry, "add_queue_zone", zone=list(ZONE), zone_name="")
    with pytest.raises(HomeAssistantError, match="Zone is too small"):
        await _call(hass, entry, "add_queue_zone", zone=[0, 0, 50, 50], zone_name="Zone")

    assert entry.runtime_data.queue_state.items == ()

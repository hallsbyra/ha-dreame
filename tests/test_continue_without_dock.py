"""Tests for sending the next queue item while the robot heads home from a finished one."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.ha_dreame.const import DOMAIN, DREAME_VACUUM_DOMAIN
from custom_components.ha_dreame.queue_core import (
    DispatchTracking,
    QueueItem,
    add_room,
    new_state,
    queue_state_from_dict,
    queue_state_to_dict,
    start_run,
)
from custom_components.ha_dreame.reconcile_core import (
    Decision,
    Observation,
    decide,
    unwashed_area,
)
from custom_components.ha_dreame.wash_policy import WashSettings, may_skip_dock

from .helpers import mock_entry, register_entity, set_dispatch

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
ROOM = QueueItem(item_id="room-1", room_id=1, room_name="Kitchen", status="running")
NEXT_ROOM = QueueItem(item_id="room-2", room_id=2, room_name="Hall")
NEXT_ZONE = QueueItem(item_id="zone-1", room_id=None, room_name="Zone", zone=(0, 0, 900, 900))
BY_AREA = WashSettings(enabled=True, frequency="by_area", area_limit=20)


# ---------------------------------------------------------------- wash policy


@pytest.mark.parametrize(
    ("mode", "wash", "unwashed", "item", "expected"),
    [
        ("sweeping_and_mopping", BY_AREA, 19, NEXT_ROOM, True),
        ("mopping", BY_AREA, 0, NEXT_ROOM, True),
        ("sweeping_and_mopping", BY_AREA, 20, NEXT_ROOM, False),
        ("sweeping_and_mopping", BY_AREA, 25, NEXT_ZONE, False),
        ("sweeping", BY_AREA, 99, NEXT_ROOM, True),
        ("sweeping_and_mopping", replace(BY_AREA, frequency="by_room"), 1, NEXT_ROOM, False),
        ("sweeping_and_mopping", replace(BY_AREA, frequency="by_room"), 1, NEXT_ZONE, True),
        ("sweeping_and_mopping", replace(BY_AREA, frequency="by_time"), 1, NEXT_ROOM, False),
        ("sweeping_and_mopping", replace(BY_AREA, enabled=False), 99, NEXT_ROOM, True),
        ("sweeping_and_mopping", replace(BY_AREA, enabled=None), 1, NEXT_ROOM, False),
        ("sweeping_and_mopping", replace(BY_AREA, area_limit=None), 1, NEXT_ROOM, False),
        ("mopping_after_sweeping", BY_AREA, 1, NEXT_ROOM, False),
        ("", BY_AREA, 1, NEXT_ROOM, False),
    ],
)
def test_the_robots_own_wash_settings_decide(
    mode: str, wash: WashSettings, unwashed: int, item: QueueItem, expected: bool
) -> None:
    """Test the mop is still washed as often as the user set, and unknown settings dock."""
    assert may_skip_dock(mode, wash, unwashed, item) is expected


# ------------------------------------------------------------------ reconcile


def _decide(
    seconds: float = 300,
    *,
    may_continue: bool = True,
    tracking: dict | None = None,
    item: QueueItem = ROOM,
    **observed: object,
) -> Decision:
    values: dict = {
        "vacuum_state": "returning",
        "task_status": "room_cleaning",
        "observed_room_id": 1,
        "observed_room_name": "Kitchen",
        "cleaning_progress": 100,
        "is_heading_home": True,
        "cleaned_area": 12,
        **observed,
    }
    values_tracking = {
        "task_status_cleared_since_dispatch": True,
        "active_room_confirmed_since_dispatch": True,
        **(tracking or {}),
    }
    return decide(
        Observation(**values),
        item,
        DispatchTracking(last_command_at=NOW, **values_tracking),
        seconds,
        may_continue=may_continue,
    )


def test_a_finished_room_is_completed_on_the_way_home() -> None:
    """Test the queue does not wait for the dock when the next item can follow."""
    decision = _decide()

    assert decision.action == "complete"
    assert decision.reasons == ("finished_continue_without_dock",)


@pytest.mark.parametrize(
    "changes",
    [
        {"may_continue": False},
        {"cleaning_progress": 95},
        {"cleaning_progress": None},
        {"is_heading_home": False},
        {"task_status": "room_cleaning_paused"},
        {"task_status": ""},
        {"vacuum_state": "cleaning"},
        {"seconds": 5},
        {"tracking": {"active_room_confirmed_since_dispatch": False}},
        {"vacuum_error_code": "brush"},
        {"water_tank_block_reason": "dirty_water_tank_not_ready"},
    ],
)
def test_anything_but_a_finished_room_waits(changes: dict) -> None:
    """Test charging, washing, problems and doubt never advance the queue on the way home."""
    assert _decide(**changes).action == "hold"


def test_a_replayed_completion_does_not_finish_a_room_confirmed_at_once() -> None:
    """Test the previous task's completion, seconds after a room sent to where the robot is."""
    decision = _decide(3, vacuum_state="cleaning", task_status="completed", is_heading_home=False)

    assert decision.action == "hold"
    assert decision.reasons == ("task_status_completed_just_dispatched_waiting",)


def test_area_since_the_last_wash_is_counted_over_several_items() -> None:
    """Test area carried from earlier items adds up until the mop is washed."""
    tracking = DispatchTracking(last_command_at=NOW, unwashed_area_before=15)
    assert unwashed_area(Observation(cleaned_area=4), tracking) == 19
    assert unwashed_area(Observation(), tracking) == 15

    washing = decide(
        Observation(
            vacuum_state="cleaning",
            task_status="room_cleaning",
            is_dock_prep_state=True,
            cleaned_area=4,
        ),
        ROOM,
        tracking,
        300,
    ).tracking

    assert unwashed_area(Observation(cleaned_area=4), washing) == 0
    assert unwashed_area(Observation(cleaned_area=9), washing) == 5


def test_wash_tracking_round_trips_and_older_stores_still_load() -> None:
    """Test the counted area survives a restart."""
    state = start_run(add_room(new_state(), room_id=1, room_name="Kitchen"))
    state = replace(
        state,
        dispatch=DispatchTracking(last_command_at=NOW, unwashed_area_before=7, area_at_wash=3),
    )
    stored = queue_state_to_dict(state)
    assert queue_state_from_dict(stored) == state

    del stored["dispatch"]["unwashed_area_before"], stored["dispatch"]["area_at_wash"]
    loaded = queue_state_from_dict(stored).dispatch
    assert loaded is not None
    assert (loaded.unwashed_area_before, loaded.area_at_wash) == (0, 0)


# ------------------------------------------------------------- Home Assistant


class _Robot:
    """A robot driven by its Home Assistant states."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self.hass = hass
        self.entry = entry
        self.sent: list[object] = []

        async def _record(call: ServiceCall) -> None:
            self.sent.append(call.data.get("segments") or call.data["zone"])

        hass.services.async_register(DREAME_VACUUM_DOMAIN, "vacuum_clean_segment", _record)
        hass.services.async_register(DREAME_VACUUM_DOMAIN, "vacuum_clean_zone", _record)
        hass.states.async_set("select.robot_cleaning_mode", "sweeping_and_mopping")
        hass.states.async_set("switch.robot_self_clean", "on")
        hass.states.async_set("select.robot_self_clean_frequency", "by_area")
        hass.states.async_set("number.robot_self_clean_area", "20")
        self.dock()

    def dock(self) -> None:
        self.hass.states.async_set("vacuum.robot", "docked")
        self.hass.states.async_set("sensor.robot_state", "charging")
        self.hass.states.async_set("sensor.robot_task_status", "completed")

    async def call(self, service: str, **data: object) -> None:
        await self.hass.services.async_call(
            DOMAIN, service, {"config_entry_id": self.entry.entry_id, **data}, blocking=True
        )

    async def clean(self, room: str, area: int, task: str = "room_cleaning") -> None:
        """Clean the dispatched item until it is done and the robot turns home."""
        states = self.hass.states
        states.async_set("vacuum.robot", "cleaning")
        states.async_set("sensor.robot_state", "sweeping_and_mopping")
        states.async_set("sensor.robot_cleaning_progress", "0")
        states.async_set("sensor.robot_task_status", task)
        states.async_set("sensor.robot_current_room", "Doorway")
        await self.hass.async_block_till_done()
        runtime = self.entry.runtime_data
        dispatch = runtime.queue_state.dispatch
        set_dispatch(
            runtime,
            replace(dispatch, last_command_at=dispatch.last_command_at - timedelta(minutes=5)),
        )
        states.async_set("sensor.robot_current_room", room)
        states.async_set("sensor.robot_cleaned_area", str(area))
        await self.hass.async_block_till_done()
        # The order of one coordinator update: the vacuum entity first, then its sensors.
        states.async_set("vacuum.robot", "returning")
        states.async_set("sensor.robot_state", "returning")
        states.async_set("sensor.robot_cleaning_progress", "100")
        await self.hass.async_block_till_done()

    @property
    def statuses(self) -> list[str]:
        return [item.status for item in self.entry.runtime_data.queue_state.items]


@pytest.fixture
async def robot(hass: HomeAssistant, mock_dreame_vacuum_dependency: None) -> _Robot:
    vacuum = register_entity(hass, "vacuum.robot")
    entry = mock_entry({"vacuum_entity_id": vacuum}, options={"allow_robot_commands": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return _Robot(hass, entry)


async def test_items_follow_each_other_until_the_mop_needs_washing(robot: _Robot) -> None:
    """Test the next item is sent on the way home until the wash area is used up."""
    await robot.call("add_queue_room", room_id=1, room_name="Kitchen")
    await robot.call("add_queue_zone", zone=[0, 0, 900, 900], zone_name="Zone")
    await robot.call("add_queue_room", room_id=2, room_name="Hall")
    await robot.call("add_queue_room", room_id=3, room_name="Pantry")
    await robot.call("start_queue")

    await robot.clean("Kitchen", 12)
    assert robot.sent == [[1], [0, 0, 900, 900]]
    await robot.clean("Kitchen", 1, "zone_cleaning")
    assert robot.sent[2:] == [[2]]
    await robot.clean("Hall", 8)

    # 21 square meters since the last wash: the next room waits for the dock.
    assert robot.sent[3:] == []
    assert robot.statuses == ["completed", "completed", "running", "pending"]
    robot.dock()
    await robot.hass.async_block_till_done()
    assert robot.sent[3:] == [[3]]


async def test_a_replayed_completion_after_following_on_is_ignored(
    robot: _Robot, hass: HomeAssistant
) -> None:
    """Test the old task's completion, seen live two seconds after the command."""
    await robot.call("add_queue_zone", zone=[0, 0, 900, 900], zone_name="Zone")
    await robot.call("add_queue_room", room_id=1, room_name="Kitchen")
    await robot.call("start_queue")
    await robot.clean("Kitchen", 1, "zone_cleaning")
    assert robot.statuses == ["completed", "running"]

    hass.states.async_set("vacuum.robot", "cleaning")
    for task in ("room_cleaning", "completed", "room_cleaning"):
        hass.states.async_set("sensor.robot_task_status", task)
        await hass.async_block_till_done()

    assert robot.statuses == ["completed", "running"]


async def test_another_cleaning_mode_goes_by_the_dock(robot: _Robot) -> None:
    """Test an item that needs another mode is not sent while the robot is out."""
    await robot.call("add_queue_room", room_id=1, room_name="Kitchen")
    await robot.call("add_queue_zone", zone=[0, 0, 900, 900], zone_name="Zone")
    zone = robot.entry.runtime_data.queue_state.items[-1]
    await robot.call(
        "update_queue_item_overrides", item_id=zone.item_id, overrides={"water_volume": 0}
    )
    await robot.call("start_queue")

    await robot.clean("Kitchen", 5)

    assert robot.sent == [[1]]
    assert robot.statuses == ["running", "pending"]


async def test_the_last_item_completes_in_the_dock(robot: _Robot) -> None:
    """Test a run with nothing left still ends when the robot is home."""
    await robot.call("add_queue_room", room_id=1, room_name="Kitchen")
    await robot.call("start_queue")

    await robot.clean("Kitchen", 5)

    assert robot.entry.runtime_data.queue_state.run_state == "running"
    robot.dock()
    await robot.hass.async_block_till_done()
    assert robot.entry.runtime_data.queue_state.run_state == "completed"

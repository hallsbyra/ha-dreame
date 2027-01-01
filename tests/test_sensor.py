"""Tests for HA Dreame sensor entities."""

import pytest

from homeassistant.const import ATTR_FRIENDLY_NAME, EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.ha_dreame.const import (
    ATTR_COMPLETED_ITEMS,
    ATTR_ITEM_ID,
    ATTR_OVERRIDES,
    ATTR_PENDING_ITEMS,
    ATTR_QUEUE_ITEMS,
    ATTR_RESULT,
    ATTR_RUNNING_ITEMS,
    ATTR_STATUS,
    ATTR_TOTAL_ITEMS,
    CONF_ALLOW_ROBOT_COMMANDS,
    CONF_CONFIG_ENTRY_ID,
    CONF_ITEM_ID,
    CONF_NEW_POSITION,
    CONF_OVERRIDES,
    CONF_ROOM_ID,
    CONF_ROOM_NAME,
    CONF_VACUUM_ENTITY_ID,
    CONF_ZONE,
    DOMAIN,
    DREAME_VACUUM_DOMAIN,
    SERVICE_ADD_QUEUE_ROOM,
    SERVICE_CANCEL_QUEUE,
    SERVICE_CLEAR_PENDING_QUEUE,
    SERVICE_MOVE_QUEUE_ITEM,
    SERVICE_REMOVE_QUEUE_ITEM,
    SERVICE_SKIP_CURRENT_ROOM,
    SERVICE_START_QUEUE,
    SERVICE_UPDATE_QUEUE_ITEM_OVERRIDES,
    SENSOR_QUEUE_STATUS,
    TITLE,
)
from custom_components.ha_dreame.queue_core import add_room, start_run

pytestmark = pytest.mark.usefixtures("mock_dreame_vacuum_dependency")


def _register_vacuum(hass: HomeAssistant, entity_id: str = "vacuum.dreame_robot") -> str:
    """Register a Dreame vacuum and return its entity id."""
    domain, object_id = entity_id.split(".", maxsplit=1)
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        domain,
        DREAME_VACUUM_DOMAIN,
        "robot-1",
        suggested_object_id=object_id,
    )
    return entry.entity_id


async def test_queue_status_sensor_exposes_initial_queue_state(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor exposes the initial empty queue state."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state is not None
    assert state.state == "idle"
    assert state.attributes[ATTR_FRIENDLY_NAME] == "HA Dreame Queue Status"
    assert state.attributes[CONF_ALLOW_ROBOT_COMMANDS] is False
    assert "auto_reconcile_enabled" not in state.attributes
    assert state.attributes[CONF_CONFIG_ENTRY_ID] == entry.entry_id
    assert state.attributes[CONF_VACUUM_ENTITY_ID] == vacuum_entity_id
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 0
    assert state.attributes[ATTR_QUEUE_ITEMS] == []
    assert state.attributes["allowed_actions"] == []
    assert state.attributes["blocked_reasons"] == {
        SERVICE_START_QUEUE: "queue_empty",
        "resume_queue": "not_running",
        SERVICE_SKIP_CURRENT_ROOM: "not_running",
        SERVICE_CANCEL_QUEUE: "commands_disabled",
    }


async def test_queue_status_sensor_has_stable_unique_id(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor unique id is based on the config entry."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry_entry = er.async_get(hass).async_get("sensor.ha_dreame_queue_status")

    assert registry_entry is not None
    assert registry_entry.config_entry_id == entry.entry_id
    assert registry_entry.platform == DOMAIN
    assert registry_entry.unique_id == f"{entry.entry_id}_{SENSOR_QUEUE_STATUS}"


async def test_queue_status_sensor_updates_when_runtime_queue_state_changes(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to runtime queue state updates."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    queued_state = add_room(
        entry.runtime_data.queue_state,
        room_id=1,
        room_name="Room 1",
    )
    running_state = start_run(queued_state)
    entry.runtime_data.set_queue_state(running_state)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "running"
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 1
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS] == [
        {
            ATTR_ITEM_ID: running_state.items[0].item_id,
            ATTR_OVERRIDES: {},
            ATTR_RESULT: None,
            ATTR_STATUS: "running",
            CONF_ROOM_ID: 1,
            CONF_ROOM_NAME: "Room 1",
            CONF_ZONE: None,
        }
    ]


async def test_queue_status_sensor_updates_when_add_queue_room_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the add queue room service."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 7,
            CONF_ROOM_NAME: "Room 7",
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "idle"
    assert state.attributes[ATTR_PENDING_ITEMS] == 1
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_ID] == 7
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_NAME] == "Room 7"
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_STATUS] == "pending"
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_ITEM_ID]


async def test_queue_status_sensor_updates_when_remove_queue_item_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the remove queue item service."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 7,
            CONF_ROOM_NAME: "Room 7",
        },
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 8,
            CONF_ROOM_NAME: "Room 8",
        },
        blocking=True,
    )
    removed_item_id = entry.runtime_data.queue_state.items[0].item_id

    await hass.services.async_call(
        DOMAIN,
        SERVICE_REMOVE_QUEUE_ITEM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ITEM_ID: removed_item_id,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "idle"
    assert state.attributes[ATTR_PENDING_ITEMS] == 1
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_ID] == 8
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_NAME] == "Room 8"


async def test_queue_status_sensor_updates_when_move_queue_item_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the move queue item service."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for room_id, room_name in ((7, "Room 7"), (8, "Room 8"), (9, "Room 9")):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADD_QUEUE_ROOM,
            {
                CONF_CONFIG_ENTRY_ID: entry.entry_id,
                CONF_ROOM_ID: room_id,
                CONF_ROOM_NAME: room_name,
            },
            blocking=True,
        )

    moved_item_id = entry.runtime_data.queue_state.items[0].item_id
    await hass.services.async_call(
        DOMAIN,
        SERVICE_MOVE_QUEUE_ITEM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ITEM_ID: moved_item_id,
            CONF_NEW_POSITION: 2,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "idle"
    assert state.attributes[ATTR_PENDING_ITEMS] == 3
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 3
    assert [item[CONF_ROOM_NAME] for item in state.attributes[ATTR_QUEUE_ITEMS]] == [
        "Room 8",
        "Room 9",
        "Room 7",
    ]


async def test_queue_status_sensor_updates_when_clear_pending_queue_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the clear pending queue service."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for room_id, room_name in ((7, "Room 7"), (8, "Room 8")):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADD_QUEUE_ROOM,
            {
                CONF_CONFIG_ENTRY_ID: entry.entry_id,
                CONF_ROOM_ID: room_id,
                CONF_ROOM_NAME: room_name,
            },
            blocking=True,
        )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_CLEAR_PENDING_QUEUE,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "idle"
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 0
    assert state.attributes[ATTR_QUEUE_ITEMS] == []


async def test_queue_status_sensor_updates_when_update_overrides_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to queue item override updates."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 7,
            CONF_ROOM_NAME: "Room 7",
        },
        blocking=True,
    )
    item_id = entry.runtime_data.queue_state.items[0].item_id
    overrides = {
        "cleaning_mode": "vacuum",
        "repeats": 2,
        "suction_level": "turbo",
    }

    await hass.services.async_call(
        DOMAIN,
        SERVICE_UPDATE_QUEUE_ITEM_OVERRIDES,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ITEM_ID: item_id,
            CONF_OVERRIDES: overrides,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "idle"
    assert state.attributes[ATTR_PENDING_ITEMS] == 1
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_ITEM_ID] == item_id
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_OVERRIDES] == overrides


async def test_queue_status_sensor_updates_when_start_queue_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the start queue service."""
    vacuum_entity_id = _register_vacuum(hass)

    async def _clean_segment(call: ServiceCall) -> None:
        return None

    hass.services.async_register(
        DREAME_VACUUM_DOMAIN,
        "vacuum_clean_segment",
        _clean_segment,
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
        options={CONF_ALLOW_ROBOT_COMMANDS: True},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(vacuum_entity_id, "docked")

    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 7,
            CONF_ROOM_NAME: "Room 7",
        },
        blocking=True,
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_START_QUEUE,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "running"
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 1
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_STATUS] == "running"
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_ID] == 7
    assert state.attributes[ATTR_QUEUE_ITEMS][0][CONF_ROOM_NAME] == "Room 7"


async def test_queue_status_sensor_updates_when_cancel_queue_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the cancel queue service."""
    vacuum_entity_id = _register_vacuum(hass)

    async def _clean_segment(call: ServiceCall) -> None:
        return None

    async def _return_to_base(call: ServiceCall) -> None:
        return None

    async def _stop(call: ServiceCall) -> None:
        return None

    hass.services.async_register(
        DREAME_VACUUM_DOMAIN,
        "vacuum_clean_segment",
        _clean_segment,
    )
    hass.services.async_register("vacuum", "return_to_base", _return_to_base)
    hass.services.async_register("vacuum", "stop", _stop)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
        options={CONF_ALLOW_ROBOT_COMMANDS: True},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(vacuum_entity_id, "docked")

    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {
            CONF_CONFIG_ENTRY_ID: entry.entry_id,
            CONF_ROOM_ID: 7,
            CONF_ROOM_NAME: "Room 7",
        },
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        SERVICE_START_QUEUE,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_CANCEL_QUEUE,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "canceled"
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 0
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 1
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_STATUS] == "canceled"
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_RESULT] == "canceled_by_user"


async def test_queue_status_sensor_updates_when_skip_current_room_service_runs(
    hass: HomeAssistant,
) -> None:
    """Test the queue status sensor reacts to the skip current room service."""
    vacuum_entity_id = _register_vacuum(hass)

    async def _clean_segment(call: ServiceCall) -> None:
        return None

    async def _stop(call: ServiceCall) -> None:
        return None

    hass.services.async_register(
        DREAME_VACUUM_DOMAIN,
        "vacuum_clean_segment",
        _clean_segment,
    )
    hass.services.async_register("vacuum", "stop", _stop)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
        options={CONF_ALLOW_ROBOT_COMMANDS: True},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(vacuum_entity_id, "docked")

    for room_id, room_name in ((7, "Room 7"), (8, "Room 8")):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADD_QUEUE_ROOM,
            {
                CONF_CONFIG_ENTRY_ID: entry.entry_id,
                CONF_ROOM_ID: room_id,
                CONF_ROOM_NAME: room_name,
            },
            blocking=True,
        )
    await hass.services.async_call(
        DOMAIN,
        SERVICE_START_QUEUE,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SKIP_CURRENT_ROOM,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id},
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")

    assert state.state == "running"
    assert state.attributes[ATTR_PENDING_ITEMS] == 0
    assert state.attributes[ATTR_RUNNING_ITEMS] == 1
    assert state.attributes[ATTR_COMPLETED_ITEMS] == 0
    assert state.attributes[ATTR_TOTAL_ITEMS] == 2
    assert [item[ATTR_STATUS] for item in state.attributes[ATTR_QUEUE_ITEMS]] == [
        "skipped",
        "running",
    ]
    assert state.attributes[ATTR_QUEUE_ITEMS][0][ATTR_RESULT] == "skip_pressed"
    assert state.attributes[ATTR_QUEUE_ITEMS][1][CONF_ROOM_ID] == 8


async def test_unload_entry_marks_queue_status_sensor_unavailable(
    hass: HomeAssistant,
) -> None:
    """Test unloading an entry marks its queue status sensor unavailable."""
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ha_dreame_queue_status") is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.ha_dreame_queue_status").state == STATE_UNAVAILABLE


async def _setup_commanded_entry_with_room(
    hass: HomeAssistant, options: dict[str, object] | None = None
) -> tuple[str, MockConfigEntry]:
    vacuum_entity_id = _register_vacuum(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TITLE,
        data={CONF_VACUUM_ENTITY_ID: vacuum_entity_id},
        options={CONF_ALLOW_ROBOT_COMMANDS: True, **(options or {})},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(vacuum_entity_id, "docked")
    hass.states.async_set("sensor.dreame_robot_task_status", "completed")
    await hass.services.async_call(
        DOMAIN,
        SERVICE_ADD_QUEUE_ROOM,
        {CONF_CONFIG_ENTRY_ID: entry.entry_id, CONF_ROOM_ID: 7, CONF_ROOM_NAME: "Room 7"},
        blocking=True,
    )
    await hass.async_block_till_done()
    return vacuum_entity_id, entry


async def test_queue_status_sensor_publishes_what_the_user_may_do_now(
    hass: HomeAssistant,
) -> None:
    """Test the sensor recomputes allowed actions when the robot changes, not only the queue."""
    vacuum_entity_id, _ = await _setup_commanded_entry_with_room(hass)

    state = hass.states.get("sensor.ha_dreame_queue_status")
    assert state.attributes["allowed_actions"] == [SERVICE_START_QUEUE, SERVICE_CANCEL_QUEUE]
    assert SERVICE_START_QUEUE not in state.attributes["blocked_reasons"]

    hass.states.async_set("sensor.dreame_robot_task_status", "room_cleaning")
    await hass.async_block_till_done()
    state = hass.states.get("sensor.ha_dreame_queue_status")
    assert state.attributes["allowed_actions"] == [SERVICE_CANCEL_QUEUE]
    assert state.attributes["blocked_reasons"][SERVICE_START_QUEUE] == "robot_busy"

    hass.states.async_set("sensor.dreame_robot_task_status", "completed")
    hass.states.async_set(vacuum_entity_id, STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.ha_dreame_queue_status")
    assert state.attributes["blocked_reasons"][SERVICE_START_QUEUE] == "robot_unavailable"

    hass.states.async_set(vacuum_entity_id, "docked")
    hass.states.async_set("sensor.dreame_robot_clean_water_tank_status", "low_water")
    await hass.async_block_till_done()
    state = hass.states.get("sensor.ha_dreame_queue_status")
    assert state.attributes["allowed_actions"] == [SERVICE_START_QUEUE, SERVICE_CANCEL_QUEUE]


async def test_queue_status_sensor_follows_configured_observation_entities(
    hass: HomeAssistant,
) -> None:
    """Test the sensor listens to explicitly configured companion sensors."""
    await _setup_commanded_entry_with_room(
        hass, {"task_status_entity_id": "sensor.robot_custom_task_status"}
    )

    hass.states.async_set("sensor.robot_custom_task_status", "room_cleaning")
    await hass.async_block_till_done()

    state = hass.states.get("sensor.ha_dreame_queue_status")
    assert state.attributes["blocked_reasons"][SERVICE_START_QUEUE] == "robot_busy"


async def test_queue_status_sensor_writes_only_when_allowed_actions_change(
    hass: HomeAssistant,
) -> None:
    """Test robot state noise that does not change what is allowed does not write state."""
    vacuum_entity_id, _ = await _setup_commanded_entry_with_room(hass)
    events = async_capture_events(hass, EVENT_STATE_CHANGED)

    hass.states.async_set("sensor.dreame_robot_cleaning_progress", "12")
    hass.states.async_set(vacuum_entity_id, "idle")
    hass.states.async_set("sensor.dreame_robot_current_room", "Hall", {"room_id": 2})
    await hass.async_block_till_done()

    assert [
        event for event in events if event.data["entity_id"] == "sensor.ha_dreame_queue_status"
    ] == []

    hass.states.async_set(vacuum_entity_id, "returning")
    await hass.async_block_till_done()

    assert [
        event.data["new_state"].attributes["blocked_reasons"][SERVICE_START_QUEUE]
        for event in events
        if event.data["entity_id"] == "sensor.ha_dreame_queue_status"
    ] == ["robot_busy"]

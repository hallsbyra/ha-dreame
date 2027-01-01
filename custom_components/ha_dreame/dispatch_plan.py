"""Pure Dreame room and zone dispatch planning."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .const import DREAME_VACUUM_DOMAIN, companion_entity_id
from .profile_core import InvalidProfile, derive_cleaning_profile
from .queue_core import InvalidOperation, QueueItem

ADVANCED_CUSTOM_CLEANING_KEYS = (
    "custom_mopping_route",
    "cleaning_route",
    "wetness_level",
    "mop_temperature",
    "mop_pressure",
)
REMOVED_OVERRIDE_KEYS = {"deep_cleaning"}
# Resolved profile mode -> dreame_vacuum cleaning-mode select options that satisfy it.
CLEANING_MODE_OPTIONS: dict[int, tuple[str, ...]] = {
    0: ("sweeping",),
    1: ("mopping",),
    2: ("sweeping_and_mopping", "mopping_after_sweeping"),
}
KNOWN_CLEANING_MODE_OPTIONS = frozenset(
    option for options in CLEANING_MODE_OPTIONS.values() for option in options
)


@dataclass(frozen=True, slots=True)
class DispatchServiceCall:
    """One planned Home Assistant service call."""

    domain: str
    service: str
    data: dict[str, Any]


def build_dispatch_plan(
    item: QueueItem,
    *,
    vacuum_entity_id: str,
    retry_count: int = 0,
    current_cleaning_mode: str | None = None,
) -> tuple[DispatchServiceCall, ...]:
    """Build planned Dreame service-call payloads for one queue item."""
    effective = {
        key: value
        for key, value in item.overrides.items()
        if value is not None and key not in REMOVED_OVERRIDE_KEYS
    }

    resolved_route = _int_or_none(effective.get("cleaning_route"))
    if resolved_route is None:
        resolved_route = _int_or_none(effective.get("route"))
    if resolved_route is not None:
        effective["cleaning_route"] = resolved_route

    try:
        profile = derive_cleaning_profile(effective)
    except InvalidProfile as err:
        raise InvalidOperation(str(err)) from err

    calls: list[DispatchServiceCall] = []
    # The robot's cleaning mode is global and survives app-started runs, so a
    # mop-only zone clean would otherwise make the next queued room mop only.
    # An unobserved mode is absence of evidence and is left untouched.
    observed_mode = str(current_cleaning_mode or "").strip().lower()
    wanted_modes = CLEANING_MODE_OPTIONS[profile.cleaning_mode]
    if observed_mode in KNOWN_CLEANING_MODE_OPTIONS and observed_mode not in wanted_modes:
        mode_entity_id = companion_entity_id(vacuum_entity_id, "select", "cleaning_mode")
        calls.append(
            DispatchServiceCall(
                domain="select",
                service="select_option",
                data={"entity_id": mode_entity_id, "option": wanted_modes[0]},
            )
        )

    has_advanced_override = any(
        effective.get(key) is not None for key in ADVANCED_CUSTOM_CLEANING_KEYS
    )
    repeats = _int_or_none(effective.get("repeats"))

    # Custom cleaning is stored per segment on the robot, so it does not apply to a zone.
    if has_advanced_override and retry_count == 0 and item.room_id is not None:
        if repeats is None:
            raise InvalidOperation("Advanced overrides require repeats")

        custom_payload: dict[str, Any] = {
            "entity_id": vacuum_entity_id,
            "segment_id": [item.room_id],
            "suction_level": [int(profile.custom_suction_level)],
            "water_volume": [int(profile.custom_water_volume)],
            "repeats": [repeats],
        }
        for key in ADVANCED_CUSTOM_CLEANING_KEYS:
            value = _int_or_none(effective.get(key))
            if value is not None:
                custom_payload[key] = [value]

        calls.append(
            DispatchServiceCall(
                domain=DREAME_VACUUM_DOMAIN,
                service="vacuum_set_custom_cleaning",
                data=custom_payload,
            )
        )

    clean_payload: dict[str, Any] = {"entity_id": vacuum_entity_id}
    if item.zone is not None:
        service = "vacuum_clean_zone"
        clean_payload["zone"] = list(item.zone)
    else:
        service = "vacuum_clean_segment"
        clean_payload["segments"] = [item.room_id]
    if repeats is not None:
        clean_payload["repeats"] = repeats
    if profile.dispatch_suction_level is not None:
        clean_payload["suction_level"] = int(profile.dispatch_suction_level)
    if profile.dispatch_water_volume is not None:
        clean_payload["water_volume"] = int(profile.dispatch_water_volume)

    calls.append(
        DispatchServiceCall(
            domain=DREAME_VACUUM_DOMAIN,
            service=service,
            data=clean_payload,
        )
    )

    return tuple(calls)


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

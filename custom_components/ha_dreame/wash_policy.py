"""Pure rule for sending the next queue item without docking the robot first."""

from __future__ import annotations

from dataclasses import dataclass

from .queue_core import QueueItem

SWEEPING_MODE = "sweeping"
MOPPING_MODES = frozenset({"mopping", "sweeping_and_mopping"})


@dataclass(frozen=True, slots=True)
class WashSettings:
    """How often the user wants the mop washed; None or empty where it is unknown."""

    enabled: bool | None = None
    frequency: str = ""
    area_limit: int | None = None


def may_skip_dock(
    cleaning_mode: str, wash: WashSettings, unwashed_area: int, next_item: QueueItem
) -> bool:
    """Return whether `next_item` can follow directly on the item that just finished.

    Every start from the dock washes the mop, so the queue docks the robot when the robot's
    own setting asks for a wash, and whenever the settings or the mode are not known.
    """
    if cleaning_mode == SWEEPING_MODE:
        return True
    if cleaning_mode not in MOPPING_MODES:
        return False
    if wash.enabled is False:
        return True
    if not wash.enabled:
        return False
    if wash.frequency == "by_room":
        # A zone is a spot, not a room of its own.
        return next_item.zone is not None
    return (
        wash.frequency == "by_area"
        and wash.area_limit is not None
        and unwashed_area < wash.area_limit
    )

"""ScaleGeometryCommand — resize an item by scaling its internal geometry."""

from __future__ import annotations

from snapmock.commands.geometry_state import ScaledState, restore_scaled, scale_recording
from snapmock.core.command_stack import BaseCommand
from snapmock.history.records import ObjectKey, item_object
from snapmock.items.base_item import SnapGraphicsItem


class ScaleGeometryCommand(BaseCommand):
    """Scale an item's internal geometry by (sx, sy) factors."""

    def __init__(self, item: SnapGraphicsItem, sx: float, sy: float) -> None:
        self._item = item
        self._sx = sx
        self._sy = sy
        self._before: ScaledState | None = None

    def redo(self) -> None:
        self._before = scale_recording(self._item, self._sx, self._sy)

    def undo(self) -> None:
        # The values from before the scale, not a division by the factor, which drifts
        # and cannot give back what a clamp cut off (Saved History notes 7.1)
        if self._before is not None:
            restore_scaled(self._before)
            self._before = None

    def touched_objects(self) -> list[ObjectKey]:
        return [item_object(self._item)]

    @property
    def description(self) -> str:
        return "Resize item"

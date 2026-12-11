"""RemoveItemCommand — removes a SnapGraphicsItem from the scene."""

from __future__ import annotations

from typing import TYPE_CHECKING

from snapmock.core.command_stack import BaseCommand
from snapmock.history.records import ObjectKey, item_object
from snapmock.items.base_item import SnapGraphicsItem

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene


class RemoveItemCommand(BaseCommand):
    """Remove an item from the scene (undoable)."""

    def __init__(self, scene: SnapScene, item: SnapGraphicsItem) -> None:
        self._scene = scene
        self._item = item
        self._layer_id = item.layer_id
        self._index = -1

    def redo(self) -> None:
        layer = self._scene.layer_manager.layer_by_id(self._layer_id)
        self._index = -1
        if layer is not None and self._item.item_id in layer.item_ids:
            self._index = layer.item_ids.index(self._item.item_id)
            layer.item_ids.remove(self._item.item_id)
        self._scene.removeItem(self._item)

    def undo(self) -> None:
        from snapmock.commands.arrange_commands import apply_layer_z_values

        self._scene.addItem(self._item)
        layer = self._scene.layer_manager.layer_by_id(self._layer_id)
        if layer is not None and self._item.item_id not in layer.item_ids:
            # Back in its old place in the stacking order, not on top (notes 7.1)
            ids = layer.item_ids
            ids.insert(
                self._index if 0 <= self._index <= len(ids) else len(ids), self._item.item_id
            )
            apply_layer_z_values(self._scene, self._layer_id)

    def touched_objects(self) -> list[ObjectKey]:
        return [item_object(self._item)]

    @property
    def description(self) -> str:
        return f"Remove {self._item.type_name}"

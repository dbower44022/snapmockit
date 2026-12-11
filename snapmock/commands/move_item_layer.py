"""MoveItemToLayerCommand — move items between layers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from snapmock.core.command_stack import BaseCommand
from snapmock.history.records import ObjectKey, item_objects
from snapmock.items.base_item import SnapGraphicsItem

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene


class MoveItemToLayerCommand(BaseCommand):
    """Move one or more items to a different layer."""

    def __init__(
        self, scene: SnapScene, items: list[SnapGraphicsItem], target_layer_id: str
    ) -> None:
        self._scene = scene
        self._items = list(items)
        self._target_layer_id = target_layer_id
        self._original_layer_ids: list[str] = [item.layer_id for item in items]
        self._original_indexes: list[int] = []

    def redo(self) -> None:
        lm = self._scene.layer_manager
        target_layer = lm.layer_by_id(self._target_layer_id)
        if target_layer is None:
            return
        # Each item's place in its old layer, before any leaves it, for undo (notes 7.1)
        self._original_indexes = []
        for item in self._items:
            old = lm.layer_by_id(item.layer_id)
            ids = old.item_ids if old is not None else []
            self._original_indexes.append(ids.index(item.item_id) if item.item_id in ids else -1)
        for item in self._items:
            old_layer = lm.layer_by_id(item.layer_id)
            if old_layer is not None and item.item_id in old_layer.item_ids:
                old_layer.item_ids.remove(item.item_id)
            item.layer_id = self._target_layer_id
            if item.item_id not in target_layer.item_ids:
                target_layer.item_ids.append(item.item_id)

    def undo(self) -> None:
        from snapmock.commands.arrange_commands import apply_layer_z_values

        lm = self._scene.layer_manager
        target_layer = lm.layer_by_id(self._target_layer_id)
        indexes = self._original_indexes or [-1] * len(self._items)
        moves = list(zip(self._items, self._original_layer_ids, indexes, strict=True))
        for item, _orig_id, _index in moves:
            if target_layer is not None and item.item_id in target_layer.item_ids:
                target_layer.item_ids.remove(item.item_id)
        # Lowest place first, so each insert finds the ones below it already back
        for item, orig_id, index in sorted(moves, key=lambda move: move[2]):
            item.layer_id = orig_id
            orig_layer = lm.layer_by_id(orig_id)
            if orig_layer is not None and item.item_id not in orig_layer.item_ids:
                ids = orig_layer.item_ids
                ids.insert(index if 0 <= index <= len(ids) else len(ids), item.item_id)
        for layer_id in {self._target_layer_id, *self._original_layer_ids}:
            apply_layer_z_values(self._scene, layer_id)

    def touched_objects(self) -> list[ObjectKey]:
        return item_objects(self._items)

    @property
    def description(self) -> str:
        return "Move to layer"

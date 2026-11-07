"""Importer — import images into the scene."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QPixmap

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.layer_commands import AddLayerCommand, CreateBackgroundLayerCommand
from snapmock.core.command_stack import BaseCommand
from snapmock.history.records import ObjectKey, item_object, unique
from snapmock.items.raster_region_item import RasterRegionItem

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene


def takes_background(scene: SnapScene) -> bool:
    """True while an image placed on *scene* becomes its Background layer: the project has
    no Background layer and no annotation item (follow-up step 5, silences 5 and 6)."""
    return scene.layer_manager.background_layer is None and not scene.annotation_items()


class _AddItemOnNewLayerCommand(BaseCommand):
    """Add a layer directly above the Background layer, then *item* on it; one undo step."""

    def __init__(self, scene: SnapScene, item: RasterRegionItem) -> None:
        self._scene = scene
        self._item = item
        self._add_layer = AddLayerCommand(scene.layer_manager, "Annotations", 1)
        self._add_item: AddItemCommand | None = None

    def redo(self) -> None:
        self._add_layer.redo()
        if self._add_item is None:
            self._add_item = AddItemCommand(
                self._scene, self._item, self._scene.layer_manager.active_layer_id
            )
        self._add_item.redo()

    def undo(self) -> None:
        if self._add_item is not None:
            self._add_item.undo()
        self._add_layer.undo()

    def touched_objects(self) -> list[ObjectKey]:
        return unique([*self._add_layer.touched_objects(), item_object(self._item)])

    @property
    def description(self) -> str:
        return f"Add {self._item.type_name}"


def add_image_item(scene: SnapScene, item: RasterRegionItem) -> bool:
    """Add *item* to the active layer as one undo step; False when there is none.

    An image never lands on a Background layer, whose image is the canvas and is fixed in
    place (General UI PRD 6.2): with the Background layer active, the image goes on the
    lowest visible, unlocked layer above it, which becomes active, or on a new layer
    "Annotations" made there (Doug's decision A of 11-07-26).
    """
    lm = scene.layer_manager
    layer = lm.active_layer
    if layer is None:
        return False
    if not layer.is_background:
        scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))
        return True
    above = [
        other
        for other in lm.layers[lm.index_of(layer.layer_id) + 1 :]
        if other.visible and not other.locked
    ]
    if above:
        lm.set_active(above[0].layer_id)
        scene.command_stack.push(AddItemCommand(scene, item, above[0].layer_id))
    else:
        scene.command_stack.push(_AddItemOnNewLayerCommand(scene, item))
    return True


def place_image(scene: SnapScene, pixmap: QPixmap, top_left: QPointF) -> RasterRegionItem | None:
    """Put *pixmap* on *scene* as one undo step and return its item.

    On a project with no Background layer and no annotation item the image becomes a
    Background layer at the bottom of the stack and the canvas takes its size (General UI
    PRD 6.2, 16.1, 17.4). Otherwise it is a raster region on the active layer with its
    top-left corner at *top_left* (never on the Background layer, ``add_image_item``).
    None when there is no active layer.
    """
    if pixmap.isNull():
        return None
    if takes_background(scene):
        background = CreateBackgroundLayerCommand(scene, pixmap)
        scene.command_stack.push(background)
        return background.item
    item = RasterRegionItem(pixmap=pixmap)
    item.setPos(top_left)
    return item if add_image_item(scene, item) else None


def import_image(scene: SnapScene, path: Path) -> RasterRegionItem | None:
    """Import an image file (File > Import Image): the background, or a region at the origin."""
    pixmap = QPixmap(str(path))
    if pixmap.isNull():
        return None
    return place_image(scene, pixmap, QPointF(0, 0))

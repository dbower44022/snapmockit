"""RestoreStatesCommand and the selective undo dependency rule (Saved History PRD 4.4, 4.5).

Undo and redo beyond the commands held in memory, and every undo after reopening, apply the
states a change record holds. They go through :class:`RestoreStatesCommand`, so every
mutation of a document still passes through a command. Restoring a state uses the same
deserialization opening a file uses; image tiles are joined back into pixels.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QSizeF
from PyQt6.QtGui import QColor, QImage, QPixmap

from snapmock.core.command_stack import BaseCommand
from snapmock.history.recorder import POSITION_FIELDS, top_level_items
from snapmock.history.records import ObjectChange, ObjectKey, State
from snapmock.history.tiles import TileGrid, join

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene
    from snapmock.items.base_item import SnapGraphicsItem

TileFetch = Callable[[str], QImage | None]


def _is_grid(value: Any) -> bool:
    return isinstance(value, dict) and "tiles" in value and "format" in value


def _image(grid: dict[str, Any], fetch: TileFetch) -> QImage:
    return join(TileGrid.from_json(grid), fetch)


def build_item(state: State, fetch: TileFetch) -> SnapGraphicsItem | None:
    """A new item from an object state: its deserialized form with its pixels joined back
    from tiles. None for an item type this version does not know."""
    from snapmock.io.project_serializer import ITEM_REGISTRY

    data, images = _strip_images(state)
    cls = ITEM_REGISTRY.get(str(data.get("type", "")))
    if cls is None:
        return None
    item = cls.deserialize(data)
    _apply_images(item, images, fetch)
    return item


def _strip_images(state: State) -> tuple[dict[str, Any], dict[str, Any]]:
    """The state without its tile grids or position fields, and the grids by field, with a
    group's members' grids under ``members``."""
    data = {k: v for k, v in state.items() if k not in POSITION_FIELDS}
    images: dict[str, Any] = {}
    if _is_grid(data.get("image_data")):
        images["image_data"] = data["image_data"]
        data["image_data"] = ""
    if _is_grid(data.get("alpha_mask_data")):
        images["alpha_mask_data"] = data["alpha_mask_data"]
        data["alpha_mask_data"] = None
    members = data.get("members")
    if isinstance(members, list):
        stripped = [_strip_images(m) if isinstance(m, dict) else (m, {}) for m in members]
        data["members"] = [m for m, _ in stripped]
        images["members"] = [i for _, i in stripped]
    return data, images


def _apply_images(item: SnapGraphicsItem, images: dict[str, Any], fetch: TileFetch) -> None:
    from snapmock.items.blur_item import BlurItem
    from snapmock.items.group_item import GroupItem
    from snapmock.items.raster_region_item import RasterRegionItem

    if "image_data" in images and isinstance(item, RasterRegionItem):
        item.pixmap = QPixmap.fromImage(_image(images["image_data"], fetch))
    if "alpha_mask_data" in images and isinstance(item, BlurItem):
        item.alpha_mask = _image(images["alpha_mask_data"], fetch)
    if isinstance(item, GroupItem) and "members" in images:
        for member, member_images in zip(item.members, images["members"], strict=False):
            _apply_images(member, member_images, fetch)


def apply_states(
    scene: SnapScene, states: list[tuple[ObjectKey, State | None]], fetch: TileFetch
) -> None:
    """Put each object into the state given; None removes it (PRD 4.4).

    Layers are created or updated first, so items have a layer to go to; then items are
    removed, then added or replaced; then layers are removed, so the stack is never empty;
    last the canvas, whose active layer must exist, and the guide set. Items and layers go
    back to their recorded places, or the nearest valid place (PRD 4.5).
    """
    from snapmock.commands.arrange_commands import apply_layer_z_values

    lm = scene.layer_manager
    layers = [(k[1], s) for k, s in states if k[0] == "layer"]
    items = [(k[1], s) for k, s in states if k[0] == "item"]
    canvas = next((s for k, s in states if k[0] == "canvas"), None)
    guides = next((s for k, s in states if k[0] == "guides"), None)
    touched_layers: set[str] = set()

    present_layers = [(lid, s) for lid, s in layers if s is not None]
    for layer_id, layer_state in sorted(
        present_layers, key=lambda pair: int(pair[1].get("stack_index", 0))
    ):
        _put_layer(scene, layer_id, layer_state)

    existing = top_level_items(scene)
    for item_id, _state in items:
        old = existing.get(item_id)
        if old is not None:
            layer = lm.layer_by_id(old.layer_id)
            if layer is not None and item_id in layer.item_ids:
                layer.item_ids.remove(item_id)
            touched_layers.add(old.layer_id)
            scene.removeItem(old)
    present = [(iid, s) for iid, s in items if s is not None]
    for item_id, state in sorted(present, key=lambda pair: int(pair[1].get("layer_index", -1))):
        item = build_item(state, fetch)
        if item is None:
            continue
        item.item_id = item_id
        layer = lm.layer_by_id(item.layer_id)
        if layer is None:
            # The layer is gone since this state was recorded: the nearest valid place
            fallback = lm.active_layer or (lm.layers[0] if lm.layers else None)
            if fallback is None:
                continue
            layer = fallback
            item.layer_id = layer.layer_id
        index = int(state.get("layer_index", -1))
        ids = layer.item_ids
        if item_id not in ids:
            ids.insert(index if 0 <= index <= len(ids) else len(ids), item_id)
        scene.addItem(item)
        touched_layers.add(layer.layer_id)

    for layer_id, gone in layers:
        if gone is None and lm.layer_by_id(layer_id) is not None:
            lm.remove_layer(layer_id)

    # Inserting beside a layer about to leave (Flatten All's Background, which nothing
    # may go below) can misplace the others: once it has left, each takes its place
    for layer_id, layer_state in sorted(
        present_layers, key=lambda pair: int(pair[1].get("stack_index", 0))
    ):
        target = max(0, min(int(layer_state.get("stack_index", 0)), lm.count - 1))
        if lm.index_of(layer_id) not in (-1, target):
            lm.move_layer(layer_id, target)

    for layer_id in touched_layers:
        apply_layer_z_values(scene, layer_id)

    if canvas is not None:
        _put_canvas(scene, canvas)
    if guides is not None:
        _put_guides(scene, guides)


def _put_layer(scene: SnapScene, layer_id: str, state: State) -> None:
    from snapmock.core.layer import Layer, normalize_blend_mode, normalize_layer_type

    lm = scene.layer_manager
    layer = lm.layer_by_id(layer_id)
    index = int(state.get("stack_index", lm.count))
    if layer is None:
        layer = Layer(
            name=str(state.get("name", "")),
            layer_id=layer_id,
            visible=bool(state.get("visible", True)),
            locked=bool(state.get("locked", False)),
            opacity=float(state.get("opacity", 1.0)),
            blend_mode=normalize_blend_mode(state.get("blend_mode")),
            layer_type=normalize_layer_type(state.get("layer_type")),
            item_ids=[],
        )
        lm.insert_layer(layer, max(0, min(index, lm.count)))
        return
    lm.rename_layer(layer_id, str(state.get("name", layer.name)))
    lm.set_visibility(layer_id, bool(state.get("visible", True)))
    lm.set_locked(layer_id, bool(state.get("locked", False)))
    lm.set_opacity(layer_id, float(state.get("opacity", 1.0)))
    lm.set_blend_mode(layer_id, normalize_blend_mode(state.get("blend_mode")))
    lm.set_layer_type(layer_id, normalize_layer_type(state.get("layer_type")))
    target = max(0, min(index, lm.count - 1))
    if lm.index_of(layer_id) != target:
        lm.move_layer(layer_id, target)


def _put_canvas(scene: SnapScene, state: State) -> None:
    from snapmock.config.constants import DEFAULT_CANVAS_DPI, BorderStyle

    canvas = state.get("canvas", {})
    if isinstance(canvas, dict):
        scene.set_canvas_size(
            QSizeF(float(canvas.get("width", 1920)), float(canvas.get("height", 1080)))
        )
        scene.set_canvas_dpi(int(canvas.get("dpi", DEFAULT_CANVAS_DPI)))
        colour = QColor(str(canvas.get("color", "")))
        scene.set_background_color(colour if colour.isValid() else QColor("white"))
        border = canvas.get("border")
        if isinstance(border, dict):
            scene.set_border_width(int(border.get("width", 0)))
            scene.set_border_color(QColor(str(border.get("color", "#ff000000"))))
            try:
                scene.set_border_style(BorderStyle(str(border.get("style", "solid"))))
            except ValueError:
                scene.set_border_style(BorderStyle.SOLID)
            shadow = border.get("shadow")
            if isinstance(shadow, dict):
                scene.set_border_shadow(shadow)
        else:
            scene.set_border_width(0)
    active = state.get("active_layer_id")
    if isinstance(active, str) and scene.layer_manager.layer_by_id(active) is not None:
        scene.layer_manager.set_active(active)


def _put_guides(scene: SnapScene, state: State) -> None:
    from snapmock.core.guides import Guide

    raw = state.get("guides", [])
    guides = [g for g in (Guide.from_dict(e) for e in raw) if g is not None] if raw else []
    scene.set_guides(guides)


class RestoreStatesCommand(BaseCommand):
    """Put objects into the states a change record holds (PRD 4.4).

    Redo applies each object's *target* state and undo its *other* state. Used for undo
    and redo navigation, it is run directly and adds no change record; used for selective
    undo, it is pushed and recorded as a change of kind ``selective_undo``.
    """

    def __init__(
        self,
        scene: SnapScene,
        objects: list[ObjectChange],
        description: str,
        fetch: TileFetch,
        *,
        to_before: bool = True,
        undoes: tuple[int, ...] = (),
    ) -> None:
        self._scene = scene
        self._objects = list(objects)
        self._description = description
        self._fetch = fetch
        self._to_before = to_before
        self.undoes = undoes

    def _states(self, before: bool) -> list[tuple[ObjectKey, State | None]]:
        return [(o.key, o.before if before else o.after) for o in self._objects]

    def redo(self) -> None:
        apply_states(self._scene, self._states(self._to_before), self._fetch)

    def undo(self) -> None:
        apply_states(self._scene, self._states(not self._to_before), self._fetch)

    def touched_objects(self) -> list[ObjectKey]:
        return [o.key for o in self._objects]

    @property
    def description(self) -> str:
        return self._description


def dependent_changes(line: list[int], keys: dict[int, set[ObjectKey]]) -> list[int]:
    """The dependent changes of ``line[0]`` among the later changes of *line* (PRD 4.5).

    A later change depends on it when they share an object; the rule is transitive, so a
    change sharing an object with a dependent change is dependent too. Layer membership
    is no tie: a layer's state leaves its member list out, and adding an item declares
    only the item."""
    if not line:
        return []
    reached = set(keys.get(line[0], set()))
    found: list[int] = []
    for change_id in line[1:]:
        touched = keys.get(change_id, set())
        if touched & reached:
            found.append(change_id)
            reached |= touched
    return found

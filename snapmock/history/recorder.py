"""The command stack hook that writes one change record per change (Saved History PRD 4).

This module also reads object states out of a scene. An object state is the form a file
uses (PRD 3.4): an item's ``serialize()``, a layer's ``layers.json`` entry, the manifest's
canvas block with the active layer, and the guide list.

Layer membership lives in each item's state, as its ``layer_id`` and its position in the
layer (``layer_index``); a layer's state leaves its member list out and records its own
position in the stack (``stack_index``) instead (PRD 4.5). Positions are recorded so a
restore can put an object back where it was, but a change that only shifts a neighbour's
position does not change that neighbour: :func:`comparable` leaves positions out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from snapmock.history.records import (
    CANVAS_KEY,
    GUIDES_KEY,
    ObjectKey,
    State,
    item_key,
    layer_key,
)

if TYPE_CHECKING:
    from snapmock.core.layer import Layer
    from snapmock.core.scene import SnapScene
    from snapmock.items.base_item import SnapGraphicsItem

POSITION_FIELDS = ("layer_index", "stack_index")
"""The fields that record where an object sits among its neighbours."""


def item_state(scene: SnapScene, item: SnapGraphicsItem) -> State:
    """A top-level item's state: its serialized form plus its place in its layer."""
    state = item.serialize()
    layer = scene.layer_manager.layer_by_id(item.layer_id)
    ids = layer.item_ids if layer is not None else []
    state["layer_index"] = ids.index(item.item_id) if item.item_id in ids else -1
    return state


def layer_state(scene: SnapScene, layer: Layer) -> State:
    """A layer's state: its ``layers.json`` entry without its members, plus its place in
    the stack."""
    from snapmock.io.project_serializer import layer_entry

    state = layer_entry(layer)
    state.pop("item_ids", None)
    state["stack_index"] = scene.layer_manager.index_of(layer.layer_id)
    return state


def canvas_state(scene: SnapScene) -> State:
    """The canvas: the manifest's canvas block and the active layer."""
    from snapmock.io.project_serializer import canvas_entry

    return {"canvas": canvas_entry(scene), "active_layer_id": scene.layer_manager.active_layer_id}


def guides_state(scene: SnapScene) -> State:
    return {"guides": [g.to_dict() for g in scene.guides]}


def top_level_items(scene: SnapScene) -> dict[str, SnapGraphicsItem]:
    return {item.item_id: item for item in scene.annotation_items()}


def capture(scene: SnapScene, key: ObjectKey, items: dict[str, Any] | None = None) -> State | None:
    """The state of the object *key* names, or None when the document has no such object.

    *items* is :func:`top_level_items`, passed when many objects are captured at once.
    """
    kind, object_id = key
    if kind == "canvas":
        return canvas_state(scene)
    if kind == "guides":
        return guides_state(scene)
    if kind == "layer":
        layer = scene.layer_manager.layer_by_id(object_id)
        return None if layer is None else layer_state(scene, layer)
    found = (items if items is not None else top_level_items(scene)).get(object_id)
    return None if found is None else item_state(scene, found)


def document_keys(scene: SnapScene) -> list[ObjectKey]:
    """Every object of the document: the canvas, the guide set, each layer, each top-level
    item."""
    keys: list[ObjectKey] = [CANVAS_KEY, GUIDES_KEY]
    keys.extend(layer_key(layer.layer_id) for layer in scene.layer_manager.layers)
    keys.extend(item_key(item.item_id) for item in scene.annotation_items())
    return keys


def snapshot(scene: SnapScene) -> dict[ObjectKey, State]:
    """The state of every object of the document."""
    items = top_level_items(scene)
    states: dict[ObjectKey, State] = {}
    for key in document_keys(scene):
        state = capture(scene, key, items)
        if state is not None:
            states[key] = state
    return states


def comparable(state: State | None) -> State | None:
    """*state* without its position fields: what a change to the object itself changes."""
    if state is None:
        return None
    return {k: v for k, v in state.items() if k not in POSITION_FIELDS}

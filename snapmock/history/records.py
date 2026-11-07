"""Change records and object states (Saved History PRD Sections 1.5, 3.3 and 3.4).

A change record describes one change: its description, its time, the change before it, and
the state of every object it touched before and after. An object is one item, one layer,
the canvas, or the guide set. An object state is a JSON dictionary in the form
``items.json`` and ``layers.json`` use, with raster pixels replaced by tile grids.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

ObjectKind = Literal["item", "layer", "canvas", "guides"]
OBJECT_KINDS: tuple[ObjectKind, ...] = ("item", "layer", "canvas", "guides")

ObjectKey = tuple[ObjectKind, str]
"""An object's kind and identifier. The canvas and the guide set have an empty identifier."""

CANVAS_KEY: ObjectKey = ("canvas", "")
GUIDES_KEY: ObjectKey = ("guides", "")

ChangeKind = Literal["base", "edit", "selective_undo"]

State = dict[str, Any]


def item_key(item_id: str) -> ObjectKey:
    return ("item", item_id)


def layer_key(layer_id: str) -> ObjectKey:
    return ("layer", layer_id)


class _Item(Protocol):
    @property
    def item_id(self) -> str: ...

    def parentItem(self) -> Any: ...  # noqa: N802


def item_object(item: _Item) -> ObjectKey:
    """The object an item belongs to: the item itself when it is top level, otherwise the
    top-level group that holds it. A group's members are part of the group's state."""
    top: Any = item
    while True:
        parent = top.parentItem()
        if parent is None or not hasattr(parent, "item_id"):
            return ("item", str(top.item_id))
        top = parent


def item_objects(items: Iterable[_Item]) -> list[ObjectKey]:
    """:func:`item_object` of each item, each object once, in order."""
    return unique(item_object(i) for i in items)


def unique(keys: Iterable[ObjectKey]) -> list[ObjectKey]:
    """*keys* with repeats removed, first occurrence kept."""
    return list(dict.fromkeys(keys))


def canonical_json(state: State) -> str:
    """The one JSON text of *state*: sorted keys, no spaces, so equal states hash equally."""
    return json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def state_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ObjectChange:
    """One object a change touched. A ``None`` before means the change created the object;
    a ``None`` after means the change removed it."""

    kind: ObjectKind
    object_id: str
    before: State | None
    after: State | None

    @property
    def key(self) -> ObjectKey:
        return (self.kind, self.object_id)


@dataclass(frozen=True)
class ChangeRecord:
    """One row of the changes table, with its touched objects when loaded with them."""

    change_id: int
    parent_id: int | None
    created_at: str
    description: str
    kind: ChangeKind
    undoes: tuple[int, ...] = ()
    sensitive: bool = False
    label: str | None = None
    app_version: str = ""
    objects: tuple[ObjectChange, ...] = field(default=(), compare=False)


def now_iso() -> str:
    """Local date and time, ISO 8601, to the second (PRD 3.3)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")

"""The exact undo of ``scale_geometry``: what a scale changed, put back as it was.

Dividing by the factor does not undo a scale. A clamp (an emoji's size, a text box's
minimum width) loses what it cut off, and floating point drifts on every undo and redo
(Saved History implementation notes, Section 7.1). Instead the attributes a scale
rebinds are recorded before it, and undo restores them. A group scales its members and
their offsets, so their states are kept with its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PyQt6.QtCore import QPointF

from snapmock.items.base_item import SnapGraphicsItem


@dataclass
class ScaledState:
    """An item's attributes as they were before a scale, and its members' likewise."""

    item: SnapGraphicsItem
    attributes: dict[str, Any]
    members: list[tuple[QPointF, ScaledState]] = field(default_factory=list)


def scale_recording(item: SnapGraphicsItem, sx: float, sy: float) -> ScaledState:
    """Scale *item* by (sx, sy) and return what puts it back exactly."""
    from snapmock.items.group_item import GroupItem

    before = dict(vars(item))
    members: list[tuple[QPointF, ScaledState]] = []
    if isinstance(item, GroupItem):
        # GroupItem.scale_geometry, member by member, so each member's state is kept
        item.prepareGeometryChange()
        for member in item.members:
            pos = QPointF(member.pos())
            member.setPos(pos.x() * sx, pos.y() * sy)
            members.append((pos, scale_recording(member, sx, sy)))
    else:
        item.scale_geometry(sx, sy)
    after = vars(item)
    changed = {
        name: value for name, value in before.items() if name in after and after[name] is not value
    }
    item.update()
    return ScaledState(item, changed, members)


def restore_scaled(state: ScaledState) -> None:
    """Put back an item scaled by :func:`scale_recording`."""
    item = state.item
    item.prepareGeometryChange()
    for name, value in state.attributes.items():
        setattr(item, name, value)
    for name in vars(item):
        # A cache made since the scale would be taken for the restored geometry's
        if "cache_key" in name:
            setattr(item, name, None)
    for pos, member_state in state.members:
        member_state.item.setPos(pos)
        restore_scaled(member_state)
    item._shape_state_restored()  # noqa: SLF001
    item.update()

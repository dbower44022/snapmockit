"""Callout tail commands (Text & Callout PRD 2.0, Section 6.3).

``MoveTailCommand`` records one drag in point editing — a tip, a base point, the base
center, a curve control or a bend — together with any anchoring or detaching on the same
release. ``SetTailsCommand`` replaces whole tail lists: adding and removing tails, Reset
tail placement, Detach from the Property Panel, and per-tail property changes, over one
or several callouts in one undo step.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from snapmock.core.command_stack import BaseCommand
from snapmock.history.records import ObjectKey, item_object

if TYPE_CHECKING:
    from snapmock.items.callout_geometry import CalloutTail
    from snapmock.items.callout_item import CalloutItem

_MOVE_TAIL_MERGE_ID = 3002
_MERGE_TIMEOUT_MS = 300


class MoveTailCommand(BaseCommand):
    """One tail of one callout, from ``old_tail`` to ``new_tail``.

    Consecutive drags of the same tail of the same callout within 300 ms merge.
    """

    def __init__(
        self,
        item: CalloutItem,
        tail_index: int,
        old_tail: CalloutTail,
        new_tail: CalloutTail,
    ) -> None:
        self._item = item
        self._index = tail_index
        self._old = old_tail.copy()
        self._new = new_tail.copy()
        self._timestamp = time.monotonic()

    def redo(self) -> None:
        self._item.set_tail(self._index, self._new)

    def undo(self) -> None:
        self._item.set_tail(self._index, self._old)

    def touched_objects(self) -> list[ObjectKey]:
        return [item_object(self._item)]

    @property
    def description(self) -> str:
        return "Move callout tail"

    @property
    def merge_id(self) -> int:
        return _MOVE_TAIL_MERGE_ID

    def merge_with(self, other: BaseCommand) -> bool:
        if not isinstance(other, MoveTailCommand):
            return False
        if other._item is not self._item or other._index != self._index:
            return False
        elapsed_ms = (other._timestamp - self._timestamp) * 1000
        if elapsed_ms > _MERGE_TIMEOUT_MS:
            return False
        self._new = other._new.copy()
        self._timestamp = other._timestamp
        return True


class SetTailsCommand(BaseCommand):
    """Replace the tail lists of one or more callouts in one undo step."""

    def __init__(
        self,
        entries: list[tuple[CalloutItem, list[CalloutTail], list[CalloutTail]]],
        label: str = "Change callout tails",
    ) -> None:
        self._entries = [
            (item, [t.copy() for t in old], [t.copy() for t in new]) for item, old, new in entries
        ]
        self._label = label

    def redo(self) -> None:
        for item, _old, new in self._entries:
            item.tails = new

    def undo(self) -> None:
        for item, old, _new in self._entries:
            item.tails = old

    def touched_objects(self) -> list[ObjectKey]:
        return [item_object(item) for item, _old, _new in self._entries]

    @property
    def description(self) -> str:
        return self._label

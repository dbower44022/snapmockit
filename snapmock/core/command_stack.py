"""Undo/redo command infrastructure."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Protocol

from PyQt6.QtCore import QObject, pyqtSignal

from snapmock.config.constants import UNDO_LIMIT

if TYPE_CHECKING:
    from snapmock.history.records import ObjectKey


class BaseCommand(ABC):
    """Abstract base for all undoable commands."""

    @abstractmethod
    def redo(self) -> None:
        """Execute (or re-execute) the command."""

    @abstractmethod
    def undo(self) -> None:
        """Reverse the command."""

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable description for the undo/redo menu."""

    @property
    def merge_id(self) -> int:
        """Return a non-zero id to enable merging with the previous command.

        Commands with the same non-zero merge_id are candidates for merging
        via :meth:`merge_with`. Return 0 (default) to disable merging.
        """
        return 0

    def merge_with(self, other: BaseCommand) -> bool:
        """Attempt to merge *other* into this command.

        Return ``True`` if the merge was successful (and *other* should be
        discarded), ``False`` otherwise.  The default implementation never
        merges.
        """
        return False

    def touched_objects(self) -> list[ObjectKey]:
        """The objects this command changes: items, layers, the canvas, the guide set
        (Saved History PRD 4.1).

        Asked twice for each run, by redo or undo alike: once before and once after. The
        answer before must name every existing object the run changes; the answer after
        may add the objects the run created. A group's member is named by its top-level
        group (``records.item_object``). The default, nothing, is for commands that do not
        change a document, such as the library's file commands; every document command
        overrides it.
        """
        return []

    def discard(self) -> None:
        """Release resources when the stack drops this command for good.

        Called once, by :class:`CommandStack`, when the command can no longer
        be undone or redone: it fell off the oldest end under the limit, it was
        redo history truncated by a new push, or the stack was cleared.  The
        default does nothing.
        """


class StackRecorder(Protocol):
    """What the command stack tells saved history (Saved History PRD 4)."""

    def before_run(self, command: BaseCommand) -> None: ...

    def after_push(self, command: BaseCommand, merged_into: BaseCommand | None) -> None: ...

    def after_undo(self, command: BaseCommand) -> None: ...

    def after_redo(self, command: BaseCommand) -> None: ...


class CommandStack(QObject):
    """Manages an ordered stack of :class:`BaseCommand` objects with undo/redo.

    Signals
    -------
    can_undo_changed(bool)
        Emitted when the ability to undo changes.
    can_redo_changed(bool)
        Emitted when the ability to redo changes.
    undo_text_changed(str)
        Emitted with the description of the next undo command (or empty string).
    redo_text_changed(str)
        Emitted with the description of the next redo command (or empty string).
    stack_changed()
        Emitted after any push/undo/redo/clear operation.
    """

    can_undo_changed = pyqtSignal(bool)
    can_redo_changed = pyqtSignal(bool)
    undo_text_changed = pyqtSignal(str)
    redo_text_changed = pyqtSignal(str)
    stack_changed = pyqtSignal()

    def __init__(self, parent: QObject | None = None, limit: int = UNDO_LIMIT) -> None:
        super().__init__(parent)
        self._commands: list[BaseCommand] = []
        self._index: int = 0  # points *past* the last executed command
        self._limit = limit
        self._clean_index: int = 0
        self._recorder: StackRecorder | None = None

    # --- public API ---

    @property
    def recorder(self) -> StackRecorder | None:
        return self._recorder

    def set_recorder(self, recorder: StackRecorder | None) -> None:
        """Tell *recorder* about every push, merge, undo and redo from now on."""
        self._recorder = recorder

    @property
    def limit(self) -> int:
        return self._limit

    def set_limit(self, limit: int) -> None:
        """Change the history limit (Preferences > Performance); trims the oldest entries."""
        self._limit = max(1, limit)
        excess = len(self._commands) - self._limit
        if excess > 0:
            del self._commands[:excess]
            self._index = max(0, self._index - excess)
            self._clean_index = self._clean_index - excess
            self.stack_changed.emit()

    def push(self, command: BaseCommand) -> None:
        """Execute *command* and push it onto the stack.

        Clears the redo history.  If the stack exceeds *limit*, the oldest
        command is dropped.
        """
        recorder = self._recorder
        if recorder is not None:
            recorder.before_run(command)
        # Try merging with the top command
        if self._index > 0:
            top = self._commands[self._index - 1]
            if top.merge_id != 0 and top.merge_id == command.merge_id:
                if top.merge_with(command):
                    # merge_with already updated top's state (e.g. combined
                    # delta).  Apply only the *new* command's effect — the
                    # top command's prior effect is already reflected in the
                    # scene.
                    command.redo()
                    if recorder is not None:
                        recorder.after_push(command, top)
                    self._emit_signals()
                    return

        # Truncate any redo history
        self._discard(self._commands[self._index :])
        del self._commands[self._index :]
        command.redo()
        self._commands.append(command)
        self._index += 1
        if recorder is not None:
            recorder.after_push(command, None)

        # Enforce limit
        if len(self._commands) > self._limit:
            excess = len(self._commands) - self._limit
            self._discard(self._commands[:excess])
            del self._commands[:excess]
            self._index -= excess
            self._clean_index = max(0, self._clean_index - excess)

        self._emit_signals()

    def undo(self) -> None:
        """Undo the most recent command, if any."""
        if not self.can_undo:
            return
        self._index -= 1
        command = self._commands[self._index]
        if self._recorder is not None:
            self._recorder.before_run(command)
        command.undo()
        if self._recorder is not None:
            self._recorder.after_undo(command)
        self._emit_signals()

    def redo(self) -> None:
        """Redo the next command, if any."""
        if not self.can_redo:
            return
        command = self._commands[self._index]
        if self._recorder is not None:
            self._recorder.before_run(command)
        command.redo()
        self._index += 1
        if self._recorder is not None:
            self._recorder.after_redo(command)
        self._emit_signals()

    def clear(self) -> None:
        """Remove all commands from the stack, discarding each."""
        self._discard(self._commands)
        self._commands.clear()
        self._index = 0
        self._clean_index = 0
        self._emit_signals()

    def mark_clean(self) -> None:
        """Mark the current position as the clean (saved) state."""
        self._clean_index = self._index

    # --- queries ---

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._commands)

    @property
    def is_dirty(self) -> bool:
        return self._index != self._clean_index

    @property
    def undo_text(self) -> str:
        if self.can_undo:
            return self._commands[self._index - 1].description
        return ""

    @property
    def redo_text(self) -> str:
        if self.can_redo:
            return self._commands[self._index].description
        return ""

    @property
    def count(self) -> int:
        return len(self._commands)

    # --- internal ---

    @staticmethod
    def _discard(commands: list[BaseCommand]) -> None:
        for cmd in commands:
            cmd.discard()

    def _emit_signals(self) -> None:
        self.can_undo_changed.emit(self.can_undo)
        self.can_redo_changed.emit(self.can_redo)
        self.undo_text_changed.emit(self.undo_text)
        self.redo_text_changed.emit(self.redo_text)
        self.stack_changed.emit()

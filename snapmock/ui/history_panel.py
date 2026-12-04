"""The history panel (Saved History PRD 2.2, 2.3).

A dock panel listing the changes on the current branch of the active document's saved
history, newest at the top. Each row shows a thumbnail of the document after the change,
the change's description and its time. The current change is highlighted; redo changes
above it are dimmed; a sensitive change carries a warning mark.

Clicking a row moves the document to the state after that change, by undo or redo along
the current branch: navigation, not a new change. Right-clicking a row offers Undo This
Change, the selective undo of PRD 2.3, with the dependency rule of PRD 4.5.

Thumbnails are kept in the recorder's memory, never in a file. The current change's is
drawn from the live scene shortly after each change; any other is drawn on demand, by
rebuilding that point off screen, when its row is in view (PRD 11, question 5).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QDockWidget,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QStyle,
    QWidget,
)

from snapmock.ui.unmet_requirements import check_requirements

if TYPE_CHECKING:
    from snapmock.core.command_stack import CommandStack
    from snapmock.core.document import Document
    from snapmock.core.scene import SnapScene
    from snapmock.history.recorder import Recorder

THUMB_SIZE = QSize(56, 42)
LIVE_THUMB_DELAY_MS = 250
"""The current change's thumbnail is drawn once changes pause this long."""
CHANGE_ROLE = Qt.ItemDataRole.UserRole
UNDO_THIS = "Undo This Change"


def confirm_dependents(parent: QWidget | None, chosen: str, names: list[str]) -> bool:
    """Ask before undoing a change together with its dependent changes (PRD 2.3)."""
    listed = "\n".join(f"  {name}" for name in names)
    count = len(names)
    text = (
        f"{chosen} cannot be undone alone: {count} later "
        f"change{'s' if count != 1 else ''} touched the same objects.\n\n{listed}\n\n"
        "Undo all of them as one change?"
    )
    answer = QMessageBox.question(
        parent,
        UNDO_THIS,
        text,
        QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    return answer == QMessageBox.StandardButton.Ok


def format_time(created_at: str, today: datetime | None = None) -> str:
    """A time for a change made today, a date for an earlier one (PRD 2.2)."""
    try:
        when = datetime.fromisoformat(created_at)
    except ValueError:
        return ""
    now = today or datetime.now().astimezone()
    local = when.astimezone(now.tzinfo) if when.tzinfo is not None else when
    if local.date() == now.date():
        return local.strftime("%H:%M")
    return local.strftime("%m-%d-%y")


def move_to(stack: CommandStack, recorder: Recorder, target: int) -> None:
    """Undo or redo along the current branch until *target* is the current change."""
    if target in recorder.current_line():
        while recorder.current_change_id != target and stack.can_undo:
            before = recorder.current_change_id
            stack.undo()
            if recorder.current_change_id == before:
                break
    elif target in recorder.redo_line():
        while recorder.current_change_id != target and stack.can_redo:
            before = recorder.current_change_id
            stack.redo()
            if recorder.current_change_id == before:
                break


class HistoryPanel(QDockWidget):
    """View > Show History Panel: the current branch of the active document's history."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("History", parent)
        self.setObjectName("HistoryPanel")
        self.setAccessibleName("History Panel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self._doc: Document | None = None
        self._list = QListWidget(self)
        self._list.setIconSize(THUMB_SIZE)
        self._list.setUniformItemSizes(True)
        self._list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.setAccessibleName("Changes")
        self._list.itemClicked.connect(self._on_clicked)
        self._list.customContextMenuRequested.connect(self._on_context_menu)
        bar = self._list.verticalScrollBar()
        if bar is not None:
            bar.valueChanged.connect(self._queue_visible)
        self.setWidget(self._list)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(LIVE_THUMB_DELAY_MS)
        self._live_timer.timeout.connect(self._draw_live_thumbnail)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.timeout.connect(self._draw_next_thumbnail)
        self._wanted: list[int] = []
        self._placeholder: QPixmap | None = None
        self.visibilityChanged.connect(self._on_visibility)

    # ---- the document ----

    @property
    def list_widget(self) -> QListWidget:
        return self._list

    def set_document(self, doc: Document | None) -> None:
        """Show *doc*'s history; follows its command stack from now on."""
        if self._doc is doc:
            return
        if self._doc is not None:
            try:
                self._doc.scene.command_stack.stack_changed.disconnect(self._on_stack_changed)
            except TypeError:
                pass
        self._doc = doc
        self._wanted.clear()
        if doc is not None:
            doc.scene.command_stack.stack_changed.connect(self._on_stack_changed)
        self.refresh()

    def _recorder(self) -> Recorder | None:
        doc = self._doc
        if doc is None:
            return None
        recorder = doc.history
        return None if recorder.closed else recorder

    def _on_stack_changed(self) -> None:
        recorder = self._recorder()
        if recorder is not None and recorder.loaded:
            current = recorder.current_change_id
            if current is not None:
                # The current change's picture is now the live scene's: draw it again
                recorder.thumbnails.pop(current, None)
        if self.isVisible():
            self._refresh_timer.start(0)
            self._live_timer.start()

    def _on_visibility(self, visible: bool) -> None:
        if visible:
            self.refresh()
            self._live_timer.start()

    # ---- the rows ----

    def refresh(self) -> None:
        """Rebuild the rows from the recorder's change index (no database read)."""
        self._list.clear()
        recorder = self._recorder()
        if recorder is None:
            return
        if not recorder.loaded:
            item = QListWidgetItem("Loading history…")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(item)
            return
        current = recorder.current_change_id
        rows = [(c, True) for c in reversed(recorder.redo_line())]
        rows += [(c, False) for c in reversed(recorder.current_line())]
        dim = self.palette().color(self.palette().ColorRole.PlaceholderText)
        current_row = -1
        for change_id, ahead in rows:
            description = recorder.description_of(change_id)
            when = format_time(recorder.created_at(change_id))
            item = QListWidgetItem(f"{description}\n{when}" if when else description)
            item.setData(CHANGE_ROLE, change_id)
            item.setIcon(QIcon(self._thumbnail_pixmap(recorder, change_id)))
            tip = description
            if recorder.is_sensitive_change(change_id):
                tip += "\nThis change flattened or erased content; its history can restore it."
            item.setToolTip(tip)
            if ahead:
                item.setForeground(dim)
            if change_id == current:
                font = QFont(item.font())
                font.setBold(True)
                item.setFont(font)
                item.setBackground(self.palette().color(self.palette().ColorRole.Highlight))
                item.setForeground(self.palette().color(self.palette().ColorRole.HighlightedText))
                current_row = self._list.count()
            self._list.addItem(item)
        if current_row >= 0:
            self._list.scrollToItem(self._list.item(current_row))
        self._queue_visible()

    def row_for(self, change_id: int) -> QListWidgetItem | None:
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item is not None and item.data(CHANGE_ROLE) == change_id:
                return item
        return None

    # ---- thumbnails ----

    def _blank(self) -> QPixmap:
        if self._placeholder is None:
            pixmap = QPixmap(THUMB_SIZE)
            pixmap.fill(QColor(0, 0, 0, 0))
            self._placeholder = pixmap
        return self._placeholder

    def _thumbnail_pixmap(self, recorder: Recorder, change_id: int) -> QPixmap:
        image = recorder.thumbnails.get(change_id)
        pixmap = QPixmap(self._blank()) if image is None else QPixmap.fromImage(image)
        if recorder.is_sensitive_change(change_id):
            pixmap = self._with_warning(pixmap)
        return pixmap

    def _with_warning(self, pixmap: QPixmap) -> QPixmap:
        """The sensitive change's mark, in the thumbnail's corner (PRD 2.2)."""
        style = self.style()
        if style is None:
            return pixmap
        mark = style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(16, 16)
        marked = QPixmap(THUMB_SIZE)
        marked.fill(QColor(0, 0, 0, 0))
        painter = QPainter(marked)
        painter.drawPixmap(
            QPoint((THUMB_SIZE.width() - pixmap.width()) // 2,
                   (THUMB_SIZE.height() - pixmap.height()) // 2),
            pixmap,
        )  # fmt: skip
        painter.drawPixmap(QPoint(THUMB_SIZE.width() - 16, THUMB_SIZE.height() - 16), mark)
        painter.end()
        return marked

    def _visible_changes(self) -> list[int]:
        viewport = self._list.viewport()
        if viewport is None or self._list.count() == 0:
            return []
        rect = viewport.rect()
        first = self._list.indexAt(rect.topLeft())
        last = self._list.indexAt(rect.bottomLeft())
        start = first.row() if first.isValid() else 0
        end = last.row() if last.isValid() else self._list.count() - 1
        found: list[int] = []
        for row in range(start, end + 1):
            item = self._list.item(row)
            value = item.data(CHANGE_ROLE) if item is not None else None
            if isinstance(value, int):
                found.append(value)
        return found

    def _queue_visible(self) -> None:
        """Draw, one at a time, the missing thumbnails of the rows in view; rows scrolled
        away are dropped from the queue (PRD 11, question 5)."""
        recorder = self._recorder()
        if recorder is None or not recorder.loaded or not self.isVisible():
            self._wanted.clear()
            return
        current = recorder.current_change_id
        self._wanted = [
            c for c in self._visible_changes() if c not in recorder.thumbnails and c != current
        ]
        if self._wanted:
            self._thumb_timer.start(0)

    def _draw_next_thumbnail(self) -> None:
        recorder = self._recorder()
        if recorder is None or not self._wanted:
            return
        change_id = self._wanted.pop(0)
        if change_id in self._visible_changes() and change_id not in recorder.thumbnails:
            image = draw_change_thumbnail(recorder, change_id)
            if image is not None:
                recorder.thumbnails[change_id] = image
                self._set_icon(recorder, change_id)
        if self._wanted:
            self._thumb_timer.start(0)

    def _draw_live_thumbnail(self) -> None:
        """The current change, drawn from the scene the user sees."""
        doc = self._doc
        recorder = self._recorder()
        if doc is None or recorder is None or not recorder.loaded or not self.isVisible():
            return
        current = recorder.current_change_id
        if current is None:
            return
        recorder.thumbnails[current] = scaled_render(doc.scene)
        self._set_icon(recorder, current)

    def _set_icon(self, recorder: Recorder, change_id: int) -> None:
        item = self.row_for(change_id)
        if item is not None:
            item.setIcon(QIcon(self._thumbnail_pixmap(recorder, change_id)))

    # ---- clicking and selective undo ----

    def _on_clicked(self, item: QListWidgetItem) -> None:
        """Move the document to the state after the clicked change (PRD 2.2)."""
        doc = self._doc
        recorder = self._recorder()
        change_id = item.data(CHANGE_ROLE)
        if doc is None or recorder is None or not isinstance(change_id, int):
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            move_to(doc.scene.command_stack, recorder, change_id)
        finally:
            QApplication.restoreOverrideCursor()
        self.refresh()

    def undo_label(self, change_id: int) -> str | None:
        """The context menu's item for *change_id*, or None where it is not offered:
        redo changes and the base change (PRD 2.3)."""
        recorder = self._recorder()
        if recorder is None or not recorder.loaded:
            return None
        if change_id not in recorder.current_line() or recorder.kind_of(change_id) == "base":
            return None
        if recorder.undone_later(change_id):
            return UNDO_THIS
        count = len(recorder.dependents(change_id))
        if count == 0:
            return UNDO_THIS
        return f"Undo This Change and {count} Later Change{'s' if count != 1 else ''}…"

    def _on_context_menu(self, pos: QPoint) -> None:
        item = self._list.itemAt(pos)
        change_id = item.data(CHANGE_ROLE) if item is not None else None
        if not isinstance(change_id, int):
            return
        label = self.undo_label(change_id)
        if label is None:
            return
        menu = QMenu(self)
        action = menu.addAction(label)
        viewport = self._list.viewport()
        chosen = menu.exec(viewport.mapToGlobal(pos) if viewport is not None else pos)
        if chosen is not None and chosen is action:
            self.undo_change(change_id)

    def undo_change(self, change_id: int) -> bool:
        """Undo This Change: selective undo of *change_id* with its dependent changes,
        as one new change (PRD 2.3). Gives whether it was done."""
        doc = self._doc
        recorder = self._recorder()
        if doc is None or recorder is None:
            return False
        if not check_requirements(
            self,
            UNDO_THIS,
            [
                (
                    not recorder.undone_later(change_id),
                    "a change not already undone by a later Undo This Change",
                )
            ],
        ):
            return False
        dependents = recorder.dependents(change_id)
        if dependents:
            names = [recorder.description_of(c) for c in dependents]
            if not confirm_dependents(self, recorder.description_of(change_id), names):
                return False
        command = recorder.selective_undo(change_id, dependents)
        if command is None:
            return False
        stack = doc.scene.command_stack
        stack.release_memory()
        stack.push(command)
        self.refresh()
        return True


def scaled_render(scene: SnapScene) -> QImage:
    """*scene* drawn to fit the thumbnail size, keeping its proportions."""
    from snapmock.core.render_engine import RenderEngine

    engine = RenderEngine(scene)
    rect = scene.output_rect
    width = max(1.0, rect.width())
    height = max(1.0, rect.height())
    scale = min(THUMB_SIZE.width() / width, THUMB_SIZE.height() / height)
    return engine.render_to_image(max(1, round(width * scale)), max(1, round(height * scale)))


def draw_change_thumbnail(recorder: Recorder, change_id: int) -> QImage | None:
    """Rebuild the document after *change_id* off screen and draw it small."""
    from snapmock.core.scene import SnapScene
    from snapmock.history.restore import apply_states

    states = recorder.states_at(change_id)
    if not states:
        return None
    scene = SnapScene()
    try:
        apply_states(scene, list(states), recorder.tile_image)
        return scaled_render(scene)
    finally:
        scene.deleteLater()

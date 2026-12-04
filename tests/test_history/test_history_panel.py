"""The history panel and selective undo (Saved History PRD 2.2, 2.3, 4.5; acceptance
criteria 9, 10 and 11)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.move_items import MoveItemsCommand
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.history.recorder import BASE_DESCRIPTION
from snapmock.history.restore import dependent_changes
from snapmock.io.project_serializer import load_project, save_project
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.blur_item import BlurItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.items.text_item import TextItem
from snapmock.main_window import MainWindow
from snapmock.ui import history_panel as panel_module
from snapmock.ui.history_panel import HistoryPanel, draw_change_thumbnail


@pytest.fixture()
def doc(qapp: QApplication) -> Iterator[Document]:
    document = Document(SnapScene(width=400, height=300))
    yield document
    document.dispose()


@pytest.fixture()
def panel(qtbot: QtBot, doc: Document) -> HistoryPanel:
    widget = HistoryPanel()
    qtbot.addWidget(widget)
    widget.set_document(doc)
    widget.show()
    return widget


def _add(doc: Document, item: SnapGraphicsItem) -> SnapGraphicsItem:
    layer = doc.scene.layer_manager.active_layer
    assert layer is not None
    doc.scene.command_stack.push(AddItemCommand(doc.scene, item, layer.layer_id))
    return item


def _types(scene: SnapScene) -> list[str]:
    return sorted(type(i).__name__ for i in scene.annotation_items())


def _rows(panel: HistoryPanel) -> list[str]:
    widget = panel.list_widget
    out = []
    for row in range(widget.count()):
        item = widget.item(row)
        assert item is not None
        out.append(item.text().split("\n")[0])
    return out


def _arrow_blur_text(doc: Document) -> list[int]:
    """Acceptance example of PRD 2.3: Add Arrow, Add Blur, Add Text; their change ids."""
    _add(doc, ArrowItem(QLineF(0, 0, 100, 30)))
    _add(doc, BlurItem(QRectF(0, 0, 40, 40)))
    _add(doc, TextItem("Hello"))
    return doc.history.current_line()[1:]


class TestRows:
    def test_newest_at_the_top_with_the_current_change_highlighted(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        _arrow_blur_text(doc)
        panel.refresh()
        assert _rows(panel) == ["Add TextItem", "Add BlurItem", "Add ArrowItem", BASE_DESCRIPTION]
        top = panel.list_widget.item(0)
        assert top is not None and top.font().bold()
        second = panel.list_widget.item(1)
        assert second is not None and not second.font().bold()

    def test_redo_changes_stay_listed_above_the_current_one(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        _arrow_blur_text(doc)
        doc.scene.command_stack.undo()
        panel.refresh()
        assert _rows(panel)[0] == "Add TextItem"
        current = panel.list_widget.item(1)
        assert current is not None and current.font().bold()

    def test_each_row_shows_its_time(self, panel: HistoryPanel, doc: Document) -> None:
        _arrow_blur_text(doc)
        panel.refresh()
        item = panel.list_widget.item(0)
        assert item is not None
        lines = item.text().split("\n")
        assert len(lines) == 2 and len(lines[1]) == 5 and lines[1][2] == ":"

    def test_a_date_for_an_earlier_day(self) -> None:
        from datetime import datetime

        today = datetime.fromisoformat("2026-12-04T10:00:00-05:00")
        assert panel_module.format_time("2026-12-04T09:15:00-05:00", today) == "09:15"
        assert panel_module.format_time("2026-11-07T09:15:00-05:00", today) == "11-07-26"


class TestClickToMove:
    def test_clicking_a_row_moves_there_and_adds_no_change(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        arrow_id, _blur_id, text_id = _arrow_blur_text(doc)
        panel.refresh()
        known = doc.history.current_line() + doc.history.redo_line()
        row = panel.row_for(arrow_id)
        assert row is not None
        panel._on_clicked(row)  # noqa: SLF001
        assert _types(doc.scene) == ["ArrowItem"]
        assert doc.history.current_change_id == arrow_id
        assert doc.history.current_line() + doc.history.redo_line() == known
        forward = panel.row_for(text_id)
        assert forward is not None
        panel._on_clicked(forward)  # noqa: SLF001
        assert _types(doc.scene) == ["ArrowItem", "BlurItem", "TextItem"]
        assert doc.history.current_change_id == text_id

    def test_clicking_past_the_in_memory_commands(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        arrow_id, _blur_id, _text_id = _arrow_blur_text(doc)
        doc.scene.command_stack._drop_all()  # noqa: SLF001
        panel.refresh()
        row = panel.row_for(arrow_id)
        assert row is not None
        panel._on_clicked(row)  # noqa: SLF001
        assert _types(doc.scene) == ["ArrowItem"]


class TestSelectiveUndo:
    def test_no_dependents_removes_only_its_effect_and_ctrl_z_restores_it(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        """Acceptance criterion 10: Undo This Change on the blur keeps the arrow and text."""
        _arrow_id, blur_id, _text_id = _arrow_blur_text(doc)
        assert panel.undo_label(blur_id) == "Undo This Change"
        assert panel.undo_change(blur_id)
        assert _types(doc.scene) == ["ArrowItem", "TextItem"]
        current = doc.history.current_change_id
        assert current is not None
        assert doc.history.kind_of(current) == "selective_undo"
        assert doc.history.description_of(current) == "Undo Add BlurItem"
        doc.scene.command_stack.undo()
        assert _types(doc.scene) == ["ArrowItem", "BlurItem", "TextItem"]

    def test_the_record_keeps_its_kind_and_what_it_undid(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        _arrow_id, blur_id, _text_id = _arrow_blur_text(doc)
        panel.undo_change(blur_id)
        doc.history.flush()
        store = doc.history.store
        current = doc.history.current_change_id
        assert store is not None and current is not None
        record = store.change(current, with_objects=False)
        assert record is not None
        assert record.kind == "selective_undo" and record.undoes == (blur_id,)

    def test_dependents_are_named_and_undone_as_one_change(
        self, panel: HistoryPanel, doc: Document, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 11 and the PRD 2.3 example: on Add Arrow, the item reads
        "Undo This Change and 1 Later Change…", naming the arrow's later move."""
        arrow = _add(doc, ArrowItem(QLineF(0, 0, 100, 30)))
        _add(doc, BlurItem(QRectF(0, 0, 40, 40)))
        _add(doc, TextItem("Hello"))
        doc.scene.command_stack.push(MoveItemsCommand([arrow], QPointF(30, 0)))
        arrow_id = doc.history.current_line()[1]
        assert panel.undo_label(arrow_id) == "Undo This Change and 1 Later Change…"
        asked: list[tuple[str, list[str]]] = []

        def _confirm(_parent: object, chosen: str, names: list[str]) -> bool:
            asked.append((chosen, names))
            return True

        monkeypatch.setattr(panel_module, "confirm_dependents", _confirm)
        before = len(doc.history.current_line())
        assert panel.undo_change(arrow_id)
        assert asked == [("Add ArrowItem", ["Move 1 item"])]
        assert _types(doc.scene) == ["BlurItem", "TextItem"]
        assert len(doc.history.current_line()) == before + 1, "one new change"
        doc.scene.command_stack.undo()
        assert _types(doc.scene) == ["ArrowItem", "BlurItem", "TextItem"]
        moved = [i for i in doc.scene.annotation_items() if isinstance(i, ArrowItem)][0]
        assert moved.pos().x() == pytest.approx(arrow.pos().x())

    def test_cancelling_the_confirmation_changes_nothing(
        self, panel: HistoryPanel, doc: Document, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        arrow = _add(doc, ArrowItem(QLineF(0, 0, 100, 30)))
        doc.scene.command_stack.push(MoveItemsCommand([arrow], QPointF(30, 0)))
        arrow_id = doc.history.current_line()[1]
        monkeypatch.setattr(panel_module, "confirm_dependents", lambda *_a: False)
        line = doc.history.current_line()
        assert not panel.undo_change(arrow_id)
        assert doc.history.current_line() == line
        assert _types(doc.scene) == ["ArrowItem"]

    def test_the_base_change_and_redo_changes_are_not_offered(
        self, panel: HistoryPanel, doc: Document
    ) -> None:
        _arrow_id, _blur_id, text_id = _arrow_blur_text(doc)
        base = doc.history.current_line()[0]
        assert panel.undo_label(base) is None
        doc.scene.command_stack.undo()
        assert panel.undo_label(text_id) is None

    def test_a_change_already_undone_by_a_later_selective_undo_is_refused(
        self,
        panel: HistoryPanel,
        doc: Document,
        unmet_messages: list[tuple[str, str]],
    ) -> None:
        _arrow_id, blur_id, _text_id = _arrow_blur_text(doc)
        assert panel.undo_change(blur_id)
        line = doc.history.current_line()
        assert not panel.undo_change(blur_id)
        assert unmet_messages and unmet_messages[0][0] == "Undo This Change"
        assert doc.history.current_line() == line

    def test_layer_membership_is_no_dependency(self, panel: HistoryPanel, doc: Document) -> None:
        """PRD 4.5: a text item added to the arrow's layer does not depend on the arrow."""
        _add(doc, ArrowItem(QLineF(0, 0, 100, 30)))
        _add(doc, TextItem("Same layer"))
        arrow_id = doc.history.current_line()[1]
        assert doc.history.dependents(arrow_id) == []

    def test_after_close_and_reopen(self, qtbot: QtBot, doc: Document, tmp_path: Path) -> None:
        _arrow_blur_text(doc)
        path = tmp_path / "abc.smk"
        save_project(doc.scene, path, history=doc.history)
        again = Document(load_project(path), file_path=path)
        try:
            panel = HistoryPanel()
            qtbot.addWidget(panel)
            panel.set_document(again)
            panel.show()
            again.history.ensure_loaded()
            panel.refresh()
            assert _rows(panel) == [
                "Add TextItem", "Add BlurItem", "Add ArrowItem", BASE_DESCRIPTION,
            ]  # fmt: skip
            blur_id = again.history.current_line()[2]
            assert panel.undo_change(blur_id)
            assert _types(again.scene) == ["ArrowItem", "TextItem"]
        finally:
            again.dispose()


class TestDependencyRule:
    def test_transitive(self) -> None:
        a, b, c = ("item", "a"), ("item", "b"), ("item", "c")
        keys = {1: {a}, 2: {b}, 3: {a, b}, 4: {c}, 5: {b, c}}
        assert dependent_changes([1, 2, 3, 4, 5], keys) == [3, 5]

    def test_nothing_shared(self) -> None:
        assert dependent_changes([1, 2], {1: {("item", "a")}, 2: {("item", "b")}}) == []


class TestThumbnails:
    def test_an_earlier_change_is_rebuilt_off_screen(self, doc: Document) -> None:
        _add(doc, RectangleItem(QRectF(0, 0, 200, 150)))
        first = doc.history.current_change_id
        _add(doc, TextItem("later"))
        assert first is not None
        image = draw_change_thumbnail(doc.history, first)
        assert image is not None and not image.isNull()
        assert image.width() <= panel_module.THUMB_SIZE.width()
        assert image.height() <= panel_module.THUMB_SIZE.height()

    def test_visible_rows_get_thumbnails_in_memory_only(
        self, qtbot: QtBot, panel: HistoryPanel, doc: Document
    ) -> None:
        ids = _arrow_blur_text(doc)
        panel.refresh()
        qtbot.waitUntil(lambda: all(c in doc.history.thumbnails for c in ids[:-1]), timeout=3000)
        qtbot.waitUntil(lambda: ids[-1] in doc.history.thumbnails, timeout=3000)
        doc.history.flush()
        store = doc.history.store
        assert store is not None
        tables = {
            r[0]
            for r in store._conn.execute(  # noqa: SLF001
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert not any("thumb" in t for t in tables)


class TestMainWindow:
    def test_view_menu_shows_the_panel_hidden_by_default(self, qtbot: QtBot) -> None:
        window = MainWindow()
        qtbot.addWidget(window)
        window.show()
        panel = window._history_panel  # noqa: SLF001
        assert not panel.isVisible()
        toggle = panel.toggleViewAction()
        assert toggle is not None and toggle.text() == "Show &History Panel"
        toggle.trigger()
        assert panel.isVisible()
        assert panel.list_widget.count() >= 1

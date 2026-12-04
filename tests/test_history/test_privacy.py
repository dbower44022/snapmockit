"""History privacy (Saved History PRD 2.4, 2.5, 2.7, 7; acceptance criteria 12 to 14
and 16): the history indicator, File > Clear History, and the flatten and erase warning,
with the raw-bytes checks that removed content cannot be found in the file."""

from __future__ import annotations

import random
import zipfile
from pathlib import Path

import pytest
from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPixmap
from pytestqt.qtbot import QtBot

from snapmock.commands.add_item import AddItemCommand
from snapmock.history.packing import HISTORY_ENTRY
from snapmock.io.project_serializer import load_project
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.blur_item import BlurItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.items.text_item import TextItem
from snapmock.main_window import MainWindow
from snapmock.ui.status_bar import SENSITIVE_HISTORY_TIP, history_text

SECRET = "SECRET-TEXT-4711"


@pytest.fixture()
def window(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    win = MainWindow()

    def _clean(w: MainWindow) -> None:
        for doc in w.documents.documents:
            doc.scene.command_stack.mark_clean()

    qtbot.addWidget(win, before_close_func=_clean)
    monkeypatch.setattr(win, "_ask_merge", lambda *_a: True)
    return win


def _add(window: MainWindow, item: SnapGraphicsItem, x: float = 0, y: float = 0) -> None:
    scene = window.scene
    layer = scene.layer_manager.active_layer
    assert layer is not None
    item.setPos(QPointF(x, y))
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))


def _noise(width: int, height: int) -> QImage:
    rng = random.Random(4711)
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor(rng.randrange(256), rng.randrange(256), 99))
    return image


def _history_bytes(path: Path) -> bytes:
    with zipfile.ZipFile(path) as zf:
        return zf.read(HISTORY_ENTRY)


def _tile_blobs(window: MainWindow) -> list[bytes]:
    """A piece of each stored tile's compressed pixels, past the PNG header, short enough
    to sit whole in one database page: SQLite splits a long blob across pages, so a whole
    tile is never found in the raw bytes even when it is there."""
    recorder = window._active_document.history  # noqa: SLF001
    recorder.flush()
    store = recorder.store
    assert store is not None
    rows = store._conn.execute("SELECT png FROM tiles").fetchall()  # noqa: SLF001
    return [bytes(r[0])[64:192] for r in rows]


def _flatten_scene(window: MainWindow) -> list[bytes]:
    """Noise under a blur, a secret text, a second layer, then Flatten All. Gives the
    noise's own tiles, which only the states before the flatten hold."""
    raster = RasterRegionItem(QPixmap.fromImage(_noise(96, 64)))
    _add(window, raster)
    noise_tiles = _tile_blobs(window)
    _add(window, TextItem(SECRET), 10, 10)
    _add(window, BlurItem(QRectF(0, 0, 96, 64)))
    window._layer_new()  # noqa: SLF001
    _add(window, ArrowItem(QLineF(0, 0, 40, 10)), 20, 20)
    window._layer_flatten()  # noqa: SLF001
    assert window.scene.layer_manager.count == 1
    return noise_tiles


class TestIndicator:
    def test_text(self) -> None:
        assert history_text(0) == "History: none"
        assert history_text(1) == "History: 1 change"
        assert history_text(42) == "History: 42 changes"

    def test_counts_the_current_branch_and_warns_after_a_flatten(self, window: MainWindow) -> None:
        button = window._status_bar.history_button  # noqa: SLF001
        assert button.text() == "History: none"
        _add(window, ArrowItem(QLineF(0, 0, 40, 10)))
        _add(window, ArrowItem(QLineF(0, 0, 40, 10)))
        assert button.text() == "History: 2 changes"
        window.scene.command_stack.undo()
        assert button.text() == "History: 1 change"
        assert button.icon().isNull()
        _flatten_scene(window)
        assert not button.icon().isNull()
        assert button.toolTip() == SENSITIVE_HISTORY_TIP

    def test_click_shows_the_history_panel(self, window: MainWindow) -> None:
        window.show()
        panel = window._history_panel  # noqa: SLF001
        assert not panel.isVisible()
        window._status_bar.history_button.click()  # noqa: SLF001
        assert panel.isVisible()


class TestClearHistory:
    def test_confirmed_and_saved_leaves_only_a_base_change(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 16."""
        _add(window, TextItem(SECRET))
        _add(window, ArrowItem(QLineF(0, 0, 40, 10)))
        secret = [i for i in window.scene.annotation_items() if isinstance(i, TextItem)]
        window._delete_items(list(secret))  # noqa: SLF001
        path = tmp_path / "clear.smk"
        window._save_to(path)  # noqa: SLF001
        assert SECRET.encode() in _history_bytes(path), "the deleted text is in the history"
        asked: list[int] = []
        monkeypatch.setattr(window, "_confirm_clear_history", lambda n: asked.append(n) or True)
        window._file_clear_history()  # noqa: SLF001
        assert asked == [3]
        recorder = window._active_document.history  # noqa: SLF001
        assert recorder.change_count() == 0
        assert window._status_bar.history_button.text() == "History: none"  # noqa: SLF001
        assert window._active_document.is_dirty, "the file still holds the old history"  # noqa: SLF001
        assert not window.scene.command_stack.can_undo
        window._save_to(path)  # noqa: SLF001
        raw = _history_bytes(path)
        assert SECRET.encode() not in raw
        assert path.read_bytes().count(SECRET.encode()) == 0
        reopened = load_project(path)
        assert len(reopened.annotation_items()) == 1

    def test_cancel_keeps_the_history(
        self, window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _add(window, ArrowItem(QLineF(0, 0, 40, 10)))
        monkeypatch.setattr(window, "_confirm_clear_history", lambda _n: False)
        window._file_clear_history()  # noqa: SLF001
        assert window._active_document.history.change_count() == 1  # noqa: SLF001

    def test_nothing_to_clear_is_refused(
        self, window: MainWindow, unmet_messages: list[tuple[str, str]]
    ) -> None:
        window._file_clear_history()  # noqa: SLF001
        assert unmet_messages == [
            ("Clear History", "Clear History needs a history with changes to remove.")
        ]


class TestFlattenWarning:
    def test_remove_history_before_the_flatten(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 12: Save asks once; Remove History Before the Flatten
        leaves a file whose Undo stops at the flattened state and whose history.db holds
        none of the pixels or text from before the flatten."""
        noise_tiles = _flatten_scene(window)
        asked: list[bool] = []

        def _ask() -> str:
            asked.append(True)
            return MainWindow.SENSITIVE_REMOVE

        monkeypatch.setattr(window, "_ask_sensitive_history", _ask)
        path = tmp_path / "flat.smk"
        window._save_to(path)  # noqa: SLF001
        assert asked == [True]
        raw = _history_bytes(path)
        assert SECRET.encode() not in raw
        assert noise_tiles and not any(blob in raw for blob in noise_tiles)
        assert not window.scene.command_stack.can_undo, "Undo stops at the flattened state"
        window._save_to(path)  # noqa: SLF001
        assert asked == [True], "nothing sensitive is left to ask about"

    def test_keep_history_keeps_it(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        noise_tiles = _flatten_scene(window)
        monkeypatch.setattr(window, "_ask_sensitive_history", lambda: MainWindow.SENSITIVE_KEEP)
        path = tmp_path / "kept.smk"
        window._save_to(path)  # noqa: SLF001
        raw = _history_bytes(path)
        assert SECRET.encode() in raw
        assert all(blob in raw for blob in noise_tiles)

    def test_closing_the_question_cancels_the_save(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _flatten_scene(window)
        monkeypatch.setattr(window, "_ask_sensitive_history", lambda: None)
        path = tmp_path / "never.smk"
        window._save_to(path)  # noqa: SLF001
        assert not path.exists()

    def test_dont_ask_again_until_a_new_flatten(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 13."""
        _flatten_scene(window)
        asked: list[str] = []
        answers = iter([MainWindow.SENSITIVE_SUPPRESS, MainWindow.SENSITIVE_KEEP])

        def _ask() -> str:
            answer = next(answers)
            asked.append(answer)
            return answer

        monkeypatch.setattr(window, "_ask_sensitive_history", _ask)
        path = tmp_path / "quiet.smk"
        window._save_to(path)  # noqa: SLF001
        window._save_to(path)  # noqa: SLF001
        assert asked == [MainWindow.SENSITIVE_SUPPRESS]
        # The choice is kept in the file: a reopened document does not ask either
        window._file_close_tab()  # noqa: SLF001
        window._open_project(path)  # noqa: SLF001
        window._save_to(path)  # noqa: SLF001
        assert asked == [MainWindow.SENSITIVE_SUPPRESS]
        window._layer_new()  # noqa: SLF001
        window._layer_flatten()  # noqa: SLF001
        window._save_to(path)  # noqa: SLF001
        assert asked == [MainWindow.SENSITIVE_SUPPRESS, MainWindow.SENSITIVE_KEEP]

    def test_autosave_never_asks(
        self, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 14, autosave."""
        path = tmp_path / "auto.smk"
        window._save_to(path)  # noqa: SLF001
        _flatten_scene(window)

        def _never() -> str:
            raise AssertionError("autosave asked")

        monkeypatch.setattr(window, "_ask_sensitive_history", _never)
        window._autosave()  # noqa: SLF001
        assert SECRET.encode() in _history_bytes(path)

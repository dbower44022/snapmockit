"""Crash recovery and pruning (Saved History PRD 2.8, 2.9, 6; acceptance criteria 17
and 19)."""

from __future__ import annotations

import random
import zipfile
from pathlib import Path

import pytest
from PyQt6.QtCore import QLineF, QPointF
from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from snapmock.commands.add_item import AddItemCommand
from snapmock.config.settings import AppSettings
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.history import store as store_module
from snapmock.history.packing import HISTORY_ENTRY
from snapmock.history.recorder import wait_for_history
from snapmock.history.recovery import discard, find_orphans
from snapmock.history.store import META_OWNER_PID, HistoryStore
from snapmock.io.project_serializer import save_project
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.main_window import MainWindow
from snapmock.ui.preferences_dialog import PreferencesDialog

DEAD_PID = "999999999"


def _add(scene: SnapScene, item: SnapGraphicsItem, x: float = 0, y: float = 0) -> None:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    item.setPos(QPointF(x, y))
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))


def _types(scene: SnapScene) -> list[str]:
    return sorted(type(i).__name__ for i in scene.annotation_items())


def _crash(doc: Document) -> Path:
    """What a crash leaves: the working copy, owned by a process that is gone."""
    recorder = doc.history
    recorder.flush()
    store = recorder.store
    assert store is not None
    path = store.path
    recorder.close(delete=False)
    orphaned = HistoryStore(path)
    orphaned.set_meta(META_OWNER_PID, DEAD_PID)
    orphaned.close()
    return path


class TestFindingWorkingCopies:
    def test_an_untitled_document_with_changes(self, qapp: QApplication) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        path = _crash(doc)
        orphans = find_orphans()
        assert [o.working_copy for o in orphans] == [path]
        assert orphans[0].name == ""

    def test_a_running_sessions_working_copy_is_left_alone(self, qapp: QApplication) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        doc.history.flush()
        try:
            assert find_orphans() == []
        finally:
            doc.dispose()

    def test_nothing_unsaved_is_deleted_without_asking(
        self, qapp: QApplication, tmp_path: Path
    ) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        file = tmp_path / "saved.smk"
        save_project(doc.scene, file, history=doc.history)
        doc.scene.command_stack.mark_clean()
        path = _crash(doc)
        assert find_orphans() == []
        assert not path.exists()

    def test_an_untouched_untitled_document_is_deleted(self, qapp: QApplication) -> None:
        doc = Document(SnapScene(400, 300))
        path = _crash(doc)
        assert find_orphans() == []
        assert not path.exists()

    def test_discard_deletes_the_working_copy(self, qapp: QApplication) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        path = _crash(doc)
        (orphan,) = find_orphans()
        discard(orphan)
        assert not path.exists()
        assert find_orphans() == []


class TestRecovery:
    def test_recover_at_startup_restores_the_unsaved_changes_dirty(
        self, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance criterion 17: killing the app with unsaved changes, then starting
        it, offers recovery; Recover restores them, the document marked unsaved."""
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        file = tmp_path / "login-bug.smk"
        save_project(doc.scene, file, history=doc.history)
        doc.scene.command_stack.mark_clean()
        _add(doc.scene, ArrowItem(QLineF(0, 0, 80, 20)), 100, 100)
        _crash(doc)
        asked: list[str] = []

        def _ask(_self: MainWindow, name: str) -> bool:
            asked.append(name)
            return True

        monkeypatch.setattr(MainWindow, "_ask_recover", _ask)
        window = MainWindow(restore_session=True)
        qtbot.addWidget(window)
        assert asked == ["login-bug.smk"]
        recovered = window.documents.active
        assert recovered is not None and recovered.file_path == file
        assert recovered.is_dirty
        assert _types(recovered.scene) == ["ArrowItem", "ArrowItem"]
        stack = recovered.scene.command_stack
        stack.undo()
        assert _types(recovered.scene) == ["ArrowItem"]
        assert not recovered.is_dirty, "back at the saved change"
        stack.undo()
        assert _types(recovered.scene) == []
        assert not stack.can_undo
        for d in window.documents.documents:
            d.scene.command_stack.mark_clean()

    def test_an_untitled_document_comes_back_untitled(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        _crash(doc)
        monkeypatch.setattr(MainWindow, "_ask_recover", lambda _s, _n: True)
        window = MainWindow(restore_session=True)
        qtbot.addWidget(window)
        recovered = window.documents.active
        assert recovered is not None
        assert recovered.file_path is None and recovered.is_dirty
        assert _types(recovered.scene) == ["ArrowItem"]
        for d in window.documents.documents:
            d.scene.command_stack.mark_clean()

    def test_the_recovered_tab_is_in_front_over_the_session_and_welcome(
        self, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PRD 2.8, Doug's decision A of 12-10-26 (final checklist section 7 step 6):
        the session restore's active tab and the Welcome panel do not hide the recovered
        document."""
        other = tmp_path / "other.smk"
        save_project(SnapScene(400, 300), other)
        settings = AppSettings()
        settings.set_session_open_files([str(other)])
        settings.set_session_active_index(1)
        settings.set_show_welcome_at_startup(True)
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        file = tmp_path / "privacy-copy.smk"
        save_project(doc.scene, file, history=doc.history)
        doc.scene.command_stack.mark_clean()
        _add(doc.scene, ArrowItem(QLineF(0, 0, 80, 20)), 100, 100)
        _crash(doc)
        monkeypatch.setattr(MainWindow, "_ask_recover", lambda _s, _n: True)
        window = MainWindow(restore_session=True)
        qtbot.addWidget(window)
        try:
            paths = [d.file_path for d in window.documents.documents]
            assert paths == [file, other], "both tabs open"
            active = window.documents.active
            assert active is not None and active.file_path == file
            assert not window.welcome_is_showing()
        finally:
            for d in window.documents.documents:
                d.scene.command_stack.mark_clean()

    def test_the_welcome_panel_still_shows_when_nothing_is_recovered(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        AppSettings().set_show_welcome_at_startup(True)
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        _crash(doc)
        monkeypatch.setattr(MainWindow, "_ask_recover", lambda _s, _n: False)
        window = MainWindow(restore_session=True)
        qtbot.addWidget(window)
        assert window.welcome_is_showing()

    def test_discard_at_startup(self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
        doc = Document(SnapScene(400, 300))
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
        path = _crash(doc)
        monkeypatch.setattr(MainWindow, "_ask_recover", lambda _s, _n: False)
        window = MainWindow(restore_session=True)
        qtbot.addWidget(window)
        assert not path.exists()
        active = window.documents.active
        assert active is not None and _types(active.scene) == []


def _noise(size: int, seed: int) -> QPixmap:
    rng = random.Random(seed)
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    for y in range(size):
        for x in range(size):
            image.setPixelColor(x, y, QColor(rng.randrange(256), rng.randrange(256), seed % 256))
    return QPixmap.fromImage(image)


class TestPruning:
    def _history_size(self, path: Path) -> int:
        with zipfile.ZipFile(path) as zf:
            return zf.getinfo(HISTORY_ENTRY).file_size

    def test_unlimited_prunes_nothing(self, qapp: QApplication, tmp_path: Path) -> None:
        doc = Document(SnapScene(400, 300))
        try:
            for seed in range(3):
                _add(doc.scene, RasterRegionItem(_noise(128, seed)))
            save_project(doc.scene, tmp_path / "all.smk", history=doc.history)
            assert len(doc.history.current_line()) == 4
        finally:
            doc.dispose()

    def test_branches_first_then_the_oldest_changes_and_under_the_limit(
        self, qapp: QApplication, tmp_path: Path
    ) -> None:
        """Acceptance criterion 20. Large images are added and removed again, so they live
        only in the history; the document itself stays small."""
        from snapmock.commands.remove_item import RemoveItemCommand

        AppSettings().set_history_size_limit_mb(1)
        doc = Document(SnapScene(800, 800))
        try:
            stack = doc.scene.command_stack
            for seed in range(4):
                image = RasterRegionItem(_noise(400, seed))
                _add(doc.scene, image, 10 * seed, 0)
                stack.push(RemoveItemCommand(doc.scene, image))
            _add(doc.scene, RasterRegionItem(_noise(300, 9)))
            stack.undo()  # becomes a branch once a new change is made
            _add(doc.scene, ArrowItem(QLineF(0, 0, 50, 10)))
            recorder = doc.history
            recorder.flush()
            store = recorder.store
            assert store is not None
            assert store.live_size_bytes() > 1024 * 1024
            line = recorder.current_line()
            branch = [c for c, *_rest in store.change_index() if c not in line]
            assert len(branch) == 1
            path = tmp_path / "pruned.smk"
            save_project(doc.scene, path, history=recorder)
            ids = [c for c, *_rest in store.change_index()]
            assert branch[0] not in ids, "the branch went first"
            kept = recorder.current_line()
            assert len(kept) < len(line), "then the oldest changes"
            assert kept[-1] == line[-1], "the current change stays"
            assert recorder.kind_of(kept[0]) == "base"
            assert self._history_size(path) <= 1024 * 1024
            assert _types(doc.scene) == ["ArrowItem"]
            while stack.can_undo:
                stack.undo()
            assert len(recorder.current_line()) == 1, "undo stops at the new base change"
        finally:
            AppSettings().set_history_size_limit_mb(0)
            doc.dispose()
            wait_for_history()

    def test_never_deletes_the_current_change_or_after(
        self, qapp: QApplication, tmp_path: Path
    ) -> None:
        AppSettings().set_history_size_limit_mb(1)
        doc = Document(SnapScene(800, 800))
        try:
            for seed in range(4):
                _add(doc.scene, RasterRegionItem(_noise(300, seed)), 10 * seed, 0)
            doc.scene.command_stack.undo()
            doc.scene.command_stack.undo()
            ahead = doc.history.redo_line()
            save_project(doc.scene, tmp_path / "p.smk", history=doc.history)
            assert doc.history.redo_line() == ahead
            assert doc.history.current_change_id is not None
        finally:
            AppSettings().set_history_size_limit_mb(0)
            doc.dispose()


class TestPreferences:
    def test_the_performance_rows(self, qtbot: QtBot) -> None:
        from PyQt6.QtWidgets import QLabel

        dialog = PreferencesDialog(AppSettings())
        qtbot.addWidget(dialog)
        labels = {label.text() for label in dialog.findChildren(QLabel)}
        assert "In-memory undo steps:" in labels
        assert "Saved history size limit per file:" in labels
        spin = dialog._history_limit_spin  # noqa: SLF001
        assert spin.value() == 0 and spin.text() == "Unlimited"

    def test_the_limit_is_kept(self) -> None:
        AppSettings().set_history_size_limit_mb(25)
        assert AppSettings().history_size_limit_mb() == 25
        assert store_module.history_size_limit_bytes() == 25 * 1024 * 1024
        AppSettings().set_history_size_limit_mb(0)


def _mark_all_clean(window: MainWindow) -> None:
    """Teardown: no Unsaved Changes dialog, even after a failed assertion."""
    for doc in window.documents.documents:
        doc.scene.command_stack.mark_clean()


class TestRecoveryKeepsTheFileFloor:
    def test_a_save_as_without_history_stays_without_it_after_recovery(
        self, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Step 7, decision B, across a crash: the floor is kept in the working copy."""
        from snapmock.items.text_item import TextItem

        window = MainWindow()
        qtbot.addWidget(window, before_close_func=_mark_all_clean)
        scene = window.scene
        secret = TextItem("SECRET-FLOOR-4711")
        _add(scene, secret)
        from snapmock.commands.remove_item import RemoveItemCommand

        scene.command_stack.push(RemoveItemCommand(scene, secret))
        path = tmp_path / "clean.smk"
        monkeypatch.setattr(
            window, "_ask_save_as", lambda: (str(path), "Snapmockit Projects (*.smk)", False)
        )
        window._file_save_as()  # noqa: SLF001
        _add(scene, ArrowItem(QLineF(0, 0, 50, 10)))
        doc = window.documents.active
        assert doc is not None
        _crash(doc)
        monkeypatch.setattr(MainWindow, "_ask_recover", lambda _s, _n: True)
        again = MainWindow(restore_session=True)
        qtbot.addWidget(again, before_close_func=_mark_all_clean)
        recovered = again.documents.active
        assert recovered is not None and recovered.file_path == path
        again._save_to(path)  # noqa: SLF001
        with zipfile.ZipFile(path) as zf:
            assert b"SECRET-FLOOR-4711" not in zf.read(HISTORY_ENTRY)

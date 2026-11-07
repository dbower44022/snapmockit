"""Recording, packing and the working copy (Saved History PRD Sections 3.1, 3.2, 3.6, 4.1 to
4.3, 5)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QApplication

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.macro_command import MacroCommand
from snapmock.commands.merge_commands import MergeLayersCommand
from snapmock.commands.modify_property import ModifyPropertyCommand
from snapmock.commands.move_items import MoveItemsCommand
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.history.packing import HISTORY_ENTRY
from snapmock.history.recorder import (
    BASE_DESCRIPTION,
    NEWER_FORMAT_NOTICE,
    OUTSIDE_CHANGE_NOTICE,
    Recorder,
)
from snapmock.history.records import CANVAS_KEY, item_key
from snapmock.history.store import (
    META_CURRENT_CHANGE,
    META_SAVED_CHANGE,
    HistoryStore,
)
from snapmock.io.project_serializer import load_project, save_project, update_library_metadata
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.items.rectangle_item import RectangleItem


def _scene() -> SnapScene:
    return SnapScene(width=800, height=600)


def _arrow(scene: SnapScene) -> ArrowItem:
    arrow = ArrowItem(QLineF(0, 0, 100, 30))
    arrow.setPos(10, 10)
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, arrow, layer.layer_id))
    return arrow


def _store(recorder: Recorder) -> HistoryStore:
    recorder.flush()
    store = recorder.store
    assert store is not None
    return store


def _line(recorder: Recorder) -> list[str]:
    """The descriptions on the line from the base change to the current change."""
    store = _store(recorder)
    current = recorder.current_change_id
    assert current is not None
    out = []
    for change_id in store.ancestry(current):
        record = store.change(change_id, with_objects=False)
        assert record is not None
        out.append(record.description)
    return out


@pytest.fixture()
def recorder(qapp: QApplication) -> Recorder:
    rec = Recorder.for_new_document(_scene())
    yield rec  # type: ignore[misc]
    rec.close()


def test_a_new_document_starts_with_a_base_change(recorder: Recorder) -> None:
    store = _store(recorder)
    base = store.base_change_id()
    assert base is not None and base == recorder.current_change_id
    record = store.change(base)
    assert record is not None
    assert record.kind == "base" and record.description == BASE_DESCRIPTION
    keys = {o.key for o in record.objects}
    assert CANVAS_KEY in keys and ("guides", "") in keys
    assert any(kind == "layer" for kind, _ in keys)


def test_each_push_is_one_change_record(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    arrow = _arrow(scene)
    scene.command_stack.push(ModifyPropertyCommand(arrow, "stroke_width", 2.0, 6.0))
    store = _store(recorder)
    assert _line(recorder) == [BASE_DESCRIPTION, "Add ArrowItem", "Change stroke_width"]
    current = recorder.current_change_id
    assert current is not None
    record = store.change(current)
    assert record is not None and record.kind == "edit"
    (obj,) = record.objects
    assert obj.key == item_key(arrow.item_id)
    assert obj.before is not None and obj.after is not None
    assert obj.before["stroke_width"] == 2.0 and obj.after["stroke_width"] == 6.0
    added = store.change(store.ancestry(current)[1])
    assert added is not None and added.objects[0].before is None
    assert store.get_meta(META_CURRENT_CHANGE) == str(current)


def test_merged_commands_update_the_open_record(recorder: Recorder) -> None:
    """A drag made of many moves is one change: before kept, after rewritten (4.2)."""
    scene = recorder._scene  # noqa: SLF001
    arrow = _arrow(scene)
    for _ in range(5):
        scene.command_stack.push(MoveItemsCommand([arrow], QPointF(10, 0)))
    store = _store(recorder)
    assert _line(recorder)[-1] == "Move 1 item"
    assert len(_line(recorder)) == 3
    current = recorder.current_change_id
    assert current is not None
    record = store.change(current)
    assert record is not None
    (obj,) = record.objects
    assert obj.before is not None and obj.after is not None
    assert obj.before["pos"] == [10.0, 10.0]
    assert obj.after["pos"] == [60.0, 10.0]


def test_a_macro_command_is_one_change_touching_the_union(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    a = _arrow(scene)
    b = _arrow(scene)
    scene.command_stack.push(
        MacroCommand([RemoveItemCommand(scene, a), RemoveItemCommand(scene, b)], "Cut")
    )
    store = _store(recorder)
    current = recorder.current_change_id
    assert current is not None
    record = store.change(current)
    assert record is not None and record.description == "Cut"
    assert {o.key for o in record.objects} == {item_key(a.item_id), item_key(b.item_id)}
    assert all(o.after is None for o in record.objects)


def test_undo_then_a_new_change_keeps_the_undone_change_as_a_branch(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    arrow = _arrow(scene)
    scene.command_stack.push(ModifyPropertyCommand(arrow, "stroke_width", 2.0, 6.0))
    store = _store(recorder)
    undone = recorder.current_change_id
    scene.command_stack.undo()
    assert recorder.current_change_id == store.ancestry(undone or 0)[-2]
    scene.command_stack.push(ModifyPropertyCommand(arrow, "stroke_width", 2.0, 9.0))
    store = _store(recorder)
    assert store.change(undone or 0) is not None, "the undone change stays in the file"
    current = recorder.current_change_id
    assert current is not None
    record = store.change(current)
    assert record is not None and record.parent_id == store.ancestry(undone or 0)[-2]
    assert len(store.children(record.parent_id or 0)) == 2


def test_redo_of_an_in_memory_command_moves_the_current_change(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    _arrow(scene)
    added = recorder.current_change_id
    scene.command_stack.undo()
    scene.command_stack.redo()
    assert recorder.current_change_id == added
    assert _store(recorder).get_meta(META_CURRENT_CHANGE) == str(added)


def test_the_in_memory_limit_drops_commands_but_not_records(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    scene.command_stack.set_limit(2)
    for _ in range(5):
        _arrow(scene)
    assert scene.command_stack.count == 2
    assert len(_line(recorder)) == 6


def test_flatten_all_is_marked_sensitive(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    _arrow(scene)
    scene.layer_manager.add_layer("Upper")
    scene.command_stack.push(MergeLayersCommand.flatten_all(scene))
    store = _store(recorder)
    record = store.change(recorder.current_change_id or 0)
    assert record is not None and record.sensitive


def test_an_unchanged_declared_object_is_not_recorded(recorder: Recorder) -> None:
    scene = recorder._scene  # noqa: SLF001
    arrow = _arrow(scene)
    other = RectangleItem(QRectF(0, 0, 10, 10))
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, other, layer.layer_id))
    # Moves both by nothing on one axis: only the arrow really moves
    scene.command_stack.push(MoveItemsCommand([arrow], QPointF(5, 0)))
    scene.command_stack.push(ModifyPropertyCommand(other, "stroke_width", 2.0, 2.0))
    record = _store(recorder).change(recorder.current_change_id or 0)
    assert record is not None and record.objects == ()


# ---- packing and reopening ----


def _document_with_arrow(qapp: QApplication) -> tuple[Document, ArrowItem]:
    doc = Document(_scene())
    return doc, _arrow(doc.scene)


def test_save_packs_the_history_uncompressed_with_the_manifest_fields(
    qapp: QApplication, tmp_path: Path
) -> None:
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "one.smk"
    save_project(doc.scene, path, history=doc.history)
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo(HISTORY_ENTRY)
        manifest = json.loads(zf.read("manifest.json"))
    assert info.compress_type == zipfile.ZIP_STORED
    assert manifest["document_id"] == doc.history.document_id
    assert len(manifest["document_id"]) == 32
    assert manifest["history_format_version"] == 1
    assert manifest["format_version"] == 1
    store = _store(doc.history)
    assert store.get_meta(META_SAVED_CHANGE) == str(doc.history.current_change_id)
    doc.dispose()


def test_reopening_continues_the_history(qapp: QApplication, tmp_path: Path) -> None:
    doc, arrow = _document_with_arrow(qapp)
    doc.scene.command_stack.push(ModifyPropertyCommand(arrow, "stroke_width", 2.0, 6.0))
    path = tmp_path / "two.smk"
    save_project(doc.scene, path, history=doc.history)
    saved_at = doc.history.current_change_id
    document_id = doc.history.document_id
    doc.dispose()

    again = Document(load_project(path), file_path=path)
    assert again.history.current_change_id == saved_at
    assert again.history.document_id == document_id
    assert again.history.last_notice == ""
    reopened = next(i for i in again.scene.annotation_items() if isinstance(i, ArrowItem))
    again.scene.command_stack.push(ModifyPropertyCommand(reopened, "stroke_width", 6.0, 8.0))
    store = _store(again.history)
    record = store.change(again.history.current_change_id or 0)
    assert record is not None and record.parent_id == saved_at
    (obj,) = record.objects
    # The before state comes from the file's history, not from a fresh base change
    assert obj.before is not None and obj.before["stroke_width"] == 6.0
    assert obj.after is not None and obj.after["stroke_width"] == 8.0
    assert store.base_change_id() == store.ancestry(saved_at or 0)[0]
    again.dispose()


def test_a_copied_file_carries_its_history(qapp: QApplication, tmp_path: Path) -> None:
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "a" / "three.smk"
    path.parent.mkdir()
    save_project(doc.scene, path, history=doc.history)
    saved_at = doc.history.current_change_id
    doc.dispose()
    copy = tmp_path / "b" / "three.smk"
    copy.parent.mkdir()
    copy.write_bytes(path.read_bytes())
    other = Document(load_project(copy), file_path=copy)
    assert other.history.current_change_id == saved_at
    assert len(_line(other.history)) == 2
    other.dispose()


def test_a_file_changed_outside_gets_a_new_base_change(qapp: QApplication, tmp_path: Path) -> None:
    """Acceptance criterion 18: the outside-change message, and Undo stops at the file."""
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "edited.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()
    edited = tmp_path / "edited2.smk"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(edited, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "items.json":
                items = json.loads(data)
                items[0]["pos"] = [300.0, 300.0]
                data = json.dumps(items, indent=2).encode()
            dst.writestr(info, data)
    doc2 = Document(load_project(edited), file_path=edited)
    doc2.history.ensure_loaded()
    assert doc2.history.last_notice == OUTSIDE_CHANGE_NOTICE
    store = _store(doc2.history)
    current = doc2.history.current_change_id
    assert current is not None
    record = store.change(current)
    assert record is not None and record.kind == "base" and record.parent_id is None
    assert store.base_change_id() == current
    # The earlier history is kept
    assert store.change_count() == 3
    doc2.dispose()


# ---- compatibility (PRD 3.6) ----


def test_a_file_without_history_opens_and_records_from_its_state(
    qapp: QApplication, tmp_path: Path
) -> None:
    scene = _scene()
    _arrow(scene)
    path = tmp_path / "old.smk"
    save_project(scene, path)
    with zipfile.ZipFile(path) as zf:
        assert HISTORY_ENTRY not in zf.namelist()
        assert "document_id" not in json.loads(zf.read("manifest.json"))
    doc = Document(load_project(path), file_path=path)
    assert _line(doc.history) == [BASE_DESCRIPTION]
    doc.dispose()


def test_load_project_reads_a_file_with_history_and_ignores_it(
    qapp: QApplication, tmp_path: Path
) -> None:
    """An earlier version reads entries by name only (verified in load_project)."""
    doc, arrow = _document_with_arrow(qapp)
    path = tmp_path / "new.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()
    scene = load_project(path)
    (loaded,) = scene.annotation_items()
    assert loaded.item_id == arrow.item_id
    assert scene.command_stack.count == 0
    # A save without history (as an earlier version saves) writes no history entry
    save_project(scene, path)
    with zipfile.ZipFile(path) as zf:
        assert HISTORY_ENTRY not in zf.namelist()


def test_a_newer_history_format_opens_without_its_history(
    qapp: QApplication, tmp_path: Path
) -> None:
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "future.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()
    future = tmp_path / "future2.smk"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(future, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "manifest.json":
                manifest = json.loads(data)
                manifest["history_format_version"] = 99
                data = json.dumps(manifest).encode()
            dst.writestr(info, data)
    before = future.read_bytes()
    opened = Document(load_project(future), file_path=future)
    assert opened.history.last_notice == NEWER_FORMAT_NOTICE
    assert _line(opened.history) == [BASE_DESCRIPTION]
    opened.dispose()
    assert future.read_bytes() == before, "kept unchanged in the file unless the user saves"


def test_renaming_a_library_file_keeps_the_history_uncompressed(
    qapp: QApplication, tmp_path: Path
) -> None:
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "lib.smk"
    save_project(doc.scene, path, {"display_name": "One"}, history=doc.history)
    doc.dispose()
    update_library_metadata(path, display_name="Two")
    with zipfile.ZipFile(path) as zf:
        assert zf.getinfo(HISTORY_ENTRY).compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("items.json").compress_type == zipfile.ZIP_DEFLATED
        assert json.loads(zf.read("manifest.json"))["library_metadata"]["display_name"] == "Two"
    reopened = Document(load_project(path), file_path=path)
    assert len(_line(reopened.history)) == 2
    assert reopened.history.last_notice == ""
    reopened.dispose()


def test_an_image_document_records_a_base_change_with_tiles(
    qapp: QApplication, tmp_path: Path
) -> None:
    image = QImage(600, 400, QImage.Format.Format_ARGB32)
    image.fill(QColor("#123456"))
    scene = _scene()
    layer = scene.layer_manager.active_layer
    assert layer is not None
    region = RasterRegionItem(pixmap=QPixmap.fromImage(image))
    scene.command_stack.push(AddItemCommand(scene, region, layer.layer_id))
    doc = Document(scene)
    store = _store(doc.history)
    base = store.change(store.base_change_id() or 0)
    assert base is not None
    state = next(o.after for o in base.objects if o.key == item_key(region.item_id))
    assert state is not None
    grid = state["image_data"]
    assert grid["width"] == 600 and grid["height"] == 400 and len(grid["tiles"]) == 6
    assert store.tile_count() == len(set(grid["tiles"]))
    doc.dispose()


# ---- the working copy (PRD 5) ----


def test_the_working_copy_lives_in_the_history_folder_and_is_deleted_on_close(
    qapp: QApplication, history_data_directory: Path
) -> None:
    doc = Document(_scene())
    store = _store(doc.history)
    assert store.path.parent == history_data_directory
    assert store.path.exists()
    doc.dispose()
    assert not store.path.exists()
    assert list(history_data_directory.iterdir()) == []


def test_two_copies_open_at_once_use_two_working_copies(
    qapp: QApplication, tmp_path: Path
) -> None:
    doc, _arrow_item = _document_with_arrow(qapp)
    path = tmp_path / "x.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()
    copy = tmp_path / "y.smk"
    copy.write_bytes(path.read_bytes())
    a = Document(load_project(path), file_path=path)
    b = Document(load_project(copy), file_path=copy)
    assert _store(a.history).path != _store(b.history).path
    assert a.history.document_id == b.history.document_id
    a.dispose()
    b.dispose()


# ---- the application's save paths ----


def test_library_write_back_packs_the_history(qapp: QApplication, tmp_path: Path) -> None:
    from snapmock.io.project_serializer import read_library_metadata
    from snapmock.library.manager import LibraryManager

    library = LibraryManager(tmp_path / "Library")
    path = library.create_blank(300, 200)
    doc = Document(
        load_project(path),
        file_path=path,
        is_library_file=True,
        library_metadata=read_library_metadata(path),
    )
    library.attach_document(doc)
    _arrow(doc.scene)
    library.flush()
    with zipfile.ZipFile(path) as zf:
        assert zf.getinfo(HISTORY_ENTRY).compress_type == zipfile.ZIP_STORED
    current = doc.history.current_change_id
    library.detach_document(doc)
    doc.dispose()
    reopened = Document(load_project(path), file_path=path, is_library_file=True)
    assert reopened.history.current_change_id == current
    reopened.dispose()


def test_file_save_writes_history_and_quitting_leaves_no_working_copy(
    main_window: object, tmp_path: Path, history_data_directory: Path
) -> None:
    from snapmock.main_window import MainWindow

    window = main_window
    assert isinstance(window, MainWindow)
    _arrow(window.scene)
    path = tmp_path / "saved.smk"
    window._save_to(path)  # noqa: SLF001
    with zipfile.ZipFile(path) as zf:
        assert HISTORY_ENTRY in zf.namelist()
    assert any(history_data_directory.iterdir())
    window.close()
    assert not any(p.suffix == ".db" for p in history_data_directory.iterdir())

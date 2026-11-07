"""The history store: tables, change records, tiles, the base change, and the copy
(Saved History PRD Sections 3.3 to 3.5, 4.3, 5.3)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from snapmock.history import store as store_module
from snapmock.history.records import CANVAS_KEY, ObjectChange, item_key
from snapmock.history.store import (
    HISTORY_FORMAT_VERSION,
    META_DOCUMENT_ID,
    META_FORMAT_VERSION,
    META_OWNER_PID,
    HistoryFormatError,
    HistoryStore,
)
from snapmock.history.tiles import TILE_SIZE, TileGrid, join, split


@pytest.fixture()
def store(qapp: QApplication) -> HistoryStore:
    return HistoryStore.create_working_copy()


def _screenshot(width: int = 600, height: int = 300) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("#336699"))
    painter = QPainter(image)
    painter.fillRect(QRect(10, 10, 50, 40), QColor("#ffcc00"))
    painter.end()
    return image


def test_working_copy_lives_in_the_history_folder(
    store: HistoryStore, history_data_directory: Path
) -> None:
    assert store.path.parent == history_data_directory
    assert store_module.history_directory() == history_data_directory
    assert len(store.document_id) == 32
    assert store.get_meta(META_FORMAT_VERSION) == str(HISTORY_FORMAT_VERSION)
    assert store.get_meta(META_OWNER_PID) is not None


def test_the_five_tables_and_secure_delete(store: HistoryStore) -> None:
    conn = sqlite3.connect(str(store.path))
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert {"meta", "changes", "change_objects", "states", "tiles"} <= names
    assert store._conn.execute("PRAGMA secure_delete").fetchone()[0] == 1  # noqa: SLF001


def test_change_record_round_trip(store: HistoryStore) -> None:
    arrow = {"type": "ArrowItem", "item_id": "a1", "pos": [1.0, 2.0]}
    moved = {"type": "ArrowItem", "item_id": "a1", "pos": [5.0, 2.0]}
    base = store.add_change(None, "Base", "base", [ObjectChange("item", "a1", None, arrow)])
    edit = store.add_change(
        base,
        "Move 1 item",
        "edit",
        [
            ObjectChange("item", "a1", arrow, moved),
            ObjectChange("canvas", "", {"width": 10}, {"width": 20}),
        ],
        sensitive=True,
        created_at="2026-11-07T14:00:00-05:00",
    )
    record = store.change(edit)
    assert record is not None
    assert record.parent_id == base
    assert record.description == "Move 1 item"
    assert record.kind == "edit"
    assert record.sensitive is True
    assert record.label is None
    assert record.created_at == "2026-11-07T14:00:00-05:00"
    assert [o.key for o in record.objects] == [item_key("a1"), CANVAS_KEY]
    assert record.objects[0].before == arrow
    assert record.objects[0].after == moved
    assert store.children(base) == [edit]
    assert store.ancestry(edit) == [base, edit]
    # The arrow's first state is shared by the base change and the edit
    assert store.state_count() == 4


def test_created_and_removed_objects_have_null_states(store: HistoryStore) -> None:
    state = {"type": "TextItem", "item_id": "t"}
    added = store.add_change(None, "Add", "edit", [ObjectChange("item", "t", None, state)])
    removed = store.add_change(added, "Remove", "edit", [ObjectChange("item", "t", state, None)])
    a = store.change(added)
    r = store.change(removed)
    assert a is not None and r is not None
    assert a.objects[0].before is None
    assert r.objects[0].after is None


def test_merged_change_keeps_before_and_rewrites_after(store: HistoryStore) -> None:
    first = {"pos": [0, 0]}
    second = {"pos": [1, 0]}
    third = {"pos": [2, 0]}
    change = store.add_change(None, "Move", "edit", [ObjectChange("item", "x", first, second)])
    store.update_change(change, [ObjectChange("item", "x", second, third)])
    record = store.change(change)
    assert record is not None
    assert record.objects[0].before == first
    assert record.objects[0].after == third


def test_selective_undo_lists_what_it_undid(store: HistoryStore) -> None:
    base = store.add_change(None, "Base", "base", [])
    undo = store.add_change(base, "Undo Blur", "selective_undo", [], undoes=[3, 4])
    record = store.change(undo)
    assert record is not None
    assert record.undoes == (3, 4)


def test_the_base_change(store: HistoryStore) -> None:
    """The base change records the after state of every object and has no parent (4.3)."""
    states = [
        ObjectChange("canvas", "", None, {"width": 800, "height": 600}),
        ObjectChange("guides", "", None, {"guides": []}),
        ObjectChange("layer", "L1", None, {"layer_id": "L1", "name": "Layer 1"}),
        ObjectChange("item", "i1", None, {"type": "RectangleItem", "item_id": "i1"}),
    ]
    base = store.add_change(None, "Base", "base", states)
    store.add_change(base, "Edit", "edit", [])
    assert store.base_change_id() == base
    record = store.change(base)
    assert record is not None
    assert record.kind == "base"
    assert record.parent_id is None
    assert all(o.before is None for o in record.objects)
    assert len(record.objects) == 4


def test_tiles_round_trip_and_edge_tiles(qapp: QApplication) -> None:
    image = _screenshot(600, 300)
    grid, tiles = split(image)
    assert (grid.columns, grid.rows) == (3, 2)
    assert len(tiles) == 6
    assert (tiles[2].width, tiles[2].height) == (600 - 2 * TILE_SIZE, TILE_SIZE)
    by_hash = {t.hash: t.image for t in tiles}
    rebuilt = join(TileGrid.from_json(grid.to_json()), by_hash.get)
    assert rebuilt == image


def test_tiles_keep_a_premultiplied_mask_exact(qapp: QApplication) -> None:
    mask = QImage(300, 280, QImage.Format.Format_ARGB32_Premultiplied)
    mask.fill(Qt.GlobalColor.transparent)
    painter = QPainter(mask)
    painter.fillRect(QRect(20, 20, 200, 100), QColor(255, 255, 255, 128))
    painter.end()
    grid, tiles = split(mask)
    rebuilt = join(grid, {t.hash: t.image for t in tiles}.get)
    assert rebuilt.format() == QImage.Format.Format_ARGB32_Premultiplied
    assert rebuilt == mask


def test_tiles_are_reused_across_two_states(store: HistoryStore) -> None:
    """An edit in one corner of a screenshot stores only the tiles that corner covers."""
    before = _screenshot(1024, 768)
    after = QImage(before)
    painter = QPainter(after)
    painter.fillRect(QRect(5, 5, 30, 30), QColor("black"))
    painter.end()
    grid_before, tiles_before = split(before)
    grid_after, tiles_after = split(after)
    first = store.put_tiles(tiles_before)
    second = store.put_tiles(tiles_after)
    # 4 by 3 tiles; the plain background tiles are identical to each other
    assert first == len(set(grid_before.hashes))
    assert second == 1
    assert store.tile_count() == first + 1
    rebuilt = join(grid_after, store.tile_image)
    assert rebuilt == after.convertToFormat(QImage.Format.Format_ARGB32)


def test_backup_is_one_self_contained_file(store: HistoryStore, tmp_path: Path) -> None:
    base = store.add_change(None, "Base", "base", [ObjectChange("canvas", "", None, {"w": 1})])
    _grid, tiles = split(_screenshot())
    store.put_tiles(tiles)
    target = tmp_path / "packed.db"
    store.backup_to(target)
    assert not Path(str(target) + "-wal").exists()
    header = target.read_bytes()[18:20]
    assert header == b"\x01\x01", "the copy is in rollback-journal mode, not WAL"
    copy = HistoryStore(target)
    try:
        assert copy.base_change_id() == base
        assert copy.tile_count() == store.tile_count()
        assert copy.document_id == store.document_id
    finally:
        copy.close()


def test_garbage_collection_and_compaction_remove_content(
    store: HistoryStore, tmp_path: Path
) -> None:
    secret = "SECRET-TEXT-" * 50
    base = store.add_change(None, "Base", "base", [ObjectChange("item", "t", None, {"s": secret})])
    with store._lock, store._conn:  # noqa: SLF001
        store._conn.execute("DELETE FROM change_objects WHERE change_id = ?", (base,))  # noqa: SLF001
    store.collect_garbage()
    store.compact()
    assert store.state_count() == 0
    target = tmp_path / "packed.db"
    store.backup_to(target)
    assert secret.encode() not in target.read_bytes()
    assert secret.encode() not in store.path.read_bytes()


def test_a_newer_format_is_refused(store: HistoryStore) -> None:
    store.set_meta(META_FORMAT_VERSION, str(HISTORY_FORMAT_VERSION + 1))
    path = store.path
    store.close()
    with pytest.raises(HistoryFormatError):
        HistoryStore(path)


def test_delete_removes_the_files(store: HistoryStore) -> None:
    store.add_change(None, "Base", "base", [])
    path = store.path
    store.delete()
    assert not path.exists()
    assert not Path(str(path) + "-wal").exists()


def test_document_id_is_kept(qapp: QApplication) -> None:
    store = HistoryStore.create_working_copy("ab" * 16)
    assert store.get_meta(META_DOCUMENT_ID) == "ab" * 16

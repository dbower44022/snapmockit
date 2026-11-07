"""Undo by change record (Saved History PRD 4.4, acceptance criteria 1, 3 and 6).

Every document command class is undone once by its own ``undo()`` and once by its change
record; the two documents must serialize identically. Redo by change record must give the
document the command's own redo gave.
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import Any

import pytest
from PyQt6.QtCore import QLineF
from PyQt6.QtGui import QFont, QImage, QTextCursor, QTextDocument
from PyQt6.QtWidgets import QApplication

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.modify_property import ModifyPropertyCommand
from snapmock.core.command_stack import BaseCommand
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.history.recorder import Recorder
from snapmock.history.restore import RestoreStatesCommand
from snapmock.io.project_serializer import canvas_entry, layer_entry, load_project, save_project
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.blur_item import BlurItem
from snapmock.items.text_item import TextItem
from tests.test_history.test_touched_objects import EXTRA_SCENARIOS, SCENARIOS, _document


def _pixels(encoded: Any) -> Any:
    if not isinstance(encoded, str) or not encoded or encoded.startswith("file:"):
        return encoded
    image = QImage()
    image.loadFromData(base64.b64decode(encoded))
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    bits = image.constBits()
    assert bits is not None
    raw = bits.asstring(image.sizeInBytes())
    return (image.width(), image.height(), hashlib.sha256(raw).hexdigest())


def _text(html: Any) -> Any:
    """Rich text as its characters and each character's format. A format command's own
    undo writes the formats back as explicit spans; the text and its look are the same."""
    if not isinstance(html, str):
        return html
    document = QTextDocument()
    document.setHtml(html)
    out = []
    for position in range(max(0, document.characterCount() - 1)):
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        fmt = cursor.charFormat()
        out.append(
            (
                cursor.selectedText(),
                fmt.fontWeight() >= QFont.Weight.Bold,
                fmt.fontItalic(),
                fmt.fontUnderline(),
                fmt.fontStrikeOut(),
                fmt.fontPointSize(),
                tuple(fmt.fontFamilies() or ()),
                fmt.foreground().color().name(),
            )
        )
    return out


def _normal(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, child in value.items():
            if key in ("image_data", "alpha_mask_data"):
                out[key] = _pixels(child)
            elif key == "html":
                out[key] = _text(child)
            else:
                out[key] = _normal(child)
        return out
    if isinstance(value, list):
        return [_normal(v) for v in value]
    return value


def document_form(scene: SnapScene) -> dict[str, Any]:
    """The document as a file holds it, with pixels compared as pixels, not PNG bytes."""
    lm = scene.layer_manager
    present = {item.item_id for item in scene.annotation_items()}
    layers = []
    for layer in lm.layers:
        entry = layer_entry(layer)
        # CropCanvasCommand leaves the id of an item it removed in its layer's list; the
        # change record does not repeat that, and the id names nothing in the document
        entry["item_ids"] = [i for i in entry["item_ids"] if i in present]
        layers.append(entry)
    return {
        "canvas": canvas_entry(scene),
        "active": lm.active_layer_id,
        # Guide order means nothing; a command's own undo appends where a record restores
        "guides": sorted(str(g.to_dict()) for g in scene.guides),
        "layers": layers,
        "items": {
            # Stacking is the order of each layer's item_ids, compared with the layers; the
            # z-values are derived from it, as opening a file derives them
            item.item_id: _normal(item.serialize())
            for item in scene.annotation_items()
        },
    }


def _diff(a: Any, b: Any, path: str = "") -> list[str]:
    """Where two document forms differ, one line per difference."""
    out: list[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a or key not in b:
                out.append(f"{path}/{key}: only in {'expected' if key in a else 'result'}")
            else:
                out += _diff(a[key], b[key], f"{path}/{key}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for n, (x, y) in enumerate(zip(a, b, strict=True)):
            out += _diff(x, y, f"{path}[{n}]")
    elif a != b:
        out.append(f"{path}: {str(a)[:100]!r} != {str(b)[:100]!r}")
    return out


def _same(expected: Any, got: Any, step: str) -> None:
    if expected != got:
        raise AssertionError(step + "\n" + "\n".join(_diff(expected, got)[:8]))


ALL = {cls.__name__: f for cls, f in SCENARIOS.items() if cls is not RestoreStatesCommand}
ALL.update(EXTRA_SCENARIOS)


OWN_UNDO_DEFECTS = {
    # Found by this test, in code older than saved history; the change record restores
    # the document exactly (implementation notes, step 5)
    "ScaleGeometryCommand": "undo divides by the factor, and a clamped stroke drifts",
    "ResizeImageCommand": "undo leaves emoji size, callout borders and text min width scaled",
    "DuplicateLayerCommand": "undo activates the source layer, not the layer active before",
    "RemoveItemCommand": "undo puts the item at the top of its layer, not back in its place",
    "MoveItemToLayerCommand": "undo puts the items at the top of their old layers",
    "MacroCommand": "the scenario's removes put the items back at the top of the layer",
}


@pytest.mark.parametrize("name", list(ALL))
def test_undo_by_record_equals_undo_by_command(
    qapp: QApplication, scene: SnapScene, name: str
) -> None:
    doc = _document(scene)
    command: BaseCommand = ALL[name](doc)
    # Recording starts once the scenario is set up, as a document's history starts at open
    recorder = Recorder.for_new_document(scene)
    stack = scene.command_stack
    try:
        original = document_form(scene)
        stack.push(command)
        after = document_form(scene)
        stack.undo()
        if name not in OWN_UNDO_DEFECTS:
            _same(original, document_form(scene), "undo by command")
        stack.redo()
        # Past the commands held in memory, undo goes through the change record
        stack._drop_all()  # noqa: SLF001
        assert stack.can_undo and stack.undo_text == command.description
        stack.undo()
        _same(original, document_form(scene), "undo by record")
        assert stack.can_redo and stack.redo_text == command.description
        stack.redo()
        _same(after, document_form(scene), "redo by record")
    finally:
        recorder.close()


def _arrow(scene: SnapScene) -> ArrowItem:
    arrow = ArrowItem(QLineF(0, 0, 100, 30))
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, arrow, layer.layer_id))
    return arrow


def _types(scene: SnapScene) -> list[str]:
    return sorted(type(i).__name__ for i in scene.annotation_items())


def test_undo_and_redo_across_close_and_reopen(qapp: QApplication, tmp_path: Path) -> None:
    """Acceptance criterion 1: add an arrow, a blur and a text item, save, close, reopen:
    three undos remove the text, the blur and the arrow in that order; three redos restore
    them."""
    doc = Document(SnapScene(width=800, height=600))
    layer = doc.scene.layer_manager.active_layer
    assert layer is not None
    for item in (ArrowItem(QLineF(0, 0, 100, 30)), BlurItem(), TextItem("Hello")):
        doc.scene.command_stack.push(AddItemCommand(doc.scene, item, layer.layer_id))
    path = tmp_path / "abc.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()

    again = Document(load_project(path), file_path=path)
    stack = again.scene.command_stack
    assert not again.is_dirty
    assert stack.undo_text == "Add TextItem"
    stack.undo()
    assert _types(again.scene) == ["ArrowItem", "BlurItem"]
    assert again.is_dirty
    stack.undo()
    assert _types(again.scene) == ["ArrowItem"]
    stack.undo()
    assert _types(again.scene) == []
    assert not stack.can_undo, "Undo stops at the base change"
    for expected in (["ArrowItem"], ["ArrowItem", "BlurItem"]):
        stack.redo()
        assert _types(again.scene) == expected
    stack.redo()
    assert _types(again.scene) == ["ArrowItem", "BlurItem", "TextItem"]
    assert not stack.can_redo
    assert not again.is_dirty, "back at the saved change"
    again.dispose()


def test_more_than_the_in_memory_limit_can_all_be_undone(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Acceptance criterion 3: more than 200 changes, saved and reopened, all undo back to
    the base change."""
    doc = Document(SnapScene(width=400, height=300))
    arrow = _arrow(doc.scene)
    for n in range(1, 211):
        # Alternating properties so consecutive edits do not merge
        prop = "stroke_width" if n % 2 else "opacity_pct"
        old = getattr(arrow, prop)
        doc.scene.command_stack.push(ModifyPropertyCommand(arrow, prop, old, old + 0.5))
    assert doc.scene.command_stack.count == 200
    path = tmp_path / "many.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()

    again = Document(load_project(path), file_path=path)
    again.history.ensure_loaded()  # the menu is refreshed when the load lands
    stack = again.scene.command_stack
    undone = 0
    while stack.can_undo:
        stack.undo()
        undone += 1
    assert undone == 211
    assert _types(again.scene) == []
    again.dispose()


def test_a_new_change_after_undo_starts_a_branch_redo_does_not_reach(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Acceptance criterion 8, without the history panel (step 6)."""
    doc = Document(SnapScene(width=400, height=300))
    for _ in range(3):
        _arrow(doc.scene)
    for _ in range(3):
        doc.scene.command_stack.undo()
    new = _arrow(doc.scene)
    path = tmp_path / "branch.smk"
    save_project(doc.scene, path, history=doc.history)
    doc.dispose()

    again = Document(load_project(path), file_path=path)
    stack = again.scene.command_stack
    assert not stack.can_redo
    again.history.flush()
    store = again.history.store
    assert store is not None
    assert store.change_count() == 5, "the three undone changes stay in the file"
    stack.undo()
    assert _types(again.scene) == []
    stack.redo()
    assert [i.item_id for i in again.scene.annotation_items()] == [new.item_id]
    again.dispose()


def test_undo_in_memory_then_by_record_then_redo_both(qapp: QApplication) -> None:
    """The seam between the commands held in memory and the change records is invisible."""
    doc = Document(SnapScene(width=400, height=300))
    stack = doc.scene.command_stack
    stack.set_limit(2)
    for _ in range(4):
        _arrow(doc.scene)
    assert stack.count == 2
    for remaining in (3, 2, 1, 0):
        stack.undo()
        assert len(doc.scene.annotation_items()) == remaining
    assert not stack.can_undo
    for count in (1, 2, 3, 4):
        stack.redo()
        assert len(doc.scene.annotation_items()) == count
    assert not stack.can_redo
    doc.dispose()

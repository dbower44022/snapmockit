"""Saved History PRD acceptance criteria 19 and 22, which no other test covers."""

from __future__ import annotations

import zipfile
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.blur_commands import ModifyBlurMaskCommand, mask_state
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.io.exporter import ExportFormat, ExportSettings, export_scene
from snapmock.io.snagit_writer import save_snagx
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.blur_item import BlurItem
from snapmock.items.raster_region_item import RasterRegionItem

UHD = (3840, 2160)


def _add(doc: Document, item: SnapGraphicsItem) -> None:
    layer = doc.scene.layer_manager.active_layer
    assert layer is not None
    doc.scene.command_stack.push(AddItemCommand(doc.scene, item, layer.layer_id))


def _screenshot() -> QPixmap:
    image = QImage(*UHD, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#eeeeee"))
    painter = QPainter(image)
    for i in range(30):
        painter.fillRect(120 * i, 60 * i, 400, 200, QColor(20 * (i % 12), 90, 160))
    painter.end()
    return QPixmap.fromImage(image)


def test_a_blur_stroke_in_one_corner_adds_tiles_only_for_its_area(qapp: QApplication) -> None:
    """Criterion 19: a blur stroke on one corner of a 4K screenshot adds tiles only for
    the area it covers."""
    doc = Document(SnapScene(*UHD))
    try:
        _add(doc, RasterRegionItem(_screenshot()))
        blur = BlurItem(QRectF(0, 0, *UHD))
        mask = QImage(*UHD, QImage.Format.Format_ARGB32_Premultiplied)
        mask.fill(Qt.GlobalColor.transparent)
        blur.alpha_mask = mask
        blur.setPos(QPointF(0, 0))
        _add(doc, blur)
        doc.history.flush()
        store = doc.history.store
        assert store is not None
        before = store.tile_count()
        old = mask_state(blur)
        stroked = QImage(mask)
        painter = QPainter(stroked)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 255))
        painter.drawEllipse(QRectF(40, 40, 150, 150))  # inside the corner tile
        painter.end()
        blur.alpha_mask = stroked
        new = mask_state(blur)
        doc.scene.command_stack.push(ModifyBlurMaskCommand(blur, old, new))
        doc.history.flush()
        added = store.tile_count() - before
        # The 4K mask is 15 by 9 tiles; the stroke lies in one of them
        assert added == 1
    finally:
        doc.dispose()


def test_snagit_saves_and_exports_carry_no_history(qapp: QApplication, tmp_path: Path) -> None:
    """Criterion 22, Snagit saves and exported images. The clipboard holds images and
    item data, never the database; no copy path reads the working copy."""
    doc = Document(SnapScene(800, 600))
    try:
        _add(doc, RasterRegionItem(QPixmap(200, 100)))
        snagx = tmp_path / "copy.snagx"
        save_snagx(doc.scene, snagx)
        with zipfile.ZipFile(snagx) as zf:
            assert not any("history" in name for name in zf.namelist())
        for fmt in (ExportFormat.PNG, ExportFormat.JPEG, ExportFormat.SVG, ExportFormat.PDF):
            target = tmp_path / f"out{fmt.suffix}"
            export_scene(doc.scene, target, ExportSettings(format=fmt))
            raw = target.read_bytes()
            assert b"SQLite format 3" not in raw and b"history.db" not in raw, fmt
    finally:
        doc.dispose()

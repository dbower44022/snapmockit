"""Pasted or imported pixels never land on the Background layer, whose image is fixed in
place; they go on the layer above it and move (Doug's decision A of 11-07-26; General UI
PRD 6.2)."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPixmap
from PyQt6.QtWidgets import QApplication

from snapmock.core.view import SnapView
from snapmock.io.importer import place_image
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.main_window import MainWindow
from snapmock.tools.select_tool import SelectTool
from tests.test_raster_delete_and_transparent_capture import _capture, _marquee


def _mouse(view: SnapView, kind: QEvent.Type, scene_pos: QPointF) -> QMouseEvent:
    vp = QPointF(view.mapFromScene(scene_pos))
    button = Qt.MouseButton.LeftButton
    return QMouseEvent(kind, vp, vp, button, button, Qt.KeyboardModifier.NoModifier)


def _topmost(window: MainWindow, point: QPointF) -> RasterRegionItem | None:
    for item in window.scene.items(point):
        if isinstance(item, RasterRegionItem):
            return item
    return None


def _regions(window: MainWindow, background: RasterRegionItem) -> list[RasterRegionItem]:
    return [
        i
        for i in window.scene.annotation_items()
        if isinstance(i, RasterRegionItem) and i is not background
    ]


def _cut_and_paste_on_background(window: MainWindow) -> tuple[RasterRegionItem, RasterRegionItem]:
    background = _capture(window)
    _marquee(window, QRectF(10, 10, 50, 50))
    window._edit_cut()  # noqa: SLF001
    window.scene.layer_manager.set_active(background.layer_id)
    window._edit_paste(at=QPointF(150, 100))  # noqa: SLF001
    (pasted,) = _regions(window, background)
    return background, pasted


def test_a_paste_with_the_background_active_goes_above_it_and_moves(
    main_window: MainWindow,
) -> None:
    background, pasted = _cut_and_paste_on_background(main_window)
    lm = main_window.scene.layer_manager
    assert pasted.layer_id != background.layer_id
    assert lm.active_layer_id == pasted.layer_id
    assert not main_window.scene.is_fixed_in_place(pasted)
    assert _topmost(main_window, QPointF(170, 120)) is pasted
    assert main_window.selection_manager.items == [pasted]

    view = main_window._view  # noqa: SLF001
    view.resize(800, 600)
    view.show()
    tool = main_window.tool_manager.active_tool
    assert isinstance(tool, SelectTool)
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, QPointF(170, 120)))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, QPointF(200, 150)))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, QPointF(200, 150)))
    assert pasted.pos() == QPointF(180, 130)
    main_window.scene.command_stack.mark_clean()


def test_with_no_layer_above_a_new_one_is_made_and_one_undo_removes_both(
    main_window: MainWindow,
) -> None:
    background, pasted = _cut_and_paste_on_background(main_window)
    lm = main_window.scene.layer_manager
    above = lm.layers[1:]
    # _capture leaves the window's first layer above the Background; take it away
    # and paste again so the paste has to make its own layer
    for layer in above:
        layer.locked = True
    main_window.scene.layer_manager.set_active(background.layer_id)
    count = lm.count
    main_window._edit_paste(at=QPointF(20, 20))  # noqa: SLF001
    assert lm.count == count + 1
    new_layer = lm.active_layer
    assert new_layer is not None and new_layer.name == "Annotations"
    assert lm.index_of(new_layer.layer_id) == 1
    (fresh,) = [r for r in _regions(main_window, background) if r is not pasted]
    assert fresh.layer_id == new_layer.layer_id
    assert _topmost(main_window, QPointF(25, 25)) is fresh

    main_window.scene.command_stack.undo()
    assert lm.count == count
    assert fresh.scene() is None
    assert lm.active_layer_id == background.layer_id
    main_window.scene.command_stack.redo()
    assert fresh.layer_id == lm.active_layer_id and lm.count == count + 1
    for layer in above:
        layer.locked = False
    main_window.scene.command_stack.mark_clean()


def test_a_system_image_and_an_import_skip_the_background_too(
    main_window: MainWindow,
) -> None:
    background = _capture(main_window)
    lm = main_window.scene.layer_manager
    lm.set_active(background.layer_id)
    pixmap = QPixmap(10, 10)
    pixmap.fill(QColor("red"))
    item = place_image(main_window.scene, pixmap, QPointF(5, 5))
    assert item is not None and item.layer_id != background.layer_id

    clipboard = QApplication.clipboard()
    assert clipboard is not None
    main_window.clipboard.clear()
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    clipboard.setImage(image)
    lm.set_active(background.layer_id)
    main_window._edit_paste(at=QPointF(40, 40))  # noqa: SLF001
    assert all(r.layer_id != background.layer_id for r in _regions(main_window, background))
    assert len(_regions(main_window, background)) == 2
    clipboard.clear()
    main_window.scene.command_stack.mark_clean()

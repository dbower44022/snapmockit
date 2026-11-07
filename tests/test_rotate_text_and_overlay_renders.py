"""A rotated text item stays visible, and renders never take the selection handles in.

Two display findings of 11-06-26: the rotate handle made a text item vanish (its rotation
was read as a resize, and the font size went to 1), and Flatten All with a rectangle
selected merged the transform handles into the image.
"""

from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.merge_commands import MergeLayersCommand
from snapmock.core.render_engine import RenderEngine
from snapmock.core.scene import SnapScene
from snapmock.core.selection_manager import SelectionManager
from snapmock.core.view import SnapView
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.items.text_item import TextItem
from snapmock.tools.select_tool import SelectTool, _State
from snapmock.ui.transform_handles import ROTATE_HANDLE_OFFSET


@pytest.fixture()
def scene(qapp: QApplication) -> SnapScene:
    return SnapScene(width=400, height=300)


def _view_for(qtbot: QtBot, scene: SnapScene) -> SnapView:
    view = SnapView(scene)
    view.resize(800, 600)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(200, 150)
    return view


def _mouse(view: SnapView, kind: QEvent.Type, scene_pos: QPointF) -> QMouseEvent:
    vp_pos = QPointF(view.mapFromScene(scene_pos))
    button = Qt.MouseButton.LeftButton
    return QMouseEvent(kind, vp_pos, vp_pos, button, button, Qt.KeyboardModifier.NoModifier)


def _add(scene: SnapScene, item: SnapGraphicsItem, x: float, y: float) -> None:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    item.setPos(x, y)
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))


def _selecting_tool(scene: SnapScene, item: SnapGraphicsItem) -> SelectTool:
    sm = SelectionManager(scene)
    tool = SelectTool()
    tool.activate(scene, sm)
    sm.select(item)
    return tool


# --- the rotate handle on text ---


def test_rotating_text_keeps_its_font_and_its_rotation(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    item = TextItem(text="Rotate me")
    _add(scene, item, 120, 120)
    font_size = item.text_document.defaultFont().pointSize()
    width = item.text_width
    tool = _selecting_tool(scene, item)
    assert tool._handles is not None
    frame = tool._handles.current_rect
    centre = frame.center()
    handle = QPointF(centre.x(), frame.top() - ROTATE_HANDLE_OFFSET)
    # A quarter turn clockwise: from above the centre to its right
    end = QPointF(centre.x() + (centre.y() - handle.y()), centre.y())

    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, handle))
    assert tool._state is _State.HANDLE_DRAG
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, end))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, end))

    assert item.text_document.defaultFont().pointSize() == font_size
    assert item.text_width == width
    xform = item.transform()
    assert xform.m12() == pytest.approx(1.0, abs=0.05)  # 90 degrees: sin = 1
    assert item.isVisible() and item.scene() is scene

    scene.command_stack.undo()
    assert item.transform().isIdentity()
    assert item.text_document.defaultFont().pointSize() == font_size


# --- renders leave the handles out ---


def _selected_rectangle(qtbot: QtBot, scene: SnapScene) -> tuple[RectangleItem, SelectTool]:
    _view_for(qtbot, scene)
    item = RectangleItem(QRectF(0, 0, 100, 60))
    item.stroke_color = QColor("red")
    _add(scene, item, 100, 100)
    tool = _selecting_tool(scene, item)
    assert tool._handles is not None and tool._handles.scene() is scene
    return item, tool


def _render_without_selection(scene: SnapScene, tool: SelectTool) -> QImage:
    assert tool._handles is not None
    tool._handles.setVisible(False)
    try:
        colour = scene.background_color
        return RenderEngine(scene).render_layers_composite(
            [layer.layer_id for layer in scene.layer_manager.layers],
            background=colour if colour.alpha() == 255 else None,
        )
    finally:
        tool._handles.setVisible(True)


def test_flatten_all_leaves_the_selection_handles_out(qtbot: QtBot, scene: SnapScene) -> None:
    _item, tool = _selected_rectangle(qtbot, scene)
    scene.layer_manager.add_layer("Second")
    expected = _render_without_selection(scene, tool)

    command = MergeLayersCommand.flatten_all(scene)
    scene.command_stack.push(command)

    region = command.region
    assert isinstance(region, RasterRegionItem)
    assert region.pixmap.toImage().convertToFormat(expected.format()) == expected
    assert tool._handles is not None and tool._handles.isVisible()


def test_copy_of_a_selection_leaves_the_handles_out(qtbot: QtBot, scene: SnapScene) -> None:
    from snapmock.core.clipboard_manager import ClipboardManager

    item, tool = _selected_rectangle(qtbot, scene)
    clipboard = ClipboardManager(scene)
    with_handles = clipboard._render_items_to_image([item])
    assert tool._handles is not None
    tool._handles.setVisible(False)
    without_handles = clipboard._render_items_to_image([item])
    tool._handles.setVisible(True)
    assert with_handles is not None and with_handles == without_handles

"""Typing in place (Text & Callout PRD 2.0, Sections 2.4 and 4.11.2).

The editor is part of the canvas: a child of the item, laid over its own text frame, so the
item stays drawn while typing and the text wraps where it will be drawn afterwards.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter
from PyQt6.QtWidgets import QGraphicsProxyWidget

from snapmock.commands.add_item import AddItemCommand
from snapmock.config.constants import BubbleShape
from snapmock.items.callout_item import CalloutItem
from snapmock.items.text_item import TextItem
from snapmock.main_window import MainWindow
from snapmock.tools.text_tool import TextTool

Button = Qt.MouseButton
Modifier = Qt.KeyboardModifier


def _add(window: MainWindow, item: CalloutItem | TextItem) -> None:
    scene = window.scene
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))


def _text_tool(window: MainWindow) -> TextTool:
    tool = window.tool_manager.tool("text")
    assert isinstance(tool, TextTool)
    return tool


def _start(window: MainWindow, item: CalloutItem | TextItem) -> TextTool:
    window.selection_manager.select_items([item])
    window.tool_manager.activate("text")
    tool = _text_tool(window)
    assert tool.editing_item is item
    return tool


def _callout(text: str = "Click Save to keep your changes before closing.") -> CalloutItem:
    return CalloutItem(text, QRectF(60, 60, 220, 90), QPointF(40, 260))


def _render(window: MainWindow, item: CalloutItem | TextItem, zoom: float) -> QImage:
    """The item's area of the scene, drawn at *zoom*, with no selection handles."""
    scene = window.scene
    rect = item.sceneBoundingRect().adjusted(-4, -4, 4, 4)
    img = QImage(
        int(rect.width() * zoom) + 1, int(rect.height() * zoom) + 1, QImage.Format.Format_ARGB32
    )
    img.fill(QColor("white"))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    only = {item, *item.childItems()}
    hidden = [gi for gi in scene.items() if gi not in only and gi.isVisible()]
    for gi in hidden:
        gi.setVisible(False)
    try:
        scene.render(painter, QRectF(0, 0, img.width(), img.height()), rect)
    finally:
        for gi in hidden:
            gi.setVisible(True)
    painter.end()
    return img


def _different_pixels(a: QImage, b: QImage) -> float:
    assert a.size() == b.size()
    diff = 0
    for y in range(a.height()):
        for x in range(a.width()):
            pa, pb = QColor(a.pixel(x, y)), QColor(b.pixel(x, y))
            if (
                abs(pa.red() - pb.red())
                + abs(pa.green() - pb.green())
                + abs(pa.blue() - pb.blue())
                > 96
            ):
                diff += 1
    return diff / (a.width() * a.height())


def _hide_marks(tool: TextTool) -> None:
    """The cursor and the dashed outline are the only marks typing adds; take them away."""
    editor = tool.active_editor
    assert editor is not None
    editor.setCursorWidth(0)
    cursor = editor.textCursor()
    cursor.clearSelection()
    editor.setTextCursor(cursor)
    outline = tool._outline  # noqa: SLF001
    assert outline is not None
    outline.setVisible(False)


# --------------------------------------------------------------------------- the editor


def test_the_callout_stays_drawn_and_the_editor_lives_in_the_canvas(
    main_window: MainWindow,
) -> None:
    item = _callout()
    _add(main_window, item)
    tool = _start(main_window, item)
    assert item.opacity() == 1.0
    # The item goes on drawing its own text; the editor paints only the cursor and selection
    assert item.editing_part is None
    proxies = [c for c in item.childItems() if isinstance(c, QGraphicsProxyWidget)]
    assert len(proxies) == 1
    assert proxies[0].widget() is tool.active_editor
    frame = item.text_frame()
    assert proxies[0].mapToParent(QPointF(0, 0)) == frame.origin
    # The editor lays out at the item's width
    assert item.text_document.textWidth() == frame.width
    # The dashed outline marks the text area, and nothing fills behind the text
    outline = tool._outline  # noqa: SLF001
    assert outline is not None
    assert outline.rect() == frame.area
    assert outline.pen().style() == Qt.PenStyle.DashLine
    tool.cancel()
    assert not [
        c for c in item.childItems() if isinstance(c, QGraphicsProxyWidget) and c.isVisible()
    ]


def test_typing_while_editing_looks_like_the_finished_callout(main_window: MainWindow) -> None:
    item = _callout()
    _add(main_window, item)
    for zoom in (0.5, 1.0, 2.0):
        before = _render(main_window, item, zoom)
        tool = _start(main_window, item)
        _hide_marks(tool)
        during = _render(main_window, item, zoom)
        tool.cancel()
        main_window.tool_manager.activate("select")
        main_window.selection_manager.deselect_all()
        assert _different_pixels(before, during) < 0.002, zoom


def test_typing_on_a_rotated_callout_looks_like_the_finished_callout(
    main_window: MainWindow,
) -> None:
    item = _callout()
    _add(main_window, item)
    item.setTransformOriginPoint(item.geometry_rect().center())
    item.setRotation(30)
    before = _render(main_window, item, 1.0)
    tool = _start(main_window, item)
    _hide_marks(tool)
    during = _render(main_window, item, 1.0)
    tool.cancel()
    assert _different_pixels(before, during) < 0.002


def test_typing_in_an_ellipse_wraps_in_its_text_area(main_window: MainWindow) -> None:
    item = _callout()
    item.bubble_shape = BubbleShape.ELLIPSE
    _add(main_window, item)
    tool = _start(main_window, item)
    frame = item.text_frame()
    editor = tool.active_editor
    assert editor is not None
    assert abs(editor.width() - frame.width) < 1.0
    assert frame.width < item.geometry_rect().width() * 0.75
    tool.cancel()


def test_typed_text_is_one_undo_step_and_an_empty_callout_is_kept(
    main_window: MainWindow,
) -> None:
    item = _callout("Old")
    _add(main_window, item)
    stack = main_window.scene.command_stack
    tool = _start(main_window, item)
    editor = tool.active_editor
    assert editor is not None
    editor.textCursor().insertText("New words")
    tool.cancel()
    assert item.plain_text() == "New words"
    assert stack.undo_text == "Edit text"
    stack.undo()
    assert item.plain_text() == "Old"
    # Emptied: the callout stays, its tails still point
    tool = _start(main_window, item)
    editor = tool.active_editor
    assert editor is not None
    cursor = editor.textCursor()
    cursor.select(cursor.SelectionType.Document)
    cursor.removeSelectedText()
    tool.cancel()
    assert item.scene() is main_window.scene
    assert item.plain_text() == ""


def test_an_emptied_text_box_is_still_removed(main_window: MainWindow) -> None:
    item = TextItem(text="Gone soon", pos_x=40, pos_y=40)
    _add(main_window, item)
    tool = _start(main_window, item)
    editor = tool.active_editor
    assert editor is not None
    cursor = editor.textCursor()
    cursor.select(cursor.SelectionType.Document)
    cursor.removeSelectedText()
    tool.cancel()
    assert item.scene() is None


def test_the_text_box_types_in_place_at_its_padding(main_window: MainWindow) -> None:
    item = TextItem(text="Some words in a box", pos_x=40, pos_y=40)
    item.padding = 9
    _add(main_window, item)
    before = _render(main_window, item, 1.0)
    tool = _start(main_window, item)
    assert item.opacity() == 1.0
    proxy = tool._proxy  # noqa: SLF001
    assert proxy is not None
    assert proxy.mapToParent(QPointF(0, 0)) == QPointF(9, 9)
    _hide_marks(tool)
    during = _render(main_window, item, 1.0)
    tool.cancel()
    assert _different_pixels(before, during) < 0.002


def test_keys_reach_the_editor_through_the_view(main_window: MainWindow) -> None:
    item = _callout("")
    _add(main_window, item)
    tool = _start(main_window, item)
    view = main_window.view
    for ch in "Hi":
        ev = QKeyEvent(QEvent.Type.KeyPress, ord(ch), Modifier.NoModifier, ch)
        view.keyPressEvent(ev)
    assert item.plain_text() == "Hi"
    bold = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Modifier.ControlModifier)
    editor = tool.active_editor
    assert editor is not None
    cursor = editor.textCursor()
    cursor.select(cursor.SelectionType.Document)
    editor.setTextCursor(cursor)
    view.keyPressEvent(bold)
    assert editor.textCursor().charFormat().fontWeight() >= 700
    tool.cancel()


# --------------------------------------------------------------------------- the header


def _press(window: MainWindow, scene_pos: QPointF) -> None:
    view_pos = QPointF(window.view.mapFromScene(scene_pos))
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress, view_pos, Button.LeftButton, Button.LeftButton,
        Modifier.NoModifier,
    )  # fmt: skip
    window.tool_manager.handle_mouse_press(press)


def test_the_header_types_in_place_and_clicks_move_between_header_and_body(
    main_window: MainWindow,
) -> None:
    item = _callout("Body text")
    item.header_enabled = True
    _add(main_window, item)
    band = item.header_band_rect()
    assert band is not None
    tool = _text_tool(main_window)
    main_window.tool_manager.activate("text")
    tool.start_editing_at(item, item.mapToScene(band.center()))
    assert tool.editing_item is item and tool._editing_part == "header"  # noqa: SLF001
    editor = tool.active_editor
    assert editor is not None
    assert editor.document() is item.header_document
    cursor = editor.textCursor()
    cursor.select(cursor.SelectionType.Document)
    cursor.insertText("Heads up")
    # A click on the body text moves typing there; the header session is one command
    _press(main_window, item.mapToScene(item.text_area_rect().center()))
    assert tool._editing_part == "body"  # noqa: SLF001
    stack = main_window.scene.command_stack
    assert "Heads up" in item.header_document.toPlainText()
    tool.cancel()
    stack.undo()
    assert item.header_document.toPlainText() == "Title"


def test_start_editing_at_places_the_cursor_under_the_click(main_window: MainWindow) -> None:
    item = _callout("abcdefghijklmnop")
    _add(main_window, item)
    main_window.tool_manager.activate("text")
    tool = _text_tool(main_window)
    frame = item.text_frame()
    tool.start_editing_at(item, item.mapToScene(frame.origin + QPointF(1, 3)))
    editor = tool.active_editor
    assert editor is not None
    assert not editor.textCursor().hasSelection()
    assert editor.textCursor().position() == 0
    tool.cancel()

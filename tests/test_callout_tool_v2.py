"""The Callout tool of Text & Callout PRD 2.0: creation (4.3), the Tool Options Bar's
callout controls (4.12), and the preset gallery with its built-in presets (4.14)."""

from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QMouseEvent

from snapmock.commands.add_item import AddItemCommand
from snapmock.config.constants import (
    BubbleShape,
    FillType,
    TailForm,
    TextFit,
    TipMarker,
)
from snapmock.core.tool_themes import builtin_presets, migrate_padding
from snapmock.core.view import SnapView
from snapmock.items.callout_item import CalloutItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.main_window import MainWindow
from snapmock.tools.callout_tool import (
    CalloutTool,
    callout_preview_pixmap,
    callout_style_values,
)

LEFT = Qt.MouseButton.LeftButton


def _mouse(view: SnapView, kind: QEvent.Type, pos: QPointF, mods=Qt.KeyboardModifier.NoModifier):
    vp = QPointF(view.mapFromScene(pos))
    return QMouseEvent(kind, vp, vp, LEFT, LEFT, mods)


def _tool(window: MainWindow) -> CalloutTool:
    window.tool_manager.activate("callout")
    tool = window.tool_manager.tool("callout")
    assert isinstance(tool, CalloutTool)
    return tool


def _add(window: MainWindow, item: object) -> None:
    layer = window.scene.layer_manager.active_layer
    assert layer is not None
    window.scene.command_stack.push(AddItemCommand(window.scene, item, layer.layer_id))


def _callouts(window: MainWindow) -> list[CalloutItem]:
    return [i for i in window.scene.items() if isinstance(i, CalloutItem)]


def test_creation_defaults_carry_every_2_0_key() -> None:
    d = CalloutTool().creation_defaults
    for key in (
        "border_radius",
        "starburst_depth",
        "cloud_lobes",
        "banner_notch",
        "tag_point",
        "hexagon_slant",
        "cut_corner",
        "padding_top",
        "padding_left",
        "text_fit",
        "max_text_width",
        "fill_type",
        "bg_color_2",
        "gradient_angle",
        "header_enabled",
        "header_color",
        "tail_form",
        "tip_marker",
        "tip_marker_size",
        "line_width",
        "bubble_count",
        "attach_tips",
    ):
        assert key in d, key
    assert "padding" not in d
    assert d["text_fit"] is TextFit.GROW_HEIGHT
    assert d["tail_form"] is TailForm.WEDGE and d["tip_marker"] is TipMarker.NONE


def test_creation_defaults_reach_the_item_and_its_tails(qtbot: object) -> None:
    tool = CalloutTool()
    d = tool.creation_defaults
    d.update(
        bubble_shape=BubbleShape.HEXAGON,
        hexagon_slant=0.2,
        tail_form=TailForm.LINE,
        tip_marker=TipMarker.ARROWHEAD,
        text_fit=TextFit.SCALE_TEXT,
        fill_type=FillType.RADIAL,
        padding_left=20.0,
        header_enabled=True,
        tail_width=30.0,
    )
    item = CalloutItem(text="", rect=QRectF(0, 0, 200, 80), tail_tip=QPointF(100, 200))
    tool._apply_creation_defaults(item)  # noqa: SLF001
    assert item.bubble_shape is BubbleShape.HEXAGON
    assert item.hexagon_slant == pytest.approx(0.2)
    assert item.tail(0).form is TailForm.LINE
    assert item.tail(0).tip_marker is TipMarker.ARROWHEAD
    assert item.text_fit is TextFit.SCALE_TEXT
    assert item.fill_type is FillType.RADIAL
    assert item.padding_left == 20.0 and item.header_enabled
    assert item.tail_width == pytest.approx(30.0, abs=0.5)


def test_a_saved_single_padding_spreads_over_the_four() -> None:
    defaults = CalloutTool().creation_defaults
    out = migrate_padding({"padding": 6.0}, defaults)
    assert "padding" not in out
    assert out["padding_top"] == out["padding_left"] == 6.0


def test_single_click_keeps_the_body_inside_the_canvas(main_window: MainWindow) -> None:
    tool = _tool(main_window)
    canvas = main_window.scene.canvas_rect
    # Near the top-right corner: above-right does not fit; below-left does.
    tip = QPointF(canvas.right() - 20, canvas.top() + 20)
    rect = tool.default_body_rect(tip)
    assert canvas.contains(rect)
    assert rect.top() > tip.y() and rect.right() < tip.x()
    # In the middle: above-right, as 1.10 placed it.
    mid = canvas.center()
    rect = tool.default_body_rect(mid)
    assert rect.bottom() < mid.y() and rect.left() > mid.x()


def test_the_press_anchors_the_first_tip_to_the_object_under_it(
    main_window: MainWindow,
) -> None:
    target = RectangleItem(QRectF(0, 0, 120, 80))
    target.fill_color = QColor("#ff0000")  # an unfilled rectangle is hit only on its stroke
    target.setPos(300, 300)
    _add(main_window, target)
    tool = _tool(main_window)
    view = main_window.view
    tip = QPointF(340, 330)
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, tip))
    assert tool._target_highlight is not None  # noqa: SLF001
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, QPointF(420, 230)))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, QPointF(500, 150)))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, QPointF(500, 150)))
    (callout,) = _callouts(main_window)
    tail = callout.tail(0)
    assert tail.anchor_id == target.item_id
    assert tail.anchor_point is not None
    assert callout.max_text_width == pytest.approx(callout.text_area_rect().width())
    # The tip follows the target.
    target.setPos(310, 300)
    tip_scene = callout.mapToScene(callout.resolved_tip(0))
    assert tip_scene.x() == pytest.approx(350, abs=0.5)


def test_alt_press_places_the_tip_without_anchoring(main_window: MainWindow) -> None:
    target = RectangleItem(QRectF(0, 0, 120, 80))
    target.fill_color = QColor("#ff0000")  # an unfilled rectangle is hit only on its stroke
    target.setPos(300, 300)
    _add(main_window, target)
    tool = _tool(main_window)
    view = main_window.view
    alt = Qt.KeyboardModifier.AltModifier
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, QPointF(340, 330), alt))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, QPointF(340, 330), alt))
    (callout,) = _callouts(main_window)
    assert not callout.tail(0).anchored


def _two_selected(window: MainWindow) -> list[CalloutItem]:
    items = [
        CalloutItem("one", QRectF(50, 50, 200, 80), QPointF(60, 220)),
        CalloutItem("two", QRectF(400, 50, 200, 80), QPointF(410, 220)),
    ]
    for item in items:
        _add(window, item)
    window.selection_manager.select_items(items)
    return items


def test_a_bar_control_restyles_selected_callouts_in_one_undo_step(
    main_window: MainWindow,
) -> None:
    items = _two_selected(main_window)
    tool = _tool(main_window)
    main_window.selection_manager.select_items(items)
    stack = main_window.scene.command_stack
    before = stack.undo_text if hasattr(stack, "undo_text") else None
    rects = [i.box_rect for i in items]
    tool._opt_fit.setCurrentIndex(tool._opt_fit.findData(TextFit.SHRINK_TO_TEXT))  # noqa: SLF001
    assert tool.creation_defaults["text_fit"] is TextFit.SHRINK_TO_TEXT
    assert all(i.text_fit is TextFit.SHRINK_TO_TEXT for i in items)
    tool._tail_form_buttons[TailForm.BUBBLES].click()  # noqa: SLF001
    assert all(i.tail(0).form is TailForm.BUBBLES for i in items)
    stack.undo()
    assert all(i.tail(0).form is TailForm.WEDGE for i in items)
    stack.undo()
    assert all(i.text_fit is TextFit.GROW_HEIGHT for i in items)
    assert [i.box_rect for i in items] == rects
    _ = before


def test_the_shared_bar_colour_reaches_selected_callouts(main_window: MainWindow) -> None:
    items = _two_selected(main_window)
    _tool(main_window)
    main_window.selection_manager.select_items(items)
    bar = main_window._tool_options  # noqa: SLF001
    picker = bar.shared_widgets["bg_color"]
    picker.color_changed.emit(QColor("#123456"))
    assert all(i.bg_color == QColor("#123456") for i in items)
    main_window.scene.command_stack.undo()
    assert all(i.bg_color == QColor("#FFFFCC") for i in items)


def test_six_built_in_presets_are_listed_for_the_callout(main_window: MainWindow) -> None:
    names = {p.name for p in builtin_presets("callout")}
    assert names == {"Classic", "Note", "Warning", "Info", "Thought", "Label"}
    themes = main_window._tool_themes  # noqa: SLF001
    assert names <= set(themes.preset_names("callout"))
    assert builtin_presets("rectangle") == []
    assert not set(themes.preset_names("rectangle")) & names


def test_the_gallery_draws_a_tile_per_preset(main_window: MainWindow) -> None:
    _tool(main_window)
    bar = main_window._tool_options  # noqa: SLF001
    bar._populate_preset_menu()  # noqa: SLF001
    tiles = bar.gallery_tiles
    assert {"Classic", "Warning", "Label"} <= set(tiles)
    assert not tiles["Warning"].icon().isNull()
    assert not callout_preview_pixmap({}).isNull()


def test_a_preset_restyles_selected_callouts_keeping_text_size_and_tips(
    main_window: MainWindow,
) -> None:
    items = _two_selected(main_window)
    _tool(main_window)
    main_window.selection_manager.select_items(items)
    bar = main_window._tool_options  # noqa: SLF001
    bar._populate_preset_menu()  # noqa: SLF001
    texts = [i.text for i in items]
    rects = [i.box_rect for i in items]
    tips = [i.tail(0).tip for i in items]
    bar.gallery_tiles["Warning"].click()
    tool = main_window.tool_manager.tool("callout")
    assert tool is not None
    assert tool.creation_defaults["bubble_shape"] is BubbleShape.STARBURST
    for item, text, rect, tip in zip(items, texts, rects, tips, strict=True):
        assert item.bubble_shape is BubbleShape.STARBURST
        assert item.font.bold()
        assert item.text == text and item.box_rect == rect and item.tail(0).tip == tip
    main_window.scene.command_stack.undo()
    assert all(i.bubble_shape is BubbleShape.ROUNDED_RECT for i in items)


def test_save_current_as_preset_stores_the_selected_callouts_style(
    main_window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = CalloutItem("x", QRectF(50, 50, 200, 80), QPointF(60, 220))
    item.bubble_shape = BubbleShape.TAG
    item.tail_form = TailForm.LINE
    _add(main_window, item)
    tool = _tool(main_window)
    main_window.selection_manager.select_items([item])
    bar = main_window._tool_options  # noqa: SLF001
    monkeypatch.setattr(bar, "_ask_preset_name", lambda initial="": "Mine")
    bar._save_as_preset()  # noqa: SLF001
    themes = main_window._tool_themes  # noqa: SLF001
    preset = themes.preset_store.preset("callout", "Mine")
    assert preset is not None
    assert preset.values["bubble_shape"] is BubbleShape.TAG
    assert preset.values["tail_form"] is TailForm.LINE
    assert tool.creation_defaults["bubble_shape"] is BubbleShape.TAG
    assert callout_style_values(item)["bubble_shape"] is BubbleShape.TAG


def test_no_callout_control_is_greyed_out(main_window: MainWindow) -> None:
    from PyQt6.QtWidgets import QWidget

    _tool(main_window)
    bar = main_window._tool_options  # noqa: SLF001
    for widget in bar.findChildren(QWidget):
        assert widget.isEnabled(), widget.accessibleName()

"""Callout point editing (Text & Callout PRD 2.0, Sections 4.8.2, 4.8.6, 4.10, 4.13)."""

from __future__ import annotations

import math

import pytest
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QMessageBox
from pytestqt.qtbot import QtBot

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.move_items import MoveItemsCommand
from snapmock.commands.move_tail_command import MoveTailCommand
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.config.constants import TailForm, TailStyle
from snapmock.core.scene import SnapScene
from snapmock.core.selection_manager import SelectionManager
from snapmock.core.view import SnapView
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.callout_geometry import width_fraction
from snapmock.items.callout_item import CalloutItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.tools.point_edit import (
    CalloutPointSession,
    HandleKind,
    callout_tail_notifier,
    session_for,
)
from snapmock.tools.select_tool import SelectTool, callout_point_target

NONE = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
ALT = Qt.KeyboardModifier.AltModifier
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture()
def scene(qapp: QApplication) -> SnapScene:
    return SnapScene(width=800, height=600)


def _view_for(qtbot: QtBot, scene: SnapScene) -> SnapView:
    view = SnapView(scene)
    view.resize(800, 600)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(300, 250)
    return view


def _mouse(
    view: SnapView,
    kind: QEvent.Type,
    scene_pos: QPointF,
    modifiers: Qt.KeyboardModifier = NONE,
) -> QMouseEvent:
    vp = QPointF(view.mapFromScene(scene_pos))
    button = Qt.MouseButton.LeftButton
    return QMouseEvent(kind, vp, vp, button, button, modifiers)


def _add(scene: SnapScene, item: SnapGraphicsItem) -> SnapGraphicsItem:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))
    return item


def _callout(scene: SnapScene) -> CalloutItem:
    item = CalloutItem("Hi", QRectF(200, 100, 200, 80), QPointF(300, 320))
    item.text_fit = item.text_fit.FIXED
    _add(scene, item)
    return item


def _tool(scene: SnapScene) -> tuple[SelectTool, SelectionManager]:
    sm = SelectionManager(scene)
    tool = SelectTool()
    tool.activate(scene, sm)
    return tool, sm


def _drag(
    tool: SelectTool,
    view: SnapView,
    start: QPointF,
    end: QPointF,
    modifiers: Qt.KeyboardModifier = NONE,
) -> None:
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, start, modifiers))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, end, modifiers))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, end, modifiers))


def _session(tool: SelectTool, item: CalloutItem) -> CalloutPointSession:
    assert tool.enter_point_edit(item)
    session = tool.point_session
    assert isinstance(session, CalloutPointSession)
    return session


def _handle(session: CalloutPointSession, key: str) -> QPointF:
    for h in session.handles():
        if h.key == key:
            return QPointF(h.pos)
    raise AssertionError(key)


def _close(a: QPointF, b: QPointF, tol: float = 1.0) -> bool:
    return math.hypot(a.x() - b.x(), a.y() - b.y()) <= tol


def test_session_for_a_callout(scene: SnapScene) -> None:
    item = _callout(scene)
    assert isinstance(session_for(item), CalloutPointSession)


def test_handles_for_every_tail(scene: SnapScene) -> None:
    item = _callout(scene)
    item.tails = [*item.tails, item.new_tail(QPointF(500, 140))]
    item.tail_style = TailStyle.CURVED
    session = CalloutPointSession(item)
    kinds = {h.key: h.kind for h in session.handles()}
    for i in (0, 1):
        assert kinds[f"tip{i}"] is HandleKind.TIP
        assert kinds[f"bs{i}"] is HandleKind.BASE
        assert kinds[f"be{i}"] is HandleKind.BASE
        assert kinds[f"bc{i}"] is HandleKind.BASE_CENTER
        assert kinds[f"ctl{i}"] is HandleKind.CONTROL
    # Tips last, so they win a hit test
    assert session.handles()[-1].key.startswith("tip")
    # The body's rectangle (four sides) and each curved tail's two guide lines
    assert len(session.guide_lines()) == 4 + 4
    assert [kinds[f"body{i}"] for i in range(4)] == [HandleKind.BODY] * 4


def test_line_form_hides_the_base_points(scene: SnapScene) -> None:
    item = _callout(scene)
    item.tail_form = TailForm.LINE
    keys = [h.key for h in CalloutPointSession(item).handles()]
    assert "bs0" not in keys and "be0" not in keys and "bc0" in keys


def test_double_click_on_tail_enters_point_editing_and_in_text_does_not(
    qtbot: QtBot, scene: SnapScene
) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    tip = item.mapToScene(item.tail_geometries()[0].tip)
    on_tail = QPointF(tip.x(), tip.y() - 30)
    tool.mouse_double_click(_mouse(view, QEvent.Type.MouseButtonDblClick, on_tail))
    assert isinstance(tool.point_session, CalloutPointSession)
    assert "Ctrl+click: add tail" in tool.status_hint
    text = item.mapToScene(item.text_area_rect().center())
    assert not callout_point_target(item, text)


def test_dragging_one_base_point_widens_the_tail(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    session = _session(tool, item)
    before = item.tail_geometries()[0]
    # On the bottom edge the outline runs right to left: the end point is the left one
    start_pos = QPointF(before.start)
    _drag(tool, view, _handle(session, "be0"), item.mapToScene(QPointF(260, 180)))
    after = item.tail_geometries()[0]
    assert after.width > before.width + 20
    assert _close(after.start, start_pos)  # the other base point stayed put
    assert not item.tail(0).auto_place
    stack = scene.command_stack
    assert isinstance(stack._commands[stack._index - 1], MoveTailCommand)  # noqa: SLF001
    scene.command_stack.undo()
    assert abs(item.tail_geometries()[0].width - before.width) < 0.5
    assert item.tail(0).auto_place
    scene.command_stack.redo()
    assert item.tail_geometries()[0].width > before.width + 20


def test_base_points_never_cross_or_come_closer_than_4px(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    session = _session(tool, item)
    geom = item.tail_geometries()[0]
    # Drag the start point past the end point
    target = item.mapToScene(QPointF(geom.end.x() - 30, geom.end.y()))
    start = _handle(session, "bs0")
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, start))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, item.mapToScene(geom.end)))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, target))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, target))
    after = item.tail_geometries()[0]
    assert after.width == pytest.approx(4.0, abs=0.5)


def test_base_center_moves_both_keeping_the_width(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    session = _session(tool, item)
    before = item.tail_geometries()[0]
    _drag(tool, view, _handle(session, "bc0"), item.mapToScene(QPointF(250, 180)))
    after = item.tail_geometries()[0]
    assert after.width == pytest.approx(before.width, abs=0.5)
    assert _close(after.center, QPointF(250, 180), 1.5)
    assert not item.tail(0).auto_place


def test_shift_snaps_a_base_point_to_a_corner(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    item.bubble_shape = item.bubble_shape.RECT
    session = _session(tool, item)
    _drag(tool, view, _handle(session, "be0"), item.mapToScene(QPointF(206, 176)), SHIFT)
    assert _close(item.tail_geometries()[0].end, QPointF(200, 180), 0.5)


def test_tip_drag_shift_constrains_the_angle(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    session = _session(tool, item)
    center = item.tail_geometries()[0].center  # the angle is taken from the press's center
    _drag(tool, view, _handle(session, "tip0"), QPointF(390, 330), SHIFT)
    geom = item.tail_geometries()[0]
    angle = math.degrees(math.atan2(geom.tip.y() - center.y(), geom.tip.x() - center.x()))
    assert abs(angle / 15 - round(angle / 15)) < 1e-3


def _target(scene: SnapScene) -> RectangleItem:
    rect = RectangleItem(rect=QRectF(0, 0, 80, 60))
    rect.fill_color = rect.stroke_color  # filled, so its inside is hit
    rect.setPos(500, 300)
    _add(scene, rect)
    return rect


def test_tip_released_over_an_object_anchors_and_follows_it(
    qtbot: QtBot, scene: SnapScene
) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    rect = _target(scene)
    session = _session(tool, item)
    tip = _handle(session, "tip0")
    over = QPointF(540, 330)
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, tip))
    tool.mouse_move(_mouse(view, QEvent.Type.MouseMove, over))
    assert session.highlight_rect() is not None
    assert tool.status_hint.startswith("Release to attach")
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, over))
    tail = item.tail(0)
    assert tail.anchored and tail.anchor_id == rect.item_id
    assert {h.key: h.kind for h in session.handles()}["tip0"] is HandleKind.TIP_ANCHORED
    # The target moves; the tip follows
    scene.command_stack.push(MoveItemsCommand([rect], QPointF(40, 20)))
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(580, 350))
    # The callout moves alone; the anchored tip stays on its target
    scene.command_stack.push(MoveItemsCommand([item], QPointF(-50, 0)))
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(580, 350))
    # Both move together; the tip moves once
    scene.command_stack.push(MoveItemsCommand([item, rect], QPointF(10, 10)))
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(590, 360))


def test_alt_places_without_anchoring_and_detaches(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    _target(scene)
    session = _session(tool, item)
    _drag(tool, view, _handle(session, "tip0"), QPointF(540, 330), ALT)
    assert not item.tail(0).anchored
    _drag(tool, view, _handle(session, "tip0"), QPointF(545, 335))
    assert item.tail(0).anchored
    _drag(tool, view, _handle(session, "tip0"), QPointF(550, 340), ALT)
    assert not item.tail(0).anchored
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(550, 340))


def test_attach_tips_off_places_without_anchoring(qtbot: QtBot, scene: SnapScene) -> None:
    item = _callout(scene)
    _target(scene)
    session = CalloutPointSession(item)
    session.attach_tips = False
    session.begin_drag("tip0")
    session.drag_to("tip0", QPointF(540, 330), NONE)
    command = session.end_drag()
    assert command is not None
    assert not item.tail(0).anchored


def test_deleting_the_target_leaves_the_tip_and_undo_resumes(
    qtbot: QtBot, scene: SnapScene
) -> None:
    item = _callout(scene)
    rect = _target(scene)
    session = CalloutPointSession(item)
    session.begin_drag("tip0")
    session.drag_to("tip0", QPointF(540, 330), NONE)
    scene.command_stack.push(session.end_drag())  # type: ignore[arg-type]
    scene.command_stack.push(RemoveItemCommand(scene, rect))
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(540, 330))
    scene.command_stack.undo()
    scene.command_stack.push(MoveItemsCommand([rect], QPointF(0, 30)))
    assert _close(item.mapToScene(item.resolved_tip(0)), QPointF(540, 360))


def test_ctrl_click_adds_a_tail_and_delete_removes_it(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    session = _session(tool, item)
    seen: list[object] = []
    callout_tail_notifier.tail_selected.connect(lambda _i, idx: seen.append(idx))
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, QPointF(600, 80), CTRL))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, QPointF(600, 80), CTRL))
    assert item.tail_count == 2
    assert tool.point_session is session
    assert session.selected_tail_index == 1
    assert seen[-1] == 1
    assert _close(item.mapToScene(item.resolved_tip(1)), QPointF(600, 80))
    delete = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, NONE)
    assert tool.key_press(delete)
    assert item.tail_count == 1
    assert item.scene() is scene  # the callout itself stays
    scene.command_stack.undo()
    assert item.tail_count == 2
    scene.command_stack.undo()
    assert item.tail_count == 1


def test_ctrl_click_on_an_object_adds_an_anchored_tail(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, _sm = _tool(scene)
    item = _callout(scene)
    rect = _target(scene)
    _session(tool, item)
    tool.mouse_press(_mouse(view, QEvent.Type.MouseButtonPress, QPointF(520, 320), CTRL))
    tool.mouse_release(_mouse(view, QEvent.Type.MouseButtonRelease, QPointF(520, 320), CTRL))
    assert item.tail_count == 2
    assert item.tail(1).anchor_id == rect.item_id


def test_consecutive_drags_of_the_same_tail_merge(scene: SnapScene) -> None:
    item = _callout(scene)
    session = CalloutPointSession(item)
    start = item.tail(0)
    for x in (310, 320):
        session.begin_drag("tip0")
        session.drag_to("tip0", QPointF(x, 330), NONE)
        command = session.end_drag()
        assert command is not None
        scene.command_stack.push(command)
    scene.command_stack.undo()
    assert item.tail(0) == start


def test_escape_ends_point_editing(qtbot: QtBot, scene: SnapScene) -> None:
    tool, _sm = _tool(scene)
    item = _callout(scene)
    _session(tool, item)
    seen: list[object] = []
    callout_tail_notifier.tail_selected.connect(lambda _i, idx: seen.append(idx))
    assert tool.key_press(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, NONE))
    assert tool.point_session is None
    assert seen == [None]


def test_resize_scales_every_tail(scene: SnapScene) -> None:
    from snapmock.tools.select_tool import _scaled_tails

    item = _callout(scene)
    item.tails = [*item.tails, item.new_tail(QPointF(500, 140))]
    scaled = _scaled_tails(item.tails, 2.0, 1.0)
    assert scaled[1].tip == QPointF(1000, 140)
    assert width_fraction(scaled[0].base_start, scaled[0].base_end) == pytest.approx(
        width_fraction(item.tail(0).base_start, item.tail(0).base_end)
    )


def test_context_menu_rows(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    from snapmock.main_window import MainWindow
    from snapmock.ui.context_menus import (
        build_item_context_menu,
        callout_add_tail,
        callout_detach_tail,
        callout_remove_tail,
        callout_tail_under,
    )

    window = MainWindow()
    qtbot.addWidget(window)
    scene = window.scene
    item = _callout(scene)
    window.selection_manager.select(item)
    tip = item.mapToScene(item.tail_geometries()[0].tip)
    on_tail = QPointF(tip.x(), tip.y() - 20)
    texts = [a.text() for a in build_item_context_menu(window, on_tail).actions()]
    assert {"Add tail", "Remove tail", "Detach tail"} <= set(texts)
    assert all(a.isEnabled() for a in build_item_context_menu(window, on_tail).actions())
    messages: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", staticmethod(lambda _p, _t, text: messages.append(text))
    )
    index = callout_tail_under(item, on_tail)
    assert index == 0
    callout_detach_tail(window, item, index)
    assert messages == ["This tail is not attached to an object."]
    callout_add_tail(window, item)
    assert item.tail_count == 2
    callout_remove_tail(window, item, 0)
    assert item.tail_count == 1
    callout_remove_tail(window, item, None)
    assert "no tail under the pointer" in messages[-1]
    scene.command_stack.mark_clean()  # no unsaved-changes question on close


# ---- handles on a single click (Doug, 12-11-26) -----------------------------------------


def test_one_click_shows_the_body_and_tail_handles(qtbot: QtBot, scene: SnapScene) -> None:
    _view_for(qtbot, scene)
    tool, sm = _tool(scene)
    item = _callout(scene)
    sm.select(item)
    session = tool.point_session
    assert isinstance(session, CalloutPointSession)
    keys = {h.key for h in session.handles()}
    assert {"body0", "body1", "body2", "body3", "tip0", "bs0", "be0", "bc0"} <= keys
    sm.deselect_all()
    assert tool.point_session is None


def test_a_body_corner_resizes_the_body_and_undoes(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, sm = _tool(scene)
    item = _callout(scene)
    sm.select(item)
    session = tool.point_session
    assert isinstance(session, CalloutPointSession)
    tip = item.mapToScene(item.tail_tip)
    _drag(tool, view, _handle(session, "body2"), QPointF(461, 223))  # bottom-right
    assert item.geometry_rect() == QRectF(200, 100, 261, 123)
    assert item.mapToScene(item.tail_tip) == tip
    _drag(tool, view, _handle(session, "body0"), QPointF(100, 50))  # top-left
    assert item.geometry_rect() == QRectF(100, 50, 361, 173)
    scene.command_stack.undo()
    scene.command_stack.undo()
    assert item.geometry_rect() == QRectF(200, 100, 200, 80)


def test_dragging_the_tip_swings_the_tail_round_the_center(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, sm = _tool(scene)
    item = _callout(scene)
    sm.select(item)
    session = tool.point_session
    assert isinstance(session, CalloutPointSession)
    # Widen the tail by hand first, then drag the tip round to the right.
    _drag(tool, view, _handle(session, "bc0"), QPointF(330, 180))
    width = item.tail_geometries()[0].width
    assert not item.tail(0).auto_place
    _drag(tool, view, _handle(session, "tip0"), QPointF(620, 140), ALT)
    g = item.tail_geometries()[0]
    assert item.tail(0).auto_place
    assert g.width == pytest.approx(width, abs=0.5)
    # The base center sits on the line from the body's center to the tip: the right side.
    assert g.center.x() == pytest.approx(400, abs=0.5)
    assert 100 <= g.center.y() <= 180


def test_pressing_the_body_moves_the_callout(qtbot: QtBot, scene: SnapScene) -> None:
    view = _view_for(qtbot, scene)
    tool, sm = _tool(scene)
    item = _callout(scene)
    sm.select(item)
    _drag(tool, view, QPointF(300, 140), QPointF(360, 190))
    assert item.pos() == QPointF(60, 50)
    assert isinstance(tool.point_session, CalloutPointSession)


def test_escape_deselects_a_callout(qtbot: QtBot, scene: SnapScene) -> None:
    _view_for(qtbot, scene)
    tool, sm = _tool(scene)
    item = _callout(scene)
    sm.select(item)
    assert tool.handle_escape()
    assert sm.items == []
    assert tool.point_session is None

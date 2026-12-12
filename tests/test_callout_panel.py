"""The Property Panel's Callout section (Text & Callout PRD 2.0, Section 4.13.1)."""

from PyQt6.QtCore import QPointF, QRectF
from pytestqt.qtbot import QtBot

from snapmock.config.constants import BubbleShape, FillType, TailForm, TextFit, TipMarker
from snapmock.core.scene import SnapScene
from snapmock.core.selection_manager import SelectionManager
from snapmock.items.callout_item import CalloutItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.ui.property_panel import PropertyPanel


def _make_panel(qtbot: QtBot) -> tuple[PropertyPanel, SnapScene, SelectionManager]:
    scene = SnapScene()
    sm = SelectionManager(scene)
    panel = PropertyPanel(sm, scene)
    qtbot.addWidget(panel)
    panel.show()
    return panel, scene, sm


def _add(scene: SnapScene, item: CalloutItem | RectangleItem) -> None:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    item.layer_id = layer.layer_id
    layer.item_ids.append(item.item_id)
    scene.addItem(item)


def _callout(scene: SnapScene, text: str = "Note") -> CalloutItem:
    item = CalloutItem(text=text, rect=QRectF(0, 0, 200, 80), tail_tip=QPointF(100, 200))
    _add(scene, item)
    return item


def _row_shown(panel: PropertyPanel, widget: object) -> bool:
    return not widget.isHidden()  # type: ignore[attr-defined]


def test_section_shows_for_callouts_only(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    rect = RectangleItem(rect=QRectF(0, 0, 50, 50))
    _add(scene, rect)
    sm.select(callout)
    assert not panel._callout_section.isHidden()
    sm.select(rect)
    assert panel._callout_section.isHidden()


def test_shape_rows_follow_the_shape(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    sm.select(callout)
    assert _row_shown(panel, panel._co_param_spins["border_radius"])
    assert not _row_shown(panel, panel._co_param_spins["starburst_points"])
    panel._co_shape_combo.setCurrentIndex(panel._co_shape_combo.findData(BubbleShape.STARBURST))
    assert callout.bubble_shape == BubbleShape.STARBURST
    assert _row_shown(panel, panel._co_param_spins["starburst_points"])
    assert _row_shown(panel, panel._co_param_spins["starburst_depth"])
    assert not _row_shown(panel, panel._co_param_spins["border_radius"])
    panel._co_param_spins["starburst_points"].setValue(16)
    assert callout.starburst_points == 16
    scene.command_stack.undo()
    assert callout.starburst_points == 12


def test_fit_padding_and_overflow(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene, "word " * 80)
    sm.select(callout)
    assert not _row_shown(panel, panel._co_max_width_spin)
    panel._co_fit_combo.setCurrentIndex(panel._co_fit_combo.findData(TextFit.FIXED))
    assert callout.text_fit == TextFit.FIXED
    assert _row_shown(panel, panel._co_overflow_label)
    panel._co_fit_combo.setCurrentIndex(panel._co_fit_combo.findData(TextFit.SHRINK_TO_TEXT))
    assert _row_shown(panel, panel._co_max_width_spin)
    panel._co_padding_spins["padding_left"].setValue(30.0)
    assert callout.padding_left == 30.0
    assert callout.padding_right == 12.0


def test_fill_type_rows(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    sm.select(callout)
    assert not _row_shown(panel, panel._co_bg2_picker)
    panel._co_fill_type_combo.setCurrentIndex(panel._co_fill_type_combo.findData(FillType.LINEAR))
    assert callout.fill_type == FillType.LINEAR
    assert _row_shown(panel, panel._co_bg2_picker)
    assert _row_shown(panel, panel._co_angle_spin)
    panel._co_angle_spin.setValue(45.0)
    assert callout.gradient_angle == 45.0


def test_header_refused_without_a_flat_top(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    callout.bubble_shape = BubbleShape.ELLIPSE
    sm.select(callout)
    assert panel._co_header_check.isEnabled()
    panel._co_header_check.click()
    assert not callout.header_enabled
    assert not panel._co_header_check.isChecked()
    assert panel.last_message == PropertyPanel.HEADER_NEEDS_FLAT_TOP
    callout.bubble_shape = BubbleShape.RECT
    sm.select(callout)
    panel._refresh_from_selection()
    panel._co_header_check.click()
    assert callout.header_enabled


def test_tail_selector_and_per_tail_changes(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    sm.select(callout)
    assert panel._co_tail_label.text() == "Tail 1 of 1"
    panel._co_add_btn.click()
    assert callout.tail_count == 2
    assert panel._co_tail_label.text() == "Tail 2 of 2"
    panel._co_tail_form_combo.setCurrentIndex(panel._co_tail_form_combo.findData(TailForm.LINE))
    assert callout.tail(1).form == TailForm.LINE
    assert callout.tail(0).form == TailForm.WEDGE
    panel._co_marker_combo.setCurrentIndex(panel._co_marker_combo.findData(TipMarker.DOT))
    assert callout.tail(1).tip_marker == TipMarker.DOT
    panel._co_tail_prev.click()
    assert panel._co_tail_label.text() == "Tail 1 of 2"
    panel._co_tail_width_spin.setValue(40.0)
    assert abs(callout.tail_geometries()[0].width - 40.0) < 1.0
    panel._co_remove_btn.click()
    assert callout.tail_count == 1
    scene.command_stack.undo()
    assert callout.tail_count == 2


def test_buttons_never_greyed_and_explain(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    sm.select(callout)
    for btn in (
        panel._co_reset_btn,
        panel._co_detach_btn,
        panel._co_add_btn,
        panel._co_remove_btn,
    ):
        assert btn.isEnabled()
    panel._co_detach_btn.click()
    assert panel.last_message == "This tail is not attached to an object."
    panel._co_remove_btn.click()
    assert callout.tail_count == 0
    assert panel._co_tail_label.text() == "No tails"
    panel._co_remove_btn.click()
    assert panel.last_message == "This callout has no tails."
    panel._co_tail_next.click()
    assert "no tails" in panel.last_message


def test_detach_and_reset_placement(qtbot: QtBot) -> None:
    panel, scene, sm = _make_panel(qtbot)
    callout = _callout(scene)
    target = RectangleItem(rect=QRectF(300, 300, 40, 40))
    _add(scene, target)
    tail = callout.tail(0)
    tail.anchor_id = target.item_id
    tail.anchor_point = QPointF(320, 320)
    tail.auto_place = False
    callout.set_tail(0, tail)
    sm.select(callout)
    assert "attached" in panel._co_placement_label.text()
    assert "Set by hand" in panel._co_placement_label.text()
    panel._co_detach_btn.click()
    assert not callout.tail(0).anchored
    assert callout.tail(0).tip == QPointF(320, 320)
    panel._co_reset_btn.click()
    assert callout.tail(0).auto_place
    panel._co_reset_btn.click()
    assert panel.last_message == "This tail is already placed automatically."

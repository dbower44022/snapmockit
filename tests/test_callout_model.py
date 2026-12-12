"""Callout 2.0 model: geometry, tails, anchors, fit, file format (Text & Callout PRD 4)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.move_tail_command import MoveTailCommand, SetTailsCommand
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.config.constants import (
    BubbleShape,
    EdgeEffect,
    FillType,
    TailForm,
    TailStyle,
    TextFit,
    TipMarker,
)
from snapmock.core.scene import SnapScene
from snapmock.items.callout_geometry import (
    FLAT_TOP_SHAPES,
    MIN_BASE_GAP,
    Outline,
    ShapeParams,
    body_path,
    text_area,
    width_fraction,
)
from snapmock.items.callout_item import CalloutItem, link_copied_anchors, remap_anchors
from snapmock.items.rectangle_item import RectangleItem


@pytest.fixture
def scene(qapp: QApplication) -> SnapScene:
    return SnapScene()


def _add(scene: SnapScene, item: object) -> None:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))  # type: ignore[arg-type]


# ---- outline positions ------------------------------------------------------------------


def test_outline_starts_at_top_center_and_runs_clockwise(qapp: QApplication) -> None:
    rect = QRectF(0, 0, 200, 100)
    outline = Outline.from_path(body_path(BubbleShape.RECT, rect, ShapeParams()), rect)
    start = outline.point_at(0.0)
    assert start.x() == pytest.approx(100) and start.y() == pytest.approx(0)
    # A quarter of the way round a 200 x 100 rectangle (perimeter 600) is 150 px on:
    # 100 px to the top-right corner, then 50 px down the right side.
    q = outline.point_at(0.25)
    assert q.x() == pytest.approx(200, abs=0.5) and q.y() == pytest.approx(50, abs=0.5)
    assert outline.total == pytest.approx(600, abs=0.5)


def test_nearest_inverts_point_at(qapp: QApplication) -> None:
    rect = QRectF(10, 20, 180, 90)
    for shape in BubbleShape:
        outline = Outline.from_path(body_path(shape, rect, ShapeParams()), rect)
        for t in (0.03, 0.31, 0.62, 0.9):
            assert outline.nearest(outline.point_at(t)) == pytest.approx(t, abs=0.01)


@pytest.mark.parametrize("shape", [s for s in BubbleShape if s != BubbleShape.ROUNDED_RECT])
def test_text_area_stays_inside_every_shape(qapp: QApplication, shape: BubbleShape) -> None:
    """4.6: the text area is inside the outline at every allowed setting. (The rounded
    rectangle's text area is its full rectangle by design; padding keeps text off the
    corners.)"""
    variants = [ShapeParams()]
    if shape == BubbleShape.CLOUD:
        variants = [ShapeParams(cloud_lobes=n) for n in range(8, 21)]
    elif shape == BubbleShape.STARBURST:
        variants = [
            ShapeParams(starburst_points=n, starburst_depth=d)
            for n in (8, 12, 24)
            for d in (0.5, 0.7, 0.9)
        ]
    elif shape == BubbleShape.BANNER:
        variants = [ShapeParams(banner_notch=v) for v in (0.05, 0.12, 0.25)]
    elif shape == BubbleShape.TAG:
        variants = [ShapeParams(tag_point=v) for v in (0.2, 0.5, 1.0)]
    elif shape == BubbleShape.HEXAGON:
        variants = [ShapeParams(hexagon_slant=v) for v in (0.05, 0.15, 0.3)]
    for w, h in ((200, 80), (120, 120), (300, 60), (80, 200)):
        rect = QRectF(10, 20, w, h)
        for params in variants:
            path = body_path(shape, rect, params)
            a = text_area(shape, rect, params).adjusted(0.5, 0.5, -0.5, -0.5)
            for p in (a.topLeft(), a.topRight(), a.bottomLeft(), a.bottomRight()):
                assert path.contains(p), (shape, w, h, vars(params))


# ---- tails ------------------------------------------------------------------------------


def test_new_callout_has_one_auto_tail_facing_its_tip(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    assert c.tail_count == 1
    g = c.tail_geometries()[0]
    assert g.center.y() == pytest.approx(80, abs=1)
    assert g.width == pytest.approx(20, abs=0.1)
    # Move the tip to the right: the automatic tail turns to the right side.
    c.tail_tip = QPointF(400, 40)
    g = c.tail_geometries()[0]
    assert g.center.x() == pytest.approx(200, abs=1)


def test_base_points_widen_and_cross_a_corner(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(260, 140))
    c.bubble_shape = BubbleShape.RECT
    outline = c.outline()
    tail = c.tail(0)
    tail.auto_place = False
    # From the right side's lower part round the bottom-right corner onto the bottom.
    tail.base_start = outline.nearest(QPointF(200, 50))
    tail.base_end = outline.nearest(QPointF(170, 80))
    c.set_tail(0, tail)
    g = c.tail_geometries()[0]
    assert g.width == pytest.approx(30 + 30, abs=1)
    assert c.shape().contains(QPointF(195, 75))


def test_minimum_gap_and_half_outline_limit(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    tail = c.tail(0)
    tail.auto_place = False
    tail.base_start, tail.base_end = 0.5, 0.5  # no width at all
    c.set_tail(0, tail)
    assert c.tail_geometries()[0].width == pytest.approx(MIN_BASE_GAP, abs=0.01)
    tail.base_start, tail.base_end = 0.1, 0.9  # 80 percent of the outline
    c.set_tail(0, tail)
    assert c.tail_geometries()[0].width == pytest.approx(c.outline().total / 2, rel=0.01)


def test_base_points_keep_their_place_through_resize_and_shape_change(
    qapp: QApplication,
) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    tail = c.tail(0)
    tail.auto_place = False
    c.set_tail(0, tail)
    before = (c.tail(0).base_start, c.tail(0).base_end)
    c.box_rect = QRectF(0, 0, 300, 120)
    c.bubble_shape = BubbleShape.HEXAGON
    assert (c.tail(0).base_start, c.tail(0).base_end) == before
    g = c.tail_geometries()[0]
    assert g.center.y() == pytest.approx(c.geometry_rect().bottom(), abs=1)


@pytest.mark.parametrize("form", list(TailForm))
@pytest.mark.parametrize("style", list(TailStyle))
def test_every_style_and_form_draws(qapp: QApplication, form: TailForm, style: TailStyle) -> None:
    c = CalloutItem("Hello", QRectF(20, 20, 160, 60), QPointF(60, 180))
    c.tail_form = form
    c.tail_style = style
    c.tip_marker = TipMarker.ARROWHEAD
    g = c.tail_geometries()[0]
    assert (g.wedge is not None) == (form == TailForm.WEDGE)
    assert bool(g.bubbles) == (form == TailForm.BUBBLES)
    image = QImage(240, 240, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    c.paint(painter, None)
    painter.end()
    # Something is drawn near the tip (a wedge point, line end, or marker).
    assert c.boundingRect().contains(QPointF(60, 178))


def test_bubbles_shrink_by_sixty_percent(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 260))
    c.tail_form = TailForm.BUBBLES
    radii = [r for _, r in c.tail_geometries()[0].bubbles]
    assert len(radii) == 4
    for a, b in zip(radii, radii[1:], strict=False):
        assert b == pytest.approx(a * 0.6)


def test_tail_width_setter_keeps_the_base_center(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    center = c.tail_geometries()[0].center
    c.tail_width = 60
    g = c.tail_geometries()[0]
    assert g.width == pytest.approx(60, abs=0.1)
    assert g.center.x() == pytest.approx(center.x(), abs=0.5)


def test_several_tails_and_no_tails_save_and_load(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.tails = [*c.tails, c.new_tail(), c.new_tail()]
    assert c.tail_count == 3
    back = CalloutItem.deserialize(c.serialize())
    assert back.tail_count == 3
    c.tails = []
    data = c.serialize()
    assert data["tails"] == []
    back = CalloutItem.deserialize(data)
    assert back.tail_count == 0
    assert not back.shape().isEmpty()


def test_new_tail_goes_to_the_side_with_fewest_tails(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))  # one tail below
    tip = c.suggest_new_tip()
    assert tip.y() < 0  # above wins the tie among the empty sides


# ---- commands ---------------------------------------------------------------------------


def test_set_tails_command_adds_and_undoes(scene: SnapScene) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    _add(scene, c)
    old = c.tails
    scene.command_stack.push(SetTailsCommand([(c, old, [*old, c.new_tail()])], "Add callout tail"))
    assert c.tail_count == 2
    scene.command_stack.undo()
    assert c.tail_count == 1
    scene.command_stack.redo()
    assert c.tail_count == 2


def test_move_tail_merges_only_the_same_tail(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.tails = [*c.tails, c.new_tail()]
    t0, t1 = c.tail(0), c.tail(1)
    a = MoveTailCommand(c, 0, t0, t0)
    b = MoveTailCommand(c, 1, t1, t1)
    assert not a.merge_with(b)
    assert a.merge_with(MoveTailCommand(c, 0, t0, t0))


# ---- anchors (4.10) ---------------------------------------------------------------------


def _anchored(scene: SnapScene) -> tuple[CalloutItem, RectangleItem]:
    target = RectangleItem(QRectF(0, 0, 50, 30))
    target.setPos(400, 300)
    _add(scene, target)
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    _add(scene, c)
    tail = c.tail(0)
    tail.anchor_id = target.item_id
    tail.anchor_point = QPointF(25, 15)
    c.set_tail(0, tail)
    return c, target


def test_anchored_tip_follows_its_target(scene: SnapScene) -> None:
    c, target = _anchored(scene)
    assert c.mapToScene(c.tail_tip) == QPointF(425, 315)
    target.setPos(500, 100)
    assert c.mapToScene(c.tail_tip) == QPointF(525, 115)


def test_moving_the_callout_leaves_anchored_tips(scene: SnapScene) -> None:
    c, _target = _anchored(scene)
    c.setPos(c.pos() + QPointF(-80, -40))
    assert c.mapToScene(c.tail_tip) == QPointF(425, 315)


def test_deleted_target_leaves_the_tip_and_undo_resumes(scene: SnapScene) -> None:
    c, target = _anchored(scene)
    scene.command_stack.push(RemoveItemCommand(scene, target))
    assert c.mapToScene(c.tail_tip) == QPointF(425, 315)
    scene.command_stack.undo()
    target.setPos(0, 0)
    assert c.mapToScene(c.tail_tip) == QPointF(25, 15)


def test_paste_with_and_without_the_target(scene: SnapScene) -> None:
    c, target = _anchored(scene)
    # Copied together: the copy's anchor points at the copied target.
    copies = [target.clone(), c.clone()]
    link_copied_anchors([target, c], copies)
    pasted = copies[1]
    assert isinstance(pasted, CalloutItem)
    assert pasted.tail(0).anchor_id == copies[0].item_id
    # Copied alone: no anchor, the tip keeps its position.
    alone = CalloutItem.deserialize(c.serialize())
    alone.renew_ids()
    remap_anchors([alone], {})
    assert not alone.tail(0).anchored
    assert alone.tail(0).tip == c.mapFromScene(QPointF(425, 315))


def test_load_drops_an_anchor_whose_target_is_missing(scene: SnapScene, tmp_path: Path) -> None:
    from snapmock.io.project_serializer import load_project, save_project

    c, target = _anchored(scene)
    scene.command_stack.push(RemoveItemCommand(scene, target))
    path = tmp_path / "a.smk"
    save_project(scene, path)
    loaded = load_project(path)
    callouts = [i for i in loaded.items() if isinstance(i, CalloutItem)]
    assert len(callouts) == 1
    assert not callouts[0].tail(0).anchored
    assert callouts[0].mapToScene(callouts[0].tail_tip) == QPointF(425, 315)


# ---- text fit, fill, header -------------------------------------------------------------


def test_text_fit_values(qapp: QApplication) -> None:
    c = CalloutItem("word " * 60, QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.text_fit = TextFit.FIXED
    assert c.geometry_rect().height() == 80
    assert c.text_overflows()
    c.text_fit = TextFit.GROW_HEIGHT
    assert c.geometry_rect().height() > 80
    assert not c.text_overflows()
    c.text_fit = TextFit.SCALE_TEXT
    assert c.geometry_rect().height() == 80
    assert 0.25 <= c.text_frame().scale < 1.0
    c.text = "Hi"
    c.text_fit = TextFit.SHRINK_TO_TEXT
    assert c.geometry_rect().width() < 200


def test_scale_text_never_enlarges(qapp: QApplication) -> None:
    c = CalloutItem("Hi", QRectF(0, 0, 300, 200), QPointF(100, 300))
    c.text_fit = TextFit.SCALE_TEXT
    assert c.text_frame().scale == 1.0


def test_legacy_auto_height_maps_to_text_fit(qapp: QApplication) -> None:
    base = {"type": "CalloutItem", "rect": [0, 0, 200, 80], "tail_tip": [100, 200]}
    assert CalloutItem.deserialize({**base, "auto_height": False}).text_fit == TextFit.FIXED
    assert CalloutItem.deserialize(base).text_fit == TextFit.GROW_HEIGHT


def test_gradient_fill_runs_top_to_bottom(qapp: QApplication) -> None:
    c = CalloutItem("", QRectF(0, 0, 100, 100), QPointF(50, 150))
    c.bubble_shape = BubbleShape.RECT
    c.fill_type = FillType.LINEAR
    c.bg_color = QColor("#ff0000")
    c.bg_color_2 = QColor("#0000ff")
    c.border_width = 0
    image = QImage(120, 180, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    c.paint(painter, None)
    painter.end()
    top, bottom = QColor(image.pixel(50, 3)), QColor(image.pixel(50, 97))
    assert top.red() > top.blue()
    assert bottom.blue() > bottom.red()


def test_header_draws_only_on_flat_topped_shapes(qapp: QApplication) -> None:
    c = CalloutItem("Body", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.header_enabled = True
    for shape in BubbleShape:
        c.bubble_shape = shape
        assert c.header_shown == (shape in FLAT_TOP_SHAPES)
        assert (c.header_frame() is not None) == (shape in FLAT_TOP_SHAPES)
    c.bubble_shape = BubbleShape.RECT
    header = c.header_frame()
    assert header is not None
    assert c.text_frame().origin.y() > header.origin.y()


def test_four_paddings_and_legacy_single_padding(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.text_fit = TextFit.FIXED
    c.bubble_shape = BubbleShape.RECT
    c.padding_left, c.padding_top = 30, 5
    frame = c.text_frame()
    assert frame.origin.x() == pytest.approx(30)
    assert frame.origin.y() == pytest.approx(5)
    old = {"type": "CalloutItem", "rect": [0, 0, 200, 80], "tail_tip": [100, 200], "padding": 7}
    back = CalloutItem.deserialize(old)
    assert (back.padding_top, back.padding_right, back.padding_bottom, back.padding_left) == (
        7,
        7,
        7,
        7,
    )


# ---- 1.10 compatibility (4.19) ----------------------------------------------------------


def test_a_1_10_file_keeps_its_tail_where_it_was(qapp: QApplication) -> None:
    data = {
        "type": "CalloutItem",
        "rect": [0, 0, 200, 80],
        "tail_tip": [300, 40],
        "tail_base_edge": "right",
        "tail_base_position": 0.5,
        "tail_width": 30,
    }
    c = CalloutItem.deserialize(data)
    g = c.tail_geometries()[0]
    assert g.center.x() == pytest.approx(200, abs=0.5)
    assert g.center.y() == pytest.approx(40, abs=0.5)
    assert g.width == pytest.approx(30, abs=0.5)
    assert not c.tail(0).auto_place


def test_2_0_file_carries_1_10_keys_for_its_first_tail(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.tails = [*c.tails, c.new_tail()]
    data = c.serialize()
    assert data["tail_tip"] == [100.0, 200.0]
    assert data["tail_base_edge"] == "auto"
    assert data["padding"] == c.padding_top
    legacy = {k: v for k, v in data.items() if k != "tails"}
    assert CalloutItem.deserialize(legacy).tail_count == 1


def test_scale_undo_restores_exactly(scene: SnapScene) -> None:
    from snapmock.commands.geometry_state import restore_scaled, scale_recording

    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    before = c.serialize()
    state = scale_recording(c, 0.5, 0.75)
    assert c.serialize() != before
    restore_scaled(state)
    assert c.serialize() == before


def test_width_fraction_wraps(qapp: QApplication) -> None:
    assert width_fraction(0.95, 0.05) == pytest.approx(0.1)
    assert math.isclose(width_fraction(0.2, 0.3), 0.1)


def test_a_thin_tail_takes_a_click_along_its_whole_length(qapp: QApplication) -> None:
    """Regression 12-11-26 (Doug: "there are no callout tails"): the hit shape added the
    wedge's widened outline on top of the wedge, and the odd-even fill rule cancelled
    the overlap, so a double-click on a long, thin tail missed it."""
    c = CalloutItem("x", QRectF(550, 125, 200, 125), QPointF(300, 500))
    g = c.tail_geometries()[0]
    for f in (0.2, 0.5, 0.8):
        p = QPointF(
            g.center.x() + (g.tip.x() - g.center.x()) * f,
            g.center.y() + (g.tip.y() - g.center.y()) * f,
        )
        assert c.tail_at(p) == 0
        assert c.shape().contains(p)


def test_every_tail_opens_into_the_body(qapp: QApplication) -> None:
    """Regression 12-11-26 (Doug: "there are two lines separating each tail from the
    body"): a wedge whose base lay exactly on a straight side kept that side as a line
    across its mouth. The outline must be one shape with no line at either mouth."""
    c = CalloutItem("Two tails", QRectF(100, 100, 200, 80), QPointF(150, 300))
    c.tails = [*c.tails, c.new_tail(QPointF(260, 300))]
    c.bubble_shape = BubbleShape.RECT
    assert len(c._geometry().combined.toSubpathPolygons()) == 1  # noqa: SLF001
    image = QImage(400, 400, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    c.paint(painter, None)
    painter.end()
    for geom in c.tail_geometries():
        mouth = QColor(image.pixel(round(geom.center.x()), round(geom.center.y())))
        assert mouth.lightness() > 200, mouth.name()  # the fill, not the dark border


# ---- 3D edge (4.11.3) -------------------------------------------------------------------


@pytest.mark.parametrize("edge", [EdgeEffect.BEVEL, EdgeEffect.FILLET])
def test_3d_edge_lights_the_top_left_and_shades_the_bottom_right(
    qapp: QApplication, edge: EdgeEffect
) -> None:
    c = CalloutItem("", QRectF(20, 20, 200, 100), QPointF(120, 220))
    c.tails = []
    c.bubble_shape = BubbleShape.RECT
    c.bg_color = QColor("#4A90D9")
    c.border_width = 0

    def render() -> QImage:
        image = QImage(260, 160, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        c.paint(painter, None)
        painter.end()
        return image

    flat = render()
    c.edge_effect = edge
    c.edge_size = 8
    lit = render()
    top = (120, 22)
    bottom = (120, 117)
    middle = (120, 70)
    assert QColor(lit.pixel(*top)).lightness() > QColor(flat.pixel(*top)).lightness() + 10
    assert QColor(lit.pixel(*bottom)).lightness() < QColor(flat.pixel(*bottom)).lightness() - 5
    assert lit.pixel(*middle) == flat.pixel(*middle)  # the face inside the edge is untouched


def test_3d_edge_saves_and_older_files_are_flat(qapp: QApplication) -> None:
    c = CalloutItem("x", QRectF(0, 0, 200, 80), QPointF(100, 200))
    c.edge_effect = EdgeEffect.FILLET
    c.edge_size = 11
    back = CalloutItem.deserialize(c.serialize())
    assert back.edge_effect == EdgeEffect.FILLET
    assert back.edge_size == 11
    old = {"type": "CalloutItem", "rect": [0, 0, 200, 80], "tail_tip": [100, 200]}
    assert CalloutItem.deserialize(old).edge_effect == EdgeEffect.NONE
    c.edge_size = 99
    assert c.edge_size == 20

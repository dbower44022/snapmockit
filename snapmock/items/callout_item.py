"""CalloutItem — a text body with any number of tails (Text & Callout PRD 2.0, Section 4).

The item sits beside ``VectorItem`` rather than under it (Vector Item Properties decision 1,
option B) and carries the shadow helper and the two opacities directly. The geometry —
outlines, outline positions, text areas, tail paths — lives in
:mod:`snapmock.items.callout_geometry`; this module holds the state, the drawing, the
anchors, and the file format.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QRadialGradient,
    QTextCharFormat,
    QTextDocument,
)
from PyQt6.QtWidgets import QGraphicsItem

from snapmock.config.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_VECTOR_SHADOW_BLUR,
    DEFAULT_VECTOR_SHADOW_COLOR,
    DEFAULT_VECTOR_SHADOW_OFFSET,
    BorderStyle,
    BubbleShape,
    EdgeEffect,
    FillType,
    TailBaseEdge,
    TailForm,
    TailStyle,
    TextFit,
    TipMarker,
    VerticalAlign,
)
from snapmock.core.rich_text_mixin import RichTextMixin
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.callout_geometry import (
    DEFAULT_TAIL_WIDTH,
    FLAT_TOP_SHAPES,
    CalloutTail,
    Outline,
    ShapeParams,
    TailGeometry,
    auto_base,
    base_points_from_legacy,
    body_path,
    body_size_for_text_area,
    clamp_width,
    legacy_edge,
    resolve_tail,
    text_area,
    width_fraction,
)
from snapmock.items.shadow import ShadowMixin
from snapmock.items.vector_item import STROKE_STYLE_MAP, with_alpha

MIN_TEXT_SCALE = 0.25
"""The smallest the Scale text to fit value draws text (4.7.3)."""


def _clamp_unit(value: object) -> float:
    try:
        return max(0.0, min(1.0, float(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0


def _enum(kind: Any, raw: object, default: Any) -> Any:
    try:
        return kind(raw)
    except ValueError:
        return default


@dataclass
class TextFrame:
    """Where a document is laid out, in item coordinates (2.4, 4.7).

    The document is laid out at ``width`` and drawn at ``origin``, scaled by ``scale``.
    ``area`` is the space it may use, after padding, in item coordinates.
    """

    origin: QPointF
    width: float
    scale: float
    area: QRectF


@dataclass
class _Geometry:
    rect: QRectF
    outline: Outline
    body: QPainterPath
    text_area: QRectF
    tails: list[TailGeometry]
    combined: QPainterPath
    body_frame: TextFrame
    header_frame: TextFrame | None
    header_band: QRectF | None


class CalloutItem(ShadowMixin, RichTextMixin, SnapGraphicsItem):
    """A text callout with zero or more tails, backed by QTextDocument."""

    def __init__(
        self,
        text: str = "Callout",
        rect: QRectF | None = None,
        tail_tip: QPointF | None = None,
        parent: SnapGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._init_shadow(
            enabled=False,
            color=DEFAULT_VECTOR_SHADOW_COLOR,
            offset=DEFAULT_VECTOR_SHADOW_OFFSET,
            blur=DEFAULT_VECTOR_SHADOW_BLUR,
        )
        self._fill_opacity: float = 1.0
        self._stroke_opacity: float = 1.0
        self._rect = rect if rect is not None else QRectF(0, 0, 200, 80)
        self._bubble_shape: BubbleShape = BubbleShape.ROUNDED_RECT
        self._params = ShapeParams()
        self._fill_type: FillType = FillType.SOLID
        self._bg_color = QColor("#FFFFCC")
        self._bg_color_2 = QColor("#FFE680")
        self._gradient_angle: float = 90.0
        self._border_color = QColor("#333333")
        self._border_width: float = 2.0
        self._border_style: BorderStyle = BorderStyle.SOLID
        self._padding_top: float = 10.0
        self._padding_right: float = 12.0
        self._padding_bottom: float = 10.0
        self._padding_left: float = 12.0
        self._vertical_align: VerticalAlign = VerticalAlign.TOP
        self._text_fit: TextFit = TextFit.GROW_HEIGHT
        self._max_text_width: float = 300.0
        self._header_enabled: bool = False
        self._edge_effect: EdgeEffect = EdgeEffect.NONE
        self._edge_size: float = 6.0
        self._header_color = QColor("#333333")
        self._editing_part: str | None = None
        self._revision = 0
        self._geometry_cache: tuple[tuple[Any, ...], _Geometry] | None = None
        self._body_cache_key: tuple[Any, ...] | None = None
        self._body_cache: tuple[QPainterPath, Outline] | None = None
        self._shape_for: tuple[_Geometry, QPainterPath] | None = None
        self._anchor_cache: dict[tuple[str, float, float], QPointF] = {}
        self._anchor_targets: dict[str, SnapGraphicsItem] = {}
        self._last_tips: list[tuple[float, float]] = []
        self._scene_hooked: Any = None

        font = QFont(DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE)
        color = QColor(Qt.GlobalColor.black)
        self._init_document(text, font, color)
        self._header_document = QTextDocument()
        self._header_document.setDocumentMargin(0)
        self._header_document.setDefaultFont(font)
        self._set_header_plain("Title", bold=True, color=QColor("#FFFFFF"))

        tip = tail_tip if tail_tip is not None else QPointF(100, 160)
        self._tails: list[CalloutTail] = [self._fresh_tail(tip)]

    # ------------------------------------------------------------------ helpers

    def _fresh_tail(self, tip: QPointF, width: float = DEFAULT_TAIL_WIDTH) -> CalloutTail:
        """A tail with automatic placement whose stored base points hold *width*."""
        outline = Outline.from_path(
            body_path(self._bubble_shape, self._rect, self._params), self._rect
        )
        frac = clamp_width(width / outline.total, outline)
        bs, be = auto_base(outline, self._rect.center(), tip, frac)
        tail = CalloutTail(tip=QPointF(tip), base_start=bs, base_end=be)
        if self._bubble_shape == BubbleShape.CLOUD:
            tail.form = TailForm.BUBBLES
        return tail

    def _set_header_plain(self, text: str, *, bold: bool, color: QColor) -> None:
        self._header_document.setPlainText(text)
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        root = self._header_document.rootFrame()
        if root is not None:
            cursor = root.firstCursorPosition()
            cursor.movePosition(cursor.MoveOperation.End, cursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(fmt)

    def _changed(self, geometry: bool = True) -> None:
        """Every setter's tail: drop the cached geometry and repaint."""
        if geometry:
            self.prepareGeometryChange()
        self._revision += 1
        self._geometry_cache = None
        self._shadow_cache_key = None
        self.update()

    # ------------------------------------------------------------------ text shims

    @property
    def text(self) -> str:
        return self._get_text()

    @text.setter
    def text(self, value: str) -> None:
        self._set_text(value)
        self._changed()

    @property
    def font(self) -> QFont:
        return self._get_font()

    @font.setter
    def font(self, value: QFont) -> None:
        self.prepareGeometryChange()
        self._set_font(value)
        self._changed()

    @property
    def horizontal_alignment(self) -> Qt.AlignmentFlag:
        """The first paragraph's horizontal alignment (Property Panel Align)."""
        return self.get_block_format().alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask

    @horizontal_alignment.setter
    def horizontal_alignment(self, value: Qt.AlignmentFlag) -> None:
        self.set_alignment(value)
        self._changed()

    @property
    def text_color(self) -> QColor:
        return self._get_text_color()

    @text_color.setter
    def text_color(self, value: QColor) -> None:
        self._set_text_color(value)
        self.update()

    @property
    def line_spacing(self) -> float:
        """Line spacing as a multiplier for every paragraph (Text PRD 2.2)."""
        return self._get_line_spacing()

    @line_spacing.setter
    def line_spacing(self, value: float) -> None:
        self.prepareGeometryChange()
        self._set_line_spacing(value)
        self._changed()

    @property
    def line_spacings(self) -> list[float]:
        return self.paragraph_line_spacings()

    @line_spacings.setter
    def line_spacings(self, values: list[float]) -> None:
        self.prepareGeometryChange()
        self._set_line_spacings(list(values))
        self._changed()

    # ------------------------------------------------------------------ body

    @property
    def box_rect(self) -> QRectF:
        return QRectF(self._rect)

    @box_rect.setter
    def box_rect(self, value: QRectF) -> None:
        self._rect = QRectF(value)
        self._changed()

    @property
    def bubble_shape(self) -> BubbleShape:
        return self._bubble_shape

    @bubble_shape.setter
    def bubble_shape(self, value: BubbleShape) -> None:
        self._bubble_shape = value
        self._changed()

    def _set_param(self, name: str, value: Any) -> None:
        setattr(self._params, name, value)
        self._changed()

    @property
    def shape_params(self) -> ShapeParams:
        return ShapeParams(**vars(self._params))

    @property
    def border_radius(self) -> float:
        return float(self._params.border_radius)

    @border_radius.setter
    def border_radius(self, value: float) -> None:
        self._set_param("border_radius", max(0.0, float(value)))

    @property
    def starburst_points(self) -> int:
        return int(self._params.starburst_points)

    @starburst_points.setter
    def starburst_points(self, value: int) -> None:
        self._set_param("starburst_points", max(8, min(24, int(value))))

    @property
    def starburst_depth(self) -> float:
        return float(self._params.starburst_depth)

    @starburst_depth.setter
    def starburst_depth(self, value: float) -> None:
        self._set_param("starburst_depth", max(0.5, min(0.9, float(value))))

    @property
    def cloud_lobes(self) -> int:
        return int(self._params.cloud_lobes)

    @cloud_lobes.setter
    def cloud_lobes(self, value: int) -> None:
        self._set_param("cloud_lobes", max(8, min(20, int(value))))

    @property
    def banner_notch(self) -> float:
        return float(self._params.banner_notch)

    @banner_notch.setter
    def banner_notch(self, value: float) -> None:
        self._set_param("banner_notch", max(0.05, min(0.25, float(value))))

    @property
    def tag_point(self) -> float:
        return float(self._params.tag_point)

    @tag_point.setter
    def tag_point(self, value: float) -> None:
        self._set_param("tag_point", max(0.2, min(1.0, float(value))))

    @property
    def hexagon_slant(self) -> float:
        return float(self._params.hexagon_slant)

    @hexagon_slant.setter
    def hexagon_slant(self, value: float) -> None:
        self._set_param("hexagon_slant", max(0.05, min(0.3, float(value))))

    @property
    def cut_corner(self) -> float:
        return float(self._params.cut_corner)

    @cut_corner.setter
    def cut_corner(self, value: float) -> None:
        self._set_param("cut_corner", max(0.0, float(value)))

    # ------------------------------------------------------------------ fill and border

    @property
    def fill_type(self) -> FillType:
        return self._fill_type

    @fill_type.setter
    def fill_type(self, value: FillType) -> None:
        self._fill_type = value
        self._changed(geometry=False)

    @property
    def bg_color(self) -> QColor:
        return QColor(self._bg_color)

    @bg_color.setter
    def bg_color(self, value: QColor) -> None:
        self._bg_color = QColor(value)
        self._changed(geometry=False)

    @property
    def bg_color_2(self) -> QColor:
        return QColor(self._bg_color_2)

    @bg_color_2.setter
    def bg_color_2(self, value: QColor) -> None:
        self._bg_color_2 = QColor(value)
        self._changed(geometry=False)

    @property
    def gradient_angle(self) -> float:
        return self._gradient_angle

    @gradient_angle.setter
    def gradient_angle(self, value: float) -> None:
        self._gradient_angle = float(value) % 360.0
        self._changed(geometry=False)

    @property
    def border_color(self) -> QColor:
        return QColor(self._border_color)

    @border_color.setter
    def border_color(self, value: QColor) -> None:
        self._border_color = QColor(value)
        self._changed(geometry=False)

    @property
    def border_width(self) -> float:
        return self._border_width

    @border_width.setter
    def border_width(self, value: float) -> None:
        self._border_width = max(0.0, float(value))
        self._changed()

    @property
    def border_style(self) -> BorderStyle:
        return self._border_style

    @border_style.setter
    def border_style(self, value: BorderStyle) -> None:
        self._border_style = value
        self._changed(geometry=False)

    @property
    def fill_opacity(self) -> float:
        """Opacity of the fill, 0.0 to 1.0 (General UI PRD 8.3)."""
        return self._fill_opacity

    @fill_opacity.setter
    def fill_opacity(self, value: float) -> None:
        self._fill_opacity = _clamp_unit(value)
        self._changed(geometry=False)

    @property
    def stroke_opacity(self) -> float:
        """Opacity of the outline, 0.0 to 1.0 (General UI PRD 8.3)."""
        return self._stroke_opacity

    @stroke_opacity.setter
    def stroke_opacity(self, value: float) -> None:
        self._stroke_opacity = _clamp_unit(value)
        self._changed(geometry=False)

    @property
    def edge_effect(self) -> EdgeEffect:
        """The 3D edge (4.11.3): none, a flat bevel, or a rounded fillet."""
        return self._edge_effect

    @edge_effect.setter
    def edge_effect(self, value: EdgeEffect) -> None:
        self._edge_effect = value
        self._changed(geometry=False)

    @property
    def edge_size(self) -> float:
        """How far the 3D edge reaches in from the outline, 2 to 20 px."""
        return self._edge_size

    @edge_size.setter
    def edge_size(self, value: float) -> None:
        self._edge_size = max(2.0, min(20.0, float(value)))
        self._changed(geometry=False)

    # ------------------------------------------------------------------ text layout

    @property
    def padding_top(self) -> float:
        return self._padding_top

    @padding_top.setter
    def padding_top(self, value: float) -> None:
        self._padding_top = max(0.0, float(value))
        self._changed()

    @property
    def padding_right(self) -> float:
        return self._padding_right

    @padding_right.setter
    def padding_right(self, value: float) -> None:
        self._padding_right = max(0.0, float(value))
        self._changed()

    @property
    def padding_bottom(self) -> float:
        return self._padding_bottom

    @padding_bottom.setter
    def padding_bottom(self, value: float) -> None:
        self._padding_bottom = max(0.0, float(value))
        self._changed()

    @property
    def padding_left(self) -> float:
        return self._padding_left

    @padding_left.setter
    def padding_left(self, value: float) -> None:
        self._padding_left = max(0.0, float(value))
        self._changed()

    @property
    def padding(self) -> float:
        """The top padding; setting it sets all four (the 1.10 single value)."""
        return self._padding_top

    @padding.setter
    def padding(self, value: float) -> None:
        v = max(0.0, float(value))
        self._padding_top = self._padding_right = self._padding_bottom = v
        self._padding_left = v
        self._changed()

    @property
    def vertical_align(self) -> VerticalAlign:
        return self._vertical_align

    @vertical_align.setter
    def vertical_align(self, value: VerticalAlign) -> None:
        self._vertical_align = value
        self._changed(geometry=False)

    @property
    def text_fit(self) -> TextFit:
        return self._text_fit

    @text_fit.setter
    def text_fit(self, value: TextFit) -> None:
        self._text_fit = value
        self._changed()

    @property
    def auto_height(self) -> bool:
        """The 1.10 flag: True for Grow taller."""
        return self._text_fit == TextFit.GROW_HEIGHT

    @auto_height.setter
    def auto_height(self, value: bool) -> None:
        self.text_fit = TextFit.GROW_HEIGHT if value else TextFit.FIXED

    @property
    def max_text_width(self) -> float:
        return self._max_text_width

    @max_text_width.setter
    def max_text_width(self, value: float) -> None:
        self._max_text_width = max(20.0, float(value))
        self._changed()

    # ------------------------------------------------------------------ header

    @property
    def header_enabled(self) -> bool:
        return self._header_enabled

    @header_enabled.setter
    def header_enabled(self, value: bool) -> None:
        self._header_enabled = bool(value)
        self._changed()

    @property
    def header_shown(self) -> bool:
        """True when the header strip is drawn: on, and the shape has a flat top."""
        return self._header_enabled and self._bubble_shape in FLAT_TOP_SHAPES

    @property
    def header_document(self) -> QTextDocument:
        return self._header_document

    @property
    def header_html(self) -> str:
        return self._header_document.toHtml()

    @header_html.setter
    def header_html(self, value: str) -> None:
        self._header_document.setHtml(value)
        self._changed()

    @property
    def header_color(self) -> QColor:
        return QColor(self._header_color)

    @header_color.setter
    def header_color(self, value: QColor) -> None:
        self._header_color = QColor(value)
        self._changed(geometry=False)

    # ------------------------------------------------------------------ tails

    @property
    def tails(self) -> list[CalloutTail]:
        """Copies of the tails, in drawing order (4.5)."""
        return [t.copy() for t in self._tails]

    @tails.setter
    def tails(self, value: list[CalloutTail]) -> None:
        self._tails = [t.copy() for t in value]
        self._changed()

    @property
    def tail_count(self) -> int:
        return len(self._tails)

    def tail(self, index: int) -> CalloutTail:
        return self._tails[index].copy()

    def set_tail(self, index: int, tail: CalloutTail) -> None:
        self._tails[index] = tail.copy()
        self._changed()

    def new_tail(
        self, tip: QPointF | None = None, defaults: CalloutTail | None = None
    ) -> CalloutTail:
        """A tail for *Add tail* (4.8.6): tip at *tip*, or 80 px out on the side with the
        fewest tails; style taken from *defaults* when given."""
        if tip is None:
            tip = self.suggest_new_tip()
        tail = self._fresh_tail(tip, DEFAULT_TAIL_WIDTH)
        if defaults is not None:
            tail.style = defaults.style
            tail.form = defaults.form
            tail.line_width = defaults.line_width
            tail.bubble_count = defaults.bubble_count
            tail.tip_marker = defaults.tip_marker
            tail.tip_marker_size = defaults.tip_marker_size
        return tail

    def suggest_new_tip(self) -> QPointF:
        r = self._effective_rect()
        c = r.center()
        sides = {"top": 0, "right": 0, "bottom": 0, "left": 0}
        for i in range(len(self._tails)):
            tip = self.resolved_tip(i)
            dx, dy = tip.x() - c.x(), tip.y() - c.y()
            if abs(dx) * r.height() > abs(dy) * r.width():
                sides["right" if dx > 0 else "left"] += 1
            else:
                sides["bottom" if dy > 0 else "top"] += 1
        side = min(("top", "right", "bottom", "left"), key=lambda s: sides[s])
        if side == "top":
            return QPointF(c.x(), r.top() - 80)
        if side == "right":
            return QPointF(r.right() + 80, c.y())
        if side == "bottom":
            return QPointF(c.x(), r.bottom() + 80)
        return QPointF(r.left() - 80, c.y())

    # 1.10 single-tail shims, on the first tail -------------------------------------

    @property
    def tail_tip(self) -> QPointF:
        if not self._tails:
            return QPointF(self._rect.center().x(), self._rect.bottom())
        return self.resolved_tip(0)

    @tail_tip.setter
    def tail_tip(self, value: QPointF) -> None:
        if not self._tails:
            self._tails.append(self._fresh_tail(value))
        else:
            self._tails[0].tip = QPointF(value)
        self._changed()

    @property
    def tail_style(self) -> TailStyle:
        return self._tails[0].style if self._tails else TailStyle.STRAIGHT

    @tail_style.setter
    def tail_style(self, value: TailStyle) -> None:
        for tail in self._tails:
            tail.style = value
        self._changed()

    @property
    def tail_form(self) -> TailForm:
        return self._tails[0].form if self._tails else TailForm.WEDGE

    @tail_form.setter
    def tail_form(self, value: TailForm) -> None:
        for tail in self._tails:
            tail.form = value
        self._changed()

    @property
    def tip_marker(self) -> TipMarker:
        return self._tails[0].tip_marker if self._tails else TipMarker.NONE

    @tip_marker.setter
    def tip_marker(self, value: TipMarker) -> None:
        for tail in self._tails:
            tail.tip_marker = value
        self._changed()

    @property
    def tail_width(self) -> float:
        """The first tail's width along the outline, in px."""
        if not self._tails:
            return DEFAULT_TAIL_WIDTH
        return self.tail_geometries()[0].width

    @tail_width.setter
    def tail_width(self, value: float) -> None:
        """Set every tail's width evenly about its base center (4.12)."""
        if not self._tails:
            return
        outline = self.outline()
        frac = clamp_width(max(4.0, min(100.0, float(value))) / outline.total, outline)
        geoms = self.tail_geometries()
        for tail, geom in zip(self._tails, geoms, strict=False):
            mid = (geom.base_start + width_fraction(geom.base_start, geom.base_end) / 2) % 1.0
            tail.base_start = (mid - frac / 2) % 1.0
            tail.base_end = (mid + frac / 2) % 1.0
        self._changed()

    @property
    def tail_base_position(self) -> float:
        if not self._tails:
            return 0.5
        geom = self.tail_geometries()[0]
        mid = (geom.base_start + width_fraction(geom.base_start, geom.base_end) / 2) % 1.0
        _, pos = legacy_edge(self.outline(), self._effective_rect(), mid)
        return pos

    @tail_base_position.setter
    def tail_base_position(self, value: float) -> None:
        if not self._tails:
            return
        edge = self.tail_base_edge
        if edge == TailBaseEdge.AUTO:
            return
        self._place_legacy(edge.value, float(value))

    @property
    def tail_base_edge(self) -> TailBaseEdge:
        if not self._tails or self._tails[0].auto_place:
            return TailBaseEdge.AUTO
        geom = self.tail_geometries()[0]
        mid = (geom.base_start + width_fraction(geom.base_start, geom.base_end) / 2) % 1.0
        edge, _ = legacy_edge(self.outline(), self._effective_rect(), mid)
        return TailBaseEdge(edge)

    @tail_base_edge.setter
    def tail_base_edge(self, value: TailBaseEdge) -> None:
        if not self._tails:
            return
        if value == TailBaseEdge.AUTO:
            self._tails[0].auto_place = True
            self._changed()
            return
        self._place_legacy(value.value, 0.5)

    def _place_legacy(self, edge: str, position: float) -> None:
        tail = self._tails[0]
        width = self.tail_geometries()[0].width
        bs, be = base_points_from_legacy(
            self.outline(), self._effective_rect(), edge, position, width
        )
        tail.base_start, tail.base_end, tail.auto_place = bs, be, False
        self._changed()

    @property
    def tail_control_point(self) -> QPointF | None:
        if not self._tails or self._tails[0].control_point is None:
            return None
        return QPointF(self._tails[0].control_point)

    @tail_control_point.setter
    def tail_control_point(self, value: QPointF | None) -> None:
        if self._tails:
            self._tails[0].control_point = QPointF(value) if value is not None else None
            self._changed()

    # ------------------------------------------------------------------ anchors (4.10)

    def _find_item(self, item_id: str) -> SnapGraphicsItem | None:
        scene = self.scene()
        if scene is None:
            return None
        cached = self._anchor_targets.get(item_id)
        if cached is not None:
            try:
                if cached.scene() is scene and cached.item_id == item_id:
                    return cached
            except RuntimeError:  # the C++ object is gone
                pass
            self._anchor_targets.pop(item_id, None)
        for gi in scene.items():
            if isinstance(gi, SnapGraphicsItem) and gi.item_id == item_id:
                self._anchor_targets[item_id] = gi
                return gi
        return None

    def anchor_target(self, index: int) -> SnapGraphicsItem | None:
        """The object tail *index* is anchored to, when it is in the scene."""
        tail = self._tails[index]
        if not tail.anchored or tail.anchor_id is None:
            return None
        return self._find_item(tail.anchor_id)

    def resolved_tip(self, index: int) -> QPointF:
        """Tail *index*'s tip in item coordinates: from its anchor when it has one."""
        tail = self._tails[index]
        if tail.anchored and tail.anchor_id is not None and tail.anchor_point is not None:
            key = (tail.anchor_id, tail.anchor_point.x(), tail.anchor_point.y())
            target = self._find_item(tail.anchor_id)
            if target is not None and target is not self:
                scene_pt = target.mapToScene(tail.anchor_point)
                self._anchor_cache[key] = QPointF(scene_pt)
                return self.mapFromScene(scene_pt)
            cached = self._anchor_cache.get(key)
            if cached is not None:
                return self.mapFromScene(cached)
        return QPointF(tail.tip)

    def has_anchors(self) -> bool:
        return any(t.anchored for t in self._tails)

    def refresh_anchors(self) -> bool:
        """Re-read anchored tips; repaint and return True when one moved."""
        if not self.has_anchors():
            return False
        tips = [(p.x(), p.y()) for p in (self.resolved_tip(i) for i in range(len(self._tails)))]
        if tips == self._last_tips:
            return False
        self._changed()
        return True

    def drop_missing_anchors(self) -> None:
        """Clear anchors whose target is not in the scene, keeping the tips (4.10, load)."""
        changed = False
        for i, tail in enumerate(self._tails):
            if tail.anchored and tail.anchor_id and self._find_item(tail.anchor_id) is None:
                tail.tip = self.resolved_tip(i)
                tail.anchor_id = None
                tail.anchor_point = None
                changed = True
        if changed:
            self._changed()

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:  # noqa: N802
        if change == QGraphicsItem.GraphicsItemChange.ItemSceneChange:
            self._unhook_scene()
        elif change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged:
            self._hook_scene()
        return super().itemChange(change, value)

    def _hook_scene(self) -> None:
        scene = self.scene()
        if scene is None:
            return
        scene.changed.connect(self._on_scene_changed)
        self._scene_hooked = scene

    def _unhook_scene(self) -> None:
        scene = self._scene_hooked
        self._scene_hooked = None
        if scene is None:
            return
        try:
            scene.changed.disconnect(self._on_scene_changed)
        except (TypeError, RuntimeError):
            pass

    def _on_scene_changed(self, _regions: object = None) -> None:
        try:
            self.refresh_anchors()
        except RuntimeError:
            self._scene_hooked = None

    # ------------------------------------------------------------------ geometry

    def outline(self) -> Outline:
        return self._geometry().outline

    def tail_geometries(self) -> list[TailGeometry]:
        return self._geometry().tails

    def body_path(self) -> QPainterPath:
        return QPainterPath(self._geometry().body)

    def text_area_rect(self) -> QRectF:
        """The body's text area after padding (4.7.1)."""
        return QRectF(self._geometry().body_frame.area)

    def text_frame(self) -> TextFrame:
        """Where the body text is laid out and drawn (2.4, 4.7)."""
        return self._geometry().body_frame

    def header_frame(self) -> TextFrame | None:
        """Where the header text is laid out and drawn; None when no strip shows."""
        return self._geometry().header_frame

    def header_band_rect(self) -> QRectF | None:
        band = self._geometry().header_band
        return QRectF(band) if band is not None else None

    def text_overflows(self) -> bool:
        """True when text runs past the body (Fixed, or Scale text at its least)."""
        f = self._geometry().body_frame
        h = self._doc_height(self._document, f.width) * f.scale
        return f.origin.y() + h > f.area.bottom() + 0.5

    def _doc_height(self, doc: QTextDocument, width: float) -> float:
        doc.setTextWidth(max(1.0, width))
        return float(doc.size().height())

    def _ideal_width(self, doc: QTextDocument) -> float:
        doc.setTextWidth(-1)
        return float(doc.idealWidth())

    def _header_height(self, width: float) -> float:
        if not self.header_shown:
            return 0.0
        return (
            self._padding_top
            + self._doc_height(self._header_document, width)
            + self._padding_bottom
        )

    def _effective_rect(self) -> QRectF:
        """The body's rectangle after the text fit (4.7.3)."""
        r = QRectF(self._rect)
        fit = self._text_fit
        if fit in (TextFit.FIXED, TextFit.SCALE_TEXT):
            return r
        pl, pr = self._padding_left, self._padding_right
        pt, pb = self._padding_top, self._padding_bottom
        if fit == TextFit.GROW_HEIGHT:
            h = r.height()
            for _ in range(6):
                area = text_area(
                    self._bubble_shape, QRectF(r.x(), r.y(), r.width(), h), self._params
                )
                content_w = max(1.0, area.width() - pl - pr)
                need = (
                    self._header_height(content_w)
                    + pt
                    + self._doc_height(self._document, content_w)
                    + pb
                )
                if need <= area.height() + 0.5:
                    break
                h = h * need / max(area.height(), 1e-6) + 0.5
            return QRectF(r.x(), r.y(), r.width(), max(h, r.height()))
        # SHRINK_TO_TEXT
        ideal = self._ideal_width(self._document)
        if self.header_shown:
            ideal = max(ideal, self._ideal_width(self._header_document))
        content_w = max(20.0, min(self._max_text_width, math.ceil(ideal) + 1))
        need_h = (
            self._header_height(content_w) + pt + self._doc_height(self._document, content_w) + pb
        )
        w, h = body_size_for_text_area(
            self._bubble_shape, content_w + pl + pr, need_h, self._params
        )
        # Grow away from the tails: the side facing them stays put.
        c = r.center()
        dx = dy = 0.0
        for tail in self._tails:
            dx += tail.tip.x() - c.x()
            dy += tail.tip.y() - c.y()
        if not self._tails:
            return QRectF(r.left(), r.top(), w, h)
        x = r.left() if dx <= 0 else r.right() - w
        y = r.top() if dy <= 0 else r.bottom() - h
        return QRectF(x, y, w, h)

    def _cache_key(self, tips: list[QPointF]) -> tuple[Any, ...]:
        return (
            self._revision,
            self._document.revision(),
            self._header_document.revision(),
            self._document.defaultFont().toString(),
            tuple((p.x(), p.y()) for p in tips),
        )

    def _geometry(self) -> _Geometry:
        tips = [self.resolved_tip(i) for i in range(len(self._tails))]
        key = self._cache_key(tips)
        if self._geometry_cache is not None and self._geometry_cache[0] == key:
            return self._geometry_cache[1]
        self._last_tips = [(p.x(), p.y()) for p in tips]
        rect = self._effective_rect()
        body_key = (
            self._bubble_shape,
            rect.x(),
            rect.y(),
            rect.width(),
            rect.height(),
            tuple(vars(self._params).values()),
        )
        if self._body_cache_key == body_key and self._body_cache is not None:
            body, outline = self._body_cache
        else:
            body = body_path(self._bubble_shape, rect, self._params)
            outline = Outline.from_path(body, rect)
            self._body_cache_key = body_key
            self._body_cache = (body, outline)
        tails = [
            resolve_tail(tail, tip, outline, rect.center(), self._border_width)
            for tail, tip in zip(self._tails, tips, strict=True)
        ]
        combined = QPainterPath(body)
        for geom in tails:
            if geom.wedge is not None:
                combined = combined.united(geom.wedge)
        area = text_area(self._bubble_shape, rect, self._params)
        body_frame, header_frame, band = self._frames(area, rect)
        geometry = _Geometry(
            rect=rect,
            outline=outline,
            body=body,
            text_area=area,
            tails=tails,
            combined=combined,
            body_frame=body_frame,
            header_frame=header_frame,
            header_band=band,
        )
        self._geometry_cache = (key, geometry)
        # Leave the documents laid out at their drawn widths: an in-place editor shares them.
        self._document.setTextWidth(max(1.0, body_frame.width))
        if header_frame is not None:
            self._header_document.setTextWidth(max(1.0, header_frame.width))
        return geometry

    def _frames(
        self, area: QRectF, rect: QRectF
    ) -> tuple[TextFrame, TextFrame | None, QRectF | None]:
        pl, pr = self._padding_left, self._padding_right
        pt, pb = self._padding_top, self._padding_bottom
        content_w = max(1.0, area.width() - pl - pr)
        header_frame: TextFrame | None = None
        band: QRectF | None = None
        top = area.top()
        if self.header_shown:
            hh = self._header_height(content_w)
            band = QRectF(rect.left(), rect.top(), rect.width(), hh)
            header_frame = TextFrame(
                origin=QPointF(area.left() + pl, rect.top() + pt),
                width=content_w,
                scale=1.0,
                area=QRectF(area.left() + pl, rect.top() + pt, content_w, max(1.0, hh - pt - pb)),
            )
            top = max(top, rect.top() + hh)
        avail = QRectF(
            area.left() + pl, top + pt, content_w, max(1.0, area.bottom() - pb - (top + pt))
        )
        scale = 1.0
        layout_w = content_w
        doc_h = self._doc_height(self._document, content_w)
        if self._text_fit == TextFit.SCALE_TEXT and doc_h > avail.height():
            lo, hi = MIN_TEXT_SCALE, 1.0
            if self._doc_height(self._document, content_w / lo) * lo > avail.height():
                scale = lo
            else:
                for _ in range(12):
                    mid = (lo + hi) / 2
                    if self._doc_height(self._document, content_w / mid) * mid <= avail.height():
                        lo = mid
                    else:
                        hi = mid
                scale = lo
            layout_w = content_w / scale
            doc_h = self._doc_height(self._document, layout_w)
        drawn_h = doc_h * scale
        y = avail.top()
        if self._vertical_align == VerticalAlign.CENTER:
            y += max(0.0, (avail.height() - drawn_h) / 2)
        elif self._vertical_align == VerticalAlign.BOTTOM:
            y += max(0.0, avail.height() - drawn_h)
        body_frame = TextFrame(
            origin=QPointF(avail.left(), y), width=layout_w, scale=scale, area=avail
        )
        return body_frame, header_frame, band

    def geometry_rect(self) -> QRectF:
        return QRectF(self._geometry().rect)

    def _line_tail_paths(self) -> list[tuple[QPainterPath, float]]:
        out = []
        for tail, geom in zip(self._tails, self.tail_geometries(), strict=True):
            if tail.form == TailForm.LINE:
                out.append((geom.path, tail.line_width))
        return out

    def shadow_path(self) -> QPainterPath:
        """What the shadow duplicates (4.15): body, wedges, bubbles, line tails, markers."""
        g = self._geometry()
        path = QPainterPath(g.combined)
        for geom in g.tails:
            for center, radius in geom.bubbles:
                path.addEllipse(center, radius, radius)
            if geom.marker is not None:
                path.addPath(geom.marker)
        for line, width in self._line_tail_paths():
            stroker = QPainterPathStroker()
            stroker.setWidth(max(0.5, width))
            path.addPath(stroker.createStroke(line))
        if self._border_width > 0 and self._border_color.alpha() > 0:
            stroker = QPainterPathStroker()
            stroker.setWidth(self._border_width)
            path = path.united(stroker.createStroke(g.combined))
        return path

    def scale_geometry(self, sx: float, sy: float) -> None:
        self._rect = QRectF(
            self._rect.x() * sx,
            self._rect.y() * sy,
            self._rect.width() * sx,
            self._rect.height() * sy,
        )
        avg = (sx + sy) / 2.0
        # Rebind rather than mutate: the exact undo of a scale (commands/geometry_state.py)
        # records the attributes a scale rebinds.
        tails = []
        for old in self._tails:
            tail = old.copy()
            tail.tip = QPointF(old.tip.x() * sx, old.tip.y() * sy)
            if old.control_point is not None:
                tail.control_point = QPointF(
                    old.control_point.x() * sx, old.control_point.y() * sy
                )
            tail.line_width = max(0.5, old.line_width * avg)
            tails.append(tail)
        self._tails = tails
        params = ShapeParams(**vars(self._params))
        params.border_radius = max(0.0, params.border_radius * avg)
        params.cut_corner = max(0.0, params.cut_corner * avg)
        self._params = params
        self._border_width = max(0.0, self._border_width * avg)
        self._padding_top *= avg
        self._padding_right *= avg
        self._padding_bottom *= avg
        self._padding_left *= avg
        self._changed()

    def boundingRect(self) -> QRectF:
        g = self._geometry()
        r = g.combined.boundingRect()
        for geom in g.tails:
            for center, radius in geom.bubbles:
                r = r.united(
                    QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
                )
            if geom.marker is not None:
                r = r.united(geom.marker.boundingRect())
            r = r.united(geom.path.boundingRect())
        f = g.body_frame
        text_h = self._doc_height(self._document, f.width) * f.scale
        r = r.united(QRectF(f.origin.x(), f.origin.y(), f.width * f.scale, text_h))
        widest = max([self._border_width] + [w for _, w in self._line_tail_paths()])
        margin = max(widest / 2, 1.0) + 2.0
        body = r.adjusted(-margin, -margin, margin, margin)
        return body.united(self.shadow_rect(body))

    def shape(self) -> QPainterPath:
        g = self._geometry()
        cached = getattr(self, "_shape_for", None)
        if cached is not None and cached[0] is g:
            return QPainterPath(cached[1])
        path = QPainterPath(g.combined)
        for index in range(len(self._tails)):
            path = path.united(self._tail_hit_path(index, 4.0))
        self._shape_for = (g, path)
        return QPainterPath(path)

    def _tail_hit_path(self, index: int, slop: float) -> QPainterPath:
        """Where tail *index* takes a click: its drawing widened by *slop* on each side.

        Joined with ``united`` rather than ``addPath``: a stroke added on top of the wedge
        it outlines cancels the wedge's inside under the odd-even fill rule, so a thin
        tail could not be hit at all.
        """
        tail = self._tails[index]
        geom = self.tail_geometries()[index]
        parts: list[QPainterPath] = []
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * slop)
        if geom.wedge is not None:
            parts.append(geom.wedge)
            parts.append(stroker.createStroke(geom.wedge))
        if tail.form == TailForm.LINE:
            wide = QPainterPathStroker()
            wide.setWidth(max(8.0, tail.line_width) + 2 * slop)
            parts.append(wide.createStroke(geom.path))
        for center, radius in geom.bubbles:
            circle = QPainterPath()
            circle.addEllipse(center, radius + slop, radius + slop)
            parts.append(circle)
        if geom.marker is not None:
            parts.append(geom.marker)
        tip = QPainterPath()
        tip.addEllipse(geom.tip, max(6.0, slop + 2), max(6.0, slop + 2))
        parts.append(tip)
        hit = QPainterPath()
        for part in parts:
            hit = hit.united(part)
        return hit

    def tail_at(self, local: QPointF, slop: float = 4.0) -> int | None:
        """The index of the topmost tail drawn at item point *local*, or None (4.13)."""
        body = self.body_path()
        for index in range(len(self._tails) - 1, -1, -1):
            if self._tail_hit_path(index, slop).contains(local):
                # A wedge overlaps the body near its base; the body's own text area wins.
                if self._tails[index].form == TailForm.WEDGE and body.contains(local):
                    continue
                return index
        return None

    # ------------------------------------------------------------------ editing

    @property
    def editing_part(self) -> str | None:
        """Which text the in-place editor draws instead of the item: "body", "header",
        or None (2.4)."""
        return self._editing_part

    @editing_part.setter
    def editing_part(self, value: str | None) -> None:
        self._editing_part = value
        self.update()

    # ------------------------------------------------------------------ painting

    def _fill_brush(self, rect: QRectF) -> QBrush:
        c1 = with_alpha(self._bg_color, self._fill_opacity)
        if self._fill_type == FillType.SOLID:
            return QBrush(c1)
        c2 = with_alpha(self._bg_color_2, self._fill_opacity)
        if self._fill_type == FillType.RADIAL:
            grad = QRadialGradient(rect.center(), max(rect.width(), rect.height()) / 2)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2)
            return QBrush(grad)
        a = math.radians(self._gradient_angle)
        dx, dy = math.cos(a), math.sin(a)
        half = abs(rect.width() / 2 * dx) + abs(rect.height() / 2 * dy)
        c = rect.center()
        lin = QLinearGradient(
            QPointF(c.x() - dx * half, c.y() - dy * half),
            QPointF(c.x() + dx * half, c.y() + dy * half),
        )
        lin.setColorAt(0.0, c1)
        lin.setColorAt(1.0, c2)
        return QBrush(lin)

    def _draw_doc(self, painter: QPainter, doc: QTextDocument, frame: TextFrame) -> None:
        doc.setTextWidth(max(1.0, frame.width))
        painter.save()
        painter.translate(frame.origin)
        if frame.scale != 1.0:
            painter.scale(frame.scale, frame.scale)
        doc.drawContents(painter, QRectF(0, 0, frame.width, doc.size().height() + 1))
        painter.restore()

    _LIGHT = (-0.7071, -0.7071)
    """Where the light comes from, as a unit vector: the top left."""

    def _paint_edge(self, painter: QPainter, g: _Geometry) -> None:
        """The 3D edge (4.11.3), inside the body and wedge tails.

        Each side of the outline gets a band reaching ``edge_size`` inward, lit by how
        much its outward normal faces the light at the top left. A bevel shades each band
        evenly, a flat angled face. A fillet fades each band from the outline inward, a
        rounded face.
        """
        outline = Outline.from_path(g.combined, g.rect)
        pts = _merge_collinear(outline.points)
        n = len(pts)
        if n < 3:
            return
        size = self._edge_size
        fillet = self._edge_effect == EdgeEffect.FILLET
        strength = 0.9 if fillet else 0.75
        painter.save()
        painter.setClipPath(g.combined)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            dx, dy = b.x() - a.x(), b.y() - a.y()
            length = math.hypot(dx, dy)
            if length < 1e-6:
                continue
            nx, ny = dy / length, -dx / length  # outward on a clockwise outline
            light = (nx * self._LIGHT[0] + ny * self._LIGHT[1]) * strength
            if abs(light) < 0.02:
                continue
            color = QColor(255, 255, 255) if light > 0 else QColor(0, 0, 0)
            alpha = abs(light) * (200 if light > 0 else 110) * self._fill_opacity
            # Reach past each end a little so neighbouring bands meet without a gap.
            ex, ey = dx / length * 0.75, dy / length * 0.75
            a2 = QPointF(a.x() - ex, a.y() - ey)
            b2 = QPointF(b.x() + ex, b.y() + ey)
            quad = QPolygonF(
                [
                    a2,
                    b2,
                    QPointF(b2.x() - nx * size, b2.y() - ny * size),
                    QPointF(a2.x() - nx * size, a2.y() - ny * size),
                ]
            )
            if fillet:
                mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
                grad = QLinearGradient(mid, QPointF(mid.x() - nx * size, mid.y() - ny * size))
                edge = QColor(color)
                edge.setAlpha(round(alpha))
                inner = QColor(color)
                inner.setAlpha(0)
                grad.setColorAt(0.0, edge)
                grad.setColorAt(1.0, inner)
                painter.setBrush(QBrush(grad))
            else:
                flat = QColor(color)
                flat.setAlpha(round(alpha))
                painter.setBrush(flat)
            painter.drawPolygon(quad)
        if not fillet:
            # The crease where the angled face meets the flat top.
            stroker = QPainterPathStroker()
            stroker.setWidth(2 * size)
            inner_edge = g.combined.subtracted(stroker.createStroke(g.combined))
            crease = QColor(0, 0, 0, round(40 * self._fill_opacity))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(crease, 1.0))
            painter.drawPath(inner_edge)
        painter.restore()

    def paint(self, painter: QPainter | None, option: Any, widget: Any = None) -> None:
        if painter is None:
            return
        g = self._geometry()
        self._apply_flip(painter)

        self.paint_shadow(painter, self.shadow_path())

        border = with_alpha(self._border_color, self._stroke_opacity)
        pen = QPen(border, self._border_width)
        pen.setStyle(STROKE_STYLE_MAP.get(self._border_style, Qt.PenStyle.SolidLine))
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if self._border_width <= 0:
            pen = QPen(Qt.PenStyle.NoPen)
        brush = self._fill_brush(g.rect)

        # Line tails, under the body.
        for line, width in self._line_tail_paths():
            line_pen = QPen(border, width)
            line_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            line_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(line_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line)

        painter.setPen(pen)
        painter.setBrush(brush)
        painter.drawPath(g.combined)

        for geom in g.tails:
            for center, radius in geom.bubbles:
                painter.setPen(pen)
                painter.setBrush(brush)
                painter.drawEllipse(center, radius, radius)

        if self._edge_effect != EdgeEffect.NONE:
            self._paint_edge(painter, g)
            if self._border_width > 0:
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(g.combined)

        if g.header_band is not None and g.header_frame is not None:
            painter.save()
            painter.setClipPath(g.body)
            painter.fillRect(g.header_band, with_alpha(self._header_color, self._fill_opacity))
            painter.restore()
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(g.combined)
            if self._editing_part != "header":
                self._draw_doc(painter, self._header_document, g.header_frame)

        if self._editing_part != "body":
            self._draw_doc(painter, self._document, g.body_frame)

        for geom in g.tails:
            if geom.marker is None:
                continue
            if geom.marker_filled:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(border))
            else:
                painter.setPen(QPen(border, max(1.0, self._border_width)))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(geom.marker)

        self._end_flip(painter)

    # ------------------------------------------------------------------ file format

    def serialize(self) -> dict[str, Any]:
        font = self._document.defaultFont()
        tips = [self.resolved_tip(i) for i in range(len(self._tails))]
        data: dict[str, Any] = {
            "type": "CalloutItem",
            "item_id": self.item_id,
            "layer_id": self.layer_id,
            "pos": [self.pos().x(), self.pos().y()],
            "transform": self._transform_entry(),
            "text": self._document.toPlainText(),
            "html": self._document.toHtml(),
            "rect": [self._rect.x(), self._rect.y(), self._rect.width(), self._rect.height()],
            "bubble_shape": self._bubble_shape.value,
            "border_radius": self._params.border_radius,
            "starburst_points": self._params.starburst_points,
            "starburst_depth": self._params.starburst_depth,
            "cloud_lobes": self._params.cloud_lobes,
            "banner_notch": self._params.banner_notch,
            "tag_point": self._params.tag_point,
            "hexagon_slant": self._params.hexagon_slant,
            "cut_corner": self._params.cut_corner,
            "tails": [t.to_dict(tip) for t, tip in zip(self._tails, tips, strict=True)],
            "fill_type": self._fill_type.value,
            "bg_color": self._bg_color.name(QColor.NameFormat.HexArgb),
            "bg_color_2": self._bg_color_2.name(QColor.NameFormat.HexArgb),
            "gradient_angle": self._gradient_angle,
            "border_color": self._border_color.name(QColor.NameFormat.HexArgb),
            "border_width": self._border_width,
            "border_style": self._border_style.value,
            "padding_top": self._padding_top,
            "padding_right": self._padding_right,
            "padding_bottom": self._padding_bottom,
            "padding_left": self._padding_left,
            "text_fit": self._text_fit.value,
            "max_text_width": self._max_text_width,
            "vertical_align": self._vertical_align.value,
            "header_enabled": self._header_enabled,
            "edge_effect": self._edge_effect.value,
            "edge_size": self._edge_size,
            "header_html": self._header_document.toHtml(),
            "header_color": self._header_color.name(QColor.NameFormat.HexArgb),
            "font_family": font.family(),
            "font_size": font.pointSize(),
            "text_color": self._get_text_color().name(QColor.NameFormat.HexArgb),
            "fill_opacity": self._fill_opacity,
            "stroke_opacity": self._stroke_opacity,
            "flip_horizontal": self._flip_horizontal,
            "flip_vertical": self._flip_vertical,
            # 1.10 keys, so an older build still reads the callout with its first tail.
            "padding": self._padding_top,
            "auto_height": self._text_fit == TextFit.GROW_HEIGHT,
            **self._item_entry(),
            **self._shadow_data(),
        }
        if self._tails:
            first = self._tails[0]
            geom = self.tail_geometries()[0]
            mid = (geom.base_start + width_fraction(geom.base_start, geom.base_end) / 2) % 1.0
            edge, pos = legacy_edge(self.outline(), self._effective_rect(), mid)
            data["tail_tip"] = [tips[0].x(), tips[0].y()]
            data["tail_style"] = first.style.value
            data["tail_width"] = max(4.0, min(100.0, geom.width))
            data["tail_base_position"] = pos
            data["tail_base_edge"] = "auto" if first.auto_place else edge
            if first.control_point is not None:
                data["tail_control_point"] = [first.control_point.x(), first.control_point.y()]
        else:
            # An older build always draws one tail: tuck it inside the body.
            c = self._rect.center()
            data["tail_tip"] = [c.x(), c.y()]
            data["tail_width"] = 4.0
        return data

    @classmethod
    def deserialize(cls, data: dict[str, Any]) -> CalloutItem:
        r = data.get("rect", [0, 0, 200, 80])
        t = data.get("tail_tip", [100, 160])
        item = cls(
            text=data.get("text", "Callout"),
            rect=QRectF(r[0], r[1], r[2], r[3]),
            tail_tip=QPointF(t[0], t[1]),
        )
        pos = data.get("pos", [0, 0])
        item.setPos(pos[0], pos[1])
        item._apply_transform_entry(data)
        item.item_id = data.get("item_id", item.item_id)
        item.layer_id = data.get("layer_id", "")
        if "bg_color" in data:
            item._bg_color = QColor(data["bg_color"])
        if "bg_color_2" in data:
            item._bg_color_2 = QColor(data["bg_color_2"])
        if "border_color" in data:
            item._border_color = QColor(data["border_color"])
        if "header_color" in data:
            item._header_color = QColor(data["header_color"])
        item._border_width = float(data.get("border_width", 2.0))
        item._fill_type = _enum(FillType, data.get("fill_type", "solid"), FillType.SOLID)
        item._gradient_angle = float(data.get("gradient_angle", 90.0))
        item._border_style = _enum(
            BorderStyle, data.get("border_style", "solid"), BorderStyle.SOLID
        )
        item._vertical_align = _enum(
            VerticalAlign, data.get("vertical_align", "top"), VerticalAlign.TOP
        )
        item._bubble_shape = _enum(
            BubbleShape, data.get("bubble_shape", "rounded_rect"), BubbleShape.ROUNDED_RECT
        )
        p = item._params
        p.border_radius = float(data.get("border_radius", p.border_radius))
        p.starburst_points = int(data.get("starburst_points", p.starburst_points))
        p.starburst_depth = float(data.get("starburst_depth", p.starburst_depth))
        p.cloud_lobes = int(data.get("cloud_lobes", p.cloud_lobes))
        p.banner_notch = float(data.get("banner_notch", p.banner_notch))
        p.tag_point = float(data.get("tag_point", p.tag_point))
        p.hexagon_slant = float(data.get("hexagon_slant", p.hexagon_slant))
        p.cut_corner = float(data.get("cut_corner", p.cut_corner))

        if "padding_top" in data:
            item._padding_top = float(data.get("padding_top", 10.0))
            item._padding_right = float(data.get("padding_right", 12.0))
            item._padding_bottom = float(data.get("padding_bottom", 10.0))
            item._padding_left = float(data.get("padding_left", 12.0))
        elif "padding" in data:
            v = float(data["padding"])
            item._padding_top = item._padding_right = v
            item._padding_bottom = item._padding_left = v
        if "text_fit" in data:
            item._text_fit = _enum(TextFit, data["text_fit"], TextFit.GROW_HEIGHT)
        else:
            item._text_fit = (
                TextFit.GROW_HEIGHT if data.get("auto_height", True) else TextFit.FIXED
            )
        item._max_text_width = float(data.get("max_text_width", 300.0))
        item._header_enabled = bool(data.get("header_enabled", False))
        item._edge_effect = _enum(EdgeEffect, data.get("edge_effect", "none"), EdgeEffect.NONE)
        item._edge_size = max(2.0, min(20.0, float(data.get("edge_size", 6.0))))
        if "header_html" in data:
            item._header_document.setHtml(str(data["header_html"]))

        item._flip_horizontal = data.get("flip_horizontal", False)
        item._flip_vertical = data.get("flip_vertical", False)
        item._apply_item_entry(data)
        item._fill_opacity = _clamp_unit(data.get("fill_opacity", 1.0))
        item._stroke_opacity = _clamp_unit(data.get("stroke_opacity", 1.0))
        item._apply_shadow_data(data)

        # Rich text
        if "html" in data:
            item._document.setHtml(data["html"])
            if "font_family" in data or "font_size" in data:
                font = QFont(
                    data.get("font_family", DEFAULT_FONT_FAMILY),
                    data.get("font_size", DEFAULT_FONT_SIZE),
                )
                item._document.setDefaultFont(font)
                item._header_document.setDefaultFont(font)
        else:
            if "font_family" in data or "font_size" in data:
                font = QFont(
                    data.get("font_family", DEFAULT_FONT_FAMILY),
                    data.get("font_size", DEFAULT_FONT_SIZE),
                )
                text_color = QColor(data.get("text_color", "#ff000000"))
                item._init_document(data.get("text", "Callout"), font, text_color)
            elif "text_color" in data:
                item._set_text_color(QColor(data["text_color"]))

        # Tails (4.19)
        raw_tails = data.get("tails")
        if isinstance(raw_tails, list):
            item._tails = [CalloutTail.from_dict(d) for d in raw_tails if isinstance(d, dict)]
        else:
            item._tails = [item._legacy_tail(data)]
        item._changed()
        return item

    def _legacy_tail(self, data: dict[str, Any]) -> CalloutTail:
        t = data.get("tail_tip", [100, 160])
        tip = QPointF(float(t[0]), float(t[1]))
        width = float(data.get("tail_width", DEFAULT_TAIL_WIDTH))
        tail = self._fresh_tail(tip, width)
        tail.style = _enum(TailStyle, data.get("tail_style", "straight"), TailStyle.STRAIGHT)
        tail.form = TailForm.BUBBLES if self._bubble_shape == BubbleShape.CLOUD else TailForm.WEDGE
        tcp = data.get("tail_control_point")
        if tcp is not None:
            tail.control_point = QPointF(float(tcp[0]), float(tcp[1]))
        edge = str(data.get("tail_base_edge", "auto"))
        if edge != "auto":
            outline = Outline.from_path(
                body_path(self._bubble_shape, self._rect, self._params), self._rect
            )
            bs, be = base_points_from_legacy(
                outline, self._rect, edge, float(data.get("tail_base_position", 0.5)), width
            )
            tail.base_start, tail.base_end, tail.auto_place = bs, be, False
        return tail


def _merge_collinear(pts: list[QPointF]) -> list[QPointF]:
    """*pts* without the points that sit on a straight run: two bands meeting on a
    straight side would overlap and show a seam (4.11.3)."""
    out = list(pts)
    changed = True
    while changed and len(out) > 3:
        changed = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            v1x, v1y = b.x() - a.x(), b.y() - a.y()
            v2x, v2y = c.x() - b.x(), c.y() - b.y()
            l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
            if l1 < 0.5 or l2 < 0.5 or (v1x * v2x + v1y * v2y) / (l1 * l2) > 0.9998:
                del out[i]
                changed = True
                break
    return out


# ---- anchors across items ---------------------------------------------------------------


def anchor_target_at(
    scene: Any, scene_pos: QPointF, exclude: QGraphicsItem | None
) -> SnapGraphicsItem | None:
    """The topmost anchor target under *scene_pos* (4.10): a top-level vector, text, marker,
    callout or group object, never a raster image and never *exclude*."""
    from snapmock.items.raster_region_item import RasterRegionItem

    for gi in scene.items(scene_pos):
        if not isinstance(gi, SnapGraphicsItem):
            continue
        top: QGraphicsItem = gi
        parent = top.parentItem()
        while parent is not None and isinstance(parent, SnapGraphicsItem):
            top = parent
            parent = top.parentItem()
        if top is exclude or not isinstance(top, SnapGraphicsItem):
            continue
        if isinstance(top, RasterRegionItem) or not top.isVisible():
            continue
        return top
    return None


def remap_anchors(items: list[SnapGraphicsItem], id_map: dict[str, str]) -> None:
    """After a paste or duplicate: point anchors at the pasted copies, or drop the ones
    whose target was not copied (4.10)."""
    for callout in callouts_in(items):
        changed = False
        for tail in callout._tails:  # noqa: SLF001
            if not tail.anchored or tail.anchor_id is None:
                continue
            new_id = id_map.get(tail.anchor_id)
            if new_id is not None:
                tail.anchor_id = new_id
            else:
                tail.anchor_id = None
                tail.anchor_point = None
            changed = True
        if changed:
            callout._changed()  # noqa: SLF001


def callouts_in(items: list[SnapGraphicsItem]) -> list[CalloutItem]:
    """Every callout in *items* and below them."""
    out: list[CalloutItem] = []
    stack: list[QGraphicsItem] = list(items)
    while stack:
        it = stack.pop()
        if isinstance(it, CalloutItem):
            out.append(it)
        stack.extend(it.childItems())
    return out


def link_copied_anchors(originals: list[Any], copies: list[Any]) -> None:
    """After *copies* were made from *originals* (same order, new ids): anchors between
    copied objects follow the copies; anchors to objects left behind are dropped (4.10)."""
    old_ids = item_ids_in(originals)
    new_ids = item_ids_in(copies)
    remap_anchors(copies, dict(zip(old_ids, new_ids, strict=False)))


def item_ids_in(items: list[SnapGraphicsItem]) -> list[str]:
    """Every item id in *items* and their children, in a fixed order."""
    out: list[str] = []
    stack: list[QGraphicsItem] = list(reversed(items))
    while stack:
        it = stack.pop()
        if isinstance(it, SnapGraphicsItem):
            out.append(it.item_id)
        stack.extend(reversed(it.childItems()))
    return out

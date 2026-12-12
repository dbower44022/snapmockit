"""Callout geometry: body outlines, outline positions, text areas, and tail paths.

Text & Callout Annotation Tools PRD 2.0, Sections 4.2, 4.6, 4.8 and 4.9. Everything here is
pure geometry in item coordinates: no painting, no Qt items, so it can be tested alone.

An *outline position* is a number from 0.0 to 1.0 naming a point on the body's outline by
arc length. Position 0.0 is where the outline crosses the vertical center line of the
body's bounding rectangle at the top; positions rise clockwise on screen.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QPainterPath, QPolygonF

from snapmock.config.constants import BubbleShape, TailForm, TailStyle, TipMarker

MIN_BASE_GAP = 4.0
"""The least distance along the outline between a tail's two base points, in px."""

DEFAULT_TAIL_WIDTH = 20.0
"""A new tail's width along the outline, in px (4.8.3)."""

BUBBLE_SHRINK = 0.6
"""Each circle of the bubbles form is this share of the one before (4.8.4)."""


# ---- shape settings -------------------------------------------------------------------


@dataclass
class ShapeParams:
    """The body shapes' settings (4.6). Every value is kept when the shape changes."""

    border_radius: float = 12.0
    starburst_points: int = 12
    starburst_depth: float = 0.7
    cloud_lobes: int = 12
    banner_notch: float = 0.12
    tag_point: float = 0.5
    hexagon_slant: float = 0.15
    cut_corner: float = 12.0

    def clamped(self, rect: QRectF) -> ShapeParams:
        """A copy with every value inside its allowed range for *rect*."""
        short = max(0.0, min(rect.width(), rect.height()))
        return ShapeParams(
            border_radius=max(0.0, min(self.border_radius, short / 2)),
            starburst_points=max(8, min(24, int(self.starburst_points))),
            starburst_depth=max(0.5, min(0.9, self.starburst_depth)),
            cloud_lobes=max(8, min(20, int(self.cloud_lobes))),
            banner_notch=max(0.05, min(0.25, self.banner_notch)),
            tag_point=max(0.2, min(1.0, self.tag_point)),
            hexagon_slant=max(0.05, min(0.3, self.hexagon_slant)),
            cut_corner=max(0.0, min(self.cut_corner, short / 4)),
        )


SHAPE_PARAM_NAMES: dict[BubbleShape, tuple[str, ...]] = {
    BubbleShape.ROUNDED_RECT: ("border_radius",),
    BubbleShape.RECT: (),
    BubbleShape.PILL: (),
    BubbleShape.ELLIPSE: (),
    BubbleShape.CLOUD: ("cloud_lobes",),
    BubbleShape.STARBURST: ("starburst_points", "starburst_depth"),
    BubbleShape.BANNER: ("banner_notch",),
    BubbleShape.TAG: ("tag_point",),
    BubbleShape.HEXAGON: ("hexagon_slant",),
    BubbleShape.CUT_CORNER: ("cut_corner",),
}
"""The settings each shape shows in the Property Panel (4.6)."""

FLAT_TOP_SHAPES: frozenset[BubbleShape] = frozenset(
    {
        BubbleShape.RECT,
        BubbleShape.ROUNDED_RECT,
        BubbleShape.BANNER,
        BubbleShape.TAG,
        BubbleShape.HEXAGON,
        BubbleShape.CUT_CORNER,
    }
)
"""The shapes that can carry a header strip (4.11.2)."""


# ---- body paths and text areas ----------------------------------------------------------


def _polygon_path(points: Sequence[tuple[float, float]]) -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    path.closeSubpath()
    return path


def body_path(shape: BubbleShape, rect: QRectF, params: ShapeParams) -> QPainterPath:
    """The body's closed outline for *shape* filling *rect*."""
    p = params.clamped(rect)
    r = QRectF(rect)
    x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
    w, h = r.width(), r.height()
    cx, cy = r.center().x(), r.center().y()
    path = QPainterPath()
    if shape == BubbleShape.RECT:
        path.addRect(r)
    elif shape == BubbleShape.ELLIPSE:
        path.addEllipse(r)
    elif shape == BubbleShape.PILL:
        rad = h / 2
        path.addRoundedRect(r, rad, rad)
    elif shape == BubbleShape.CLOUD:
        path = _cloud_path(r, p.cloud_lobes)
    elif shape == BubbleShape.STARBURST:
        n = p.starburst_points
        pts = []
        for i in range(n * 2):
            angle = math.pi * i / n - math.pi / 2
            k = 1.0 if i % 2 == 0 else p.starburst_depth
            pts.append((cx + k * w / 2 * math.cos(angle), cy + k * h / 2 * math.sin(angle)))
        path = _polygon_path(pts)
    elif shape == BubbleShape.BANNER:
        d = p.banner_notch * w
        path = _polygon_path([(x0, y0), (x1, y0), (x1 - d, cy), (x1, y1), (x0, y1), (x0 + d, cy)])
    elif shape == BubbleShape.TAG:
        d = min(p.tag_point * h, w * 0.5)
        path = _polygon_path([(x0 + d, y0), (x1, y0), (x1, y1), (x0 + d, y1), (x0, cy)])
    elif shape == BubbleShape.HEXAGON:
        d = p.hexagon_slant * w
        path = _polygon_path(
            [(x0 + d, y0), (x1 - d, y0), (x1, cy), (x1 - d, y1), (x0 + d, y1), (x0, cy)]
        )
    elif shape == BubbleShape.CUT_CORNER:
        c = p.cut_corner
        path = _polygon_path(
            [
                (x0 + c, y0),
                (x1 - c, y0),
                (x1, y0 + c),
                (x1, y1 - c),
                (x1 - c, y1),
                (x0 + c, y1),
                (x0, y1 - c),
                (x0, y0 + c),
            ]
        )
    else:  # ROUNDED_RECT
        rad = p.border_radius
        path.addRoundedRect(r, rad, rad)
    return path


def _cloud_path(r: QRectF, lobes: int) -> QPainterPath:
    """An ellipse ringed by *lobes* overlapping circles, as one outline with no hole."""
    cx, cy = r.center().x(), r.center().y()
    lobe_r = min(r.width(), r.height()) * 0.18
    rx = max(1.0, r.width() / 2 - lobe_r)
    ry = max(1.0, r.height() / 2 - lobe_r)
    path = QPainterPath()
    path.addEllipse(QPointF(cx, cy), rx, ry)
    for i in range(lobes):
        angle = 2 * math.pi * i / lobes
        lobe = QPainterPath()
        lobe.addEllipse(
            QPointF(cx + rx * math.cos(angle), cy + ry * math.sin(angle)), lobe_r, lobe_r
        )
        path = path.united(lobe)
    return path.simplified()


def text_area(shape: BubbleShape, rect: QRectF, params: ShapeParams) -> QRectF:
    """The largest rectangle inside the body where text is laid out (4.6), before padding."""
    p = params.clamped(rect)
    r = QRectF(rect)
    w, h = r.width(), r.height()
    c = r.center()

    def centered(tw: float, th: float) -> QRectF:
        return QRectF(c.x() - tw / 2, c.y() - th / 2, tw, th)

    if shape == BubbleShape.PILL:
        # Corners on the end circles at 45 degrees: inset 0.146h each side, 0.707h tall.
        return centered(max(1.0, w - 0.293 * h), h * 0.707)
    if shape == BubbleShape.ELLIPSE:
        return centered(w * 0.707, h * 0.707)
    if shape == BubbleShape.CLOUD:
        # Inscribed in the inner ellipse the lobes ring (see _cloud_path), at any lobe count.
        lobe_r = min(w, h) * 0.18
        return centered(0.707 * max(1.0, w - 2 * lobe_r), 0.707 * max(1.0, h - 2 * lobe_r))
    if shape == BubbleShape.STARBURST:
        k = 0.707 * p.starburst_depth
        return centered(w * k, h * k)
    if shape == BubbleShape.BANNER:
        d = p.banner_notch * w
        return QRectF(r.left() + d, r.top(), max(1.0, w - 2 * d), h)
    if shape == BubbleShape.TAG:
        d = min(p.tag_point * h, w * 0.5)
        return QRectF(r.left() + d, r.top(), max(1.0, w - d), h)
    if shape == BubbleShape.HEXAGON:
        d = p.hexagon_slant * w
        return QRectF(r.left() + d, r.top(), max(1.0, w - 2 * d), h)
    if shape == BubbleShape.CUT_CORNER:
        cut = p.cut_corner
        return centered(max(1.0, w - cut), max(1.0, h - cut))
    return r


def body_size_for_text_area(
    shape: BubbleShape, text_w: float, text_h: float, params: ShapeParams
) -> tuple[float, float]:
    """The body size whose text area is *text_w* × *text_h* (the shrink-to-text fit)."""
    # Fixed point: the shapes whose settings depend on the body size converge quickly.
    w, h = text_w, text_h
    for _ in range(6):
        area = text_area(shape, QRectF(0, 0, max(w, 1.0), max(h, 1.0)), params)
        sx = text_w / max(area.width(), 1e-6)
        sy = text_h / max(area.height(), 1e-6)
        w, h = max(w * sx, text_w), max(h * sy, text_h)
    return w, h


# ---- the outline as a measured polyline ------------------------------------------------


@dataclass
class Outline:
    """The body outline flattened to a closed polyline, measured by arc length.

    ``points[0]`` is outline position 0.0 and the points run clockwise on screen. The
    polyline is closed: the last point joins the first.
    """

    points: list[QPointF]
    cum: list[float] = field(default_factory=list)
    total: float = 0.0

    @classmethod
    def from_path(cls, path: QPainterPath, rect: QRectF) -> Outline:
        polys = path.toSubpathPolygons()
        best: list[QPointF] = []
        best_area = -1.0
        for poly in polys:
            pts = [QPointF(poly.at(i)) for i in range(poly.count())]
            if len(pts) > 1 and pts[0] == pts[-1]:
                pts.pop()
            if len(pts) < 3:
                continue
            area = abs(_signed_area(pts))
            if area > best_area:
                best, best_area = pts, area
        if not best:
            best = [rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]
        best = _decimate(best, 1.5)
        if _signed_area(best) < 0:
            best.reverse()
        best = _start_at_top_center(best, rect.center().x())
        outline = cls(points=best)
        outline._measure()
        return outline

    def _measure(self) -> None:
        self.cum = [0.0]
        n = len(self.points)
        for i in range(n):
            a, b = self.points[i], self.points[(i + 1) % n]
            self.cum.append(self.cum[-1] + math.hypot(b.x() - a.x(), b.y() - a.y()))
        self.total = max(self.cum[-1], 1e-9)

    def point_at(self, t: float) -> QPointF:
        """The point at outline position *t* (taken modulo 1)."""
        d = (t % 1.0) * self.total
        i = max(0, min(len(self.points) - 1, bisect.bisect_right(self.cum, d) - 1))
        seg = self.cum[i + 1] - self.cum[i]
        a = self.points[i]
        b = self.points[(i + 1) % len(self.points)]
        f = 0.0 if seg <= 0 else (d - self.cum[i]) / seg
        return QPointF(a.x() + (b.x() - a.x()) * f, a.y() + (b.y() - a.y()) * f)

    def normal_at(self, t: float) -> QPointF:
        """The outward unit normal at outline position *t*."""
        eps = 0.5 / self.total
        a, b = self.point_at(t - eps), self.point_at(t + eps)
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = math.hypot(dx, dy) or 1.0
        # Clockwise on screen (y down): the outward side is the left of the direction.
        return QPointF(dy / length, -dx / length)

    def nearest(self, p: QPointF) -> float:
        """The outline position nearest to *p*."""
        best_t, best_d = 0.0, math.inf
        n = len(self.points)
        for i in range(n):
            a, b = self.points[i], self.points[(i + 1) % n]
            abx, aby = b.x() - a.x(), b.y() - a.y()
            seg2 = abx * abx + aby * aby
            f = 0.0 if seg2 <= 0 else ((p.x() - a.x()) * abx + (p.y() - a.y()) * aby) / seg2
            f = max(0.0, min(1.0, f))
            qx, qy = a.x() + abx * f, a.y() + aby * f
            d = (qx - p.x()) ** 2 + (qy - p.y()) ** 2
            if d < best_d:
                best_d = d
                best_t = (self.cum[i] + f * math.sqrt(seg2)) / self.total
        return best_t % 1.0

    def crossing_toward(self, origin: QPointF, target: QPointF) -> float:
        """Where the segment from *origin* (inside the body) to *target* leaves the outline.

        Falls back to the outline point nearest *target* when the segment never crosses.
        """
        line = QLineF(origin, target)
        best_t, best_f = None, math.inf
        n = len(self.points)
        for i in range(n):
            a, b = self.points[i], self.points[(i + 1) % n]
            seg = QLineF(a, b)
            kind, hit = line.intersects(seg)
            if kind != QLineF.IntersectionType.BoundedIntersection or hit is None:
                continue
            f = _param_on(line, hit)
            if f < best_f:
                best_f = f
                seg_len = self.cum[i + 1] - self.cum[i]
                g = _param_on(seg, hit)
                best_t = (self.cum[i] + g * seg_len) / self.total
        if best_t is None:
            return self.nearest(target)
        return best_t % 1.0

    def corner_positions(self) -> list[float]:
        """Positions of the polyline's sharp corners and the middles of straight sides,
        the Shift snap targets of a base-point drag (4.13)."""
        out: list[float] = []
        n = len(self.points)
        for i in range(n):
            a = self.points[i - 1]
            b = self.points[i]
            c = self.points[(i + 1) % n]
            v1 = (b.x() - a.x(), b.y() - a.y())
            v2 = (c.x() - b.x(), c.y() - b.y())
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            if l1 < 1e-6 or l2 < 1e-6:
                continue
            cos = (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)
            if cos < 0.9:  # a turn of more than about 25 degrees
                out.append(self.cum[i] / self.total)
            if l2 > 20:
                out.append((self.cum[i] + l2 / 2) / self.total)
        return out


def _decimate(pts: list[QPointF], tolerance: float) -> list[QPointF]:
    """*pts* without the points closer than *tolerance* to the last one kept."""
    if len(pts) < 8:
        return pts
    out = [pts[0]]
    t2 = tolerance * tolerance
    for p in pts[1:]:
        q = out[-1]
        if (p.x() - q.x()) ** 2 + (p.y() - q.y()) ** 2 >= t2:
            out.append(p)
    return out if len(out) >= 3 else pts


def _signed_area(pts: Sequence[QPointF]) -> float:
    s = 0.0
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        s += a.x() * b.y() - b.x() * a.y()
    return s / 2


def _param_on(line: QLineF, p: QPointF) -> float:
    dx, dy = line.dx(), line.dy()
    d2 = dx * dx + dy * dy
    if d2 <= 0:
        return 0.0
    return ((p.x() - line.x1()) * dx + (p.y() - line.y1()) * dy) / d2


def _start_at_top_center(pts: list[QPointF], cx: float) -> list[QPointF]:
    """Rotate *pts* so the list starts where the outline crosses x = *cx* at the top."""
    n = len(pts)
    best_i, best_y, best_p = 0, math.inf, pts[0]
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        lo, hi = min(a.x(), b.x()), max(a.x(), b.x())
        if not (lo <= cx <= hi) or hi - lo < 1e-9:
            if abs(a.x() - cx) < 1e-9 and a.y() < best_y:
                best_i, best_y, best_p = i, a.y(), QPointF(a)
            continue
        f = (cx - a.x()) / (b.x() - a.x())
        y = a.y() + (b.y() - a.y()) * f
        if y < best_y:
            best_i, best_y, best_p = i, y, QPointF(cx, y)
    rotated = [best_p] + pts[best_i + 1 :] + pts[: best_i + 1]
    # Drop a duplicate of the start point.
    if len(rotated) > 1 and rotated[-1] == best_p:
        rotated.pop()
    return rotated


# ---- tails -----------------------------------------------------------------------------


@dataclass
class CalloutTail:
    """One tail of a callout (4.5). Positions are in the callout's item coordinates."""

    tip: QPointF
    base_start: float = 0.5
    base_end: float = 0.5
    auto_place: bool = True
    style: TailStyle = TailStyle.STRAIGHT
    form: TailForm = TailForm.WEDGE
    control_point: QPointF | None = None
    line_width: float = 2.0
    bubble_count: int = 4
    tip_marker: TipMarker = TipMarker.NONE
    tip_marker_size: float = 8.0
    anchor_id: str | None = None
    anchor_point: QPointF | None = None

    def copy(self) -> CalloutTail:
        return CalloutTail(
            tip=QPointF(self.tip),
            base_start=self.base_start,
            base_end=self.base_end,
            auto_place=self.auto_place,
            style=self.style,
            form=self.form,
            control_point=QPointF(self.control_point) if self.control_point else None,
            line_width=self.line_width,
            bubble_count=self.bubble_count,
            tip_marker=self.tip_marker,
            tip_marker_size=self.tip_marker_size,
            anchor_id=self.anchor_id,
            anchor_point=QPointF(self.anchor_point) if self.anchor_point else None,
        )

    @property
    def anchored(self) -> bool:
        return self.anchor_id is not None and self.anchor_point is not None

    def to_dict(self, tip: QPointF | None = None) -> dict[str, object]:
        t = tip if tip is not None else self.tip
        return {
            "tip": [t.x(), t.y()],
            "base_start": self.base_start,
            "base_end": self.base_end,
            "auto_place": self.auto_place,
            "style": self.style.value,
            "form": self.form.value,
            "control_point": (
                [self.control_point.x(), self.control_point.y()] if self.control_point else None
            ),
            "line_width": self.line_width,
            "bubble_count": self.bubble_count,
            "tip_marker": self.tip_marker.value,
            "tip_marker_size": self.tip_marker_size,
            "anchor": (
                {
                    "item_id": self.anchor_id,
                    "point": [self.anchor_point.x(), self.anchor_point.y()],
                }
                if self.anchored and self.anchor_point is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> CalloutTail:
        def pt(value: object) -> QPointF | None:
            if isinstance(value, list | tuple) and len(value) >= 2:
                try:
                    return QPointF(float(value[0]), float(value[1]))
                except (TypeError, ValueError):
                    return None
            return None

        def num(key: str, default: float) -> float:
            try:
                return float(data.get(key, default))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return default

        def enum(key: str, kind: type, default: object) -> object:
            try:
                return kind(data.get(key, default.value))  # type: ignore[attr-defined]
            except ValueError:
                return default

        tail = cls(tip=pt(data.get("tip")) or QPointF(0, 0))
        tail.base_start = num("base_start", 0.5) % 1.0
        tail.base_end = num("base_end", 0.5) % 1.0
        tail.auto_place = bool(data.get("auto_place", True))
        tail.style = enum("style", TailStyle, TailStyle.STRAIGHT)  # type: ignore[assignment]
        tail.form = enum("form", TailForm, TailForm.WEDGE)  # type: ignore[assignment]
        tail.control_point = pt(data.get("control_point"))
        tail.line_width = max(0.5, num("line_width", 2.0))
        tail.bubble_count = max(3, min(6, int(num("bubble_count", 4))))
        tail.tip_marker = enum("tip_marker", TipMarker, TipMarker.NONE)  # type: ignore[assignment]
        tail.tip_marker_size = max(4.0, min(40.0, num("tip_marker_size", 8.0)))
        anchor = data.get("anchor")
        if isinstance(anchor, dict) and anchor.get("item_id"):
            tail.anchor_id = str(anchor["item_id"])
            tail.anchor_point = pt(anchor.get("point"))
            if tail.anchor_point is None:
                tail.anchor_id = None
        return tail


def width_fraction(base_start: float, base_end: float) -> float:
    """The share of the outline from *base_start* clockwise to *base_end*."""
    return (base_end - base_start) % 1.0


def clamp_width(fraction: float, outline: Outline) -> float:
    """A tail width share kept between the 4 px gap and half the outline (4.8.2)."""
    lo = MIN_BASE_GAP / outline.total
    return max(lo, min(0.5, fraction))


def auto_base(
    outline: Outline, body_center: QPointF, tip: QPointF, fraction: float
) -> tuple[float, float]:
    """Base points for a tail with automatic placement (4.8.3)."""
    center = outline.crossing_toward(body_center, tip)
    frac = clamp_width(fraction, outline)
    return (center - frac / 2) % 1.0, (center + frac / 2) % 1.0


@dataclass
class TailGeometry:
    """A tail resolved against its body: every point the drawing and the handles need."""

    tip: QPointF
    start: QPointF
    end: QPointF
    center: QPointF
    base_start: float
    base_end: float
    width: float
    control: QPointF | None
    path: QPainterPath  # the centerline from the base center to the tip
    wedge: QPainterPath | None
    bubbles: list[tuple[QPointF, float]]
    marker: QPainterPath | None
    marker_filled: bool


def resolve_tail(
    tail: CalloutTail,
    tip: QPointF,
    outline: Outline,
    body_center: QPointF,
    border_width: float,
) -> TailGeometry:
    """Resolve *tail*, whose tip is at *tip*, against *outline*."""
    if tail.auto_place:
        bs, be = auto_base(
            outline, body_center, tip, width_fraction(tail.base_start, tail.base_end)
        )
    else:
        bs, be = tail.base_start, tail.base_end
        frac = width_fraction(bs, be)
        if frac < MIN_BASE_GAP / outline.total or frac > 0.5:
            mid = (bs + frac / 2) % 1.0
            frac = clamp_width(frac, outline)
            bs, be = (mid - frac / 2) % 1.0, (mid + frac / 2) % 1.0
    frac = width_fraction(bs, be)
    width = frac * outline.total
    start = outline.point_at(bs)
    end = outline.point_at(be)
    center = outline.point_at(bs + frac / 2)
    normal = outline.normal_at(bs + frac / 2)

    control = calculated_control(tail.style, tail.control_point, center, tip, normal)
    centerline = QPainterPath(center)
    if tail.style == TailStyle.CURVED and control is not None:
        centerline.quadTo(control, tip)
    elif tail.style == TailStyle.ELBOW and control is not None:
        centerline.lineTo(control)
        centerline.lineTo(tip)
    else:
        centerline.lineTo(tip)

    wedge: QPainterPath | None = None
    if tail.form == TailForm.WEDGE:
        # The wedge's base reaches a little inside the body. A base lying exactly on a
        # straight side shares that edge with the body, and the union then keeps the
        # edge as a line across the tail's mouth (Doug, 12-11-26: "there should be
        # openings in the line from the tail to the text body").
        depth = max(2.0, border_width) + 2.0
        n_start, n_end = outline.normal_at(bs), outline.normal_at(be)
        start_in = QPointF(start.x() - n_start.x() * depth, start.y() - n_start.y() * depth)
        end_in = QPointF(end.x() - n_end.x() * depth, end.y() - n_end.y() * depth)
        wedge = _wedge_path(tail.style, start_in, end_in, center, tip, control, width)

    bubbles: list[tuple[QPointF, float]] = []
    if tail.form == TailForm.BUBBLES:
        n = max(3, min(6, tail.bubble_count))
        radius = max(2.0, width / 2)
        for i in range(n):
            pos = centerline.pointAtPercent(min(1.0, (i + 1) / (n + 1)))
            bubbles.append((pos, radius))
            radius *= BUBBLE_SHRINK

    marker, filled = _marker_path(tail, tip, centerline, border_width)
    return TailGeometry(
        tip=QPointF(tip),
        start=start,
        end=end,
        center=center,
        base_start=bs,
        base_end=be,
        width=width,
        control=control,
        path=centerline,
        wedge=wedge,
        bubbles=bubbles,
        marker=marker,
        marker_filled=filled,
    )


def calculated_control(
    style: TailStyle,
    stored: QPointF | None,
    center: QPointF,
    tip: QPointF,
    normal: QPointF,
) -> QPointF | None:
    """The curve control (curved) or the bend (elbow): *stored*, or calculated."""
    if style == TailStyle.STRAIGHT:
        return None
    if stored is not None:
        return QPointF(stored)
    if style == TailStyle.CURVED:
        return QPointF(
            (center.x() + tip.x()) / 2 + (tip.y() - center.y()) * 0.3,
            (center.y() + tip.y()) / 2 - (tip.x() - center.x()) * 0.3,
        )
    # Elbow: the first segment leaves at right angles to the outline at the base center.
    if abs(normal.y()) >= abs(normal.x()):
        return QPointF(center.x(), tip.y())
    return QPointF(tip.x(), center.y())


def _wedge_path(
    style: TailStyle,
    start: QPointF,
    end: QPointF,
    center: QPointF,
    tip: QPointF,
    control: QPointF | None,
    width: float,
) -> QPainterPath:
    path = QPainterPath(start)
    if style == TailStyle.CURVED and control is not None:
        path.quadTo(control, tip)
        path.quadTo(control, end)
    elif style == TailStyle.ELBOW and control is not None:
        bend = control
        len1 = math.hypot(bend.x() - center.x(), bend.y() - center.y())
        len2 = math.hypot(tip.x() - bend.x(), tip.y() - bend.y())
        hw = width / 2 * (len2 / max(len1 + len2, 1e-6))
        d1 = _unit(bend.x() - center.x(), bend.y() - center.y())
        d2 = _unit(tip.x() - bend.x(), tip.y() - bend.y())
        n1 = QPointF(-d1.y(), d1.x())
        n2 = QPointF(-d2.y(), d2.x())
        miter = QPointF(n1.x() + n2.x(), n1.y() + n2.y())
        dot = n1.x() * n2.x() + n1.y() * n2.y()
        k = hw / max(1.0 + dot, 0.3)
        left = QPointF(bend.x() + miter.x() * k, bend.y() + miter.y() * k)
        right = QPointF(bend.x() - miter.x() * k, bend.y() - miter.y() * k)
        # The start base point's side of the first segment takes the "left" offset.
        side = d1.x() * (start.y() - center.y()) - d1.y() * (start.x() - center.x())
        if side < 0:
            left, right = right, left
        path.lineTo(left)
        path.lineTo(tip)
        path.lineTo(right)
        path.lineTo(end)
    else:
        path.lineTo(tip)
        path.lineTo(end)
    path.closeSubpath()
    return path


def _unit(dx: float, dy: float) -> QPointF:
    length = math.hypot(dx, dy) or 1.0
    return QPointF(dx / length, dy / length)


def _marker_path(
    tail: CalloutTail, tip: QPointF, centerline: QPainterPath, border_width: float
) -> tuple[QPainterPath | None, bool]:
    size = max(4.0, min(40.0, tail.tip_marker_size))
    if tail.tip_marker == TipMarker.NONE:
        return None, False
    path = QPainterPath()
    if tail.tip_marker == TipMarker.DOT:
        path.addEllipse(tip, size / 2, size / 2)
        return path, True
    if tail.tip_marker == TipMarker.CIRCLE:
        path.addEllipse(tip, size / 2, size / 2)
        return path, False
    # Arrowhead along the last stretch of the path.
    back = centerline.pointAtPercent(max(0.0, 1.0 - min(0.5, size / max(centerline.length(), 1))))
    d = _unit(tip.x() - back.x(), tip.y() - back.y())
    n = QPointF(-d.y(), d.x())
    base = QPointF(tip.x() - d.x() * size, tip.y() - d.y() * size)
    half = size * 0.45
    path.moveTo(tip)
    path.lineTo(base.x() + n.x() * half, base.y() + n.y() * half)
    path.lineTo(base.x() - n.x() * half, base.y() - n.y() * half)
    path.closeSubpath()
    return path, True


def base_points_from_legacy(
    outline: Outline,
    rect: QRectF,
    edge: str,
    position: float,
    width: float,
) -> tuple[float, float]:
    """Base points for a tail saved before 2.0: an edge, a position along it, and a
    width (4.19). The center goes to the outline point nearest the 1.10 base center."""
    pos = max(0.0, min(1.0, position))
    if edge == "top":
        p = QPointF(rect.left() + pos * rect.width(), rect.top())
    elif edge == "left":
        p = QPointF(rect.left(), rect.top() + pos * rect.height())
    elif edge == "right":
        p = QPointF(rect.right(), rect.top() + pos * rect.height())
    else:
        p = QPointF(rect.left() + pos * rect.width(), rect.bottom())
    center = outline.nearest(p)
    frac = clamp_width(max(width, MIN_BASE_GAP) / outline.total, outline)
    return (center - frac / 2) % 1.0, (center + frac / 2) % 1.0


def legacy_edge(outline: Outline, rect: QRectF, t: float) -> tuple[str, float]:
    """The 1.10 edge and position nearest outline position *t*, for the legacy keys."""
    p = outline.point_at(t)
    d = {
        "top": abs(p.y() - rect.top()),
        "bottom": abs(p.y() - rect.bottom()),
        "left": abs(p.x() - rect.left()),
        "right": abs(p.x() - rect.right()),
    }
    edge = min(d, key=lambda k: d[k])
    if edge in ("top", "bottom"):
        pos = (p.x() - rect.left()) / max(rect.width(), 1e-6)
    else:
        pos = (p.y() - rect.top()) / max(rect.height(), 1e-6)
    return edge, max(0.0, min(1.0, pos))


def snap_angle(origin: QPointF, target: QPointF, step_deg: float = 15.0) -> QPointF:
    """*target* moved so the angle from *origin* is a multiple of *step_deg*."""
    dx, dy = target.x() - origin.x(), target.y() - origin.y()
    dist = math.hypot(dx, dy)
    if dist < 1:
        return QPointF(target)
    step = math.radians(step_deg)
    angle = round(math.atan2(dy, dx) / step) * step
    return QPointF(origin.x() + dist * math.cos(angle), origin.y() + dist * math.sin(angle))


__all__ = [
    "BUBBLE_SHRINK",
    "DEFAULT_TAIL_WIDTH",
    "FLAT_TOP_SHAPES",
    "MIN_BASE_GAP",
    "SHAPE_PARAM_NAMES",
    "CalloutTail",
    "Outline",
    "ShapeParams",
    "TailGeometry",
    "auto_base",
    "base_points_from_legacy",
    "body_path",
    "body_size_for_text_area",
    "calculated_control",
    "clamp_width",
    "legacy_edge",
    "resolve_tail",
    "snap_angle",
    "text_area",
    "width_fraction",
]

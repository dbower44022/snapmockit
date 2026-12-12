"""Point editing — the control-point handles of Basic Shape PRD 3.5, 4.5, 4.6, 7.5, 8.5, 9.7
and of the Blur, Highlighter & Eyedropper PRD 3.6.

Point-editing mode is a mode of the Select tool (Basic Shape remainder decision 1,
option A): a double-click on a line, an arrow, an arc, a polygon, a freehand item, or a
highlight stroke starts a :class:`PointEditSession` for it. The session knows the item's
handles in scene coordinates, applies a drag with its modifiers, and builds the command it
pushes,
a :class:`ModifyGeometryCommand` (11.3). :class:`PointHandlesItem` draws the handles as a
scene item above every annotation item, as the transform handles are drawn.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any

from PyQt6.QtCore import QLineF, QObject, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QGraphicsItem

from snapmock.commands.geometry_commands import (
    InsertVertexCommand,
    ModifyGeometryCommand,
    RemoveVertexCommand,
    copy_geometry,
)
from snapmock.commands.move_tail_command import MoveTailCommand, SetTailsCommand
from snapmock.config.constants import LineStyle, PolygonMode, TailForm, TailStyle
from snapmock.core.command_stack import BaseCommand
from snapmock.core.path_utils import BezierSegment, constrain_angle
from snapmock.core.theme_manager import current_theme
from snapmock.items.arc_item import ArcItem
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.callout_geometry import (
    MIN_BASE_GAP,
    CalloutTail,
    snap_angle,
    width_fraction,
)
from snapmock.items.callout_item import CalloutItem, anchor_target_at
from snapmock.items.freehand_item import FreehandItem
from snapmock.items.highlight_item import HighlightItem
from snapmock.items.line_item import LineItem
from snapmock.items.polygon_item import MIN_VERTICES, PolygonItem

CONTROL_COLOR = QColor("#2E9E44")
"""The green of a control point, a bend point, and an off-curve handle (4.5, 9.7)."""

HANDLE_HIT_SLOP = 3.0
"""Scene pixels beyond a handle's radius that still grab it."""

HANDLES_Z = 999998.0


class HandleKind(Enum):
    """How a handle is drawn: its diameter in pixels, colour, and fill (3.5, 4.5, 9.7)."""

    ENDPOINT = "endpoint"  # an 8 px filled circle in the accent colour
    CONTROL = "control"  # a 10 px filled green circle
    ON_CURVE = "on_curve"  # a 6 px filled circle in the accent colour
    OFF_CURVE = "off_curve"  # a 5 px hollow green circle
    TIP = "tip"  # a 10 px filled red circle: a callout tail's tip (Text & Callout PRD 4.13)
    TIP_ANCHORED = "tip_anchored"  # the tip of an anchored tail, with a link mark (4.10)
    BASE = "base"  # an 8 px filled blue square: a callout tail's base point
    BASE_CENTER = "base_center"  # a 10 px filled blue diamond: a tail's base center
    BODY = "body"  # an 8 px white square: a corner of a callout's body rectangle


HANDLE_DIAMETER: dict[HandleKind, float] = {
    HandleKind.ENDPOINT: 8.0,
    HandleKind.CONTROL: 10.0,
    HandleKind.ON_CURVE: 6.0,
    HandleKind.OFF_CURVE: 5.0,
    HandleKind.TIP: 10.0,
    HandleKind.TIP_ANCHORED: 10.0,
    HandleKind.BASE: 8.0,
    HandleKind.BASE_CENTER: 10.0,
    HandleKind.BODY: 8.0,
}

TIP_COLOR = QColor("#D93025")
"""The red of a callout tail's tip handle (Text & Callout PRD 4.13)."""

BASE_COLOR = QColor("#1A73E8")
"""The blue of a callout tail's base-point and base-center handles (4.13)."""


@dataclass(frozen=True)
class PointHandle:
    """One draggable point: its key within the session, its scene position, its look."""

    key: str
    pos: QPointF
    kind: HandleKind = HandleKind.ENDPOINT


def mirror_point(item: SnapGraphicsItem, point: QPointF) -> QPointF:
    """*point* mirrored as the item's flips mirror its painting (around the bounding-rect
    centre); the mirror is its own inverse."""
    if not (item.flip_horizontal or item.flip_vertical):
        return QPointF(point)
    centre = item.boundingRect().center()
    x = 2.0 * centre.x() - point.x() if item.flip_horizontal else point.x()
    y = 2.0 * centre.y() - point.y() if item.flip_vertical else point.y()
    return QPointF(x, y)


class PointEditSession:
    """The point editing of one item. Subclasses name the handles and apply the drags."""

    HINT: str = "Drag points to reshape. Escape: exit."

    @property
    def status_hint(self) -> str:
        """The status bar text while the mode lasts (the PRD's Point editing rows)."""
        return self.HINT

    def __init__(self, item: SnapGraphicsItem) -> None:
        self.item = item
        self._drag_key: str | None = None
        self._drag_property = ""
        self._drag_old: Any = None

    # --- coordinates ---

    def to_scene(self, local: QPointF) -> QPointF:
        """The scene position where the item paints its local point *local*."""
        return self.item.mapToScene(mirror_point(self.item, local))

    def to_local(self, scene_pos: QPointF) -> QPointF:
        """The item's local point that paints at *scene_pos*."""
        return mirror_point(self.item, self.item.mapFromScene(scene_pos))

    # --- what the subclass supplies ---

    def handles(self) -> list[PointHandle]:
        raise NotImplementedError

    def guide_lines(self) -> list[QLineF]:
        """Dashed lines in scene coordinates, from a control point to its anchors."""
        return []

    def property_for(self, key: str) -> str:
        """The item property a drag of the handle *key* changes."""
        raise NotImplementedError

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        """Move the handle *key* to *scene_pos*, live."""
        raise NotImplementedError

    def double_click(self, scene_pos: QPointF) -> BaseCommand | None:
        """The command a double-click on the item makes (an inserted point), if any."""
        return None

    def press_elsewhere(
        self, scene_pos: QPointF, modifiers: Qt.KeyboardModifier
    ) -> BaseCommand | None:
        """The command a press away from the item and its handles makes, if any (a
        callout's Ctrl+click adds a tail). None leaves the mode as usual."""
        return None

    def delete_selected(self) -> BaseCommand | None:
        """The command Delete makes in the mode (a callout removes the selected tail), if
        any. None lets Delete fall through to its usual meaning."""
        return None

    def highlight_rect(self) -> QRectF | None:
        """A scene rectangle to outline with a dashed line during a drag (an anchor target),
        or None."""
        return None

    def right_click(self, scene_pos: QPointF) -> BaseCommand | None:
        """The command a right-click on a handle makes (a deleted point), if any."""
        return None

    # --- hit testing ---

    def handle_at(self, scene_pos: QPointF) -> str | None:
        """The key of the handle under *scene_pos*; the topmost (last drawn) wins."""
        for handle in reversed(self.handles()):
            reach = HANDLE_DIAMETER[handle.kind] / 2.0 + HANDLE_HIT_SLOP
            delta = handle.pos - scene_pos
            if delta.x() * delta.x() + delta.y() * delta.y() <= reach * reach:
                return handle.key
        return None

    # --- a drag ---

    @property
    def dragging(self) -> str | None:
        return self._drag_key

    def begin_drag(self, key: str) -> None:
        self._drag_key = key
        self._drag_property = self.property_for(key)
        self._drag_old = copy_geometry(getattr(self.item, self._drag_property))

    def cancel_drag(self) -> None:
        """Put the dragged property back as it was before the drag began."""
        if self._drag_key is not None:
            setattr(self.item, self._drag_property, copy_geometry(self._drag_old))
            self._drag_key = None

    def end_drag(self) -> BaseCommand | None:
        """The command for the drag that just ended, or None when nothing moved."""
        key, prop, old = self._drag_key, self._drag_property, self._drag_old
        self._drag_key = None
        if key is None:
            return None
        new = copy_geometry(getattr(self.item, prop))
        if new == old:
            return None
        return ModifyGeometryCommand(self.item, prop, old, new, point=key)


class LinePointSession(PointEditSession):
    """A line's two endpoints (Basic Shape PRD 3.5)."""

    HINT = "Drag endpoints to reshape. Shift: constrain angle. Escape: exit."

    item: LineItem | ArrowItem

    def handles(self) -> list[PointHandle]:
        line = self.item.line
        return [
            PointHandle("start", self.to_scene(line.p1())),
            PointHandle("end", self.to_scene(line.p2())),
        ]

    def property_for(self, key: str) -> str:
        return "line"

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        line = self.item.line
        if key not in ("start", "end"):
            return
        anchor = self.to_scene(line.p2() if key == "start" else line.p1())
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            scene_pos = constrain_angle(anchor, scene_pos)
        local = self.to_local(scene_pos)
        if key == "start":
            line.setP1(local)
        else:
            line.setP2(local)
        self.item.line = line


class ArrowPointSession(LinePointSession):
    """An arrow's endpoints, and its control point when curved (4.5) or its bend point
    when an elbow (4.6), each as the green handle of 4.5."""

    item: ArrowItem

    @property
    def status_hint(self) -> str:
        style = self.item.line_style
        if style is LineStyle.CURVED:
            return "Drag endpoints or control point to reshape. Escape: exit."
        if style is LineStyle.ELBOW:
            return "Drag endpoints or bend point to reshape. Escape: exit."
        return self.HINT

    def handles(self) -> list[PointHandle]:
        handles = super().handles()
        style = self.item.line_style
        if style is LineStyle.CURVED:
            control = self.to_scene(self.item.effective_control_point())
            handles.append(PointHandle("control", control, HandleKind.CONTROL))
        elif style is LineStyle.ELBOW:
            bend = self.to_scene(self.item.bend_handle_point())
            handles.append(PointHandle("bend", bend, HandleKind.CONTROL))
        return handles

    def guide_lines(self) -> list[QLineF]:
        if self.item.line_style is not LineStyle.CURVED:
            return []
        line = self.item.line
        control = self.to_scene(self.item.effective_control_point())
        return [
            QLineF(control, self.to_scene(line.p1())),
            QLineF(control, self.to_scene(line.p2())),
        ]

    def property_for(self, key: str) -> str:
        if key == "control":
            return "control_point"
        if key == "bend":
            return "bend_point"
        return "line"

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        if key == "control":
            self.item.control_point = self.to_local(scene_pos)
        elif key == "bend":
            # Only across: the bend keeps every segment at a right angle (4.6)
            line = self.item.line
            local = self.to_local(scene_pos)
            self.item.bend_point = QPointF(local.x(), (line.y1() + line.y2()) / 2.0)
        else:
            super().drag_to(key, scene_pos, modifiers)


def _lerp(a: QPointF, b: QPointF, t: float) -> QPointF:
    return QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)


def _cubic_at(seg: BezierSegment, t: float) -> QPointF:
    p0, p1, p2, p3 = seg
    u = 1.0 - t
    return QPointF(
        u**3 * p0.x() + 3 * u * u * t * p1.x() + 3 * u * t * t * p2.x() + t**3 * p3.x(),
        u**3 * p0.y() + 3 * u * u * t * p1.y() + 3 * u * t * t * p2.y() + t**3 * p3.y(),
    )


def split_cubic(seg: BezierSegment, t: float) -> tuple[BezierSegment, BezierSegment]:
    """*seg* split at *t* into two segments that trace the same curve (de Casteljau)."""
    p0, p1, p2, p3 = seg
    a, b, c = _lerp(p0, p1, t), _lerp(p1, p2, t), _lerp(p2, p3, t)
    d, e = _lerp(a, b, t), _lerp(b, c, t)
    f = _lerp(d, e, t)
    return (QPointF(p0), a, d, f), (QPointF(f), e, c, QPointF(p3))


class FreehandPointSession(PointEditSession):
    """A freehand stroke's Bezier points (Basic Shape PRD 9.7): the on-curve points as blue
    6 px circles and each segment's two control handles as green 5 px hollow circles on
    dashed lines to their on-curve point.

    Dragging an on-curve point carries its two handles along, so the curve stays smooth
    through it; dragging a handle turns the opposite handle to stay in line, keeping its
    length. Alt breaks that continuity: the point or the handle moves alone, making a
    corner. A double-click on the stroke inserts an on-curve point there, splitting the
    segment without changing the curve; a right-click on an on-curve point deletes it,
    merging its two segments, while at least two points remain.
    """

    HINT = (
        "Drag points to reshape. Alt+drag: corner. Double-click segment: insert. "
        "Right-click: delete. Escape: exit."
    )

    item: FreehandItem

    @staticmethod
    def _parse(key: str) -> tuple[str, int]:
        """("point", i), ("cp1", i), or ("cp2", i) for a handle key."""
        if key.startswith("p"):
            return "point", int(key[1:])
        return ("cp1" if key.endswith("a") else "cp2"), int(key[1:-1])

    def handles(self) -> list[PointHandle]:
        segments = self.item.bezier_segments
        handles: list[PointHandle] = []
        for i, (_start, cp1, cp2, _end) in enumerate(segments):
            handles.append(PointHandle(f"c{i}a", self.to_scene(cp1), HandleKind.OFF_CURVE))
            handles.append(PointHandle(f"c{i}b", self.to_scene(cp2), HandleKind.OFF_CURVE))
        # The on-curve points last, so they win where a handle lies on its point
        for i, seg in enumerate(segments):
            handles.append(PointHandle(f"p{i}", self.to_scene(seg[0]), HandleKind.ON_CURVE))
        if segments:
            end = self.to_scene(segments[-1][3])
            handles.append(PointHandle(f"p{len(segments)}", end, HandleKind.ON_CURVE))
        return handles

    def guide_lines(self) -> list[QLineF]:
        lines: list[QLineF] = []
        for start, cp1, cp2, end in self.item.bezier_segments:
            lines.append(QLineF(self.to_scene(start), self.to_scene(cp1)))
            lines.append(QLineF(self.to_scene(end), self.to_scene(cp2)))
        return lines

    def property_for(self, key: str) -> str:
        return "bezier_segments"

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        segs = [list(s) for s in self.item.bezier_segments]
        if not segs:
            return
        local = self.to_local(scene_pos)
        corner = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        kind, i = self._parse(key)
        n = len(segs)
        if kind == "point":
            old = segs[i][0] if i < n else segs[n - 1][3]
            delta = local - old
            if i < n:
                segs[i][0] = QPointF(local)
                if not corner:
                    segs[i][1] = segs[i][1] + delta
            if i > 0:
                segs[i - 1][3] = QPointF(local)
                if not corner:
                    segs[i - 1][2] = segs[i - 1][2] + delta
        elif kind == "cp1":
            segs[i][1] = QPointF(local)
            if not corner and i > 0:
                self._align(segs[i][0], segs[i][1], segs[i - 1], 2)
        else:
            segs[i][2] = QPointF(local)
            if not corner and i + 1 < n:
                self._align(segs[i][3], segs[i][2], segs[i + 1], 1)
        self.item.bezier_segments = [(s[0], s[1], s[2], s[3]) for s in segs]

    @staticmethod
    def _align(anchor: QPointF, moved: QPointF, other: list[QPointF], index: int) -> None:
        """Turn *other*'s handle at *index* to point away from *moved* through *anchor*,
        keeping its length, so the curve stays smooth through the anchor."""
        length = QLineF(anchor, other[index]).length()
        direction = QLineF(moved, anchor)
        if direction.length() <= 1e-9:
            return
        direction.setLength(direction.length() + length)
        other[index] = direction.p2()

    def _nearest_on_path(self, scene_pos: QPointF) -> tuple[int, float, float]:
        """The segment, the parameter, and the distance of the stroke nearest *scene_pos*."""
        local = self.to_local(scene_pos)
        best = (0, 0.0, float("inf"))
        for i, seg in enumerate(self.item.bezier_segments):
            for step in range(1, 64):
                t = step / 64.0
                p = _cubic_at(seg, t)
                d = QLineF(p, local).length()
                if d < best[2]:
                    best = (i, t, d)
        return best

    def double_click(self, scene_pos: QPointF) -> BaseCommand | None:
        segs = self.item.bezier_segments
        if not segs:
            return None
        index, t, distance = self._nearest_on_path(scene_pos)
        if distance > max(self.item.stroke_width / 2.0 + 4.0, 6.0):
            return None
        left, right = split_cubic(segs[index], t)
        new = segs[:index] + [left, right] + segs[index + 1 :]
        return ModifyGeometryCommand(self.item, "bezier_segments", segs, new, point="insert")

    def right_click(self, scene_pos: QPointF) -> BaseCommand | None:
        key = self.handle_at(scene_pos)
        segs = self.item.bezier_segments
        if key is None or not key.startswith("p") or len(segs) < 2:
            return None  # a stroke keeps at least two on-curve points
        i = int(key[1:])
        if i == 0:
            new = segs[1:]
        elif i == len(segs):
            new = segs[:-1]
        else:
            before, after = segs[i - 1], segs[i]
            new = segs[: i - 1] + [(before[0], before[1], after[2], after[3])] + segs[i + 1 :]
        return ModifyGeometryCommand(self.item, "bezier_segments", segs, new, point="delete")


class ArcPointSession(PointEditSession):
    """An arc's three handles (Basic Shape PRD 7.5): the start and end points as blue
    circles and the control point as the green one, with dashed guides from the control
    point to both ends; Shift on an endpoint drag constrains the chord to 15-degree steps
    from the other end."""

    HINT = "Drag endpoints or control point to reshape. Escape: exit."

    item: ArcItem

    def handles(self) -> list[PointHandle]:
        return [
            PointHandle("start", self.to_scene(self.item.start_point)),
            PointHandle("end", self.to_scene(self.item.end_point)),
            PointHandle("control", self.to_scene(self.item.control_point), HandleKind.CONTROL),
        ]

    def guide_lines(self) -> list[QLineF]:
        control = self.to_scene(self.item.control_point)
        return [
            QLineF(control, self.to_scene(self.item.start_point)),
            QLineF(control, self.to_scene(self.item.end_point)),
        ]

    def property_for(self, key: str) -> str:
        return {"start": "start_point", "end": "end_point"}.get(key, "control_point")

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        if key == "control":
            self.item.control_point = self.to_local(scene_pos)
            return
        other = self.item.end_point if key == "start" else self.item.start_point
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            scene_pos = constrain_angle(self.to_scene(other), scene_pos)
        local = self.to_local(scene_pos)
        if key == "start":
            self.item.start_point = local
        else:
            self.item.end_point = local


def _nearest_on_segment(p: QPointF, a: QPointF, b: QPointF) -> tuple[QPointF, float]:
    """The point of segment *a*-*b* nearest *p*, and its distance from *p*."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length_sq = dx * dx + dy * dy
    t = 0.0 if length_sq == 0 else ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    nearest = QPointF(a.x() + t * dx, a.y() + t * dy)
    return nearest, QLineF(nearest, p).length()


class PolygonPointSession(PointEditSession):
    """A polygon's points (Basic Shape PRD 8.5).

    Freeform: every vertex as an 8 px handle; a drag moves it, Shift constraining it to
    15-degree steps from the previous vertex; a double-click on an edge inserts a vertex
    there (``InsertVertexCommand``, 11.4); a right-click on a vertex deletes it while more
    than three remain (``RemoveVertexCommand``, 11.5). Regular: the centre, which moves the
    whole polygon, and one radius handle on the first vertex, which sizes and turns it,
    Shift snapping the turn to 15-degree steps; single vertices cannot be edited, since
    the shape is defined by its sides, centre, radius, and rotation.
    """

    HINT = (
        "Drag vertices to reshape. Double-click segment: insert vertex. "
        "Right-click vertex: delete. Escape: exit."
    )

    item: PolygonItem

    def _regular(self) -> bool:
        return self.item.polygon_mode is PolygonMode.REGULAR and self.item.center is not None

    @property
    def status_hint(self) -> str:
        if self._regular():
            return (
                "Drag the centre to move. Drag the radius point to resize and turn. "
                "Shift: constrain rotation. Escape: exit."
            )
        return self.HINT

    def handles(self) -> list[PointHandle]:
        if self._regular():
            center = self.item.center
            assert center is not None
            radius_point = self.item.vertices[0]
            return [
                PointHandle("center", self.to_scene(center)),
                PointHandle("radius", self.to_scene(radius_point), HandleKind.CONTROL),
            ]
        return [PointHandle(f"v{i}", self.to_scene(v)) for i, v in enumerate(self.item.vertices)]

    def guide_lines(self) -> list[QLineF]:
        if not self._regular():
            return []
        center = self.item.center
        assert center is not None
        return [QLineF(self.to_scene(center), self.to_scene(self.item.vertices[0]))]

    def property_for(self, key: str) -> str:
        return "regular_geometry" if self._regular() else "vertices"

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if self._regular():
            center, radius, rotation = self.item.regular_geometry
            assert center is not None
            local = self.to_local(scene_pos)
            if key == "center":
                self.item.regular_geometry = (local, radius, rotation)
                return
            dx, dy = local.x() - center.x(), local.y() - center.y()
            angle = math.degrees(math.atan2(dy, dx))
            if shift:
                angle = round(angle / 15.0) * 15.0
            self.item.regular_geometry = (center, math.hypot(dx, dy), angle)
            return
        vertices = self.item.vertices
        index = int(key[1:])
        if shift and len(vertices) > 1:
            previous = vertices[index - 1] if index > 0 or self.item.closed else vertices[1]
            scene_pos = constrain_angle(self.to_scene(previous), scene_pos)
        vertices[index] = self.to_local(scene_pos)
        self.item.vertices = vertices

    def double_click(self, scene_pos: QPointF) -> BaseCommand | None:
        if self._regular():
            return None
        vertices = self.item.vertices
        local = self.to_local(scene_pos)
        count = len(vertices)
        edges = count if self.item.closed else count - 1
        best: tuple[int, QPointF, float] | None = None
        for i in range(edges):
            nearest, distance = _nearest_on_segment(local, vertices[i], vertices[(i + 1) % count])
            if best is None or distance < best[2]:
                best = (i, nearest, distance)
        if best is None or best[2] > max(self.item.stroke_width / 2.0 + 4.0, 6.0):
            return None
        return InsertVertexCommand(self.item, best[0] + 1, best[1])

    def right_click(self, scene_pos: QPointF) -> BaseCommand | None:
        key = self.handle_at(scene_pos)
        vertices = self.item.vertices
        if self._regular() or key is None or not key.startswith("v"):
            return None
        if len(vertices) <= MIN_VERTICES:
            return None  # a polygon keeps three vertices (8.5)
        index = int(key[1:])
        return RemoveVertexCommand(self.item, index, vertices[index])


class HighlightPointSession(PointEditSession):
    """A highlight stroke's points (Blur PRD 3.6).

    A straightened stroke has two points and shows two endpoint handles, so the start and
    the end of the highlight can be adjusted; a freeform one shows its simplified points as
    the freehand item shows its on-curve points. Each drag is one
    :class:`ModifyGeometryCommand` over ``path_points``, and Shift constrains an endpoint
    drag of a straightened stroke to 15-degree steps from the other end.
    """

    HINT = "Drag points to reshape. Escape: exit."

    item: HighlightItem

    def handles(self) -> list[PointHandle]:
        points = self.item.path_points
        if self.item.is_straight:
            return [
                PointHandle("p0", self.to_scene(points[0])),
                PointHandle("p1", self.to_scene(points[1])),
            ]
        return [
            PointHandle(f"p{i}", self.to_scene(p), HandleKind.ON_CURVE)
            for i, p in enumerate(points)
        ]

    def property_for(self, key: str) -> str:
        return "path_points"

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        points = self.item.path_points
        index = int(key[1:])
        if index >= len(points):
            return
        if self.item.is_straight and modifiers & Qt.KeyboardModifier.ShiftModifier:
            other = points[1 - index]
            scene_pos = constrain_angle(self.to_scene(other), scene_pos)
        points[index] = self.to_local(scene_pos)
        self.item.path_points = points


class _TailSelectionNotifier(QObject):
    """Announces which callout tail point editing has selected (Text & Callout PRD 4.13.1).

    ``tail_selected`` carries the callout and the tail's index, or the callout and None
    when point editing ends. The Property Panel listens, so its Tails rows show the tail
    whose handle was last pressed.
    """

    tail_selected = pyqtSignal(object, object)


callout_tail_notifier = _TailSelectionNotifier()
"""The one notifier every callout point-editing session reports through."""


class CalloutPointSession(PointEditSession):
    """The tails of a callout (Text & Callout PRD 4.8.2, 4.8.6, 4.10, 4.13).

    Every tail shows its handles at once: the tip (red), the two base points (blue
    squares), the base center (blue diamond), and the curve control or bend (green). A
    drag changes one tail and is one :class:`MoveTailCommand`; Ctrl+click on the canvas
    adds a tail and Delete removes the selected one, each a :class:`SetTailsCommand`.
    """

    HINT = (
        "Drag a white corner to resize the body, the tip (red) to swing the tail round the "
        "body's center, a base point (blue square) to widen it, or the blue diamond to "
        "slide it. Ctrl+click: add tail. Delete: remove tail."
    )
    ANCHOR_HINT = "Release to attach to this object. Hold Alt to place without attaching."

    item: CalloutItem

    def __init__(self, item: CalloutItem) -> None:
        super().__init__(item)
        self.attach_tips = True
        """The callout tool's Attach tips to objects toggle (4.12), set by the Select tool."""
        self.selected_tail_index: int | None = None
        """The tail whose handle was last pressed, or None (4.13.1)."""
        self._old_tail: CalloutTail | None = None
        self._modifiers = Qt.KeyboardModifier.NoModifier
        self._target: SnapGraphicsItem | None = None
        self._prev_fraction = 0.0
        self._old_rect: QRectF | None = None
        self._start_rect: QRectF | None = None

    @property
    def status_hint(self) -> str:
        if self._target is not None:
            return self.ANCHOR_HINT
        return self.HINT

    # --- handles ---

    @staticmethod
    def _parse(key: str) -> tuple[str, int]:
        for prefix in ("body", "tip", "bs", "be", "bc", "ctl"):
            if key.startswith(prefix) and key[len(prefix) :].isdigit():
                return prefix, int(key[len(prefix) :])
        return "", -1

    _CORNERS = ("topLeft", "topRight", "bottomRight", "bottomLeft")

    def _body_corners(self) -> list[QPointF]:
        r = self.item.geometry_rect()
        return [getattr(r, name)() for name in self._CORNERS]

    def handles(self) -> list[PointHandle]:
        tails = self.item.tails
        geoms = self.item.tail_geometries()
        lower: list[PointHandle] = [
            PointHandle(f"body{i}", self.to_scene(p), HandleKind.BODY)
            for i, p in enumerate(self._body_corners())
        ]
        tips: list[PointHandle] = []
        for i, (tail, geom) in enumerate(zip(tails, geoms, strict=False)):
            if tail.form is not TailForm.LINE:
                lower.append(PointHandle(f"bs{i}", self.to_scene(geom.start), HandleKind.BASE))
                lower.append(PointHandle(f"be{i}", self.to_scene(geom.end), HandleKind.BASE))
            lower.append(PointHandle(f"bc{i}", self.to_scene(geom.center), HandleKind.BASE_CENTER))
            if tail.style is not TailStyle.STRAIGHT and geom.control is not None:
                lower.append(
                    PointHandle(f"ctl{i}", self.to_scene(geom.control), HandleKind.CONTROL)
                )
            kind = HandleKind.TIP_ANCHORED if tail.anchored else HandleKind.TIP
            tips.append(PointHandle(f"tip{i}", self.to_scene(geom.tip), kind))
        return lower + tips

    def guide_lines(self) -> list[QLineF]:
        corners = [self.to_scene(p) for p in self._body_corners()]
        lines: list[QLineF] = [QLineF(corners[i - 1], corners[i]) for i in range(4)]
        for tail, geom in zip(self.item.tails, self.item.tail_geometries(), strict=False):
            if tail.style is TailStyle.CURVED and geom.control is not None:
                control = self.to_scene(geom.control)
                lines.append(QLineF(control, self.to_scene(geom.center)))
                lines.append(QLineF(control, self.to_scene(geom.tip)))
        return lines

    def highlight_rect(self) -> QRectF | None:
        if self._target is None:
            return None
        try:
            return self._target.sceneBoundingRect()
        except RuntimeError:
            return None

    def property_for(self, key: str) -> str:
        return "tails"

    # --- a drag ---

    def _select(self, index: int | None) -> None:
        self.selected_tail_index = index
        callout_tail_notifier.tail_selected.emit(self.item, index)

    def begin_drag(self, key: str) -> None:
        part, index = self._parse(key)
        if part == "body":
            self._drag_key = key
            self._drag_property = "box_rect"
            self._old_rect = QRectF(self.item.geometry_rect())
            self._target = None
            return
        if part == "" or not 0 <= index < self.item.tail_count:
            return
        self._drag_key = key
        self._drag_property = "tails"
        self._old_tail = self.item.tail(index)
        self._modifiers = Qt.KeyboardModifier.NoModifier
        self._target = None
        geom = self.item.tail_geometries()[index]
        self._prev_fraction = width_fraction(geom.base_start, geom.base_end)
        self._select(index)

    def cancel_drag(self) -> None:
        if self._drag_key is not None and self._drag_key.startswith("body"):
            if self._start_rect is not None:
                self.item.box_rect = self._start_rect
            self._drag_key = None
            self._old_rect = None
            return
        if self._drag_key is not None and self._old_tail is not None:
            _, index = self._parse(self._drag_key)
            if 0 <= index < self.item.tail_count:
                self.item.set_tail(index, self._old_tail)
        self._drag_key = None
        self._old_tail = None
        self._target = None

    def drag_to(self, key: str, scene_pos: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        part, index = self._parse(key)
        if part == "body":
            self._drag_body(index, scene_pos)
            return
        if not 0 <= index < self.item.tail_count:
            return
        self._modifiers = modifiers
        tail = self.item.tail(index)
        geom = self.item.tail_geometries()[index]
        outline = self.item.outline()
        local = self.to_local(scene_pos)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if part == "tip":
            if shift:
                local = snap_angle(geom.center, local)
                scene_pos = self.to_scene(local)
            tail.tip = local
            # The tail is pinned to the body's center: it swings round it, keeping its
            # width, with the base points where it crosses the outline (Doug, 12-11-26)
            tail.base_start, tail.base_end = geom.base_start, geom.base_end
            tail.auto_place = True
            # While it moves the tip is free; the release decides its anchor (4.10)
            tail.anchor_id = None
            tail.anchor_point = None
            self._target = None
            alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
            scene = self.item.scene()
            if self.attach_tips and not alt and scene is not None:
                self._target = anchor_target_at(scene, scene_pos, self.item)
        elif part in ("bs", "be"):
            t = outline.nearest(local)
            if shift:
                t = _snap_position(t, outline.corner_positions())
            gap = MIN_BASE_GAP / outline.total
            if part == "bs":
                frac = (geom.base_end - t) % 1.0
            else:
                frac = (t - geom.base_start) % 1.0
            if frac > 0.5:
                # Past half the outline: either too wide, or dragged across the other point
                frac = gap if self._prev_fraction < 0.25 else 0.5
            frac = max(gap, frac)
            self._prev_fraction = frac
            if part == "bs":
                tail.base_start, tail.base_end = (geom.base_end - frac) % 1.0, geom.base_end
            else:
                tail.base_start, tail.base_end = geom.base_start, (geom.base_start + frac) % 1.0
            tail.auto_place = False
        elif part == "bc":
            t = outline.nearest(local)
            if shift:
                t = _snap_position(t, outline.corner_positions())
            frac = width_fraction(geom.base_start, geom.base_end)
            tail.base_start = (t - frac / 2) % 1.0
            tail.base_end = (t + frac / 2) % 1.0
            tail.auto_place = False
        elif part == "ctl":
            tail.control_point = local
        else:
            return
        self.item.set_tail(index, tail)

    def _drag_body(self, corner: int, scene_pos: QPointF) -> None:
        """Resize the body: the opposite corner stays, the body fills the rectangle."""
        if self._old_rect is None:
            return
        if self._start_rect is None:
            self._start_rect = QRectF(self.item.box_rect)
        old = self._old_rect
        corners = [getattr(old, name)() for name in self._CORNERS]
        fixed = corners[(corner + 2) % 4]
        local = self.to_local(scene_pos)
        x0, x1 = sorted((fixed.x(), local.x()))
        y0, y1 = sorted((fixed.y(), local.y()))
        if x1 - x0 < 20:
            x0, x1 = (
                (fixed.x(), fixed.x() + 20)
                if local.x() >= fixed.x()
                else (fixed.x() - 20, fixed.x())
            )
        if y1 - y0 < 20:
            y0, y1 = (
                (fixed.y(), fixed.y() + 20)
                if local.y() >= fixed.y()
                else (fixed.y() - 20, fixed.y())
            )
        self.item.box_rect = QRectF(x0, y0, x1 - x0, y1 - y0)

    def end_drag(self) -> BaseCommand | None:
        if self._drag_key is not None and self._drag_key.startswith("body"):
            start = self._start_rect
            self._drag_key = None
            self._old_rect = None
            self._start_rect = None
            new_rect = QRectF(self.item.box_rect)
            if start is None or new_rect == start:
                return None
            from snapmock.commands.modify_property import ModifyPropertyCommand

            return ModifyPropertyCommand(self.item, "box_rect", start, new_rect)
        key, old = self._drag_key, self._old_tail
        target = self._target
        self._drag_key = None
        self._old_tail = None
        self._target = None
        if key is None or old is None:
            return None
        part, index = self._parse(key)
        if not 0 <= index < self.item.tail_count:
            return None
        new = self.item.tail(index)
        if part == "tip" and target is not None:
            alt = bool(self._modifiers & Qt.KeyboardModifier.AltModifier)
            if not alt:
                new.anchor_id = target.item_id
                new.anchor_point = target.mapFromScene(self.to_scene(new.tip))
                self.item.set_tail(index, new)
        if new == old:
            return None
        return MoveTailCommand(self.item, index, old, new)

    # --- adding and removing tails (4.8.6) ---

    def press_elsewhere(
        self, scene_pos: QPointF, modifiers: Qt.KeyboardModifier
    ) -> BaseCommand | None:
        if not modifiers & Qt.KeyboardModifier.ControlModifier:
            return None
        old = self.item.tails
        defaults = old[-1] if old else None
        tail = self.item.new_tail(tip=self.to_local(scene_pos), defaults=defaults)
        scene = self.item.scene()
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        if self.attach_tips and not alt and scene is not None:
            target = anchor_target_at(scene, scene_pos, self.item)
            if target is not None:
                tail.anchor_id = target.item_id
                tail.anchor_point = target.mapFromScene(scene_pos)
        command = SetTailsCommand([(self.item, old, [*old, tail])], "Add callout tail")
        self._select(len(old))
        return command

    def delete_selected(self) -> BaseCommand | None:
        index = self.selected_tail_index
        if index is None or not 0 <= index < self.item.tail_count:
            return None
        old = self.item.tails
        new = old[:index] + old[index + 1 :]
        self._select(None)
        return SetTailsCommand([(self.item, old, new)], "Remove callout tail")


def _snap_position(t: float, targets: list[float]) -> float:
    """*t* moved to the nearest of *targets* (outline positions, wrapping at 1)."""
    if not targets:
        return t
    return min(targets, key=lambda c: min((c - t) % 1.0, (t - c) % 1.0))


def session_for(item: SnapGraphicsItem) -> PointEditSession | None:
    """The point-editing session for *item*, or None when the item has no points to edit."""
    if isinstance(item, CalloutItem):
        return CalloutPointSession(item)
    if isinstance(item, HighlightItem):
        return HighlightPointSession(item)
    if isinstance(item, PolygonItem):
        return PolygonPointSession(item)
    if isinstance(item, ArcItem):
        return ArcPointSession(item)
    if isinstance(item, FreehandItem):
        return FreehandPointSession(item)
    if isinstance(item, ArrowItem):
        return ArrowPointSession(item)
    if isinstance(item, LineItem):
        return LinePointSession(item)
    return None


class PointHandlesItem(QGraphicsItem):
    """The handles and guide lines of a point-editing session, drawn above every item.

    Ephemeral user interface, like the transform handles: never serialized, on no layer,
    and not a :class:`SnapGraphicsItem`, so no walk over the annotation items meets it.
    """

    def __init__(self) -> None:
        super().__init__()
        self._handles: list[PointHandle] = []
        self._guides: list[QLineF] = []
        self._highlight: QRectF | None = None
        self._rect = QRectF()
        self.setZValue(HANDLES_Z)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    @property
    def handles(self) -> list[PointHandle]:
        return list(self._handles)

    def set_handles(
        self,
        handles: list[PointHandle],
        guides: list[QLineF],
        highlight: QRectF | None = None,
    ) -> None:
        self.prepareGeometryChange()
        self._handles = list(handles)
        self._guides = list(guides)
        self._highlight = QRectF(highlight) if highlight is not None else None
        rect = QRectF()
        if self._highlight is not None:
            rect = self._highlight.adjusted(-3, -3, 3, 3)
        for handle in self._handles:
            r = HANDLE_DIAMETER[handle.kind] / 2.0 + 2.0
            if handle.kind is HandleKind.TIP_ANCHORED:
                r += 12.0
            rect = rect.united(QRectF(handle.pos.x() - r, handle.pos.y() - r, 2 * r, 2 * r))
        for guide in self._guides:
            rect = rect.united(QRectF(guide.p1(), guide.p2()).normalized().adjusted(-1, -1, 1, 1))
        self._rect = rect
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(self._rect)

    def paint(self, painter: QPainter | None, option: Any, widget: Any = None) -> None:
        if painter is None:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        theme = current_theme()
        guide_pen = QPen(theme.selection_outline, 1, Qt.PenStyle.DashLine)
        guide_pen.setCosmetic(True)
        painter.setPen(guide_pen)
        for guide in self._guides:
            painter.drawLine(guide)
        if self._highlight is not None:
            target_pen = QPen(theme.accent, 2, Qt.PenStyle.DashLine)
            target_pen.setCosmetic(True)
            painter.setPen(target_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._highlight)
        outline = QPen(QColor(255, 255, 255), 1)
        for handle in self._handles:
            r = HANDLE_DIAMETER[handle.kind] / 2.0
            if handle.kind is HandleKind.BODY:
                painter.setPen(outline)
                painter.setBrush(QColor("#FFFFFF"))
                painter.drawRect(QRectF(handle.pos.x() - r, handle.pos.y() - r, 2 * r, 2 * r))
                continue
            if handle.kind is HandleKind.BASE:
                painter.setPen(outline)
                painter.setBrush(BASE_COLOR)
                painter.drawRect(QRectF(handle.pos.x() - r, handle.pos.y() - r, 2 * r, 2 * r))
                continue
            if handle.kind is HandleKind.BASE_CENTER:
                painter.setPen(outline)
                painter.setBrush(BASE_COLOR)
                p = handle.pos
                painter.drawPolygon(
                    QPolygonF(
                        [
                            QPointF(p.x(), p.y() - r),
                            QPointF(p.x() + r, p.y()),
                            QPointF(p.x(), p.y() + r),
                            QPointF(p.x() - r, p.y()),
                        ]
                    )
                )
                continue
            if handle.kind in (HandleKind.TIP, HandleKind.TIP_ANCHORED):
                painter.setPen(outline)
                painter.setBrush(TIP_COLOR)
                painter.drawEllipse(handle.pos, r, r)
                if handle.kind is HandleKind.TIP_ANCHORED:
                    # The link mark: two small linked rings beside the tip (4.10)
                    link = QPen(theme.accent, 1.5)
                    painter.setPen(link)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    c = QPointF(handle.pos.x() + r + 4, handle.pos.y() - r - 2)
                    painter.drawEllipse(QPointF(c.x() - 2, c.y()), 3, 2)
                    painter.drawEllipse(QPointF(c.x() + 2, c.y()), 3, 2)
                continue
            if handle.kind is HandleKind.OFF_CURVE:
                painter.setPen(QPen(CONTROL_COLOR, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                color = CONTROL_COLOR if handle.kind is HandleKind.CONTROL else theme.accent
                painter.setPen(outline)
                painter.setBrush(color)
            painter.drawEllipse(handle.pos, r, r)

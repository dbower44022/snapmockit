"""CalloutTool — press on the point to annotate, drag to place the body, or click.

Text & Callout PRD 2.0: creation (4.3), the Tool Options Bar's callout controls (4.12),
and the style a preset or a bar control applies to selected callouts (4.14). The press
sets the first tail's tip and, with *Attach tips to objects* on, anchors it to the object
under it (4.10). A single click places a 200 × 80 body 80 px from the tip, inside the
canvas when one of the four placements fits.
"""

from __future__ import annotations

import math
from typing import Any

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsRectItem,
    QLabel,
    QToolBar,
    QToolButton,
)

from snapmock.commands.add_item import AddItemCommand
from snapmock.config.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_LINE_SPACING,
    BorderStyle,
    BubbleShape,
    EdgeEffect,
    FillType,
    TailForm,
    TailStyle,
    TextFit,
    TipMarker,
    VerticalAlign,
)
from snapmock.core.command_stack import BaseCommand
from snapmock.items.callout_geometry import ShapeParams, body_path
from snapmock.items.callout_item import CalloutItem, anchor_target_at
from snapmock.tools.base_tool import BaseTool

_MIN_DRAG = 20.0
_MIN_BODY_W = 100.0
_MIN_BODY_H = 60.0
_DEFAULT_BUBBLE_W = 200.0
_DEFAULT_BUBBLE_H = 80.0
_DEFAULT_OFFSET = 80.0

SHAPE_LABELS: dict[BubbleShape, str] = {
    BubbleShape.ROUNDED_RECT: "Rounded Rectangle",
    BubbleShape.RECT: "Rectangle",
    BubbleShape.PILL: "Pill",
    BubbleShape.ELLIPSE: "Ellipse",
    BubbleShape.CLOUD: "Cloud",
    BubbleShape.STARBURST: "Starburst",
    BubbleShape.BANNER: "Banner",
    BubbleShape.TAG: "Tag",
    BubbleShape.HEXAGON: "Hexagon",
    BubbleShape.CUT_CORNER: "Cut-Corner Rectangle",
}

TEXT_FIT_LABELS: dict[TextFit, str] = {
    TextFit.FIXED: "Fixed",
    TextFit.GROW_HEIGHT: "Grow taller",
    TextFit.SHRINK_TO_TEXT: "Shrink to text",
    TextFit.SCALE_TEXT: "Scale text to fit",
}

EDGE_LABELS: dict[EdgeEffect, str] = {
    EdgeEffect.NONE: "Flat",
    EdgeEffect.BEVEL: "Bevel",
    EdgeEffect.FILLET: "Fillet",
}

TIP_MARKER_LABELS: dict[TipMarker, str] = {
    TipMarker.NONE: "None",
    TipMarker.DOT: "Dot",
    TipMarker.ARROWHEAD: "Arrowhead",
    TipMarker.CIRCLE: "Circle",
}

# ---- the style a preset or a bar control carries (4.12, 4.14) ---------------------------

ITEM_STYLE_KEYS: tuple[str, ...] = (
    "bubble_shape",
    "border_radius",
    "starburst_points",
    "starburst_depth",
    "cloud_lobes",
    "banner_notch",
    "tag_point",
    "hexagon_slant",
    "cut_corner",
    "padding_top",
    "padding_right",
    "padding_bottom",
    "padding_left",
    "text_fit",
    "vertical_align",
    "fill_type",
    "edge_effect",
    "edge_size",
    "bg_color",
    "bg_color_2",
    "gradient_angle",
    "fill_opacity",
    "border_color",
    "border_width",
    "border_style",
    "stroke_opacity",
    "header_enabled",
    "header_color",
    "text_color",
    "line_spacing",
)
"""Creation defaults that are a callout property of the same name."""

FONT_KEYS: tuple[str, ...] = ("font_family", "font_size", "bold", "italic", "underline")

TAIL_KEYS: dict[str, str] = {
    "tail_style": "style",
    "tail_form": "form",
    "tip_marker": "tip_marker",
    "tip_marker_size": "tip_marker_size",
    "line_width": "line_width",
    "bubble_count": "bubble_count",
}
"""Creation defaults that set an attribute of every tail."""


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-9
        except (TypeError, ValueError):
            return False
    return bool(a == b)


def callout_style_commands(
    items: list[CalloutItem], values: dict[str, Any], label: str = "Change callout style"
) -> BaseCommand | None:
    """One undoable command that gives *items* the style in *values* (4.12, 4.14).

    Text, size, tips, base points and anchors are kept: only style keys are applied.
    None when nothing would change.
    """
    from snapmock.commands.macro_command import MacroCommand
    from snapmock.commands.modify_property import ModifyPropertyCommand
    from snapmock.commands.move_tail_command import SetTailsCommand

    commands: list[BaseCommand] = []
    tail_entries = []
    for item in items:
        for key in ITEM_STYLE_KEYS:
            if key not in values:
                continue
            old = getattr(item, key)
            new = values[key]
            if isinstance(old, QColor):
                new = QColor(new)
            if not _same(old, new):
                commands.append(ModifyPropertyCommand(item, key, old, new))
        if any(k in values for k in FONT_KEYS):
            old_font = QFont(item.font)
            font = QFont(old_font)
            if "font_family" in values:
                font.setFamily(str(values["font_family"]))
            if "font_size" in values:
                font.setPointSize(int(values["font_size"]))
            if "bold" in values:
                font.setBold(bool(values["bold"]))
            if "italic" in values:
                font.setItalic(bool(values["italic"]))
            if "underline" in values:
                font.setUnderline(bool(values["underline"]))
            if font != old_font:
                commands.append(ModifyPropertyCommand(item, "font", old_font, font))
        align = values.get("horizontal_align")
        if isinstance(align, Qt.AlignmentFlag) and item.horizontal_alignment != align:
            commands.append(
                ModifyPropertyCommand(
                    item, "horizontal_alignment", item.horizontal_alignment, align
                )
            )
        if item.tail_count and (any(k in values for k in TAIL_KEYS) or "tail_width" in values):
            old_tails = item.tails
            new_tails = item.tails
            for tail in new_tails:
                for key, attr in TAIL_KEYS.items():
                    if key in values:
                        setattr(tail, attr, values[key])
            if "tail_width" in values:
                # The width follows the geometry: set it, read the tails, put them back.
                item.tails = new_tails
                item.tail_width = float(values["tail_width"])
                new_tails = item.tails
                item.tails = old_tails
            if [t.to_dict() for t in old_tails] != [t.to_dict() for t in new_tails]:
                tail_entries.append((item, old_tails, new_tails))
    if tail_entries:
        commands.append(SetTailsCommand(tail_entries, label))
    if not commands:
        return None
    if len(commands) == 1:
        return commands[0]
    return MacroCommand(commands, label)


def callout_style_values(item: CalloutItem) -> dict[str, Any]:
    """The creation-default form of *item*'s style, for Save current as preset… (4.14)."""
    values: dict[str, Any] = {}
    for key in ITEM_STYLE_KEYS:
        value = getattr(item, key)
        values[key] = QColor(value) if isinstance(value, QColor) else value
    font = item.font
    values.update(
        {
            "font_family": font.family(),
            "font_size": font.pointSize(),
            "bold": font.bold(),
            "italic": font.italic(),
            "underline": font.underline(),
            "horizontal_align": item.horizontal_alignment,
            "max_text_width": item.max_text_width,
        }
    )
    if item.tail_count:
        first = item.tail(0)
        values.update(
            {
                "tail_style": first.style,
                "tail_form": first.form,
                "tip_marker": first.tip_marker,
                "tip_marker_size": first.tip_marker_size,
                "line_width": first.line_width,
                "bubble_count": first.bubble_count,
                "tail_width": round(item.tail_width, 1),
            }
        )
    return values


def callout_shape_icon(shape: BubbleShape, size: int = 20) -> QIcon:
    """The shape dropdown's glyph: the body outline of *shape* (4.12)."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(2, size * 0.2, size - 4, size * 0.6)
    params = ShapeParams(border_radius=3.0, cut_corner=3.0)
    painter.setPen(QPen(QColor(90, 90, 90), 1.2))
    painter.setBrush(QBrush(QColor("#FFF6B3")))
    painter.drawPath(body_path(shape, rect, params))
    painter.end()
    return QIcon(pixmap)


def callout_preview_pixmap(values: dict[str, Any], width: int = 72, height: int = 48) -> QPixmap:
    """A small drawn callout in the style of *values*, the preset gallery's tile (4.14)."""
    item = CalloutItem(
        text="Aa",
        rect=QRectF(4, 4, width - 8, height * 0.62),
        tail_tip=QPointF(width * 0.22, height - 3),
    )
    tool = CalloutTool()
    tool.creation_defaults.update(values)
    tool._apply_creation_defaults(item)  # noqa: SLF001
    item.text_fit = TextFit.FIXED
    font = QFont(item.font)
    font.setPointSizeF(7.0)
    item.font = font
    item.header_document.setDefaultFont(QFont(font))
    item.padding_top = item.padding_bottom = 2.0
    item.padding_left = item.padding_right = 3.0
    item.tail_width = 8.0
    pixmap = QPixmap(width, height)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setClipRect(QRectF(0, 0, width, height))
    item.paint(painter, None)
    painter.end()
    return pixmap


class CalloutTool(BaseTool):
    """Press on the point to annotate, drag to place the body, or click for a default."""

    # Tool Options Bar shared controls (General UI PRD 5.3, Callout PRD 4.12)
    options_controls = (
        "font_family",
        "font_size",
        "text_style",
        "text_color",
        "bg_color",
        "border_color",
        "border_width",
        "border_style",
    )

    def __init__(self) -> None:
        super().__init__()
        self._drag_start: QPointF | None = None
        self._is_dragging: bool = False
        self._preview_line: QGraphicsLineItem | None = None
        self._preview_dot: QGraphicsEllipseItem | None = None
        self._target_highlight: QGraphicsRectItem | None = None
        self._anchor_target: Any = None
        params = ShapeParams()
        self._creation_defaults = {
            "font_family": DEFAULT_FONT_FAMILY,
            "font_size": DEFAULT_FONT_SIZE,
            "bold": False,
            "italic": False,
            "underline": False,
            "text_color": QColor(Qt.GlobalColor.black),
            "bg_color": QColor("#FFFFCC"),
            "border_color": QColor("#333333"),
            "border_width": 2.0,
            "border_style": BorderStyle.SOLID,
            "fill_opacity": 1.0,
            "stroke_opacity": 1.0,
            "line_spacing": DEFAULT_LINE_SPACING,
            "bubble_shape": BubbleShape.ROUNDED_RECT,
            "border_radius": params.border_radius,
            "starburst_points": params.starburst_points,
            "starburst_depth": params.starburst_depth,
            "cloud_lobes": params.cloud_lobes,
            "banner_notch": params.banner_notch,
            "tag_point": params.tag_point,
            "hexagon_slant": params.hexagon_slant,
            "cut_corner": params.cut_corner,
            "padding_top": 10.0,
            "padding_right": 12.0,
            "padding_bottom": 10.0,
            "padding_left": 12.0,
            "text_fit": TextFit.GROW_HEIGHT,
            "max_text_width": 300.0,
            "vertical_align": VerticalAlign.TOP,
            "horizontal_align": Qt.AlignmentFlag.AlignLeft,
            "fill_type": FillType.SOLID,
            "edge_effect": EdgeEffect.NONE,
            "edge_size": 6.0,
            "bg_color_2": QColor("#FFE680"),
            "gradient_angle": 90.0,
            "header_enabled": False,
            "header_color": QColor("#333333"),
            "tail_style": TailStyle.STRAIGHT,
            "tail_form": TailForm.WEDGE,
            "tail_width": 20.0,
            "tip_marker": TipMarker.NONE,
            "tip_marker_size": 8.0,
            "line_width": 2.0,
            "bubble_count": 4,
            "attach_tips": True,
        }

    @property
    def tool_id(self) -> str:
        return "callout"

    @property
    def display_name(self) -> str:
        return "Callout"

    @property
    def cursor(self) -> Qt.CursorShape:
        return Qt.CursorShape.CrossCursor

    @property
    def status_hint(self) -> str:
        if self._drag_start is not None:
            attached = "Attached to an object. " if self._anchor_target is not None else ""
            return (
                f"{attached}Drag to place the body. Shift: 15° steps. "
                "Release to create. Esc: cancel."
            )
        return (
            "Press on the point to annotate, then drag to place the callout. "
            "Click for a default callout."
        )

    @property
    def is_active_operation(self) -> bool:
        return self._drag_start is not None

    # ------------------------------------------------------------ the bar (4.12)

    def build_options_widgets(self, toolbar: QToolBar) -> None:
        """Body Shape, Tail Style, Tail Form, Tail Width, Tip Marker, Attach tips to
        objects, Text Fit (4.12); the rest is shared."""
        d = self._creation_defaults
        toolbar.addWidget(QLabel(" Shape:"))
        self._opt_shape = QComboBox()
        self._opt_shape.setAccessibleName("Bubble shape")
        self._opt_shape.setToolTip("Body shape")
        self._opt_shape.setMaximumWidth(170)
        self._opt_shape.setMaximumHeight(26)
        for shape, label in SHAPE_LABELS.items():
            self._opt_shape.addItem(callout_shape_icon(shape), label, shape)
        self._opt_shape.setCurrentIndex(
            max(0, self._opt_shape.findData(d.get("bubble_shape", BubbleShape.ROUNDED_RECT)))
        )
        self._opt_shape.currentIndexChanged.connect(self._on_opt_shape)
        toolbar.addWidget(self._opt_shape)

        toolbar.addWidget(QLabel(" Tail:"))
        self._tail_style_buttons: dict[TailStyle, QToolButton] = {}
        for style in TailStyle:
            btn = self._toggle(style.value.title(), f"{style.value.title()} tail")
            btn.setChecked(style == d.get("tail_style", TailStyle.STRAIGHT))
            btn.clicked.connect(lambda _checked=False, s=style: self._on_opt_tail_style(s))
            toolbar.addWidget(btn)
            self._tail_style_buttons[style] = btn

        toolbar.addWidget(QLabel(" Form:"))
        self._tail_form_buttons: dict[TailForm, QToolButton] = {}
        for form in TailForm:
            btn = self._toggle(form.value.title(), f"{form.value.title()} tail form")
            btn.setChecked(form == d.get("tail_form", TailForm.WEDGE))
            btn.clicked.connect(lambda _checked=False, f=form: self._on_opt_tail_form(f))
            toolbar.addWidget(btn)
            self._tail_form_buttons[form] = btn

        toolbar.addWidget(QLabel(" Tail W:"))
        self._opt_tail_w = QDoubleSpinBox()
        self._opt_tail_w.setAccessibleName("Tail width")
        self._opt_tail_w.setToolTip("Tail width")
        self._opt_tail_w.setRange(4.0, 100.0)
        self._opt_tail_w.setDecimals(0)
        self._opt_tail_w.setSuffix(" px")
        self._opt_tail_w.setValue(float(d.get("tail_width", 20.0)))
        self._opt_tail_w.setMaximumWidth(80)
        self._opt_tail_w.setMaximumHeight(26)
        self._opt_tail_w.valueChanged.connect(self._on_opt_tail_width)
        toolbar.addWidget(self._opt_tail_w)

        toolbar.addWidget(QLabel(" Marker:"))
        self._opt_marker = QComboBox()
        self._opt_marker.setAccessibleName("Tip marker")
        self._opt_marker.setToolTip("Tip marker")
        self._opt_marker.setMaximumHeight(26)
        for marker, label in TIP_MARKER_LABELS.items():
            self._opt_marker.addItem(label, marker)
        self._opt_marker.setCurrentIndex(
            max(0, self._opt_marker.findData(d.get("tip_marker", TipMarker.NONE)))
        )
        self._opt_marker.currentIndexChanged.connect(
            lambda i: self._option_written("tip_marker", self._opt_marker.itemData(i))
        )
        toolbar.addWidget(self._opt_marker)

        self._opt_attach = self._toggle("Attach", "Attach tips to objects", exclusive=False)
        self._opt_attach.setAccessibleName("Attach tips to objects")
        self._opt_attach.setChecked(bool(d.get("attach_tips", True)))
        self._opt_attach.toggled.connect(
            lambda checked: self._option_written("attach_tips", bool(checked))
        )
        toolbar.addWidget(self._opt_attach)

        toolbar.addWidget(QLabel(" Fit:"))
        self._opt_fit = QComboBox()
        self._opt_fit.setAccessibleName("Text fit")
        self._opt_fit.setToolTip("How text and body fit each other")
        self._opt_fit.setMaximumHeight(26)
        for fit, label in TEXT_FIT_LABELS.items():
            self._opt_fit.addItem(label, fit)
        self._opt_fit.setCurrentIndex(
            max(0, self._opt_fit.findData(d.get("text_fit", TextFit.GROW_HEIGHT)))
        )
        self._opt_fit.currentIndexChanged.connect(
            lambda i: self._option_written("text_fit", self._opt_fit.itemData(i))
        )
        toolbar.addWidget(self._opt_fit)

        toolbar.addWidget(QLabel(" Edge:"))
        self._opt_edge = QComboBox()
        self._opt_edge.setAccessibleName("3D edge")
        self._opt_edge.setToolTip("3D edge: flat, a bevel (angled), or a fillet (rounded)")
        self._opt_edge.setMaximumHeight(26)
        for edge, label in EDGE_LABELS.items():
            self._opt_edge.addItem(label, edge)
        self._opt_edge.setCurrentIndex(
            max(0, self._opt_edge.findData(d.get("edge_effect", EdgeEffect.NONE)))
        )
        self._opt_edge.currentIndexChanged.connect(
            lambda i: self._option_written("edge_effect", self._opt_edge.itemData(i))
        )
        toolbar.addWidget(self._opt_edge)

    @staticmethod
    def _toggle(text: str, tip: str, *, exclusive: bool = True) -> QToolButton:
        btn = QToolButton()
        btn.setText(text)
        btn.setCheckable(True)
        btn.setAutoExclusive(exclusive)
        btn.setToolTip(tip)
        btn.setAccessibleName(text)
        btn.setMaximumHeight(26)
        return btn

    def _on_opt_shape(self, index: int) -> None:
        shape = self._opt_shape.itemData(index)
        if isinstance(shape, BubbleShape):
            self._option_written("bubble_shape", shape)

    def _on_opt_tail_style(self, style: TailStyle) -> None:
        self._option_written("tail_style", style)

    def _on_opt_tail_form(self, form: TailForm) -> None:
        self._option_written("tail_form", form)

    def _on_opt_tail_width(self, value: float) -> None:
        self._option_written("tail_width", float(value))

    def _option_written(self, key: str, value: Any) -> None:
        """One of this tool's own controls changed: the default, the selection, the panel."""
        self._creation_defaults[key] = value
        self.apply_option_to_selection(key, value)
        manager = self._tool_manager_of_view()
        if manager is not None:
            manager.tool_defaults_changed.emit(self.tool_id)

    def on_option_changed(self, key: str, value: Any) -> None:
        """Keep this tool's own controls showing *value* when a preset or theme sets it."""
        try:
            combo = {
                "bubble_shape": getattr(self, "_opt_shape", None),
                "tip_marker": getattr(self, "_opt_marker", None),
                "text_fit": getattr(self, "_opt_fit", None),
                "edge_effect": getattr(self, "_opt_edge", None),
            }.get(key)
            if isinstance(combo, QComboBox):
                index = combo.findData(value)
                if index >= 0 and index != combo.currentIndex():
                    combo.blockSignals(True)
                    combo.setCurrentIndex(index)
                    combo.blockSignals(False)
            elif key == "tail_width" and hasattr(self, "_opt_tail_w"):
                self._opt_tail_w.blockSignals(True)
                self._opt_tail_w.setValue(float(value))
                self._opt_tail_w.blockSignals(False)
            elif key == "attach_tips" and hasattr(self, "_opt_attach"):
                self._opt_attach.blockSignals(True)
                self._opt_attach.setChecked(bool(value))
                self._opt_attach.blockSignals(False)
            elif key == "tail_style" and hasattr(self, "_tail_style_buttons"):
                button = self._tail_style_buttons.get(value)
                if button is not None:
                    button.setChecked(True)
            elif key == "tail_form" and hasattr(self, "_tail_form_buttons"):
                button = self._tail_form_buttons.get(value)
                if button is not None:
                    button.setChecked(True)
        except RuntimeError:  # the bar was rebuilt and the widget is gone
            pass

    def _tool_manager_of_view(self) -> Any:
        view: Any = self._view
        if view is None and self._scene is not None and self._scene.views():
            view = self._scene.views()[0]
        window: Any = view.window() if view is not None else None
        return getattr(window, "tool_manager", None)

    # ------------------------------------------------------------ the selection (4.12, 4.14)

    def selected_callouts(self) -> list[CalloutItem]:
        """The selected callouts that are not locked."""
        if self._selection_manager is None:
            return []
        out: list[CalloutItem] = []
        for item in self._selection_manager.items:
            if not isinstance(item, CalloutItem):
                continue
            scene = item.scene()
            if scene is not None and hasattr(scene, "is_locked") and scene.is_locked(item):
                continue
            out.append(item)
        return out

    def apply_option_to_selection(self, key: str, value: Any) -> bool:
        """A bar control changed with callouts selected: one undo step over them (4.12)."""
        return self.apply_style_to_selection({key: value}, "Change callout style")

    def apply_style_to_selection(self, values: dict[str, Any], label: str) -> bool:
        """Give the selected callouts *values* as one undo step; True when any changed."""
        items = self.selected_callouts()
        if not items:
            return False
        command = callout_style_commands(items, values, label)
        if command is None:
            return False
        scene = items[0].scene()
        stack = getattr(scene, "command_stack", None)
        if stack is None:
            command.redo()
        else:
            stack.push(command)
        return True

    # ------------------------------------------------------------ creation (4.3)

    def mouse_press(self, event: QMouseEvent) -> bool:
        if self._scene is None or event.button() != Qt.MouseButton.LeftButton:
            return False
        view = self._view
        if view is None:
            return False

        scene_pos = view.mapToScene(event.pos())
        self._drag_start = scene_pos
        self._is_dragging = False
        self._anchor_target = None
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if self._creation_defaults.get("attach_tips", True) and not alt:
            self._anchor_target = anchor_target_at(self._scene, scene_pos, None)
        if self._anchor_target is not None:
            highlight = QGraphicsRectItem(self._anchor_target.sceneBoundingRect())
            pen = QPen(QColor("#0078d7"), 2, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            highlight.setPen(pen)
            highlight.setBrush(QBrush(QColor(0, 120, 215, 30)))
            highlight.setZValue(1e9)
            self._scene.addItem(highlight)
            self._target_highlight = highlight

        dot = QGraphicsEllipseItem(-4, -4, 8, 8)
        dot.setPen(QPen(QColor("#FF0000"), 1))
        dot.setBrush(QBrush(QColor("#FF0000")))
        dot.setPos(scene_pos)
        dot.setZValue(1e9)
        self._scene.addItem(dot)
        self._preview_dot = dot
        return True

    def mouse_move(self, event: QMouseEvent) -> bool:
        if self._drag_start is None or self._scene is None:
            return False
        view = self._view
        if view is None:
            return False

        current = view.mapToScene(event.pos())
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            current = self._constrain_angle(self._drag_start, current)

        dx = abs(current.x() - self._drag_start.x())
        dy = abs(current.y() - self._drag_start.y())
        if not self._is_dragging and (dx > _MIN_DRAG or dy > _MIN_DRAG):
            self._is_dragging = True

        if self._is_dragging:
            if self._preview_line is None:
                line = QGraphicsLineItem()
                pen = QPen(QColor("#0078d7"), 1, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                line.setPen(pen)
                self._scene.addItem(line)
                self._preview_line = line
            self._preview_line.setLine(QLineF(self._drag_start, current))
        return True

    def mouse_release(self, event: QMouseEvent) -> bool:
        if self._drag_start is None or self._scene is None:
            return False
        view = self._view
        if view is None:
            self._cleanup()
            return False

        scene_pos = view.mapToScene(event.pos())
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            scene_pos = self._constrain_angle(self._drag_start, scene_pos)
        target = self._anchor_target
        self._cleanup_preview()

        tip = self._drag_start
        dx = scene_pos.x() - tip.x()
        dy = scene_pos.y() - tip.y()
        dragged = self._is_dragging and (abs(dx) >= _MIN_DRAG or abs(dy) >= _MIN_DRAG)
        if dragged:
            # The body grows from the cursor, on the side away from the tip.
            bw = max(_MIN_BODY_W, _DEFAULT_BUBBLE_W, abs(dx) * 0.8)
            bh = max(_MIN_BODY_H, abs(dy) * 0.5)
            x = scene_pos.x() if dx >= 0 else scene_pos.x() - bw
            y = scene_pos.y() if dy >= 0 else scene_pos.y() - bh
            rect = QRectF(x, y, bw, bh)
        else:
            rect = self.default_body_rect(tip)
        item = CalloutItem(text="", rect=rect, tail_tip=tip)
        self._apply_creation_defaults(item)
        if dragged:
            # A drag-created callout's text may run as wide as it was drawn (4.7.3).
            item.max_text_width = max(20.0, item.text_area_rect().width())
        if target is not None and item.tail_count:
            tails = item.tails
            tails[0].anchor_id = target.item_id
            tails[0].anchor_point = target.mapFromScene(tip)
            item.tails = tails

        layer = self._scene.layer_manager.active_layer
        if layer is not None:
            cmd = AddItemCommand(self._scene, item, layer.layer_id)
            self._scene.command_stack.push(cmd)
            self._enter_text_editing(item)

        self._drag_start = None
        self._is_dragging = False
        self._anchor_target = None
        return True

    def default_body_rect(self, tip: QPointF) -> QRectF:
        """The single-click body (4.3): 80 px above-right of *tip*, else above-left,
        below-right, below-left, the first wholly inside the canvas; else above-right."""
        w, h, off = _DEFAULT_BUBBLE_W, _DEFAULT_BUBBLE_H, _DEFAULT_OFFSET
        candidates = [
            QRectF(tip.x() + off * 0.3, tip.y() - off - h, w, h),  # above-right
            QRectF(tip.x() - off * 0.3 - w, tip.y() - off - h, w, h),  # above-left
            QRectF(tip.x() + off * 0.3, tip.y() + off, w, h),  # below-right
            QRectF(tip.x() - off * 0.3 - w, tip.y() + off, w, h),  # below-left
        ]
        canvas = self._scene.canvas_rect if self._scene is not None else None
        if canvas is not None and not canvas.isEmpty():
            for rect in candidates:
                if canvas.contains(rect):
                    return rect
        return candidates[0]

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._drag_start is not None:
            self._cleanup()
            return True
        return False

    def cancel(self) -> None:
        self._cleanup()

    def deactivate(self) -> None:
        self._cleanup()
        super().deactivate()

    def _cleanup_preview(self) -> None:
        if self._scene is None:
            return
        for attr in ("_preview_line", "_preview_dot", "_target_highlight"):
            preview = getattr(self, attr)
            if preview is not None:
                self._scene.removeItem(preview)
                setattr(self, attr, None)

    def _cleanup(self) -> None:
        self._cleanup_preview()
        self._drag_start = None
        self._is_dragging = False
        self._anchor_target = None

    def _apply_creation_defaults(self, item: CalloutItem) -> None:
        """Apply user-configured creation defaults to a newly constructed item."""
        d = self._creation_defaults
        font = QFont(d.get("font_family", DEFAULT_FONT_FAMILY))
        font.setPointSize(int(d.get("font_size", DEFAULT_FONT_SIZE)))
        font.setBold(bool(d.get("bold", False)))
        font.setItalic(bool(d.get("italic", False)))
        font.setUnderline(bool(d.get("underline", False)))
        item.font = font
        item.header_document.setDefaultFont(QFont(font))
        for key in ITEM_STYLE_KEYS:
            if key not in d:
                continue
            value = d[key]
            setattr(item, key, QColor(value) if isinstance(value, QColor) else value)
        if "padding" in d and "padding_top" not in d:  # an unmigrated 1.10 value
            item.padding = float(d["padding"])
        item.max_text_width = float(d.get("max_text_width", 300.0))
        ha = d.get("horizontal_align", Qt.AlignmentFlag.AlignLeft)
        if isinstance(ha, Qt.AlignmentFlag):
            item.set_alignment(ha)
        tails = item.tails
        for tail in tails:
            for key, attr in TAIL_KEYS.items():
                if key in d:
                    setattr(tail, attr, d[key])
        item.tails = tails
        item.tail_width = float(d.get("tail_width", 20.0))

    def _enter_text_editing(self, item: CalloutItem) -> None:
        """Switch to text tool and start editing the newly created callout."""
        if self._scene is None:
            return
        views = self._scene.views()
        if not views:
            return
        view = views[0]
        main_window = view.window()
        if main_window is not None and hasattr(main_window, "tool_manager"):
            tm = main_window.tool_manager
            if self._selection_manager is not None:
                self._selection_manager.select_items([item])
            tm.activate("text")

    @staticmethod
    def _constrain_angle(origin: QPointF, target: QPointF) -> QPointF:
        """Constrain angle to 15-degree increments."""
        dx = target.x() - origin.x()
        dy = target.y() - origin.y()
        dist = math.hypot(dx, dy)
        if dist < 1:
            return target
        angle = math.atan2(dy, dx)
        step = math.radians(15)
        angle = round(angle / step) * step
        return QPointF(
            origin.x() + dist * math.cos(angle),
            origin.y() + dist * math.sin(angle),
        )

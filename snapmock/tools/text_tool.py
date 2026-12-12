"""TextTool — click to place or drag to define a text box, click existing text to edit."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, cast

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QPen,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTransform,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsItem,
    QGraphicsProxyWidget,
    QGraphicsRectItem,
    QTextEdit,
    QToolBar,
    QToolButton,
)

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.modify_property import ModifyPropertyCommand
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.commands.text_edit_command import TextEditCommand
from snapmock.config.constants import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_LINE_SPACING,
    DEFAULT_TEXT_BG_COLOR,
    DEFAULT_TEXT_BORDER_COLOR,
    DEFAULT_TEXT_BORDER_RADIUS,
    DEFAULT_TEXT_BORDER_WIDTH,
    DEFAULT_TEXT_PADDING,
    DEFAULT_TEXT_WIDTH,
    MIN_DRAG_TEXT_BOX,
    BorderStyle,
    VerticalAlign,
)
from snapmock.core.rich_text_mixin import TextFrame
from snapmock.core.theme_manager import current_theme
from snapmock.items.callout_item import CalloutItem
from snapmock.items.text_item import TextItem
from snapmock.tools.base_tool import BaseTool
from snapmock.ui.cursors import text_hover_cursor
from snapmock.ui.find_replace_bar import FindReplaceBar

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene
    from snapmock.core.selection_manager import SelectionManager

# Items that support inline text editing
_TextLike = TextItem | CalloutItem


class _RichTextEditor(QTextEdit):
    """QTextEdit subclass that intercepts formatting shortcuts during editing."""

    editing_finished = pyqtSignal()
    find_requested = pyqtSignal()
    replace_requested = pyqtSignal()

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return

        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_Escape:
            self.editing_finished.emit()
            return

        if ctrl and not shift:
            if key == Qt.Key.Key_B:
                self._toggle_bold()
                return
            if key == Qt.Key.Key_I:
                self._toggle_italic()
                return
            if key == Qt.Key.Key_U:
                self._toggle_underline()
                return
            if key == Qt.Key.Key_L:
                self._set_alignment(Qt.AlignmentFlag.AlignLeft)
                return
            if key == Qt.Key.Key_E:
                self._set_alignment(Qt.AlignmentFlag.AlignCenter)
                return
            if key == Qt.Key.Key_R:
                self._set_alignment(Qt.AlignmentFlag.AlignRight)
                return
            if key == Qt.Key.Key_J:
                self._set_alignment(Qt.AlignmentFlag.AlignJustify)
                return
            if key == Qt.Key.Key_V:
                # Plain-text paste (strip formatting)
                self._paste_plain()
                return
            if key == Qt.Key.Key_F:
                self.find_requested.emit()
                return
            if key == Qt.Key.Key_H:
                self.replace_requested.emit()
                return

        if ctrl and shift:
            if key == Qt.Key.Key_X:
                self._toggle_strikethrough()
                return
            if key == Qt.Key.Key_Period:
                self._change_font_size(1)
                return
            if key == Qt.Key.Key_Comma:
                self._change_font_size(-1)
                return
            if key == Qt.Key.Key_Equal:
                self._toggle_superscript()
                return
            if key == Qt.Key.Key_V:
                # Rich-text paste (preserve formatting)
                self._paste_rich()
                return

        if ctrl and not shift and key == Qt.Key.Key_Equal:
            self._toggle_subscript()
            return

        if key == Qt.Key.Key_Tab:
            self.textCursor().insertText("    ")
            return

        # Shift+Enter → soft line break
        if shift and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.textCursor().insertText("\n")
            return

        super().keyPressEvent(event)

    def _toggle_bold(self) -> None:
        fmt = QTextCharFormat()
        cur = self.textCursor().charFormat()
        is_bold = cur.fontWeight() >= QFont.Weight.Bold
        fmt.setFontWeight(QFont.Weight.Normal if is_bold else QFont.Weight.Bold)
        self.textCursor().mergeCharFormat(fmt)

    def _toggle_italic(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontItalic(not self.textCursor().charFormat().fontItalic())
        self.textCursor().mergeCharFormat(fmt)

    def _toggle_underline(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontUnderline(not self.textCursor().charFormat().fontUnderline())
        self.textCursor().mergeCharFormat(fmt)

    def _toggle_strikethrough(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontStrikeOut(not self.textCursor().charFormat().fontStrikeOut())
        self.textCursor().mergeCharFormat(fmt)

    def _set_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        self.setAlignment(alignment)

    def _change_font_size(self, delta: int) -> None:
        fmt = QTextCharFormat()
        cur_size = self.textCursor().charFormat().font().pointSize()
        new_size = max(1, cur_size + delta)
        fmt.setFontPointSize(float(new_size))
        self.textCursor().mergeCharFormat(fmt)

    def _toggle_superscript(self) -> None:
        fmt = QTextCharFormat()
        cur = self.textCursor().charFormat()
        if cur.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript:
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal)
        else:
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
        self.textCursor().mergeCharFormat(fmt)

    def _toggle_subscript(self) -> None:
        fmt = QTextCharFormat()
        cur = self.textCursor().charFormat()
        if cur.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSubScript:
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal)
        else:
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSubScript)
        self.textCursor().mergeCharFormat(fmt)

    def _paste_plain(self) -> None:
        """Paste clipboard content as plain text, using current cursor format."""
        from PyQt6.QtWidgets import QApplication as QApp

        clipboard = QApp.clipboard()
        if clipboard is None:
            return
        text = clipboard.text()
        if text:
            self.textCursor().insertText(text)

    def _paste_rich(self) -> None:
        """Paste clipboard content preserving rich-text formatting."""
        from PyQt6.QtWidgets import QApplication as QApp

        clipboard = QApp.clipboard()
        if clipboard is None:
            return
        mime = clipboard.mimeData()
        if mime is None:
            return
        if mime.hasHtml():
            html = mime.html()
            # Sanitize: strip scripts and iframes
            import re

            html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
            html = re.sub(r"<iframe[^>]*>.*?</iframe>", "", html, flags=re.DOTALL | re.IGNORECASE)
            self.textCursor().insertHtml(html)
        elif mime.hasText():
            self.textCursor().insertText(mime.text())


class _InPlaceEditor(_RichTextEditor):
    """The in-canvas editor (Text PRD 2.4). It handles the keys, the mouse and the cursor,
    and paints only the cursor and the selection: the item itself goes on drawing its
    text, so what is typed looks exactly as it will once typing ends."""

    def __init__(self) -> None:
        super().__init__()
        self._caret_on = True
        self._blink = QTimer(self)
        flash = QApplication.cursorFlashTime()
        self._blink.setInterval(max(250, flash // 2) if flash > 0 else 500)
        self._blink.timeout.connect(self._toggle_caret)
        self._blink.start()
        self.cursorPositionChanged.connect(self._restart_caret)
        self.selectionChanged.connect(self._repaint)

    def stop_blinking(self) -> None:
        self._blink.stop()

    def _toggle_caret(self) -> None:
        self._caret_on = not self._caret_on
        self._repaint()

    def _restart_caret(self) -> None:
        self._caret_on = True
        self._blink.start()
        self._repaint()

    def _repaint(self) -> None:
        vp = self.viewport()
        if vp is not None:
            vp.update()

    def paintEvent(self, event: object) -> None:  # noqa: N802
        vp = self.viewport()
        doc = self.document()
        if vp is None or doc is None:
            return
        painter = QPainter(vp)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cursor = self.textCursor()
        if cursor.hasSelection():
            highlight = QColor(current_theme().accent)
            highlight.setAlpha(90)
            for rect in _selection_rects(doc, cursor.selectionStart(), cursor.selectionEnd()):
                painter.fillRect(rect, highlight)
        elif self._caret_on and self.cursorWidth() > 0:
            r = self.cursorRect(cursor)
            fg = cursor.charFormat().foreground()
            color = QColor(fg.color()) if fg.style() != Qt.BrushStyle.NoBrush else QColor("black")
            painter.fillRect(QRectF(r.x(), r.y(), self.cursorWidth(), r.height()), color)
        painter.end()


def _selection_rects(doc: QTextDocument, start: int, end: int) -> list[QRectF]:
    """The line-by-line rectangles of the selection from *start* to *end*."""
    rects: list[QRectF] = []
    layout = doc.documentLayout()
    if layout is None:
        return rects
    block = doc.findBlock(start)
    while block.isValid() and block.position() <= end:
        text_layout = block.layout()
        if text_layout is None:
            block = block.next()
            continue
        origin = layout.blockBoundingRect(block).topLeft()
        bpos = block.position()
        for i in range(text_layout.lineCount()):
            line = text_layout.lineAt(i)
            ls = bpos + line.textStart()
            le = ls + line.textLength()
            s = max(start, ls)
            e = min(end, le)
            if s > e or (s == e and end <= le):
                continue
            x1 = _cursor_x(line, s - bpos)
            x2 = _cursor_x(line, e - bpos)
            if end > le:  # the selection runs on past this line's end
                x2 = max(x2, line.naturalTextWidth() + line.x()) + 4
            left, right = min(x1, x2), max(x1, x2)
            rects.append(
                QRectF(origin.x() + left, origin.y() + line.y(), right - left, line.height())
            )
        block = block.next()
    return rects


def _cursor_x(line: object, pos: int) -> float:
    value = line.cursorToX(pos)  # type: ignore[attr-defined]
    if isinstance(value, tuple):
        return float(value[0])
    return float(value)


class TextTool(BaseTool):
    """Click to place text, drag to define a text box, or click existing text to edit."""

    # Tool Options Bar (General UI PRD 5.3, Text PRD 3.5): shared controls, with the
    # tool's own alignment buttons ("tool") between the text colour and the box controls.
    options_controls = (
        "font_family",
        "font_size",
        "text_style",
        "text_color",
        "tool",
        "bg_color",
        "border_color",
        "border_width",
        "border_style",
    )

    def __init__(self) -> None:
        super().__init__()
        self._editing_item: _TextLike | None = None
        self._editor: _InPlaceEditor | None = None
        self._proxy: QGraphicsProxyWidget | None = None
        self._outline: QGraphicsRectItem | None = None
        self._editing_part: str = "body"
        self._find_bar: FindReplaceBar | None = None
        self._old_html: str = ""
        # Drag-to-create state
        self._drag_start: QPointF | None = None
        self._drag_preview: QGraphicsRectItem | None = None
        self._is_dragging: bool = False
        # Creation defaults (pre-configurable via PropertyPanel)
        self._creation_defaults = {
            "font_family": DEFAULT_FONT_FAMILY,
            "font_size": DEFAULT_FONT_SIZE,
            "bold": False,
            "italic": False,
            "underline": False,
            "text_color": QColor(Qt.GlobalColor.black),
            "bg_color": QColor(DEFAULT_TEXT_BG_COLOR),
            "border_color": QColor(DEFAULT_TEXT_BORDER_COLOR),
            "border_width": DEFAULT_TEXT_BORDER_WIDTH,
            "border_style": BorderStyle.SOLID,
            "fill_opacity": 1.0,
            "stroke_opacity": 1.0,
            "line_spacing": DEFAULT_LINE_SPACING,
            "border_radius": DEFAULT_TEXT_BORDER_RADIUS,
            "padding": DEFAULT_TEXT_PADDING,
            "vertical_align": VerticalAlign.TOP,
            "horizontal_align": Qt.AlignmentFlag.AlignLeft,
            "auto_size": True,
        }

    @property
    def tool_id(self) -> str:
        return "text"

    @property
    def display_name(self) -> str:
        return "Text"

    @property
    def cursor(self) -> Qt.CursorShape:
        return Qt.CursorShape.IBeamCursor

    @property
    def status_hint(self) -> str:
        if self._editing_item is not None:
            return (
                "Type to edit | Ctrl+B/I/U: format | Escape to finish | Click elsewhere to finish"
            )
        return "Click to place text | Drag to define text box | Click existing text to edit"

    @property
    def active_editor(self) -> _InPlaceEditor | None:
        """The active editor widget, if currently editing. Used by PropertyPanel."""
        return self._editor

    @property
    def editing_item(self) -> _TextLike | None:
        """The item currently being edited, if any."""
        return self._editing_item

    @property
    def is_active_operation(self) -> bool:
        """True when dragging or editing."""
        return self._is_dragging or self._editing_item is not None

    def build_options_widgets(self, toolbar: QToolBar) -> None:
        """Text Alignment (Text PRD 3.5); the font, style, colour and box controls are shared."""
        self._opt_align_buttons: dict[Qt.AlignmentFlag, QToolButton] = {}
        for align, label, tip in (
            (Qt.AlignmentFlag.AlignLeft, "L", "Align Left (Ctrl+L)"),
            (Qt.AlignmentFlag.AlignCenter, "C", "Align Center (Ctrl+E)"),
            (Qt.AlignmentFlag.AlignRight, "R", "Align Right (Ctrl+R)"),
            (Qt.AlignmentFlag.AlignJustify, "J", "Justify (Ctrl+J)"),
        ):
            btn = QToolButton()
            btn.setText(label)
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setToolTip(tip)
            btn.setFixedSize(26, 26)
            btn.clicked.connect(lambda checked, a=align: self._on_opt_align(a))
            toolbar.addWidget(btn)
            self._opt_align_buttons[align] = btn
        current = self._creation_defaults.get("horizontal_align", Qt.AlignmentFlag.AlignLeft)
        if isinstance(current, Qt.AlignmentFlag) and current in self._opt_align_buttons:
            self._opt_align_buttons[current].setChecked(True)

    def on_option_changed(self, key: str, value: object) -> None:
        """A shared control changed: while editing, apply it to the selection too (PRD 3.5)."""
        if self._editor is None:
            return
        fmt = QTextCharFormat()
        if key == "font_family":
            fmt.setFontFamilies([str(value)])
        elif key == "font_size":
            fmt.setFontPointSize(float(value))  # type: ignore[arg-type]
        elif key == "bold":
            fmt.setFontWeight(QFont.Weight.Bold if value else QFont.Weight.Normal)
        elif key == "italic":
            fmt.setFontItalic(bool(value))
        elif key == "underline":
            fmt.setFontUnderline(bool(value))
        elif key == "text_color" and isinstance(value, QColor):
            fmt.setForeground(value)
        else:
            return
        self._editor.textCursor().mergeCharFormat(fmt)

    def _on_opt_align(self, alignment: Qt.AlignmentFlag) -> None:
        if self._editor is not None:
            self._editor.setAlignment(alignment)
        else:
            self._creation_defaults["horizontal_align"] = alignment

    def activate(self, scene: SnapScene, selection_manager: SelectionManager) -> None:
        super().activate(scene, selection_manager)
        # If activated with a text item already selected (e.g. double-click from select tool),
        # start editing it immediately.
        if self._selection_manager is not None:
            for item in self._selection_manager.items:
                if isinstance(item, (TextItem, CalloutItem)):
                    self._start_editing(item)
                    break

    def deactivate(self) -> None:
        self._cleanup_drag()
        self._finish_editing()
        view = self._view
        if view is not None:
            view.set_hover_cursor(None)
        super().deactivate()

    def cancel(self) -> None:
        self._cleanup_drag()
        self._finish_editing()

    def mouse_press(self, event: QMouseEvent) -> bool:
        if self._scene is None or event.button() != Qt.MouseButton.LeftButton:
            return False

        view = self._view
        if view is None:
            return False

        scene_pos = view.mapToScene(event.pos())

        # Check if clicking on an existing text-like item
        clicked_item = self._text_item_at(scene_pos)

        if clicked_item is not None and clicked_item is self._editing_item:
            return self._press_in_editing_item(clicked_item, scene_pos)

        # Finish any current editing first
        self._finish_editing()

        if clicked_item is not None:
            # Edit existing text item, at the part under the click
            self.start_editing_at(clicked_item, scene_pos)
        elif self._locked_text_item_at(scene_pos) is not None:
            # A locked text item is not edited, and no new box is started over it
            return True
        else:
            # Start potential drag-to-create
            self._drag_start = scene_pos
            self._is_dragging = False
            # Create a dashed-blue preview rectangle
            preview = QGraphicsRectItem()
            pen = QPen(QColor("#0078d7"), 1, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            preview.setPen(pen)
            preview.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            preview.setRect(QRectF(scene_pos, scene_pos))
            self._scene.addItem(preview)
            self._drag_preview = preview
        return True

    def _press_in_editing_item(self, item: _TextLike, scene_pos: QPointF) -> bool:
        """A press on the item being typed in. Inside the text being typed the editor takes
        it; on a callout's other text, typing moves there (Text & Callout PRD 4.11.2)."""
        proxy = self._proxy
        in_editor = proxy is not None and proxy.contains(proxy.mapFromScene(scene_pos))
        if isinstance(item, CalloutItem):
            local = item.mapFromScene(scene_pos)
            band = item.header_band_rect()
            in_header = band is not None and band.contains(local)
            in_body = not in_header and item.text_area_rect().contains(local)
            if in_header and self._editing_part != "header":
                self.start_editing_at(item, scene_pos)
                return True
            if in_body and self._editing_part != "body":
                self.start_editing_at(item, scene_pos)
                return True
            if not (in_header or in_body):
                return True
        if in_editor:
            return False
        self._place_cursor(scene_pos)
        return True

    def mouse_move(self, event: QMouseEvent) -> bool:
        view = self._view
        if view is None or self._scene is None:
            return False
        if self._drag_start is None or self._drag_preview is None:
            if self._editing_item is None:
                self._update_hover_cursor(view.mapToScene(event.pos()))
            return False

        current = view.mapToScene(event.pos())
        rect = QRectF(self._drag_start, current).normalized()
        self._drag_preview.setRect(rect)

        # Set _is_dragging once past threshold
        if not self._is_dragging:
            dx = abs(current.x() - self._drag_start.x())
            dy = abs(current.y() - self._drag_start.y())
            if dx > MIN_DRAG_TEXT_BOX or dy > MIN_DRAG_TEXT_BOX:
                self._is_dragging = True

        return True

    def _apply_creation_defaults(self, item: TextItem) -> None:
        """Apply user-configured creation defaults to a newly constructed item."""
        d = self._creation_defaults
        font = QFont(d.get("font_family", DEFAULT_FONT_FAMILY))
        font.setPointSize(d.get("font_size", DEFAULT_FONT_SIZE))
        font.setBold(d.get("bold", False))
        font.setItalic(d.get("italic", False))
        font.setUnderline(d.get("underline", False))
        item.font = font
        item.text_color = QColor(d.get("text_color", QColor(Qt.GlobalColor.black)))
        item.bg_color = QColor(d.get("bg_color", QColor(DEFAULT_TEXT_BG_COLOR)))
        item.border_color = QColor(d.get("border_color", QColor(DEFAULT_TEXT_BORDER_COLOR)))
        item.border_width = d.get("border_width", DEFAULT_TEXT_BORDER_WIDTH)
        style = d.get("border_style", BorderStyle.SOLID)
        item.border_style = style if isinstance(style, BorderStyle) else BorderStyle.SOLID
        item.border_radius = d.get("border_radius", DEFAULT_TEXT_BORDER_RADIUS)
        item.fill_opacity = float(d.get("fill_opacity", 1.0))
        item.stroke_opacity = float(d.get("stroke_opacity", 1.0))
        item.line_spacing = float(d.get("line_spacing", DEFAULT_LINE_SPACING))
        item.padding = d.get("padding", DEFAULT_TEXT_PADDING)
        item.vertical_align = d.get("vertical_align", VerticalAlign.TOP)
        ha = d.get("horizontal_align", Qt.AlignmentFlag.AlignLeft)
        if isinstance(ha, Qt.AlignmentFlag):
            item.set_alignment(ha)
        item.auto_size = d.get("auto_size", True)

    def mouse_release(self, event: QMouseEvent) -> bool:
        if self._drag_start is None or self._scene is None:
            return False

        view = self._view
        if view is None:
            self._cleanup_drag()
            return False

        scene_pos = view.mapToScene(event.pos())

        # Remove preview
        self._cleanup_drag_preview()

        if (
            self._is_dragging
            and abs(scene_pos.x() - self._drag_start.x()) >= MIN_DRAG_TEXT_BOX
            and abs(scene_pos.y() - self._drag_start.y()) >= MIN_DRAG_TEXT_BOX
        ):
            # Drag-to-create: set drawn dimensions as minimums, auto-size enabled
            rect = QRectF(self._drag_start, scene_pos).normalized()
            item = TextItem(text="", pos_x=rect.x(), pos_y=rect.y())
            self._apply_creation_defaults(item)
            item._width = rect.width()
            item._auto_size = True
            item._auto_width = True
            item._min_width = rect.width()
            item._min_height = rect.height()
            layer = self._scene.layer_manager.active_layer
            if layer is not None:
                cmd = AddItemCommand(self._scene, item, layer.layer_id)
                self._scene.command_stack.push(cmd)
                self._start_editing(item)
        else:
            # Simple click: place new text item with auto-size
            click_pos = self._drag_start
            item = TextItem(text="", pos_x=click_pos.x(), pos_y=click_pos.y())
            self._apply_creation_defaults(item)
            item._min_width = DEFAULT_TEXT_WIDTH
            layer = self._scene.layer_manager.active_layer
            if layer is not None:
                cmd = AddItemCommand(self._scene, item, layer.layer_id)
                self._scene.command_stack.push(cmd)
                self._start_editing(item)

        # Reset drag state
        self._drag_start = None
        self._is_dragging = False
        return True

    def handle_escape(self) -> bool:
        """Escape reaches the window as Edit > Deselect's shortcut before the editor sees
        it, so editing ends here (Text PRD 2.4; end-to-end pass finding 15)."""
        if self._editor is None:
            return super().handle_escape()
        self._finish_editing()
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if self._editor is not None:
            if event.key() == Qt.Key.Key_Escape:
                self._finish_editing()
                return True
            # Let the editor widget handle all other keys
            return False
        return False

    def _update_hover_cursor(self, scene_pos: QPointF) -> None:
        """PRD 6.6: the highlighted I-beam over an existing text item, forbidden over a
        locked one or one on a locked layer, the plain I-beam elsewhere."""
        view = self._view
        if view is None or self._scene is None:
            return
        if self._text_item_at(scene_pos) is not None:
            view.set_hover_cursor(text_hover_cursor())
            return
        if self._locked_text_item_at(scene_pos) is not None:
            view.set_hover_cursor(Qt.CursorShape.ForbiddenCursor)
            return
        view.set_hover_cursor(None)

    def _locked_text_item_at(self, scene_pos: QPointF) -> _TextLike | None:
        """A visible top-level text item under *scene_pos* that a click may not edit:
        locked itself (the item lock, decision B of 09-25-26) or on a locked layer."""
        if self._scene is None:
            return None
        for gitem in self._scene.items(scene_pos):
            if isinstance(gitem, (TextItem, CalloutItem)) and gitem.parentItem() is None:
                layer = self._scene.layer_manager.layer_by_id(gitem.layer_id)
                if layer is None or not layer.visible:
                    continue
                if self._scene.is_locked(gitem):
                    return gitem
        return None

    def _text_item_at(self, scene_pos: QPointF) -> _TextLike | None:
        """Find a top-level TextItem or CalloutItem under the given scene position.

        A group's member is not found: its text is edited after Ungroup (General UI
        PRD 3.6, Group and Ungroup kickoff silence 1).
        """
        if self._scene is None:
            return None
        for gitem in self._scene.items(scene_pos):
            if isinstance(gitem, (TextItem, CalloutItem)) and gitem.parentItem() is None:
                layer = self._scene.layer_manager.layer_by_id(gitem.layer_id)
                if layer is not None and (layer.locked or not layer.visible):
                    continue
                if self._scene.is_locked(gitem):
                    continue
                return gitem
        return None

    def _cleanup_drag_preview(self) -> None:
        """Remove the drag preview rect from the scene."""
        if self._drag_preview is not None:
            if self._scene is not None:
                self._scene.removeItem(self._drag_preview)
            self._drag_preview = None

    def _cleanup_drag(self) -> None:
        """Clean up all drag state."""
        self._cleanup_drag_preview()
        self._drag_start = None
        self._is_dragging = False

    def start_editing_at(self, item: _TextLike, scene_pos: QPointF | None = None) -> None:
        """Start typing in *item* at *scene_pos* (Text PRD 2.4, 4.11.2).

        On a callout whose header strip shows, a position inside the strip types in the
        header; anywhere else types in the body. With a position, the cursor goes there;
        without one, all the text is selected.
        """
        part = "body"
        if scene_pos is not None and isinstance(item, CalloutItem) and item.header_shown:
            band = item.header_band_rect()
            if band is not None and band.contains(item.mapFromScene(scene_pos)):
                part = "header"
        if self._editing_item is item and self._editing_part == part:
            if scene_pos is not None:
                self._place_cursor(scene_pos)
            return
        self._finish_editing()
        self._start_editing(item, part)
        if scene_pos is not None:
            self._place_cursor(scene_pos)

    def _place_cursor(self, scene_pos: QPointF) -> None:
        editor, proxy = self._editor, self._proxy
        if editor is None or proxy is None:
            return
        local = proxy.mapFromScene(scene_pos)
        cursor = editor.cursorForPosition(local.toPoint())
        editor.setTextCursor(cursor)

    def _part_document(self, item: _TextLike, part: str) -> QTextDocument:
        if part == "header" and isinstance(item, CalloutItem):
            return item.header_document
        return item.text_document

    def _part_frame(self, item: _TextLike, part: str) -> TextFrame | None:
        if isinstance(item, CalloutItem):
            frame = item.header_frame() if part == "header" else item.text_frame()
            return cast("TextFrame | None", frame)
        return item.text_frame()

    def _start_editing(self, item: _TextLike, part: str = "body") -> None:
        """Type in place: an editor inside the canvas, over the item's own text area.

        The item stays drawn — fill, border, shadow, tails — and only skips the text the
        editor draws (Text PRD 2.4). The editor is a child of the item, so it zooms,
        rotates and flips with it, and it lays the text out at the item's own width.
        """
        if self._scene is None:
            return
        if part == "header" and (not isinstance(item, CalloutItem) or item.header_frame() is None):
            part = "body"

        self._editing_item = item
        self._editing_part = part
        doc = self._part_document(item, part)
        self._old_html = doc.toHtml()
        item.is_editing = True

        # Ensure the item is selected so PropertyPanel can show/edit its properties
        if self._selection_manager is not None:
            self._selection_manager.select_items([item])

        editor = _InPlaceEditor()
        self._editor = editor
        editor.setFrameShape(QFrame.Shape.NoFrame)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        editor.setViewportMargins(0, 0, 0, 0)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        editor.setAutoFillBackground(False)
        vp = editor.viewport()
        if vp is not None:
            vp.setAutoFillBackground(False)
        palette = editor.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(0, 0, 0, 0))
        palette.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0, 0))
        palette.setColor(
            QPalette.ColorRole.Text, QGuiApplication.palette().color(QPalette.ColorRole.Text)
        )
        editor.setPalette(palette)
        editor.setStyleSheet("_RichTextEditor { background: transparent; border: none; }")

        # Share the document — edits go directly to the item
        editor.setDocument(doc)
        if isinstance(item, TextItem) and item.auto_width:
            editor.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)

        proxy = QGraphicsProxyWidget(item)
        proxy.setWidget(editor)
        proxy.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self._proxy = proxy

        outline = QGraphicsRectItem(item)
        pen = QPen(current_theme().accent, 1, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        outline.setPen(pen)
        outline.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        outline.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._outline = outline

        # Enable document undo for per-keystroke Ctrl+Z during editing
        doc.setUndoRedoEnabled(True)
        doc.clearUndoRedoStacks()
        doc.contentsChanged.connect(self._on_document_changed)

        self._reposition_editor()

        # Select all text
        cursor = editor.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        editor.setTextCursor(cursor)

        editor.editing_finished.connect(self._finish_editing)
        editor.find_requested.connect(self._show_find)
        editor.replace_requested.connect(self._show_find_replace)
        self._scene.setFocusItem(proxy)
        proxy.setFocus()
        editor.setFocus()

    def _reposition_editor(self) -> None:
        """Lay the editor over the item's text frame, in the item's own coordinates."""
        editor, proxy, item = self._editor, self._proxy, self._editing_item
        if editor is None or proxy is None or item is None:
            return
        frame = self._part_frame(item, self._editing_part)
        if frame is None:
            # The header strip no longer shows: type in the body instead.
            self._finish_editing()
            return
        doc = self._part_document(item, self._editing_part)
        doc.setTextWidth(max(1.0, frame.width))
        doc_h = float(doc.size().height())
        line_h = QFontMetricsF(doc.defaultFont()).height()
        width = max(1, math.ceil(frame.width))
        height = max(1, math.ceil(doc_h + line_h))
        if editor.width() != width or editor.height() != height:
            editor.resize(width, height)
        # The editor relays its document out at its own whole-pixel width on a resize;
        # the item's width is the one that counts, so the text wraps where it will be drawn.
        doc.setTextWidth(max(1.0, frame.width))
        vbar = editor.verticalScrollBar()
        if vbar is not None:
            vbar.setValue(0)
        hbar = editor.horizontalScrollBar()
        if hbar is not None:
            hbar.setValue(0)

        transform = QTransform()
        transform.translate(frame.origin.x(), frame.origin.y())
        transform.scale(frame.scale, frame.scale)
        if item.flip_horizontal or item.flip_vertical:
            c = item.boundingRect().center()
            flip = QTransform()
            flip.translate(c.x(), c.y())
            flip.scale(-1.0 if item.flip_horizontal else 1.0, -1.0 if item.flip_vertical else 1.0)
            flip.translate(-c.x(), -c.y())
            transform = transform * flip
        proxy.setPos(0, 0)
        proxy.setTransform(transform)

        if self._outline is not None:
            self._outline.setRect(QRectF(frame.area))
            if item.flip_horizontal or item.flip_vertical:
                c = item.boundingRect().center()
                flip = QTransform()
                flip.translate(c.x(), c.y())
                flip.scale(
                    -1.0 if item.flip_horizontal else 1.0, -1.0 if item.flip_vertical else 1.0
                )
                flip.translate(-c.x(), -c.y())
                self._outline.setTransform(flip)
            else:
                self._outline.setTransform(QTransform())
        if self._find_bar is not None and self._find_bar.isVisible():
            self._position_find_bar()

    def _on_document_changed(self) -> None:
        """Typed text changes the item's size: resize it, then follow it with the editor."""
        item = self._editing_item
        if item is None:
            return
        if isinstance(item, TextItem):
            changed = False
            if item.auto_size:
                item._height = None
                changed = True
            if item.auto_width:
                # Recalculate width from document ideal width
                item._document.setTextWidth(-1)
                ideal = item._document.idealWidth() + 2 * item._padding
                new_width = max(ideal, item._min_width)
                item._width = new_width
                changed = True
            if changed:
                item.prepareGeometryChange()
                item.update()
        else:
            # A callout reflows by itself (Text & Callout PRD 4.7); its bounds may change.
            item.prepareGeometryChange()
        item.update()
        self._reposition_editor()

    def _finish_editing(self) -> None:
        """Commit the typed text and take the editor away."""
        if self._editor is None or self._editing_item is None:
            return

        item = self._editing_item
        part = self._editing_part
        doc = self._part_document(item, part)
        new_html = doc.toHtml()

        try:
            doc.contentsChanged.disconnect(self._on_document_changed)
        except (TypeError, RuntimeError):
            pass

        # Close find bar if open
        if self._find_bar is not None:
            self._find_bar.detach()
            self._find_bar.hide()
            self._find_bar.setParent(None)
            self._find_bar.deleteLater()
            self._find_bar = None

        editor = self._editor
        proxy = self._proxy
        outline = self._outline
        self._editor = None
        self._proxy = None
        self._outline = None
        try:
            editor.editing_finished.disconnect(self._finish_editing)
        except (TypeError, RuntimeError):
            pass
        # Detach the editor from the item's document BEFORE destroying it, so Qt does
        # not delete the item's document with the editor.
        editor.setDocument(QTextDocument(editor))
        editor.stop_blinking()
        if proxy is not None:
            scene = proxy.scene()
            if scene is not None and scene.focusItem() is proxy:
                scene.setFocusItem(None)
            # Qt keeps ownership: the proxy (and the editor inside it) is deleted by its
            # own event loop turn, which also takes it out of the scene. Taking it out of
            # the scene here would hand it to Python, which could delete it twice.
            proxy.hide()
            proxy.deleteLater()
        else:
            editor.deleteLater()
        if outline is not None:
            scene = outline.scene()
            if scene is not None:
                scene.removeItem(outline)

        doc.setUndoRedoEnabled(False)
        doc.clearUndoRedoStacks()

        item.is_editing = False
        view = self._view
        if view is not None:
            view.setFocus()

        # Lock in the current dimensions — auto_width is only active during editing.
        if isinstance(item, TextItem) and item.auto_width:
            item.prepareGeometryChange()
            item._auto_width = False
            item.update()

        if self._scene is not None:
            if part == "header" and isinstance(item, CalloutItem):
                if new_html != self._old_html:
                    item.header_html = self._old_html
                    self._scene.command_stack.push(
                        ModifyPropertyCommand(item, "header_html", self._old_html, new_html)
                    )
            elif isinstance(item, TextItem) and not item.plain_text().strip():
                # An empty text box is an abandoned creation; an empty callout is kept,
                # because its tails and shape still annotate (Text PRD 2.4).
                self._scene.command_stack.push(RemoveItemCommand(self._scene, item))
            elif new_html != self._old_html:
                # One command for the whole session: back to the old text, then redo()
                item.set_html(self._old_html)
                self._scene.command_stack.push(TextEditCommand(item, self._old_html, new_html))

        self._editing_item = None
        self._editing_part = "body"
        self._old_html = ""

    def _show_find(self) -> None:
        """Open the inline find bar."""
        if self._editor is None or self._editing_item is None:
            return
        bar = self._ensure_find_bar()
        bar.show_find()

    def _show_find_replace(self) -> None:
        """Open the inline find+replace bar."""
        if self._editor is None or self._editing_item is None:
            return
        bar = self._ensure_find_bar()
        bar.show_find_replace()

    def _ensure_find_bar(self) -> FindReplaceBar:
        """Create the find bar if it doesn't exist, attach to current document."""
        if self._find_bar is None:
            viewport = self._view.viewport() if self._view is not None else None
            self._find_bar = FindReplaceBar(viewport)
            self._find_bar.closed.connect(self._on_find_bar_closed)
            self._find_bar.replace_all_requested.connect(self._on_replace_all)
        if self._editing_item is not None:
            self._find_bar.attach(self._part_document(self._editing_item, self._editing_part))
        self._position_find_bar()
        return self._find_bar

    def _position_find_bar(self) -> None:
        """Just above the text being typed, in the viewport."""
        bar, proxy, view = self._find_bar, self._proxy, self._view
        if bar is None or proxy is None or view is None:
            return
        rect = view.mapFromScene(proxy.sceneBoundingRect()).boundingRect()
        bar.setGeometry(rect.x(), max(0, rect.y() - 30), max(rect.width(), 240), 28)

    def _on_find_bar_closed(self) -> None:
        """Return focus to the editor when the find bar is closed."""
        if self._editor is not None and self._proxy is not None:
            proxy_scene = self._proxy.scene()
            if proxy_scene is not None:
                proxy_scene.setFocusItem(self._proxy)
            self._editor.setFocus()

    def _on_replace_all(self, old_html: str, new_html: str) -> None:
        """Push a TextEditCommand for a Replace All operation."""
        if self._scene is None or self._editing_item is None:
            return
        if old_html != new_html:
            cmd = TextEditCommand(
                self._editing_item,
                old_html,
                new_html,
                is_clipboard_op=True,  # Prevents merge — treat like a batch op
            )
            self._scene.command_stack.push(cmd)

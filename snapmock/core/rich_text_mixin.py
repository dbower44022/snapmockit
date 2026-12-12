"""RichTextMixin — shared QTextDocument-based rich text for TextItem and CalloutItem."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextListFormat,
)


@dataclass
class TextFrame:
    """Where a document is laid out, in item coordinates (Text PRD 2.4).

    The document is laid out at ``width`` and drawn at ``origin``, scaled by ``scale``.
    ``area`` is the text area after padding, which the in-place editor outlines.
    """

    origin: QPointF
    width: float
    scale: float
    area: QRectF


class RichTextMixin:
    """Mixin providing a QTextDocument data model for text-bearing items.

    Both TextItem and CalloutItem use this to replace plain ``str`` + ``QFont``
    + ``QColor`` with a single QTextDocument that supports rich text.
    """

    _document: QTextDocument
    _is_editing: bool

    def _init_document(
        self,
        text: str,
        font: QFont,
        color: QColor,
    ) -> None:
        """Initialise the QTextDocument with default text, font, and color."""
        self._document = QTextDocument()
        self._document.setDocumentMargin(0)
        self._document.setDefaultFont(font)
        self._is_editing = False

        self._document.setPlainText(text)
        # Apply color to all existing text
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        root = self._document.rootFrame()
        if root is not None:
            cursor = root.firstCursorPosition()
            cursor.movePosition(cursor.MoveOperation.End, cursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(fmt)

    @property
    def text_document(self) -> QTextDocument:
        """Return the underlying QTextDocument."""
        return self._document

    @property
    def is_editing(self) -> bool:
        """True when the item is being edited inline."""
        return self._is_editing

    @is_editing.setter
    def is_editing(self, value: bool) -> None:
        self._is_editing = value

    def plain_text(self) -> str:
        """Return the document's plain text content."""
        return self._document.toPlainText()

    def html(self) -> str:
        """Return the document's HTML content."""
        return self._document.toHtml()

    def set_html(self, html: str) -> None:
        """Set the document's HTML content."""
        self._document.setHtml(html)

    def draw_document(self, painter: QPainter, text_rect: QRectF) -> None:
        """Render the document into *text_rect* using *painter*.

        The painter's current transform is used; the document is drawn at the
        top-left of *text_rect* with its text width set to ``text_rect.width()``.
        """
        self._document.setTextWidth(text_rect.width())
        painter.save()
        painter.translate(text_rect.topLeft())
        clip = QRectF(0, 0, text_rect.width(), text_rect.height())
        self._document.drawContents(painter, clip)
        painter.restore()

    def document_height(self, width: float) -> float:
        """Return the ideal document height for the given width."""
        self._document.setTextWidth(width)
        return self._document.size().height()

    # --- backward-compat property helpers ---

    def _get_text(self) -> str:
        return self._document.toPlainText()

    def _set_text(self, value: str) -> None:
        self._document.setPlainText(value)

    def _get_font(self) -> QFont:
        return QFont(self._document.defaultFont())

    def _set_font(self, value: QFont) -> None:
        self._document.setDefaultFont(QFont(value))
        # Update all existing text to the new font
        root = self._document.rootFrame()
        if root is not None:
            cursor = root.firstCursorPosition()
            cursor.movePosition(cursor.MoveOperation.End, cursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setFont(value, QTextCharFormat.FontPropertiesInheritanceBehavior.FontPropertiesAll)
            cursor.mergeCharFormat(fmt)

    def _get_text_color(self) -> QColor:
        root = self._document.rootFrame()
        if root is not None:
            cursor = root.firstCursorPosition()
            fmt = cursor.charFormat()
            fg = fmt.foreground()
            if fg.style() != Qt.BrushStyle.NoBrush:
                return QColor(fg.color())
        return QColor(Qt.GlobalColor.black)

    def _set_text_color(self, value: QColor) -> None:
        root = self._document.rootFrame()
        if root is not None:
            cursor = root.firstCursorPosition()
            cursor.movePosition(cursor.MoveOperation.End, cursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setForeground(value)
            cursor.mergeCharFormat(fmt)

    # --- paragraph-level formatting ---

    def get_block_format(self, cursor: QTextCursor | None = None) -> QTextBlockFormat:
        """Return the QTextBlockFormat for the block at *cursor* (or first block)."""
        if cursor is None:
            root = self._document.rootFrame()
            if root is None:
                return QTextBlockFormat()
            cursor = root.firstCursorPosition()
        return cursor.blockFormat()

    def set_block_format(self, fmt: QTextBlockFormat, cursor: QTextCursor | None = None) -> None:
        """Merge *fmt* into all blocks touched by *cursor* (or the entire document)."""
        if cursor is None:
            root = self._document.rootFrame()
            if root is None:
                return
            cursor = root.firstCursorPosition()
            cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeBlockFormat(fmt)

    def set_alignment(
        self,
        alignment: Qt.AlignmentFlag,
        cursor: QTextCursor | None = None,
    ) -> None:
        """Set paragraph alignment for blocks touched by *cursor*."""
        fmt = QTextBlockFormat()
        fmt.setAlignment(alignment)
        self.set_block_format(fmt, cursor)

    def set_line_height(
        self,
        height: float,
        height_type: QTextBlockFormat.LineHeightTypes | None = None,
        cursor: QTextCursor | None = None,
    ) -> None:
        """Set line spacing for blocks touched by *cursor*.

        *height_type* defaults to ``ProportionalHeight`` (percentage, e.g. 150 = 1.5x).
        """
        if height_type is None:
            height_type = QTextBlockFormat.LineHeightTypes.ProportionalHeight
        fmt = QTextBlockFormat()
        fmt.setLineHeight(height, cast(int, height_type.value))
        self.set_block_format(fmt, cursor)

    def paragraph_line_spacings(self) -> list[float]:
        """Each paragraph's line spacing as a multiplier (Text PRD 2.2): the proportional
        line height over 100, or 1.0 for a paragraph that has none set (Qt's single)."""
        out: list[float] = []
        block = self._document.begin()
        while block.isValid():
            fmt = block.blockFormat()
            proportional = cast(int, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            if fmt.lineHeightType() == proportional and fmt.lineHeight() > 0:
                out.append(round(fmt.lineHeight() / 100.0, 3))
            else:
                out.append(1.0)
            block = block.next()
        return out or [1.0]

    def _get_line_spacing(self) -> float:
        """The first paragraph's line spacing (the value the Property Panel shows)."""
        return self.paragraph_line_spacings()[0]

    def _set_line_spacing(self, value: float) -> None:
        """Every paragraph's line spacing to *value* (0.5 to 5.0)."""
        clamped = max(0.5, min(5.0, float(value)))
        self.set_line_height(round(clamped * 100.0, 3))

    def _set_line_spacings(self, values: list[float]) -> None:
        """Each paragraph's line spacing from *values* in order, the last value repeating;
        the form an undo restores, since paragraphs may differ."""
        if not values:
            return
        block = self._document.begin()
        index = 0
        while block.isValid():
            value = max(0.5, min(5.0, float(values[min(index, len(values) - 1)])))
            cursor = QTextCursor(block)
            fmt = QTextBlockFormat()
            fmt.setLineHeight(
                round(value * 100.0, 3),
                cast(int, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value),
            )
            cursor.mergeBlockFormat(fmt)
            block = block.next()
            index += 1

    def set_text_indent(self, indent: float, cursor: QTextCursor | None = None) -> None:
        """Set first-line text indent (in pixels) for blocks touched by *cursor*."""
        fmt = QTextBlockFormat()
        fmt.setTextIndent(indent)
        self.set_block_format(fmt, cursor)

    def set_indent(self, level: int, cursor: QTextCursor | None = None) -> None:
        """Set block indent level for blocks touched by *cursor*."""
        fmt = QTextBlockFormat()
        fmt.setIndent(level)
        self.set_block_format(fmt, cursor)

    def set_space_before(self, spacing: float, cursor: QTextCursor | None = None) -> None:
        """Set space above paragraph (in pixels)."""
        fmt = QTextBlockFormat()
        fmt.setTopMargin(spacing)
        self.set_block_format(fmt, cursor)

    def set_space_after(self, spacing: float, cursor: QTextCursor | None = None) -> None:
        """Set space below paragraph (in pixels)."""
        fmt = QTextBlockFormat()
        fmt.setBottomMargin(spacing)
        self.set_block_format(fmt, cursor)

    def toggle_list(
        self,
        style: QTextListFormat.Style,
        cursor: QTextCursor | None = None,
    ) -> None:
        """Toggle a list style on the blocks at *cursor*.

        If the current block is already in a list with the given *style*,
        remove it from the list.  Otherwise create or change to that style.
        """
        if cursor is None:
            root = self._document.rootFrame()
            if root is None:
                return
            cursor = root.firstCursorPosition()
        current_list = cursor.currentList()
        if current_list is not None and current_list.format().style() == style:
            # Remove from list — reset indent and clear list format
            fmt = QTextBlockFormat()
            fmt.setIndent(0)
            cursor.setBlockFormat(fmt)
        else:
            list_fmt = QTextListFormat()
            list_fmt.setStyle(style)
            cursor.createList(list_fmt)

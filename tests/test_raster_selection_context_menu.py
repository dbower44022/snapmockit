"""A right-click while a marquee or a lasso selection shows opens Cut, Copy, Delete, and
Deselect (Doug's decision A of 11-07-26; Navigation PRD 5.5.6)."""

from __future__ import annotations

from typing import Any

import pytest
from PyQt6.QtCore import QPoint, QPointF, QRectF
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QMenu

from snapmock.main_window import MainWindow
from snapmock.tools.lasso_select_tool import LassoSelectTool
from snapmock.ui.context_menus import build_raster_selection_context_menu
from tests.test_raster_delete_and_transparent_capture import _capture, _marquee


def _event() -> QContextMenuEvent:
    return QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5))


def _labels(menu: QMenu) -> list[str]:
    return [a.text() if not a.isSeparator() else "-" for a in menu.actions()]


def _row(window: MainWindow, label: str) -> None:
    menu = build_raster_selection_context_menu(window)
    (action,) = [a for a in menu.actions() if a.text() == label]
    action.trigger()


@pytest.fixture()
def shown(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Every menu opened, by its row labels; exec never blocks."""
    opened: list[list[str]] = []

    def fake_exec(self: QMenu, *args: Any) -> None:
        opened.append(_labels(self))

    monkeypatch.setattr(QMenu, "exec", fake_exec)
    return opened


def test_the_marquee_menu_has_the_four_rows(main_window: MainWindow) -> None:
    menu = build_raster_selection_context_menu(main_window)
    assert _labels(menu) == ["Cut", "Copy", "Delete", "-", "Deselect"]


def test_a_right_click_opens_it_only_while_a_marquee_shows(
    main_window: MainWindow, shown: list[list[str]]
) -> None:
    _capture(main_window)
    main_window.tool_manager.activate("raster_select")
    tool = main_window.tool_manager.active_tool
    assert tool is not None and not tool.context_menu(_event())
    assert shown == []
    _marquee(main_window, QRectF(10, 10, 50, 50))
    assert tool.context_menu(_event())
    assert shown == [["Cut", "Copy", "Delete", "-", "Deselect"]]
    main_window.scene.command_stack.mark_clean()


def test_the_lasso_opens_it_too(main_window: MainWindow, shown: list[list[str]]) -> None:
    _capture(main_window)
    main_window.tool_manager.activate("lasso_select")
    tool = main_window.tool_manager.active_tool
    assert isinstance(tool, LassoSelectTool)
    assert not tool.context_menu(_event())
    tool._points = [QPointF(10, 10), QPointF(60, 10), QPointF(60, 60), QPointF(10, 60)]  # noqa: SLF001
    tool._finalize_selection()  # noqa: SLF001
    assert tool.has_active_selection
    assert tool.context_menu(_event())
    assert shown and shown[-1][0] == "Cut"
    main_window.scene.command_stack.mark_clean()


def test_copy_and_cut_rows_act_as_their_keys(main_window: MainWindow) -> None:
    image = _capture(main_window)
    _marquee(main_window, QRectF(10, 10, 50, 50))
    _row(main_window, "Copy")
    assert main_window.clipboard.has_raster
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 255
    main_window.clipboard.clear()
    _marquee(main_window, QRectF(10, 10, 50, 50))
    _row(main_window, "Cut")
    assert main_window.clipboard.has_raster
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 0
    main_window.scene.command_stack.mark_clean()


def test_delete_and_deselect_rows_act_as_their_keys(main_window: MainWindow) -> None:
    image = _capture(main_window)
    tool = _marquee(main_window, QRectF(10, 10, 50, 50))
    _row(main_window, "Deselect")
    assert not tool.has_active_selection
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 255
    _marquee(main_window, QRectF(10, 10, 50, 50))
    _row(main_window, "Delete")
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 0
    assert not main_window.clipboard.has_raster
    main_window.scene.command_stack.mark_clean()

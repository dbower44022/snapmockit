"""Delete erases a marquee's pixels, and a screenshot's canvas is transparent (Doug's
decision A of 11-07-26; Navigation PRD 5.5.2 and 5.5.5)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPixmap
from PyQt6.QtWidgets import QApplication

from snapmock.commands.layer_commands import CreateBackgroundLayerCommand
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.library.manager import LibraryManager
from snapmock.main_window import MainWindow
from snapmock.tools.raster_select_tool import RasterSelectTool, _RasterState


def _capture(window: MainWindow) -> RasterRegionItem:
    pixmap = QPixmap(300, 200)
    pixmap.fill(QColor("green"))
    command = CreateBackgroundLayerCommand(window.scene, pixmap)
    window.scene.command_stack.push(command)
    return command.item


def _marquee(window: MainWindow, rect: QRectF) -> RasterSelectTool:
    window.tool_manager.activate("raster_select")
    tool = window.tool_manager.active_tool
    assert isinstance(tool, RasterSelectTool)
    overlay = tool._ensure_overlay()  # noqa: SLF001
    overlay.set_selection_rect(rect)
    overlay.add_to_scene()
    tool._state = _RasterState.ACTIVE  # noqa: SLF001
    return tool


def test_delete_erases_the_marquee_and_copies_nothing(
    main_window: MainWindow, unmet_messages: list[tuple[str, str]]
) -> None:
    image = _capture(main_window)
    _marquee(main_window, QRectF(10, 10, 50, 50))

    main_window._edit_delete()  # noqa: SLF001

    assert not unmet_messages
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 0
    assert image.pixmap.toImage().pixelColor(100, 100).alpha() == 255
    assert not main_window._clipboard.has_raster  # noqa: SLF001
    main_window.scene.command_stack.undo()
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 255
    main_window.scene.command_stack.mark_clean()


def test_delete_with_a_marquee_leaves_a_selected_object_alone(
    main_window: MainWindow, unmet_messages: list[tuple[str, str]]
) -> None:
    """The marquee is what Delete acts on; it had deleted the object selected before it."""
    from snapmock.items.rectangle_item import RectangleItem

    image = _capture(main_window)
    shape = RectangleItem(QRectF(0, 0, 40, 40))
    shape.setPos(200, 120)
    main_window.scene.addItem(shape)
    layer = main_window.scene.layer_manager.active_layer
    assert layer is not None
    shape.layer_id = layer.layer_id
    main_window._selection_manager.select(shape)  # noqa: SLF001
    _marquee(main_window, QRectF(10, 10, 50, 50))

    main_window._edit_delete()  # noqa: SLF001

    assert shape.scene() is main_window.scene
    assert image.pixmap.toImage().pixelColor(30, 30).alpha() == 0
    main_window.scene.command_stack.mark_clean()


def test_copy_of_a_marquee_pastes_where_asked(
    main_window: MainWindow, unmet_messages: list[tuple[str, str]]
) -> None:
    _capture(main_window)
    _marquee(main_window, QRectF(10, 10, 50, 40))
    main_window._edit_copy()  # noqa: SLF001
    before = set(map(id, main_window.scene.annotation_items()))

    main_window._edit_paste(at=QPointF(200, 120))  # noqa: SLF001

    pasted = [i for i in main_window.scene.annotation_items() if id(i) not in before]
    assert len(pasted) == 1 and isinstance(pasted[0], RasterRegionItem)
    assert pasted[0].pos() == QPointF(200, 120)
    assert pasted[0].pixmap.width() == 50
    assert pasted[0].pixmap.toImage().pixelColor(20, 20) == QColor("green")
    main_window.scene.command_stack.mark_clean()


def test_a_screenshot_document_has_a_transparent_canvas(
    qapp: QApplication, tmp_path: Path
) -> None:
    from snapmock.io.project_serializer import load_project

    library = LibraryManager(tmp_path / "Library")

    image = QImage(80, 60, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    path = library.create_from_image(image, source="capture")
    scene = load_project(path)
    assert scene.background_color.alpha() == 0


def test_the_canvas_colour_survives_a_save(qapp: QApplication, tmp_path: Path) -> None:
    from snapmock.core.scene import SnapScene
    from snapmock.io.project_serializer import load_project, save_project

    for colour in (QColor(0, 0, 0, 0), QColor("#336699"), QColor("white")):
        scene = SnapScene(width=40, height=30)
        scene.set_background_color(colour)
        path = tmp_path / f"c{colour.name(QColor.NameFormat.HexArgb)[1:]}.smk"
        save_project(scene, path)
        assert load_project(path).background_color == colour

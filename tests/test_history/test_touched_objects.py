"""Every document command declares what it touches (Saved History PRD 4.1).

Each command class runs on a document holding every kind of object. The whole document
is captured before and after its redo, its undo, and its redo again. The test fails if an
object changed that the command did not declare: an existing object must be declared
before the run, and an object the run created may be declared after it.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from PyQt6.QtCore import QLineF, QPointF, QRectF, QSizeF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap, QTextCursor
from PyQt6.QtWidgets import QApplication

import snapmock.commands
from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.arrange_commands import (
    AlignItemsCommand,
    AlignToCanvasCommand,
    ChangeZOrderCommand,
    DistributeItemsCommand,
)
from snapmock.commands.blur_commands import ModifyBlurMaskCommand, mask_state
from snapmock.commands.canvas_property_commands import (
    SetCanvasBorderCommand,
    SetCanvasPropertyCommand,
)
from snapmock.commands.canvas_transform_commands import FlipCanvasCommand, RotateCanvasCommand
from snapmock.commands.eyedropper_commands import ApplyEyedropperColorCommand
from snapmock.commands.geometry_commands import (
    InsertVertexCommand,
    ModifyGeometryCommand,
    RemoveVertexCommand,
    ResizeShapeCommand,
)
from snapmock.commands.group_commands import GroupItemsCommand, UngroupItemsCommand
from snapmock.commands.guide_commands import (
    AddGuideCommand,
    ChangeGuideCommand,
    ClearGuidesCommand,
    MoveGuideCommand,
    RemoveGuideCommand,
)
from snapmock.commands.layer_commands import (
    AddLayerCommand,
    ChangeLayerPropertyCommand,
    CreateBackgroundLayerCommand,
    DuplicateLayerCommand,
    RemoveLayerCommand,
    ReorderLayerCommand,
)
from snapmock.commands.macro_command import MacroCommand
from snapmock.commands.marker_commands import (
    ChangeEmojiCommand,
    ChangeStampCommand,
    RenumberStepsCommand,
)
from snapmock.commands.merge_commands import MergeLayersCommand
from snapmock.commands.modify_property import ModifyPropertiesCommand, ModifyPropertyCommand
from snapmock.commands.move_item_layer import MoveItemToLayerCommand
from snapmock.commands.move_items import MoveItemsCommand
from snapmock.commands.move_tail_command import MoveTailCommand, SetTailsCommand
from snapmock.commands.raster_commands import (
    CropCanvasCommand,
    RasterCutCommand,
    ResizeCanvasCommand,
    ResizeImageCommand,
)
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.commands.scale_geometry_command import ScaleGeometryCommand
from snapmock.commands.text_edit_command import TextEditCommand
from snapmock.commands.text_format_command import TextFormatCommand
from snapmock.commands.transform_item import TransformItemCommand
from snapmock.core.command_stack import BaseCommand
from snapmock.core.guides import Guide, GuideOrientation
from snapmock.core.layer import Layer
from snapmock.core.scene import SnapScene
from snapmock.history.recorder import comparable, snapshot
from snapmock.history.records import ObjectKey
from snapmock.io import importer
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.base_item import SnapGraphicsItem
from snapmock.items.blur_item import BlurItem
from snapmock.items.callout_item import CalloutItem
from snapmock.items.emoji_item import EmojiItem
from snapmock.items.freehand_item import FreehandItem
from snapmock.items.group_item import GroupItem
from snapmock.items.numbered_step_item import NumberedStepItem
from snapmock.items.polygon_item import PolygonItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.items.rectangle_item import RectangleItem
from snapmock.items.stamp_item import StampItem
from snapmock.items.text_item import TextItem


@dataclass
class Doc:
    """A document with one of every kind of object, and names for the ones scenarios use."""

    scene: SnapScene
    lower: Layer
    upper: Layer
    rect: RectangleItem
    rect2: RectangleItem
    rect3: RectangleItem
    arrow: ArrowItem
    text: TextItem
    callout: CalloutItem
    step1: NumberedStepItem
    step2: NumberedStepItem
    stamp: StampItem
    emoji: EmojiItem
    blur: BlurItem
    image: RasterRegionItem
    polygon: PolygonItem
    freehand: FreehandItem
    group: GroupItem
    guide: Guide


def _picture(width: int, height: int, colour: str = "#336699") -> QPixmap:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(colour))
    painter = QPainter(image)
    painter.fillRect(QRectF(10, 10, 40, 30), QColor("#ffcc00"))
    painter.end()
    return QPixmap.fromImage(image)


def _add(scene: SnapScene, item: SnapGraphicsItem, layer: Layer, x: float, y: float) -> Any:
    item.setPos(x, y)
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))
    return item


def _document(scene: SnapScene) -> Doc:
    lm = scene.layer_manager
    lower = lm.layers[0]
    upper = lm.add_layer("Upper")
    rect = _add(scene, RectangleItem(QRectF(0, 0, 100, 60)), lower, 20, 20)
    rect2 = _add(scene, RectangleItem(QRectF(0, 0, 80, 50)), lower, 300, 40)
    rect3 = _add(scene, RectangleItem(QRectF(0, 0, 60, 60)), lower, 500, 300)
    arrow = _add(scene, ArrowItem(QLineF(0, 0, 120, 40)), lower, 50, 200)
    text = _add(scene, TextItem("Hello world"), lower, 200, 300)
    callout = _add(scene, CalloutItem("Note", QRectF(0, 0, 120, 60)), lower, 400, 100)
    step1 = _add(scene, NumberedStepItem(3), lower, 600, 50)
    step2 = _add(scene, NumberedStepItem(1), lower, 100, 450)
    stamp = _add(scene, StampItem("status/heart"), lower, 650, 400)
    emoji = _add(scene, EmojiItem("😀"), lower, 700, 200)
    blur = BlurItem(QRectF(0, 0, 80, 80))
    mask = QImage(80, 80, QImage.Format.Format_ARGB32_Premultiplied)
    mask.fill(Qt.GlobalColor.transparent)
    painter = QPainter(mask)
    painter.fillRect(QRectF(10, 10, 40, 40), QColor("white"))
    painter.end()
    blur.alpha_mask = mask
    _add(scene, blur, lower, 250, 150)
    image = _add(scene, RasterRegionItem(pixmap=_picture(200, 120)), lower, 0, 0)
    polygon = _add(
        scene,
        PolygonItem([QPointF(0, 0), QPointF(60, 0), QPointF(60, 50), QPointF(0, 50)]),
        lower,
        350,
        400,
    )
    freehand = FreehandItem()
    for x in range(0, 100, 5):
        freehand.add_point(QPointF(x, (x % 20) * 1.5))
    freehand.smooth()  # as the tool does on release
    _add(scene, freehand, upper, 120, 380)
    a = _add(scene, RectangleItem(QRectF(0, 0, 40, 40)), upper, 500, 500)
    b = _add(scene, RectangleItem(QRectF(0, 0, 40, 40)), upper, 560, 520)
    grouping = GroupItemsCommand(scene, [a, b])
    scene.command_stack.push(grouping)
    group = grouping.group
    assert group is not None
    guide = Guide(GuideOrientation.VERTICAL, 100.0)
    scene.add_guide(guide)
    scene.add_guide(Guide(GuideOrientation.HORIZONTAL, 250.0))
    lm.set_active(lower.layer_id)
    scene.command_stack.clear()
    return Doc(
        scene, lower, upper, rect, rect2, rect3, arrow, text, callout, step1, step2, stamp,
        emoji, blur, image, polygon, freehand, group, guide,
    )  # fmt: skip


def _move_tail(d: Any) -> MoveTailCommand:
    old = d.callout.tail(0)
    new = old.copy()
    new.tip = QPointF(-60, 140)
    new.auto_place = False
    return MoveTailCommand(d.callout, 0, old, new)


def _bold_values(item: TextItem, end: int) -> dict[int, Any]:
    values: dict[int, Any] = {}
    for i in range(end):
        cursor = QTextCursor(item.text_document)
        cursor.setPosition(i)
        cursor.setPosition(i + 1, QTextCursor.MoveMode.KeepAnchor)
        values[i] = cursor.charFormat().fontWeight() >= QFont.Weight.Bold
    return values


def _resize_shape(d: Doc) -> BaseCommand:
    item = d.rect
    old_pos = QPointF(item.pos())
    old = item.shape_state()
    item.resize_shape(1.5, 2.0)
    new = item.shape_state()
    item.restore_shape_state(old)
    return ResizeShapeCommand(item, old_pos, QPointF(5, 5), old, new)


def _blur_mask(d: Doc) -> BaseCommand:
    old = mask_state(d.blur)
    rect, mask = old
    assert mask is not None
    changed = mask.copy()
    changed.fill(QColor("white"))
    return ModifyBlurMaskCommand(d.blur, old, (QRectF(rect).adjusted(0, 0, 20, 0), changed))


def _change_stamp(d: Doc) -> BaseCommand:
    from snapmock.core.stamp_library import stamp_library

    info = stamp_library().stamp("shapes/bolt")
    assert info is not None
    return ChangeStampCommand(d.stamp, info, stamp_library().svg_data(info.id))


def _remove_layer(d: Doc) -> BaseCommand:
    # The app's Delete Layer removes the items first in one macro; the command alone is
    # run on an empty layer (notes 3.2)
    empty = d.scene.layer_manager.add_layer("Empty")
    return RemoveLayerCommand(d.scene.layer_manager, empty.layer_id)


def _raster_cut(d: Doc) -> BaseCommand:
    rect = QRectF(20, 20, 60, 40)
    return RasterCutCommand(d.scene, rect, d.image.pixmap.toImage().copy(20, 20, 60, 40),
                            d.lower.layer_id)  # fmt: skip


def _create_background(d: Doc) -> BaseCommand:
    return CreateBackgroundLayerCommand(d.scene, _picture(1200, 900, "#225522"))


def _restore_states(d: Doc) -> BaseCommand:
    from snapmock.history.recorder import capture
    from snapmock.history.records import ObjectChange
    from snapmock.history.restore import RestoreStatesCommand

    state = capture(d.scene, ("item", d.rect.item_id))
    return RestoreStatesCommand(
        d.scene, [ObjectChange("item", d.rect.item_id, state, None)], "Undo",
        lambda _h: None, to_before=False,
    )  # fmt: skip


def _import_on_new_layer(d: Doc) -> BaseCommand:
    return importer._AddItemOnNewLayerCommand(  # noqa: SLF001
        d.scene, RasterRegionItem(pixmap=_picture(50, 40))
    )


SCENARIOS: dict[type[BaseCommand], Callable[[Doc], BaseCommand]] = {
    AddItemCommand: lambda d: AddItemCommand(
        d.scene, RectangleItem(QRectF(0, 0, 30, 30)), d.lower.layer_id
    ),
    RemoveItemCommand: lambda d: RemoveItemCommand(d.scene, d.rect2),
    MoveItemsCommand: lambda d: MoveItemsCommand([d.rect, d.arrow], QPointF(15, -5)),
    MoveItemToLayerCommand: lambda d: MoveItemToLayerCommand(
        d.scene, [d.rect, d.text], d.upper.layer_id
    ),
    TransformItemCommand: lambda d: TransformItemCommand(
        d.rect, d.rect.pos(), QPointF(40, 40), d.rect.transform(), d.rect.transform().rotate(30)
    ),
    ScaleGeometryCommand: lambda d: ScaleGeometryCommand(d.arrow, 2.0, 1.5),
    ModifyPropertyCommand: lambda d: ModifyPropertyCommand(d.rect, "stroke_width", 2.0, 7.0),
    ModifyPropertiesCommand: lambda d: ModifyPropertiesCommand(
        [d.rect, d.rect2], "fill_color", QColor("red")
    ),
    ModifyBlurMaskCommand: _blur_mask,
    ApplyEyedropperColorCommand: lambda d: ApplyEyedropperColorCommand(
        [d.rect, d.arrow], "stroke_color", QColor("#00ff00")
    ),
    ModifyGeometryCommand: lambda d: ModifyGeometryCommand(
        d.arrow, "line", d.arrow.line, QLineF(0, 0, 200, 90), point="end"
    ),
    ResizeShapeCommand: _resize_shape,
    InsertVertexCommand: lambda d: InsertVertexCommand(d.polygon, 1, QPointF(30, -20)),
    RemoveVertexCommand: lambda d: RemoveVertexCommand(d.polygon, 1, d.polygon.vertices[1]),
    RenumberStepsCommand: lambda d: RenumberStepsCommand(d.scene, 1),
    ChangeStampCommand: _change_stamp,
    ChangeEmojiCommand: lambda d: ChangeEmojiCommand(d.emoji, "🎉"),
    MoveTailCommand: _move_tail,
    SetTailsCommand: lambda d: SetTailsCommand(
        [(d.callout, d.callout.tails, [*d.callout.tails, d.callout.new_tail()])],
        "Add callout tail",
    ),
    TextEditCommand: lambda d: TextEditCommand(d.text, d.text.html(), "<p>Changed text</p>"),
    TextFormatCommand: lambda d: TextFormatCommand(
        d.text, 0, 5, "bold", _bold_values(d.text, 5), True
    ),  # fmt: skip
    ChangeZOrderCommand: lambda d: ChangeZOrderCommand(d.scene, [d.rect], "front"),
    AlignItemsCommand: lambda d: AlignItemsCommand([d.rect, d.rect2, d.rect3], "left"),
    DistributeItemsCommand: lambda d: DistributeItemsCommand(
        [d.rect, d.rect2, d.rect3], "horizontal"
    ),
    AlignToCanvasCommand: lambda d: AlignToCanvasCommand(d.scene, [d.rect, d.arrow]),
    SetCanvasPropertyCommand: lambda d: SetCanvasPropertyCommand(
        d.scene, "background_color", d.scene.background_color, QColor("#202020")
    ),
    SetCanvasBorderCommand: lambda d: SetCanvasBorderCommand(
        d.scene, "border_width", d.scene.border_width, 12
    ),
    RotateCanvasCommand: lambda d: RotateCanvasCommand(d.scene, clockwise=True),
    FlipCanvasCommand: lambda d: FlipCanvasCommand(d.scene, horizontal=True),
    CropCanvasCommand: lambda d: CropCanvasCommand(d.scene, QRectF(100, 50, 500, 400)),
    RasterCutCommand: _raster_cut,
    ResizeCanvasCommand: lambda d: ResizeCanvasCommand(d.scene, QSizeF(1000, 800), anchor=4),
    ResizeImageCommand: lambda d: ResizeImageCommand(d.scene, QSizeF(1200, 900)),
    AddLayerCommand: lambda d: AddLayerCommand(d.scene.layer_manager, "New"),
    DuplicateLayerCommand: lambda d: DuplicateLayerCommand(d.scene, d.upper.layer_id),
    RemoveLayerCommand: _remove_layer,
    ReorderLayerCommand: lambda d: ReorderLayerCommand(
        d.scene.layer_manager, d.upper.layer_id, 0
    ),  # fmt: skip
    ChangeLayerPropertyCommand: lambda d: ChangeLayerPropertyCommand(
        d.scene.layer_manager, d.upper.layer_id, "opacity", 1.0, 0.4
    ),
    CreateBackgroundLayerCommand: _create_background,
    MergeLayersCommand: lambda d: MergeLayersCommand(
        d.scene, [d.lower.layer_id, d.upper.layer_id], d.lower.layer_id
    ),
    GroupItemsCommand: lambda d: GroupItemsCommand(d.scene, [d.rect, d.rect2]),
    UngroupItemsCommand: lambda d: UngroupItemsCommand(d.scene, [d.group]),
    AddGuideCommand: lambda d: AddGuideCommand(d.scene, Guide(GuideOrientation.HORIZONTAL, 400.0)),
    RemoveGuideCommand: lambda d: RemoveGuideCommand(d.scene, d.guide),
    MoveGuideCommand: lambda d: MoveGuideCommand(d.scene, d.guide, 180.0),
    ChangeGuideCommand: lambda d: ChangeGuideCommand(
        d.scene, d.guide, Guide(GuideOrientation.VERTICAL, 100.0, color="#ff0000"), "Colour"
    ),
    ClearGuidesCommand: lambda d: ClearGuidesCommand(d.scene),
    MacroCommand: lambda d: MacroCommand(
        [RemoveItemCommand(d.scene, d.rect), RemoveItemCommand(d.scene, d.callout)], "Cut"
    ),
    importer._AddItemOnNewLayerCommand: _import_on_new_layer,  # noqa: SLF001
}


def _restore_class() -> type[BaseCommand]:
    from snapmock.history.restore import RestoreStatesCommand

    return RestoreStatesCommand


SCENARIOS[_restore_class()] = _restore_states

# Flatten All is a second shape of the merge command, with a new layer and every layer gone
EXTRA_SCENARIOS: dict[str, Callable[[Doc], BaseCommand]] = {
    "flatten_all": lambda d: MergeLayersCommand.flatten_all(d.scene),
    "group_member_property": lambda d: ModifyPropertyCommand(
        d.group.members[0], "stroke_width", 2.0, 9.0
    ),
}


def document_command_classes() -> set[type[BaseCommand]]:
    """Every BaseCommand subclass the application defines that changes a document."""
    for info in pkgutil.iter_modules(snapmock.commands.__path__):
        importlib.import_module(f"snapmock.commands.{info.name}")
    importlib.import_module("snapmock.history.restore")
    found: set[type[BaseCommand]] = set()
    pending = list(BaseCommand.__subclasses__())
    while pending:
        cls = pending.pop()
        pending.extend(cls.__subclasses__())
        module = cls.__module__
        if not module.startswith("snapmock.") or module.startswith("snapmock.library."):
            continue
        found.add(cls)
    return found


def _changed(before: dict[ObjectKey, Any], after: dict[ObjectKey, Any]) -> set[ObjectKey]:
    return {
        key
        for key in before.keys() | after.keys()
        if comparable(before.get(key)) != comparable(after.get(key))
    }


def _check(
    scene: SnapScene, command: BaseCommand, run: Callable[[], None], step: str
) -> set[ObjectKey]:
    before = snapshot(scene)
    declared_before = set(command.touched_objects())
    run()
    after = snapshot(scene)
    declared_after = set(command.touched_objects())
    changed = _changed(before, after)
    existing = {key for key in changed if key in before}
    name = type(command).__name__
    assert existing <= declared_before, (
        f"{name} {step}: changed existing objects it did not declare before the run: "
        f"{sorted(existing - declared_before)}"
    )
    assert changed <= declared_before | declared_after, (
        f"{name} {step}: changed objects it never declared: "
        f"{sorted(changed - declared_before - declared_after)}"
    )
    # A change of place shifts the neighbours too, which need not be declared; the
    # object moved must be (notes 3.3)
    moved = {key for key in before.keys() & after.keys() if before[key] != after[key]}
    if moved and not changed:
        assert moved & (declared_before | declared_after), f"{name} {step}: moved nothing declared"
    return changed | moved


def _exercise(scene: SnapScene, command: BaseCommand) -> None:
    stack = scene.command_stack
    changed = _check(scene, command, lambda: stack.push(command), "redo")
    assert changed, f"{type(command).__name__}: the scenario changed nothing"
    _check(scene, command, stack.undo, "undo")
    _check(scene, command, stack.redo, "redo again")


def test_every_document_command_class_has_a_scenario() -> None:
    classes = document_command_classes()
    missing = {cls.__name__ for cls in classes - SCENARIOS.keys()}
    assert not missing, f"command classes with no scenario: {sorted(missing)}"
    # 47 under snapmock/commands/, the importer's, and saved history's RestoreStatesCommand
    assert len(classes) == 50


def test_every_document_command_class_overrides_touched_objects() -> None:
    defaults = [
        cls.__name__
        for cls in document_command_classes()
        if cls.touched_objects is BaseCommand.touched_objects
    ]
    assert not defaults


@pytest.mark.parametrize("cls", list(SCENARIOS), ids=lambda c: c.__name__)
def test_command_declares_every_object_it_changes(
    qapp: QApplication, scene: SnapScene, cls: type[BaseCommand]
) -> None:
    doc = _document(scene)
    command = SCENARIOS[cls](doc)
    assert type(command) is cls
    _exercise(scene, command)


@pytest.mark.parametrize("name", list(EXTRA_SCENARIOS))
def test_command_shapes_declare_every_object_they_change(
    qapp: QApplication, scene: SnapScene, name: str
) -> None:
    doc = _document(scene)
    _exercise(scene, EXTRA_SCENARIOS[name](doc))

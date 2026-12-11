"""A command's own undo puts things back exactly (Saved History implementation notes,
Section 7.1, fixed 12-11-26): the stacking a viewer sees, and the guide order."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.guide_commands import RemoveGuideCommand
from snapmock.commands.move_item_layer import MoveItemToLayerCommand
from snapmock.commands.remove_item import RemoveItemCommand
from snapmock.commands.scale_geometry_command import ScaleGeometryCommand
from snapmock.core.guides import Guide, GuideOrientation
from snapmock.core.scene import SnapScene
from snapmock.items.emoji_item import EmojiItem
from snapmock.items.rectangle_item import RectangleItem


def _three(scene: SnapScene) -> list[RectangleItem]:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    items = []
    for n in range(3):
        item = RectangleItem(QRectF(0, 0, 50, 50))
        item.setPos(QPointF(n * 10, n * 10))
        scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))
        items.append(item)
    return items


def test_an_undone_delete_comes_back_behind_what_was_in_front(scene: SnapScene) -> None:
    bottom, middle, top = _three(scene)
    scene.command_stack.push(RemoveItemCommand(scene, middle))
    scene.command_stack.undo()
    assert bottom.zValue() < middle.zValue() < top.zValue()


def test_an_undone_move_to_layer_comes_back_in_its_place(scene: SnapScene) -> None:
    bottom, middle, top = _three(scene)
    lm = scene.layer_manager
    source = lm.active_layer
    assert source is not None
    other = lm.add_layer("Other")
    scene.command_stack.push(MoveItemToLayerCommand(scene, [middle, bottom], other.layer_id))
    scene.command_stack.undo()
    ids = [bottom.item_id, middle.item_id, top.item_id]
    assert source.item_ids == ids
    assert bottom.zValue() < middle.zValue() < top.zValue()


def test_an_undone_guide_removal_keeps_the_guide_order(scene: SnapScene) -> None:
    guides = [Guide(GuideOrientation.HORIZONTAL, float(y)) for y in (10, 20, 30)]
    for guide in guides:
        scene.add_guide(guide)
    scene.command_stack.push(RemoveGuideCommand(scene, guides[1]))
    scene.command_stack.undo()
    assert scene.guides == guides


def test_undo_of_a_clamped_scale_gives_back_the_size(scene: SnapScene) -> None:
    """Dividing by the factor could not give back what the clamp cut off."""
    emoji = EmojiItem()
    size = emoji.serialize()["emoji_size"]
    command = ScaleGeometryCommand(emoji, 0.01, 0.01)
    command.redo()
    command.undo()
    assert emoji.serialize()["emoji_size"] == size


def test_a_new_item_on_an_upper_layer_draws_in_front(scene: SnapScene) -> None:
    """Doug's decision A of 12-11-26: stacking follows the layers after every change."""
    below = _three(scene)
    upper = scene.layer_manager.add_layer("Upper")
    item = RectangleItem(QRectF(0, 0, 50, 50))
    scene.command_stack.push(AddItemCommand(scene, item, upper.layer_id))
    assert all(item.zValue() > other.zValue() for other in below)


def test_move_to_an_upper_layer_draws_in_front(scene: SnapScene) -> None:
    """Final display check of 12-11-26, step 13: the moved badge stayed in between."""
    bottom, middle, top = _three(scene)
    upper = scene.layer_manager.add_layer("Upper")
    scene.command_stack.push(MoveItemToLayerCommand(scene, [middle], upper.layer_id))
    assert middle.zValue() > top.zValue() > bottom.zValue()


def test_reordering_the_layers_reorders_what_draws_in_front(scene: SnapScene) -> None:
    from snapmock.commands.layer_commands import ReorderLayerCommand

    lm = scene.layer_manager
    lower = _three(scene)
    upper = lm.add_layer("Upper")
    item = RectangleItem(QRectF(0, 0, 50, 50))
    scene.command_stack.push(AddItemCommand(scene, item, upper.layer_id))
    scene.command_stack.push(ReorderLayerCommand(lm, upper.layer_id, 0))
    assert all(item.zValue() < other.zValue() for other in lower)

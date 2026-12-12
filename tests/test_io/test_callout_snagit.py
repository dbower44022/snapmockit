"""Callout tails through .snagx (Text & Callout PRD 4.18)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from PyQt6.QtCore import QPointF, QRectF

from snapmock.commands.add_item import AddItemCommand
from snapmock.config.constants import TailStyle
from snapmock.core.scene import SnapScene
from snapmock.io.snagit_reader import _convert_callout, load_snagx
from snapmock.io.snagit_writer import save_snagx
from snapmock.items.callout_item import CalloutItem


def _callout_objects(path: Path) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get("ToolMode") == "Callout":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.endswith(".json"):
                walk(json.loads(archive.read(name)))
    return found


def test_triangle_control_points_become_the_base_points(qapp: object) -> None:
    """The sample shape: ControlPoints = ratios, then the two base points (page coords)."""
    obj = {
        "ToolMode": "Callout",
        "PointsArray": ["635,726", "975,833"],
        "CalloutTails": ["690,1172"],
        "ControlPoints": ["0.945,0.935", "751,833", "782,833"],
        "TailStyle": "Triangle",
        "CalloutShape": "CTBalloon1",
    }
    item = _convert_callout(obj)
    g = item.tail_geometries()[0]
    start = item.mapToScene(g.start)
    end = item.mapToScene(g.end)
    xs = sorted([start.x(), end.x()])
    assert xs[0] == pytest.approx(751, abs=2)
    assert xs[1] == pytest.approx(782, abs=2)
    assert start.y() == pytest.approx(833, abs=2)
    assert not item.tail(0).auto_place
    assert item.mapToScene(item.tail_tip) == QPointF(690, 1172)


def test_remix_reads_as_curved_and_none_as_no_tails(qapp: object) -> None:
    base = {"ToolMode": "Callout", "PointsArray": ["0,0", "200,80"], "CalloutTails": ["100,200"]}
    remix = _convert_callout({**base, "TailStyle": "Remix", "ControlPoints": ["0,0"]})
    assert remix.tail_style == TailStyle.CURVED
    none = _convert_callout({**base, "TailStyle": "None"})
    assert none.tail_count == 0


def test_every_tail_is_written_and_read_back(qapp: object, tmp_path: Path) -> None:
    scene = SnapScene()
    layer = scene.layer_manager.active_layer
    assert layer is not None
    c = CalloutItem("Several", QRectF(100, 100, 200, 80), QPointF(150, 300))
    c.tails = [*c.tails, c.new_tail(QPointF(450, 140))]
    scene.command_stack.push(AddItemCommand(scene, c, layer.layer_id))
    path = tmp_path / "tails.snagx"
    save_snagx(scene, path)
    written = _callout_objects(path)
    assert len(written) == 1
    assert written[0]["CalloutTails"] == ["150,300", "450,140"]
    assert written[0]["TailStyle"] == "Triangle"
    assert len(written[0]["ControlPoints"]) == 3  # type: ignore[arg-type]
    loaded = [i for i in load_snagx(path).items() if isinstance(i, CalloutItem)]
    assert len(loaded) == 1
    assert loaded[0].tail_count == 2


SAMPLES = Path.home() / "Dropbox/Projects/Snagit_FOSS/Example Snag Files"


@pytest.mark.skipif(not SAMPLES.is_dir(), reason="sample .snagx files not on this machine")
def test_sample_callouts_load_with_their_tails(qapp: object) -> None:
    files = sorted(SAMPLES.glob("*.snagx"))
    checked = 0
    for path in files:
        if not _callout_objects(path):
            continue
        scene = load_snagx(path)
        for item in scene.items():
            if isinstance(item, CalloutItem):
                assert item.tail_count >= 1
                assert item.tail_geometries()[0].width >= 4.0
                checked += 1
        if checked >= 10:
            break
    assert checked > 0

"""Saved History PRD Section 8: every performance limit, measured (step 9).

Marked ``benchmark``: the normal suite skips them; run them with

    QT_QPA_PLATFORM=offscreen uv run pytest tests/test_history/test_benchmarks.py \\
        --benchmarks -s -p no:cacheprovider

Each prints its measurement, which the implementation notes record. A limit missed fails
the test: a stop for Doug, not a change to the limit.

Saves and opens are timed in a temporary folder under ``~/.cache``, with the working
copies there too: that is the disk the application writes to. On this machine ``/tmp``
is on a slower disk, which alone added about 100 ms to packing a 50 MB history.

The 4K images are drawn to look like a screenshot (flat panels, lines of text, a photo
area of noise), not pure noise, which no screenshot is and which no codec compresses.
"""

from __future__ import annotations

import os
import random
import statistics
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from snapmock.commands.add_item import AddItemCommand
from snapmock.commands.move_items import MoveItemsCommand
from snapmock.commands.raster_commands import RasterCutCommand
from snapmock.core.document import Document
from snapmock.core.scene import SnapScene
from snapmock.history.recorder import Recorder, wait_for_history
from snapmock.history.records import ObjectChange
from snapmock.history.restore import dependent_changes
from snapmock.history.store import HistoryStore
from snapmock.io.project_serializer import load_project, save_project
from snapmock.items.arrow_item import ArrowItem
from snapmock.items.raster_region_item import RasterRegionItem
from snapmock.items.rectangle_item import RectangleItem

pytestmark = pytest.mark.benchmark

UHD = (3840, 2160)


def _ms(seconds: float) -> float:
    return seconds * 1000.0


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[max(0, int(round(0.95 * len(ordered))) - 1)]


def _report(name: str, value_ms: float, limit_ms: float) -> None:
    print(f"\nBENCH {name}: {value_ms:.1f} ms (limit {limit_ms:.0f} ms)")


def screenshot(width: int, height: int, seed: int = 1) -> QImage:
    """A screenshot-like image: panels, text, and one photo area of noise."""
    rng = random.Random(seed)
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#f3f3f3"))
    painter = QPainter(image)
    for _ in range(40):
        painter.fillRect(
            rng.randrange(width), rng.randrange(height), rng.randrange(100, 900),
            rng.randrange(40, 500), QColor(rng.randrange(256), rng.randrange(256), 200),
        )  # fmt: skip
    painter.setFont(QFont("Sans", 14))
    painter.setPen(Qt.GlobalColor.black)
    for row in range(0, height, 28):
        painter.drawText(40, row + 20, f"Line {row // 28}: the quick brown fox {rng.random()}")
    noise = QImage(os.urandom(640 * 480 * 4), 640, 480, 640 * 4, QImage.Format.Format_RGB32)
    painter.drawImage(width - 700, height - 540, noise)
    painter.end()
    return image


def _add(scene: SnapScene, item: RasterRegionItem | ArrowItem | RectangleItem) -> None:
    layer = scene.layer_manager.active_layer
    assert layer is not None
    scene.command_stack.push(AddItemCommand(scene, item, layer.layer_id))


def _hook_time(recorder: Recorder) -> Callable[[], float]:
    """Wrap the recorder's command-stack hooks; gives a reader of their main-thread time."""
    spent = [0.0]
    for name in ("before_run", "after_push"):
        original = getattr(recorder, name)

        def timed(*args: object, _original: Callable[..., None] = original) -> None:
            start = time.perf_counter()
            _original(*args)
            spent[0] += time.perf_counter() - start

        setattr(recorder, name, timed)

    def read() -> float:
        value, spent[0] = spent[0], 0.0
        return value

    return read


@pytest.fixture()
def bench_dir(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A throwaway folder on the home disk, for the files and the working copies."""
    import shutil
    import tempfile

    from snapmock.history import store as store_module

    base = Path.home() / ".cache"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="snapmockit-bench-", dir=base))
    monkeypatch.setattr(store_module, "history_directory", lambda: folder / "history")
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture()
def doc(qapp: QApplication, bench_dir: Path) -> Document:
    document = Document(SnapScene(*UHD))
    yield document  # type: ignore[misc]
    document.dispose()


def test_recording_a_change_without_pixels(doc: Document) -> None:
    """5 ms at the 95th percentile, on the main thread."""
    items = [RectangleItem(QRectF(0, 0, 80, 50)) for _ in range(60)]
    for i, item in enumerate(items):
        item.setPos(QPointF(30 * i, 20 * (i % 9)))
        _add(doc.scene, item)
    wait_for_history()
    read = _hook_time(doc.history)
    samples = []
    for i in range(300):
        doc.scene.command_stack.push(MoveItemsCommand([items[i % 60]], QPointF(1, 0)))
        samples.append(_ms(read()))
    p95 = _p95(samples)
    _report("record, no pixels, p95", p95, 5)
    assert p95 <= 5


def test_recording_a_change_with_pixels_main_thread(doc: Document) -> None:
    """10 ms on the main thread; the rest off it."""
    read = _hook_time(doc.history)
    samples = []
    for seed in range(8):
        _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD, seed))))
        samples.append(_ms(read()))
        wait_for_history()
    worst = max(samples)
    _report("record, 4K pixels, main thread, worst of 8", worst, 10)
    assert worst <= 10


def test_a_change_with_pixels_is_committed_within_500_ms(doc: Document) -> None:
    samples = []
    for seed in range(5):
        pixmap = QPixmap.fromImage(screenshot(*UHD, seed))
        wait_for_history()
        start = time.perf_counter()
        _add(doc.scene, RasterRegionItem(pixmap))
        wait_for_history()
        samples.append(_ms(time.perf_counter() - start))
    worst = max(samples)
    _report("4K change committed, worst of 5", worst, 500)
    assert worst <= 500


def _fat_history(doc: Document, megabytes: int) -> None:
    """Pad the working copy with stored tiles to *megabytes*, as a long history would be."""
    doc.history.flush()
    store = doc.history.store
    assert store is not None
    with store._lock, store._conn:  # noqa: SLF001
        for i in range(megabytes * 4):
            blob = os.urandom(256 * 1024)
            store._conn.execute(  # noqa: SLF001
                "INSERT INTO tiles(hash, width, height, png) VALUES (?, 256, 256, ?)",
                (f"pad{i:06d}", blob),
            )


def _timed_save(scene: SnapScene, path: Path, history: Recorder | None) -> float:
    """One save, timed from a settled disk: a user's save does not follow 100 MB of other
    writes still in flight, which the first measurement of 12-04-26 did."""
    os.sync()
    time.sleep(0.3)
    start = time.perf_counter()
    save_project(scene, path, history=history)
    return _ms(time.perf_counter() - start)


def test_packing_a_50_mb_history(doc: Document, bench_dir: Path) -> None:
    """150 ms of extra save time."""
    _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD))))
    _fat_history(doc, 50)
    store = doc.history.store
    assert store is not None and store.size_bytes() >= 50 * 1024 * 1024
    doc.history.flush()
    extra = []
    for i in range(5):
        bare = _timed_save(doc.scene, bench_dir / f"bare{i}.smk", None)
        packed = _timed_save(doc.scene, bench_dir / f"packed{i}.smk", doc.history)
        print(f"BENCH-SAMPLE bare {bare:.0f} ms, with history {packed:.0f} ms")
        extra.append(packed - bare)
    median = statistics.median(extra)
    _report("extra save time, 50 MB history, median of 5", median, 150)
    assert median <= 150


def test_save_after_a_save_as_without_history(doc: Document, bench_dir: Path) -> None:
    """Not a PRD limit: the cost of decision B, the trim at every save of a file saved
    without its history, measured against the same 150 ms."""
    _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD))))
    _fat_history(doc, 50)
    doc.history.leave_history_out()
    _add(doc.scene, ArrowItem(QLineF(0, 0, 100, 40)))
    extra = []
    for i in range(3):
        bare = _timed_save(doc.scene, bench_dir / f"bare{i}.smk", None)
        packed = _timed_save(doc.scene, bench_dir / f"floor{i}.smk", doc.history)
        extra.append(packed - bare)
    median = statistics.median(extra)
    _report("extra save time with a file floor, 50 MB history, median of 3", median, 150)
    print(f"BENCH-INFO trim alone is included; limit not binding: {median:.1f} ms")


def test_open_shows_the_canvas_no_later(qapp: QApplication, bench_dir: Path) -> None:
    """No increase over today: the history loads after the canvas, off the main thread."""
    doc = Document(SnapScene(*UHD))
    _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD))))
    for i in range(40):
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50 + i, 20)))
    _fat_history(doc, 20)
    with_history = bench_dir / "with.smk"
    without = bench_dir / "without.smk"
    save_project(doc.scene, with_history, history=doc.history)
    save_project(doc.scene, without, history=None)
    doc.dispose()

    def opened(path: Path) -> float:
        start = time.perf_counter()
        opened_doc = Document(load_project(path), file_path=path)
        QApplication.processEvents()
        elapsed = _ms(time.perf_counter() - start)
        opened_doc.history.ensure_loaded()
        opened_doc.dispose()
        return elapsed

    plain_samples = [opened(without) for _ in range(7)]
    carried_samples = [opened(with_history) for _ in range(7)]
    print(f"BENCH-SAMPLE open without {[round(x) for x in plain_samples]}")
    print(f"BENCH-SAMPLE open with {[round(x) for x in carried_samples]}")
    plain = statistics.median(plain_samples)
    carried = statistics.median(carried_samples)
    _report(f"open until canvas, with history (without: {plain:.1f} ms)", carried, plain)
    # "No increase": within the run-to-run noise of 10% or 5 ms
    assert carried <= max(plain * 1.10, plain + 5)


def _undo_redo_by_record(doc: Document) -> tuple[float, float]:
    stack = doc.scene.command_stack
    stack._drop_all()  # noqa: SLF001
    wait_for_history()
    start = time.perf_counter()
    stack.undo()
    undo = _ms(time.perf_counter() - start)
    wait_for_history()
    start = time.perf_counter()
    stack.redo()
    redo = _ms(time.perf_counter() - start)
    return undo, redo


def test_undo_and_redo_by_record_without_pixels(doc: Document) -> None:
    """50 ms each."""
    _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD))))
    for i in range(50):
        _add(doc.scene, ArrowItem(QLineF(0, 0, 50 + i, 20)))
    worst = 0.0
    for _ in range(5):
        arrow = ArrowItem(QLineF(0, 0, 70, 30))
        _add(doc.scene, arrow)
        doc.scene.command_stack.push(MoveItemsCommand([arrow], QPointF(5, 5)))
        worst = max(worst, *_undo_redo_by_record(doc))
    _report("undo or redo by record, no pixels, worst of 5", worst, 50)
    assert worst <= 50


def test_undo_and_redo_by_record_with_pixels_on_4k(doc: Document) -> None:
    """200 ms each, on a 4K screenshot."""
    _add(doc.scene, RasterRegionItem(QPixmap.fromImage(screenshot(*UHD))))
    layer = doc.scene.layer_manager.active_layer
    assert layer is not None
    worst = 0.0
    for i in range(3):
        rect = QRectF(200 + 300 * i, 200, 400, 300)
        doc.scene.command_stack.push(RasterCutCommand(doc.scene, rect, QImage(), layer.layer_id))
        worst = max(worst, *_undo_redo_by_record(doc))
    _report("undo or redo by record, 4K pixels, worst of 3", worst, 200)
    assert worst <= 200


def test_the_dependency_check_over_10000_changes(tmp_path: Path, qapp: QApplication) -> None:
    """50 ms: the selective undo dependency check on a line of 10,000 changes."""
    store = HistoryStore(tmp_path / "long.db")
    rng = random.Random(7)
    parent = store.add_change(None, "Start of history", "base", [])
    line = [parent]
    state = {"x": 1}
    for i in range(10_000):
        objects = [
            ObjectChange("item", f"item{rng.randrange(400)}", state, {"x": i})
            for _ in range(rng.randrange(1, 3))
        ]
        unique = {o.key: o for o in objects}
        parent = store.add_change(parent, f"Change {i}", "edit", list(unique.values()))
        line.append(parent)
    samples = []
    for start_index in (1, 100, 5000):
        later = line[start_index:]
        start = time.perf_counter()
        dependent_changes(later, store.touched_keys(later))
        samples.append(_ms(time.perf_counter() - start))
    worst = max(samples)
    _report("dependency check over 10,000 changes, worst of 3", worst, 50)
    store.delete()
    assert worst <= 50

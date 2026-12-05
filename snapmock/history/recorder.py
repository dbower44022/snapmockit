"""The command stack hook that writes one change record per change (Saved History PRD 4).

Object states. An object state is the form a file uses (PRD 3.4): an item's serialized form,
a layer's ``layers.json`` entry, the manifest's canvas block with the active layer, and the
guide list. Layer membership lives in each item's state, as its ``layer_id`` and its place in
the layer (``layer_index``); a layer's state leaves its member list out and records its own
place in the stack (``stack_index``) instead (PRD 4.5). Places are recorded so a restore can
put an object back where it was, but a change that only shifts a neighbour's place does not
change that neighbour: :func:`comparable` leaves them out.

Recording. A :class:`Recorder` belongs to one open document. It keeps a model of the
document as history knows it: the last recorded state of each object. A change's before
states come from that model, which is the state the previous change left; its after states
are read from the scene once the command has run (implementation notes 5.1). An object the
model does not hold is looked up in the database. The main thread only reads states; one
background thread cuts images into tiles, hashes them, and writes each change record in its
own transaction, in order (PRD 5.2). Editing never waits for history.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import uuid
import weakref
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap

from snapmock.history import store as store_module
from snapmock.history.packing import archive_state_hash, extract_history, has_history
from snapmock.history.records import (
    CANVAS_KEY,
    GUIDES_KEY,
    ChangeKind,
    ObjectChange,
    ObjectKey,
    State,
    canonical_json,
    item_key,
    layer_key,
    now_iso,
    unique,
)
from snapmock.history.store import (
    HISTORY_FORMAT_VERSION,
    META_CURRENT_CHANGE,
    META_DOCUMENT_ID,
    META_DOCUMENT_PATH,
    META_OWNER_PID,
    META_SAVED_CHANGE,
    META_SAVED_STATE_HASH,
    META_SENSITIVE_SUPPRESSED,
    HistoryStore,
    new_document_id,
)
from snapmock.history.tiles import split

if TYPE_CHECKING:
    from snapmock.core.command_stack import BaseCommand
    from snapmock.core.layer import Layer
    from snapmock.core.scene import SnapScene
    from snapmock.items.base_item import SnapGraphicsItem

log = logging.getLogger(__name__)

POSITION_FIELDS = ("layer_index", "stack_index")
"""The fields that record where an object sits among its neighbours."""

BASE_DESCRIPTION = "Start of history"
"""The base change's description, as the history panel shows it."""

OUTSIDE_CHANGE_NOTICE = (
    "This file was changed outside Snapmockit; earlier history can't be undone."
)
NEWER_FORMAT_NOTICE = (
    "This file's history was saved by a newer Snapmockit. It is kept in the file unless you "
    "save, and can't be used here."
)

PACK_SUFFIX = ".pack"


# ---- object states -------------------------------------------------------------------


def item_state(
    scene: SnapScene, item: SnapGraphicsItem, images: ImageCache | None = None
) -> State:
    """A top-level item's state: its serialized form plus its place in its layer.

    With *images*, pixel fields hold :class:`ImageRef` objects in place of a PNG."""
    state = item.serialize() if images is None else images.convert(item.history_state())
    layer = scene.layer_manager.layer_by_id(item.layer_id)
    ids = layer.item_ids if layer is not None else []
    state["layer_index"] = ids.index(item.item_id) if item.item_id in ids else -1
    return state


def layer_state(scene: SnapScene, layer: Layer) -> State:
    """A layer's state: its ``layers.json`` entry without its members, plus its place in
    the stack."""
    from snapmock.io.project_serializer import layer_entry

    state = layer_entry(layer)
    state.pop("item_ids", None)
    state["stack_index"] = scene.layer_manager.index_of(layer.layer_id)
    return state


def canvas_state(scene: SnapScene) -> State:
    """The canvas: the manifest's canvas block and the active layer."""
    from snapmock.io.project_serializer import canvas_entry

    return {"canvas": canvas_entry(scene), "active_layer_id": scene.layer_manager.active_layer_id}


def guides_state(scene: SnapScene) -> State:
    return {"guides": [g.to_dict() for g in scene.guides]}


def top_level_items(scene: SnapScene) -> dict[str, SnapGraphicsItem]:
    return {item.item_id: item for item in scene.annotation_items()}


def capture(
    scene: SnapScene,
    key: ObjectKey,
    items: dict[str, SnapGraphicsItem] | None = None,
    images: ImageCache | None = None,
) -> State | None:
    """The state of the object *key* names, or None when the document has no such object.

    *items* is :func:`top_level_items`, passed when many objects are captured at once."""
    kind, object_id = key
    if kind == "canvas":
        return canvas_state(scene)
    if kind == "guides":
        return guides_state(scene)
    if kind == "layer":
        layer = scene.layer_manager.layer_by_id(object_id)
        return None if layer is None else layer_state(scene, layer)
    found = (items if items is not None else top_level_items(scene)).get(object_id)
    return None if found is None else item_state(scene, found, images)


def document_keys(scene: SnapScene) -> list[ObjectKey]:
    """Every object of the document: the canvas, the guide set, each layer, each top-level
    item."""
    keys: list[ObjectKey] = [CANVAS_KEY, GUIDES_KEY]
    keys.extend(layer_key(layer.layer_id) for layer in scene.layer_manager.layers)
    keys.extend(item_key(item.item_id) for item in scene.annotation_items())
    return keys


def snapshot(scene: SnapScene, images: ImageCache | None = None) -> dict[ObjectKey, State]:
    """The state of every object of the document."""
    items = top_level_items(scene)
    states: dict[ObjectKey, State] = {}
    for key in document_keys(scene):
        state = capture(scene, key, items, images)
        if state is not None:
            states[key] = state
    return states


def comparable(state: State | None) -> State | None:
    """*state* without its position fields: what a change to the object itself changes."""
    if state is None:
        return None
    return {k: v for k, v in state.items() if k not in POSITION_FIELDS}


def is_sensitive(command: BaseCommand) -> bool:
    """A change that destroys pixels or bakes live items into pixels (PRD 1.5, 11 question
    3): Flatten All, Merge Down, Merge Visible, a crop, and Delete or Cut on a marquee."""
    from snapmock.commands.macro_command import MacroCommand
    from snapmock.commands.merge_commands import MergeLayersCommand
    from snapmock.commands.raster_commands import CropCanvasCommand, RasterCutCommand

    if isinstance(command, MergeLayersCommand | CropCanvasCommand | RasterCutCommand):
        return True
    if isinstance(command, MacroCommand):
        return any(is_sensitive(part) for part in command._commands)  # noqa: SLF001
    return False


# ---- images ----------------------------------------------------------------------------


class ImageRef:
    """An image inside a state on its way to the tiles table. The main thread hands over
    the pixels; the worker cuts, hashes, and stores them once, then keeps only the grid."""

    __slots__ = ("_grid", "_image")

    def __init__(self, image: QImage) -> None:
        self._image: QImage | None = image
        self._grid: dict[str, Any] | None = None

    def resolve(self, store: HistoryStore) -> dict[str, Any]:
        """The tile grid, storing the tiles the first time. Worker thread only."""
        if self._grid is None:
            image = self._image if self._image is not None else QImage()
            grid, tiles = split(image)
            store.put_tiles(tiles)
            self._grid = grid.to_json()
            self._image = None
        return self._grid


class ImageCache:
    """One :class:`ImageRef` per distinct pixmap or image, by Qt's cache key, so an image
    that did not change is never cut and hashed again."""

    LIMIT = 256

    def __init__(self) -> None:
        self._refs: OrderedDict[tuple[str, int], ImageRef] = OrderedDict()

    def ref(self, value: QPixmap | QImage) -> ImageRef:
        tag = "p" if isinstance(value, QPixmap) else "i"
        key = (tag, int(value.cacheKey()))
        found = self._refs.get(key)
        if found is None:
            image = value.toImage() if isinstance(value, QPixmap) else QImage(value)
            found = ImageRef(image)
            self._refs[key] = found
            if len(self._refs) > self.LIMIT:
                self._refs.popitem(last=False)
        else:
            self._refs.move_to_end(key)
        return found

    def convert(self, value: Any) -> Any:
        """*value* with every non-null pixmap or image replaced by its :class:`ImageRef`; a
        null one becomes None."""
        if isinstance(value, QPixmap | QImage):
            return None if value.isNull() else self.ref(value)
        if isinstance(value, dict):
            return {k: self.convert(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.convert(v) for v in value]
        return value


def encode(value: Any, store: HistoryStore) -> Any:
    """*value* as JSON can hold it: every :class:`ImageRef` becomes its tile grid."""
    if isinstance(value, ImageRef):
        return value.resolve(store)
    if isinstance(value, dict):
        return {k: encode(v, store) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v, store) for v in value]
    return value


# ---- the worker ------------------------------------------------------------------------


class _Worker:
    """One background thread, shared by every recorder, that runs jobs in order."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()

    def submit(self, job: Callable[[], None]) -> None:
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="snapmock-history", daemon=True
                )
                self._thread.start()
        self._jobs.put(job)

    def wait(self) -> None:
        """Block until every job submitted so far has run."""
        done = threading.Event()
        self.submit(done.set)
        done.wait()

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                job()
            except Exception:  # noqa: BLE001
                log.exception("saved history job failed")


WORKER = _Worker()


def wait_for_history() -> None:
    """Block until every history job submitted so far has run (tests, packing)."""
    WORKER.wait()


# ---- the recorder ----------------------------------------------------------------------


class _Lazy:
    """Marks a before state the model does not hold: the worker reads it from the database."""


LAZY = _Lazy()


class Recorder(QObject):
    """The saved history of one open document: its working copy and its change records.

    Signals
    -------
    notice(str)
        A message for the status bar, such as the outside-change message of PRD 5.6.
    """

    notice = pyqtSignal(str)
    _loaded = pyqtSignal()

    def __init__(self, scene: SnapScene) -> None:
        super().__init__()
        self._scene = scene
        self._store: HistoryStore | None = None
        self._images = ImageCache()
        self._model: dict[ObjectKey, Any] = {}
        self._current: int | None = None
        self._next_id = 1
        self._ids: weakref.WeakKeyDictionary[BaseCommand, int] = weakref.WeakKeyDictionary()
        self._keys: dict[int, list[ObjectKey]] = {}
        # Every change's parent, description and kind, and each change's children: undo
        # and redo name and walk the history from these without waiting on the database
        self._info: dict[int, tuple[int | None, str, str]] = {}
        self._children: dict[int | None, list[int]] = {}
        # Each change's time, sensitive flag and the changes a selective undo undid: what
        # the history panel shows (PRD 2.2, 2.3); thumbnails, drawn for the panel, are
        # kept here in memory only and never reach a file
        self._when: dict[int, str] = {}
        self._sensitive: set[int] = set()
        self._undoes: dict[int, tuple[int, ...]] = {}
        self.thumbnails: dict[int, QImage] = {}
        self._suppressed_through = 0
        self._pending_load: Callable[[], None] | None = None
        # Save As with Include History unchecked (step 7, decision B): the change the
        # bound file's history starts at, and the newest change id at that moment
        self._floor: tuple[int, int] | None = None
        self._clean: int | None = None
        self._pending_keys: list[ObjectKey] = []
        self._document_id = ""
        self._ready = threading.Event()
        self._load_result: dict[str, Any] | None = None
        self._load_finished = False
        self._closed = False
        self.last_notice = ""
        self._loaded.connect(self._finish_load)

    # ---- starting ----

    @classmethod
    def for_new_document(
        cls, scene: SnapScene, document_id: str | None = None, document_path: Path | None = None
    ) -> Recorder:
        """A history that starts now, from the scene as it stands (PRD 4.3)."""
        recorder = cls(scene)
        recorder._start_fresh(document_id or new_document_id(), document_path)
        recorder._attach()
        return recorder

    @classmethod
    def for_file(cls, scene: SnapScene, path: Path) -> Recorder:
        """The history of a document just opened from *path* (PRD 3.6, 5.1, 5.6).

        A ``.smk`` file that carries history continues it; any other file starts one."""
        if path.suffix.lower() != ".smk":
            return cls.for_new_document(scene, document_path=path)
        try:
            with zipfile.ZipFile(path, "r") as zf:
                import json

                manifest = json.loads(zf.read("manifest.json"))
                carried = has_history(zf)
        except (OSError, zipfile.BadZipFile, KeyError, ValueError):
            return cls.for_new_document(scene, document_path=path)
        if not isinstance(manifest, dict):
            manifest = {}
        raw_id = manifest.get("document_id")
        document_id = raw_id if isinstance(raw_id, str) and len(raw_id) == 32 else None
        version = manifest.get("history_format_version", HISTORY_FORMAT_VERSION)
        if not carried:
            return cls.for_new_document(scene, document_id, path)
        if not isinstance(version, int) or version > HISTORY_FORMAT_VERSION:
            recorder = cls.for_new_document(scene, document_id, path)
            recorder._announce(NEWER_FORMAT_NOTICE)
            return recorder
        recorder = cls(scene)
        recorder._document_id = document_id or ""
        recorder._start_from_file(path)
        recorder._attach()
        return recorder

    @classmethod
    def for_recovery(cls, scene: SnapScene, store: HistoryStore) -> Recorder:
        """Adopt the working copy a session that did not close cleanly left behind (PRD
        2.8): *scene* already shows its current change. The document is unsaved unless
        the current change is the one last saved."""
        recorder = cls(scene)
        recorder._store = store
        store.set_meta(META_OWNER_PID, str(os.getpid()))
        recorder._document_id = store.document_id
        recorder._next_id = store.max_change_id() + 1
        for change_id, parent, description, kind in store.change_index():
            recorder._note(change_id, parent, description, kind)
        for change_id, created_at, sensitive, undoes in store.change_details():
            recorder._detail(change_id, created_at, sensitive, undoes)
        recorder._suppressed_through = store.get_meta_int(META_SENSITIVE_SUPPRESSED) or 0
        recorder._current = store.get_meta_int(META_CURRENT_CHANGE)
        saved = store.get_meta_int(META_SAVED_CHANGE)
        recorder._clean = saved if saved in recorder._info else None
        recorder._floor = parse_floor(store.get_meta(META_FILE_FLOOR))
        recorder._load_finished = True
        recorder._ready.set()
        recorder._attach()
        return recorder

    def _attach(self) -> None:
        self._scene.command_stack.set_recorder(self)

    def _start_fresh(self, document_id: str, document_path: Path | None) -> None:
        self._document_id = document_id
        directory = store_module.history_directory()

        def create() -> None:
            self._store = HistoryStore.create_working_copy(document_id, directory)
            if document_path is not None:
                self._store.set_meta(META_DOCUMENT_PATH, str(document_path))

        WORKER.submit(create)
        self._load_finished = True
        self._record_base(parent=None)
        WORKER.submit(self._ready.set)

    def _start_from_file(self, path: Path) -> None:
        directory = store_module.history_directory()

        def load() -> None:
            result: dict[str, Any] = {}
            try:
                # The saved state check reads items.json again, megabytes for a large
                # screenshot: here, off the main thread (step 9, decision A)
                with zipfile.ZipFile(path, "r") as zf:
                    file_hash = archive_state_hash(zf)
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / f"{uuid.uuid4().hex}{store_module.WORKING_COPY_SUFFIX}"
                extract_history(path, target)
                store = HistoryStore(target)
                store.set_meta(META_OWNER_PID, str(os.getpid()))
                store.set_meta(META_DOCUMENT_PATH, str(path))
                # A floor belongs to the session that set it, not to the file
                store.set_meta(META_FILE_FLOOR, "")
                if not store.document_id:
                    store.set_meta(META_DOCUMENT_ID, self._document_id or new_document_id())
                self._store = store
                result["document_id"] = store.document_id
                result["next_id"] = store.max_change_id() + 1
                saved = store.get_meta_int(META_SAVED_CHANGE)
                matches = saved is not None and store.get_meta(META_SAVED_STATE_HASH) == file_hash
                result["saved"] = saved if matches else None
                result["changes"] = store.change_index()
                result["details"] = store.change_details()
                result["suppressed"] = store.get_meta_int(META_SENSITIVE_SUPPRESSED) or 0
            except Exception:  # noqa: BLE001
                log.exception("could not read the history of %s", path)
                result = {"failed": True}
            self._load_result = result
            self._ready.set()
            self._loaded.emit()

        # Step 9, decision A: the copy starts once the event loop has drawn the canvas,
        # so it does not compete with the open (PRD 8, "no increase"); anything that needs
        # the history before then starts it at once
        self._pending_load = load
        QTimer.singleShot(0, self._submit_load)

    def _submit_load(self) -> None:
        load = self._pending_load
        if load is not None:
            self._pending_load = None
            WORKER.submit(load)

    def _finish_load(self) -> None:
        """Main thread: take what the worker read from the file (PRD 5.6)."""
        if self._load_finished or self._load_result is None:
            return
        self._load_finished = True
        result = self._load_result
        if result.get("failed"):
            # The file's history can't be read: start one from the document as it is
            self._start_fresh(self._document_id or new_document_id(), None)
            return
        self._document_id = str(result["document_id"])
        self._next_id = int(result["next_id"])
        for change_id, parent, description, kind in result["changes"]:
            self._note(change_id, parent, description, kind)
        for change_id, created_at, sensitive, undoes in result.get("details", []):
            self._detail(change_id, created_at, sensitive, undoes)
        self._suppressed_through = int(result.get("suppressed", 0))
        saved = result["saved"]
        if saved is None:
            # Changed outside Snapmockit, or never saved here: a new base change records
            # the file's actual state and Undo stops at it
            self._record_base(parent=None)
            self._announce(OUTSIDE_CHANGE_NOTICE)
        else:
            self._current = int(saved)
            self._write_current()
        self._clean = self._current
        # Undo and Redo name the file's changes now that they are known
        if self._scene.command_stack.recorder is self:
            self._scene.command_stack.refresh()

    def ensure_loaded(self) -> None:
        """Wait for the file's history to be read, then take it (main thread)."""
        if not self._load_finished:
            self._submit_load()
            self._ready.wait()
            self._finish_load()

    def _announce(self, text: str) -> None:
        self.last_notice = text
        self.notice.emit(text)

    # ---- facts ----

    @property
    def document_id(self) -> str:
        self.ensure_loaded()
        return self._document_id

    @property
    def current_change_id(self) -> int | None:
        self.ensure_loaded()
        return self._current

    @property
    def store(self) -> HistoryStore | None:
        """The working copy, once the worker has opened it. Wait with :meth:`flush` first."""
        return self._store

    def flush(self) -> None:
        """Wait until every change record so far is written."""
        self.ensure_loaded()
        WORKER.wait()

    # ---- recording ----

    def _capture_after(self, keys: list[ObjectKey]) -> dict[ObjectKey, Any]:
        items = top_level_items(self._scene)
        return {k: capture(self._scene, k, items, self._images) for k in keys}

    def _record_base(self, parent: int | None) -> int:
        """Record the state of every object as a base change (PRD 4.3)."""
        keys = document_keys(self._scene)
        after = self._capture_after(keys)
        self._model = dict(after)
        change_id = self._next_id
        self._next_id += 1
        self._current = change_id
        self._clean = change_id
        self._note(change_id, parent, BASE_DESCRIPTION, "base")
        created_at = now_iso()
        self._detail(change_id, created_at, False, ())
        self._keys[change_id] = keys

        def write() -> None:
            store = self._require_store()
            objects = [
                ObjectChange(kind, object_id, None, encode(after[(kind, object_id)], store))
                for kind, object_id in keys
                if after[(kind, object_id)] is not None
            ]
            store.add_change(
                parent, BASE_DESCRIPTION, "base", objects, created_at=created_at,
                change_id=change_id,
            )  # fmt: skip
            store.set_meta(META_CURRENT_CHANGE, str(change_id))

        WORKER.submit(write)
        return change_id

    def _require_store(self) -> HistoryStore:
        if self._store is None:
            raise RuntimeError("the history store is not open")
        return self._store

    def before_run(self, command: BaseCommand) -> None:
        """The command stack is about to run *command*: note what it says it will touch."""
        if self._closed:
            return
        self._pending_keys = list(command.touched_objects())

    def after_push(self, command: BaseCommand, merged_into: BaseCommand | None) -> None:
        """*command* ran as a new change, or merged into *merged_into* (PRD 4.1, 4.2)."""
        if self._closed:
            return
        self.ensure_loaded()
        keys = unique([*self._pending_keys, *command.touched_objects()])
        self._pending_keys = []
        after = self._capture_after(keys)
        before = {k: self._model.get(k, LAZY) for k in keys}
        self._model.update(after)
        open_id = self._ids.get(merged_into) if merged_into is not None else None
        if open_id is not None and open_id == self._current:
            self._ids[command] = open_id
            known = self._keys.setdefault(open_id, [])
            fresh = [k for k in keys if k not in known]
            known.extend(fresh)
            parent = self._parent(open_id)
            description = merged_into.description if merged_into is not None else None
            if description is not None:
                self._note(open_id, parent, description, "edit")
            WORKER.submit(lambda: self._write_update(open_id, parent, keys, fresh, before, after,
                                                     description))  # fmt: skip
            return
        change_id = self._next_id
        self._next_id += 1
        parent = self._current
        self._ids[command] = change_id
        self._keys[change_id] = keys
        description = command.description
        # A selective undo pushed from the history panel says which changes it undoes
        undoes = tuple(getattr(command, "undoes", ()))
        kind: ChangeKind = "selective_undo" if undoes else "edit"
        self._note(change_id, parent, description, kind)
        self._current = change_id
        sensitive = is_sensitive(command)
        created_at = now_iso()
        self._detail(change_id, created_at, sensitive, undoes)
        WORKER.submit(
            lambda: self._write_change(
                change_id,
                parent,
                description,
                sensitive,
                keys,
                before,
                after,
                kind=kind,
                undoes=undoes,
                created_at=created_at,
            )  # fmt: skip
        )

    def after_undo(self, command: BaseCommand) -> None:
        """An in-memory command was undone by its own ``undo()`` (PRD 4.4)."""
        change_id = self._ids.get(command)
        if self._closed or change_id is None:
            return
        self._forget(change_id)
        self._current = self._parent(change_id)
        self._write_current()

    def after_redo(self, command: BaseCommand) -> None:
        """An in-memory command was redone by its own ``redo()``."""
        change_id = self._ids.get(command)
        if self._closed or change_id is None:
            return
        self._forget(change_id)
        self._current = change_id
        self._write_current()

    # ---- the change index ----

    def _note(self, change_id: int, parent: int | None, description: str, kind: str) -> None:
        known = self._info.get(change_id)
        self._info[change_id] = (parent, description, kind)
        if known is None:
            self._children.setdefault(parent, []).append(change_id)

    def _detail(
        self, change_id: int, created_at: str, sensitive: bool, undoes: tuple[int, ...]
    ) -> None:
        self._when[change_id] = created_at
        if sensitive:
            self._sensitive.add(change_id)
        if undoes:
            self._undoes[change_id] = tuple(undoes)

    def _parent(self, change_id: int) -> int | None:
        info = self._info.get(change_id)
        return None if info is None else info[0]

    def description_of(self, change_id: int) -> str:
        info = self._info.get(change_id)
        return "" if info is None else info[1]

    def kind_of(self, change_id: int) -> str:
        info = self._info.get(change_id)
        return "" if info is None else info[2]

    def newest_child(self, change_id: int | None) -> int | None:
        """The change Redo reaches from *change_id*: its newest child (PRD 4.4)."""
        children = self._children.get(change_id)
        return max(children) if children else None

    def current_line(self) -> list[int]:
        """The changes from the base change to the current one, oldest first."""
        line: list[int] = []
        change_id = self._current
        while change_id is not None:
            line.append(change_id)
            change_id = self._parent(change_id)
        line.reverse()
        return line

    def redo_line(self) -> list[int]:
        """The changes Redo reaches from the current one, nearest first (PRD 2.2)."""
        line: list[int] = []
        change_id = self.newest_child(self._current)
        while change_id is not None:
            line.append(change_id)
            change_id = self.newest_child(change_id)
        return line

    @property
    def loaded(self) -> bool:
        """The file's history has been read; until then the panel has nothing to list."""
        return self._load_finished and not self._closed

    def created_at(self, change_id: int) -> str:
        return self._when.get(change_id, "")

    def is_sensitive_change(self, change_id: int) -> bool:
        return change_id in self._sensitive

    def undone_later(self, change_id: int) -> bool:
        """A selective undo after *change_id*, on the line to the current change, already
        undid it (kickoff silence 4: Undo This Change is then refused)."""
        line = self.current_line()
        if change_id not in line:
            return False
        later = line[line.index(change_id) + 1 :]
        return any(change_id in self._undoes.get(c, ()) for c in later)

    def dependents(self, change_id: int) -> list[int]:
        """The dependent changes of *change_id* on the current line (PRD 4.5)."""
        from snapmock.history.restore import dependent_changes

        self.flush()
        line = self.current_line()
        if change_id not in line:
            return []
        later = line[line.index(change_id) :]
        keys = self._require_store().touched_keys(later)
        return dependent_changes(later, keys)

    def selective_undo(self, change_id: int, dependents: list[int]) -> BaseCommand | None:
        """The command that undoes *change_id* and *dependents* as one new change (PRD
        2.3): each object goes back to its state before the first of them that touched
        it. Push it after the commands held in memory are released."""
        from snapmock.history.restore import RestoreStatesCommand

        self.flush()
        store = self._require_store()
        group = [change_id, *dependents]
        first_before: dict[ObjectKey, State | None] = {}
        for member in group:
            for obj in store.change_objects(member):
                first_before.setdefault(obj.key, obj.before)
        if not first_before:
            return None
        objects = [
            ObjectChange(key[0], key[1], before, store.latest_state(key[0], key[1],
                                                                    self._current)[1])
            for key, before in first_before.items()
        ]  # fmt: skip
        description = f"Undo {self.description_of(change_id)}"
        if dependents:
            count = len(dependents)
            description += f" and {count} Later Change{'s' if count != 1 else ''}"
        return RestoreStatesCommand(
            self._scene, objects, description, store.tile_image, undoes=tuple(group)
        )

    def states_at(self, change_id: int) -> list[tuple[ObjectKey, State]]:
        """Every object after *change_id*, to rebuild that point off screen (thumbnails)."""
        self.flush()
        return self._require_store().states_at(change_id)

    def tile_image(self, digest: str) -> QImage | None:
        return self._require_store().tile_image(digest)

    # ---- privacy (PRD 2.4, 2.5, 2.7) ----

    def change_count(self) -> int:
        """The changes on the current branch up to the current one, the base change not
        counted: the history indicator's number (PRD 2.4)."""
        return max(0, len(self.current_line()) - 1) if self.loaded else 0

    def removable_count(self) -> int:
        """Every change Clear History removes, on any branch, the base change not counted."""
        return max(0, len(self._info) - 1) if self.loaded else 0

    def branch_is_sensitive(self) -> bool:
        """The current branch, redo changes included, holds a sensitive change (PRD 2.4)."""
        return any(c in self._sensitive for c in (*self.current_line(), *self.redo_line()))

    def needs_sensitive_prompt(self) -> bool:
        """The history a save writes holds a sensitive change that "Don't Ask Again" does
        not cover: one newer than the newest sensitive change when it was chosen (PRD
        2.7). With a file floor, only the changes made after it are written."""
        self.ensure_loaded()
        floor = self._suppressed_through
        if self._floor is not None:
            floor = max(floor, self._floor[1])
        return any(c > floor for c in self._sensitive)

    def suppress_sensitive_prompt(self) -> None:
        """Don't Ask Again for This File: covers the sensitive changes that exist now."""
        self.ensure_loaded()
        self._suppressed_through = max(self._sensitive, default=0)
        value = str(self._suppressed_through)
        WORKER.submit(lambda: self._require_store().set_meta(META_SENSITIVE_SUPPRESSED, value))

    def sensitive_cut_point(self) -> int | None:
        """Where Remove History Before the Flatten cuts: the newest sensitive change on the
        line to the current change, or the current change when the sensitive changes are
        all on abandoned branches or undone (decided in step 7)."""
        line = self.current_line()
        found = [c for c in line if c in self._sensitive]
        return found[-1] if found else self._current

    def remove_before_sensitive(self) -> None:
        """Remove History Before the Flatten (PRD 2.7)."""
        cut = self.sensitive_cut_point()
        if cut is not None:
            self.cut_at(cut, keep_later=True)

    def leave_history_out(self) -> None:
        """Save As with Include History unchecked (PRD 2.6; step 7, decision B): the file
        about to be bound gets a history of only the state now, and every later save to
        it keeps only the changes made after this point. The open document keeps its
        whole history."""
        self.ensure_loaded()
        if self._current is not None:
            self._set_floor((self._current, self._next_id - 1))

    def include_history(self) -> None:
        """Save As with Include History checked: the file gets the whole history again."""
        self._set_floor(None)

    def _set_floor(self, floor: tuple[int, int] | None) -> None:
        """Keep the floor in the working copy too, so crash recovery keeps it."""
        self._floor = floor
        value = "" if floor is None else f"{floor[0]}:{floor[1]}"
        WORKER.submit(lambda: self._require_store().set_meta(META_FILE_FLOOR, value))

    @property
    def file_floor(self) -> int | None:
        return None if self._floor is None else self._floor[0]

    @property
    def floor_state(self) -> tuple[int, int] | None:
        """The file floor as it stands, to put back if a Save As does not happen."""
        return self._floor

    def restore_floor(self, state: tuple[int, int] | None) -> None:
        self._set_floor(state)

    def _floor_point(self) -> int | None:
        """Where a save with a file floor cuts: at the floor while the current change
        follows it through changes made after it; otherwise at the current change, so an
        undo past the floor saves a history that starts at the state shown."""
        if self._floor is None:
            return None
        point, above = self._floor
        line = self.current_line()
        if point in line and all(c > above for c in line[line.index(point) + 1 :]):
            return point
        return self._current

    def clear_history(self) -> None:
        """File > Clear History (PRD 2.5): the current state becomes the only change."""
        if self._current is not None:
            self.cut_at(self._current, keep_later=False)

    def cut_at(self, change_id: int, *, keep_later: bool) -> None:
        """Make *change_id* the base change and delete what comes before it, in the
        working copy now; the file follows at the next save. The commands held in memory
        are released, since their changes may be gone."""
        self.flush()
        store = self._require_store()
        store.cut_at(change_id, BASE_DESCRIPTION, keep_later=keep_later)
        self._reload_index()
        self._current = change_id if self._current not in self._info else self._current
        self._write_current()
        self._refresh_stack()

    def _refresh_stack(self) -> None:
        stack = self._scene.command_stack
        if stack.recorder is self:
            stack.refresh()

    def _reload_index(self) -> None:
        """Read the change index again after changes were deleted (a cut, pruning). The
        commands held in memory are released, since their changes may be gone."""
        stack = self._scene.command_stack
        if stack.recorder is self:
            stack.release_memory()
        store = self._require_store()
        self._info.clear()
        self._children.clear()
        self._when.clear()
        self._sensitive.clear()
        self._undoes.clear()
        self._keys.clear()
        self._model.clear()
        for found, parent, description, kind in store.change_index():
            self._note(found, parent, description, kind)
        for found, created_at, sensitive, undoes in store.change_details():
            self._detail(found, created_at, sensitive, undoes)
        self.thumbnails = {k: v for k, v in self.thumbnails.items() if k in self._info}
        # The file still holds the old history until the next save, so the document is
        # unsaved whether or not its saved change survived the cut
        self._clean = None

    # ---- undo and redo by change record (PRD 4.4) ----

    def can_undo_record(self) -> bool:
        if self._closed or not self._load_finished:
            return False
        current = self._current
        return current is not None and self.kind_of(current) not in ("", "base")

    def can_redo_record(self) -> bool:
        if self._closed or not self._load_finished:
            return False
        return self.newest_child(self._current) is not None

    def undo_record_text(self) -> str:
        current = self._current
        return (
            self.description_of(current) if current is not None and self.can_undo_record() else ""
        )

    def redo_record_text(self) -> str:
        child = self.newest_child(self._current) if self.can_redo_record() else None
        return "" if child is None else self.description_of(child)

    def undo_record(self) -> None:
        """Undo the current change by applying its before states."""
        if not self.can_undo_record() or self._current is None:
            return
        change_id = self._current
        self._navigate(change_id, to_before=True)
        self._current = self._parent(change_id)
        self._write_current()

    def redo_record(self) -> None:
        """Redo the newest child of the current change by applying its after states."""
        child = self.newest_child(self._current) if self.can_redo_record() else None
        if child is None:
            return
        self._navigate(child, to_before=False)
        self._current = child
        self._write_current()

    def _navigate(self, change_id: int, *, to_before: bool) -> None:
        from snapmock.history.restore import RestoreStatesCommand

        self.flush()
        store = self._require_store()
        record = store.change(change_id)
        if record is None:
            return
        command = RestoreStatesCommand(
            self._scene,
            list(record.objects),
            record.description,
            store.tile_image,
            to_before=to_before,
        )
        command.redo()
        for obj in record.objects:
            self._model.pop(obj.key, None)

    # ---- unsaved changes ----

    @property
    def is_dirty(self) -> bool:
        """The document differs from its last save: the current change is not the saved
        one. Works across in-memory commands and change records alike."""
        self.ensure_loaded()
        return self._current != self._clean

    def mark_clean(self) -> None:
        self.ensure_loaded()
        self._clean = self._current

    def _forget(self, change_id: int) -> None:
        """Drop the model's states for a change's objects; the next change that touches
        them reads them from the database, which holds them exactly."""
        for key in self._keys.get(change_id, []):
            self._model.pop(key, None)

    def _write_current(self) -> None:
        current = self._current

        def write() -> None:
            self._require_store().set_meta(
                META_CURRENT_CHANGE, "" if current is None else str(current)
            )

        WORKER.submit(write)

    # ---- worker jobs ----

    def _before_json(
        self, store: HistoryStore, key: ObjectKey, value: Any, parent: int | None
    ) -> Any:
        if value is LAZY:
            _found, value = store.latest_state(key[0], key[1], parent)
        return encode(value, store)

    def _write_change(
        self,
        change_id: int,
        parent: int | None,
        description: str,
        sensitive: bool,
        keys: list[ObjectKey],
        before: dict[ObjectKey, Any],
        after: dict[ObjectKey, Any],
        *,
        kind: ChangeKind = "edit",
        undoes: tuple[int, ...] = (),
        created_at: str | None = None,
    ) -> None:
        store = self._require_store()
        objects: list[ObjectChange] = []
        for key in keys:
            old = self._before_json(store, key, before[key], parent)
            new = encode(after[key], store)
            if _same(old, new):
                continue
            objects.append(ObjectChange(key[0], key[1], old, new))
        store.add_change(
            parent, description, kind, objects, sensitive=sensitive, undoes=undoes,
            created_at=created_at, change_id=change_id,
        )  # fmt: skip
        store.set_meta(META_CURRENT_CHANGE, str(change_id))

    def _write_update(
        self,
        change_id: int,
        parent: int | None,
        keys: list[ObjectKey],
        fresh: list[ObjectKey],
        before: dict[ObjectKey, Any],
        after: dict[ObjectKey, Any],
        description: str | None,
    ) -> None:
        store = self._require_store()
        recorded = {o.key: o for o in store.change_objects(change_id)}
        objects: list[ObjectChange] = []
        for key in keys:
            new = encode(after[key], store)
            if key in recorded:
                objects.append(ObjectChange(key[0], key[1], recorded[key].before, new))
                continue
            if key not in fresh:
                # Declared by the open change but unchanged by it; compare with the state
                # the line held before the change
                old = store.latest_state(key[0], key[1], parent)[1]
            else:
                old = self._before_json(store, key, before[key], parent)
            if not _same(old, new):
                objects.append(ObjectChange(key[0], key[1], old, new))
        store.update_change(change_id, objects, description)

    # ---- saving ----

    def _prune(self) -> None:
        """Pruning at save (PRD 6), with a size limit set in Preferences."""
        limit = store_module.history_size_limit_bytes()
        current = self._current
        if not limit or current is None:
            return
        store = self._require_store()
        branch = [*self.current_line(), *self.redo_line()]
        if store.prune(limit, branch, current):
            clean = self._clean
            self._reload_index()
            self._clean = clean if clean in self._info else None
            self._refresh_stack()

    def pack(self, state_hash: str) -> Path:
        """A consistent copy of the working copy, marked as saved now (PRD 5.3)."""
        self.flush()
        self._prune()
        store = self._require_store()
        old_saved = store.get_meta(META_SAVED_CHANGE)
        old_hash = store.get_meta(META_SAVED_STATE_HASH)
        store.set_meta(META_SAVED_CHANGE, "" if self._current is None else str(self._current))
        store.set_meta(META_SAVED_STATE_HASH, state_hash)
        target = store.path.with_name(f"{uuid.uuid4().hex}{PACK_SUFFIX}")
        try:
            store.backup_to(target)
        finally:
            store.set_meta(META_SAVED_CHANGE, old_saved)
            store.set_meta(META_SAVED_STATE_HASH, old_hash)
        point = self._floor_point()
        if self._floor is not None and point is not None:
            above = self._floor[1]
            # Step 9, decision A: no compaction; secure_delete has zeroed what the trim
            # removed, and the tests read the raw bytes to prove it
            trim_pack(target, point, keep_later=True, above_id=above, compact=False)
            if point != self._floor[0]:
                self._set_floor((point, above))
        return target

    def saved(self, state_hash: str, path: Path) -> None:
        """The file at *path* now holds the history as packed."""
        store = self._require_store()
        store.set_meta(META_SAVED_CHANGE, "" if self._current is None else str(self._current))
        store.set_meta(META_SAVED_STATE_HASH, state_hash)
        store.set_meta(META_DOCUMENT_PATH, str(path))

    def for_copy(self, *, include_history: bool = True) -> _CopySource:
        """A source for writing a copy to another file: the copy carries the history, or
        with *include_history* False only a base change of the state now (PRD 2.6), and
        this document's own saved point and path stay as they are."""
        return _CopySource(self, include_history=include_history)

    # ---- closing ----

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self, *, delete: bool = True) -> None:
        """Stop recording; delete the working copy unless *delete* is False (PRD 5.4)."""
        if self._closed:
            return
        self.ensure_loaded()
        self._closed = True
        if self._scene.command_stack.recorder is self:
            self._scene.command_stack.set_recorder(None)
        WORKER.wait()
        store = self._store
        if store is not None:
            if delete:
                store.delete()
            else:
                store.close()


class _CopySource:
    """:class:`Recorder` as the source of a copy written elsewhere (Save As on a library
    file, Library Export)."""

    def __init__(self, recorder: Recorder, *, include_history: bool = True) -> None:
        self._recorder = recorder
        self._include = include_history

    @property
    def document_id(self) -> str:
        return self._recorder.document_id

    def pack(self, state_hash: str) -> Path:
        packed = self._recorder.pack(state_hash)
        current = self._recorder.current_change_id
        if not self._include and current is not None:
            trim_pack(packed, current, keep_later=False)
        return packed

    def saved(self, state_hash: str, path: Path) -> None:
        """A copy does not move this document's saved point."""


def _same(old: Any, new: Any) -> bool:
    if old is None or new is None:
        return old is None and new is None
    return bool(canonical_json(old) == canonical_json(new))


# ---- a packed or copied history (step 7) ------------------------------------------------

META_FILE_FLOOR = "file_floor"
"""The working copy's record of a Save As without history (step 7, decision B), as
"change:above". A working copy key only: a pack is trimmed at it, and a file's history
never needs it."""


def parse_floor(value: str | None) -> tuple[int, int] | None:
    if not value or ":" not in value:
        return None
    point, _sep, above = value.partition(":")
    try:
        return int(point), int(above)
    except ValueError:
        return None


def trim_pack(
    path: Path,
    point: int,
    *,
    keep_later: bool,
    above_id: int | None = None,
    compact: bool = True,
) -> None:
    """Cut the history database at *path*, a pack or a copy, at *point* (PRD 2.6, 2.7)."""
    store = HistoryStore(path)
    try:
        store.cut_at(
            point, BASE_DESCRIPTION, keep_later=keep_later, above_id=above_id, compact=compact
        )
    finally:
        store.close_as_file()


def file_point(store: HistoryStore) -> int | None:
    """The change a file's history was saved at: its state in the file."""
    return (
        store.get_meta_int(META_SAVED_CHANGE)
        or store.get_meta_int(META_CURRENT_CHANGE)
        or (store.max_change_id() or None)
    )


def file_needs_sensitive_prompt(store: HistoryStore) -> bool:
    """A file's history holds a sensitive change its Don't Ask Again does not cover."""
    suppressed = store.get_meta_int(META_SENSITIVE_SUPPRESSED) or 0
    return any(sensitive and c > suppressed for c, _t, sensitive, _u in store.change_details())


def file_suppress_sensitive_prompt(store: HistoryStore) -> None:
    newest = max((c for c, _t, sensitive, _u in store.change_details() if sensitive), default=0)
    store.set_meta(META_SENSITIVE_SUPPRESSED, str(newest))


def file_remove_before_sensitive(store: HistoryStore) -> None:
    """Remove History Before the Flatten on a file's history, as on an open document's."""
    point = file_point(store)
    if point is None:
        return
    sensitive = {c for c, _t, flag, _u in store.change_details() if flag}
    found = [c for c in store.ancestry(point) if c in sensitive]
    store.cut_at(found[-1] if found else point, BASE_DESCRIPTION, keep_later=True)


def file_base_only(store: HistoryStore) -> None:
    """Include History unchecked on a file's history: a base change of its state only."""
    point = file_point(store)
    if point is not None:
        store.cut_at(point, BASE_DESCRIPTION, keep_later=False)

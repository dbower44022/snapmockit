"""Crash recovery at startup (Saved History PRD 2.8, 5.4).

A session that closes cleanly deletes its working copies. One that does not leaves them
in the history folder. At startup each one whose owning process is gone is looked at:
one with changes after its last save is offered for recovery; one without is deleted.
Recovering rebuilds the document at the working copy's current change and adopts the
working copy, so the whole history comes back with it and the document stays unsaved.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from snapmock.history import store as store_module
from snapmock.history.records import ObjectKey, State
from snapmock.history.store import (
    META_CURRENT_CHANGE,
    META_DOCUMENT_PATH,
    META_OWNER_PID,
    META_SAVED_CHANGE,
    HistoryStore,
)

if TYPE_CHECKING:
    from snapmock.core.scene import SnapScene

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Orphan:
    """A working copy left by a session that did not close cleanly, with changes after
    its last save."""

    working_copy: Path
    document_path: Path | None

    @property
    def name(self) -> str:
        """The file name the recovery question names."""
        return self.document_path.name if self.document_path is not None else ""


def process_alive(pid: int) -> bool:
    """Whether a process with *pid* is running. A Snapmockit still running holds its
    working copies; they are not offered."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        return _windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _windows_process_alive(pid: int) -> bool:  # pragma: no cover - Windows only
    """On Windows ``os.kill`` ends the process rather than probing it: ask for a handle."""
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def find_orphans(directory: Path | None = None) -> list[Orphan]:
    """The working copies to offer, oldest first. Working copies of a dead session with
    nothing unsaved are deleted here."""
    folder = directory if directory is not None else store_module.history_directory()
    if not folder.is_dir():
        return []
    found: list[tuple[float, Orphan]] = []
    for path in folder.glob(f"*{store_module.WORKING_COPY_SUFFIX}"):
        try:
            store = HistoryStore(path)
        except Exception:  # noqa: BLE001  a newer format, a damaged file
            log.warning("skipped an unreadable working copy: %s", path)
            continue
        try:
            owner = store.get_meta_int(META_OWNER_PID) or 0
            if process_alive(owner):
                store.close()
                continue
            current = store.get_meta_int(META_CURRENT_CHANGE)
            saved = store.get_meta_int(META_SAVED_CHANGE)
            raw_path = store.get_meta(META_DOCUMENT_PATH) or ""
            unsaved = current is not None and current != saved
            if saved is None and store.change_count() <= 1:
                # Never saved, and nothing after the base change: nothing was lost
                unsaved = False
        except Exception:  # noqa: BLE001
            store.close()
            log.warning("skipped an unreadable working copy: %s", path)
            continue
        if not unsaved:
            store.delete()
            continue
        store.close()
        orphan = Orphan(path, Path(raw_path) if raw_path else None)
        found.append((path.stat().st_mtime, orphan))
    return [orphan for _mtime, orphan in sorted(found, key=lambda pair: pair[0])]


def discard(orphan: Orphan) -> None:
    """Discard: delete the working copy."""
    try:
        HistoryStore(orphan.working_copy).delete()
    except Exception:  # noqa: BLE001
        orphan.working_copy.unlink(missing_ok=True)


def rebuild(orphan: Orphan) -> tuple[SnapScene, HistoryStore] | None:
    """The scene at the working copy's current change, and the store to adopt; None when
    the working copy cannot be read."""
    from snapmock.core.scene import SnapScene
    from snapmock.history.restore import apply_states

    try:
        store = HistoryStore(orphan.working_copy)
    except Exception:  # noqa: BLE001
        return None
    current = store.get_meta_int(META_CURRENT_CHANGE)
    if current is None:
        store.close()
        return None
    states = store.states_at(current)
    scene = SnapScene()
    default_layers = [layer.layer_id for layer in scene.layer_manager.layers]
    present: list[tuple[ObjectKey, State | None]] = list(states)
    apply_states(scene, present, store.tile_image)
    recorded = {key[1] for key, _state in states if key[0] == "layer"}
    lm = scene.layer_manager
    for layer_id in default_layers:
        if layer_id not in recorded and lm.count > 1:
            lm.remove_layer(layer_id)
    scene.command_stack.clear()
    return scene, store

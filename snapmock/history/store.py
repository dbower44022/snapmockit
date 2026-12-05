"""The working copy: the SQLite history database of one open document.

Saved History PRD Sections 3.3 and 5. While a document is open, its changes go to a working
copy in the application data folder (``~/.local/share/Snapmockit/history/`` on Linux). Every
write of the ``.smk`` file packs a consistent copy of it into the archive. The database has
five tables (``meta``, ``changes``, ``change_objects``, ``states``, ``tiles``), runs with
``secure_delete`` on, and writes each change in one transaction.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, cast

from PyQt6.QtCore import QStandardPaths
from PyQt6.QtGui import QImage

from snapmock.config.constants import APP_NAME, APP_VERSION
from snapmock.history.records import (
    ChangeKind,
    ChangeRecord,
    ObjectChange,
    ObjectKey,
    ObjectKind,
    State,
    canonical_json,
    now_iso,
    state_hash,
)
from snapmock.history.tiles import Tile, decode_png

HISTORY_FORMAT_VERSION = 1
"""The history database format this version writes and reads (PRD 3.2)."""

HISTORY_FOLDER = "history"
WORKING_COPY_SUFFIX = ".db"

# meta keys (PRD 3.3); the last three are the working copy's own (PRD 5.1)
META_FORMAT_VERSION = "history_format_version"
META_DOCUMENT_ID = "document_id"
META_CURRENT_CHANGE = "current_change_id"
META_SAVED_CHANGE = "saved_change_id"
META_SAVED_STATE_HASH = "saved_state_hash"
META_SENSITIVE_SUPPRESSED = "sensitive_prompt_suppressed_through"
META_DOCUMENT_PATH = "document_path"
META_OWNER_PID = "owner_pid"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER REFERENCES changes(change_id),
    created_at TEXT NOT NULL,
    description TEXT NOT NULL,
    kind TEXT NOT NULL,
    undoes TEXT,
    sensitive INTEGER NOT NULL DEFAULT 0,
    label TEXT,
    app_version TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS changes_parent ON changes(parent_id);
CREATE TABLE IF NOT EXISTS states (
    state_id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL UNIQUE,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS change_objects (
    change_id INTEGER NOT NULL REFERENCES changes(change_id),
    object_kind TEXT NOT NULL,
    object_id TEXT NOT NULL,
    before_state INTEGER REFERENCES states(state_id),
    after_state INTEGER REFERENCES states(state_id),
    PRIMARY KEY (change_id, object_kind, object_id)
);
CREATE INDEX IF NOT EXISTS change_objects_object ON change_objects(object_kind, object_id);
CREATE TABLE IF NOT EXISTS tiles (
    hash TEXT PRIMARY KEY,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    png BLOB NOT NULL
);
"""


class HistoryFormatError(RuntimeError):
    """The database was written by a newer history format than this version reads."""


BASE_DESCRIPTION_PRUNED = "Start of history"
"""The base change's description after pruning: the recorder's own, repeated here so the
store need not import the recorder."""


def history_size_limit_bytes() -> int:
    """Preferences > Performance > Saved history size limit per file (PRD 2.9, 6), in
    bytes; 0 for Unlimited."""
    from snapmock.config.settings import AppSettings

    return AppSettings().history_size_limit_mb() * 1024 * 1024


def history_directory() -> Path:
    """The folder working copies live in: ``~/.local/share/Snapmockit/history/`` on Linux,
    the platform's generic application data folder elsewhere (PRD 5.1).

    Tests point this at a temporary folder through ``tests/conftest.py``.
    """
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_NAME / HISTORY_FOLDER


def new_document_id() -> str:
    """A document identifier: 32 hexadecimal characters (PRD 3.2)."""
    return uuid.uuid4().hex


class HistoryStore:
    """One history database, open for reading and writing.

    The connection is shared by the main thread and the tile encoder, so every use takes
    the store's lock.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.execute("PRAGMA secure_delete = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        with self._conn:
            self._conn.executescript(_SCHEMA)
        version = self.get_meta(META_FORMAT_VERSION)
        if version is None:
            self.set_meta(META_FORMAT_VERSION, str(HISTORY_FORMAT_VERSION))
        elif int(version) > HISTORY_FORMAT_VERSION:
            self._conn.close()
            raise HistoryFormatError(
                f"history format {version} is newer than {HISTORY_FORMAT_VERSION}"
            )

    @classmethod
    def create_working_copy(
        cls, document_id: str | None = None, directory: Path | None = None
    ) -> HistoryStore:
        """A new, empty working copy with a random file name (PRD 5.5), owned by this
        process."""
        folder = directory if directory is not None else history_directory()
        folder.mkdir(parents=True, exist_ok=True)
        store = cls(folder / f"{uuid.uuid4().hex}{WORKING_COPY_SUFFIX}")
        store.set_meta(META_DOCUMENT_ID, document_id or new_document_id())
        store.set_meta(META_OWNER_PID, str(os.getpid()))
        return store

    # ---- the file ----

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def delete(self) -> None:
        """Close the store and remove its file and SQLite's side files."""
        self.close()
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(str(self._path) + suffix).unlink(missing_ok=True)

    def backup_to(self, target: Path) -> None:
        """Write a consistent copy of the database to *target* with SQLite's backup
        function (PRD 5.3). The copy is a single file, with no write-ahead log beside it."""
        target.unlink(missing_ok=True)
        dest = sqlite3.connect(str(target))
        try:
            with self._lock:
                self._conn.backup(dest)
            dest.execute("PRAGMA journal_mode = DELETE")
        finally:
            dest.close()

    def compact(self) -> None:
        """Rebuild the file so removed content leaves no free pages behind (PRD 3.3)."""
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.execute("VACUUM")
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def live_size_bytes(self) -> int:
        """The size the file would have once compacted: its pages less the free ones."""
        with self._lock:
            pages = int(self._scalar("PRAGMA page_count") or 0)
            free = int(self._scalar("PRAGMA freelist_count") or 0)
            size = int(self._scalar("PRAGMA page_size") or 0)
        return (pages - free) * size

    def prune(self, limit_bytes: int, branch: list[int], current: int) -> bool:
        """Bring the database under *limit_bytes* (PRD 6). *branch* is the current branch,
        oldest first, redo changes included; *current* the change the document shows.

        Branches off the current branch go first, oldest first; then the oldest changes
        on the current branch, the base change moving forward to the state after the last
        one deleted. Nothing from *current* on is deleted. Gives whether anything was."""
        if limit_bytes <= 0 or self.live_size_bytes() <= limit_bytes:
            return False
        removed = False
        on_branch = json.dumps(branch)
        with self._lock:
            roots = [
                int(r[0])
                for r in self._conn.execute(
                    "SELECT change_id FROM changes WHERE parent_id IN "
                    "(SELECT value FROM json_each(?)) AND change_id NOT IN "
                    "(SELECT value FROM json_each(?)) ORDER BY change_id",
                    (on_branch, on_branch),
                ).fetchall()
            ]
        for root in roots:
            doomed = json.dumps([root, *self.descendants(root)])
            with self._lock, self._conn:
                self._conn.execute(
                    "DELETE FROM change_objects WHERE change_id IN "
                    "(SELECT value FROM json_each(?))",
                    (doomed,),
                )
                self._conn.execute(
                    "DELETE FROM changes WHERE change_id IN (SELECT value FROM json_each(?))",
                    (doomed,),
                )
            self.collect_garbage()
            removed = True
            if self.live_size_bytes() <= limit_bytes:
                break
        line = branch[: branch.index(current) + 1] if current in branch else []
        index = 1
        while self.live_size_bytes() > limit_bytes and index < len(line):
            self.cut_at(line[index], BASE_DESCRIPTION_PRUNED, keep_later=True, compact=False)
            index += 1
            removed = True
        if removed:
            self.compact()
        return removed

    def size_bytes(self) -> int:
        with self._lock:
            pages = self._scalar("PRAGMA page_count")
            size = self._scalar("PRAGMA page_size")
        return int(pages or 0) * int(size or 0)

    # ---- meta ----

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else cast(str | None, row[0])

    def set_meta(self, key: str, value: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_meta_int(self, key: str) -> int | None:
        value = self.get_meta(key)
        return None if value is None or value == "" else int(value)

    @property
    def document_id(self) -> str:
        return self.get_meta(META_DOCUMENT_ID) or ""

    # ---- changes ----

    def add_change(
        self,
        parent_id: int | None,
        description: str,
        kind: ChangeKind,
        objects: Iterable[ObjectChange],
        *,
        sensitive: bool = False,
        undoes: Iterable[int] = (),
        created_at: str | None = None,
        app_version: str = APP_VERSION,
        change_id: int | None = None,
    ) -> int:
        """Write one change record and its objects in one transaction; gives its id.

        *change_id* is given by a recorder that numbers changes itself; it must be larger
        than every id already used."""
        undone = list(undoes)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO changes(change_id, parent_id, created_at, description, kind, "
                "undoes, sensitive, label, app_version) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (
                    change_id,
                    parent_id,
                    created_at or now_iso(),
                    description,
                    kind,
                    json.dumps(undone) if undone else None,
                    1 if sensitive else 0,
                    app_version,
                ),
            )
            change_id = int(cursor.lastrowid or 0) if change_id is None else change_id
            for obj in objects:
                self._insert_object(change_id, obj)
        return change_id

    def update_change(
        self, change_id: int, objects: Iterable[ObjectChange], description: str | None = None
    ) -> None:
        """Fold a merged command into its open record (PRD 4.2): each object's after state
        is rewritten and its before state kept; an object new to the record is added
        whole."""
        with self._lock, self._conn:
            for obj in objects:
                row = self._conn.execute(
                    "SELECT 1 FROM change_objects WHERE change_id = ? AND object_kind = ? "
                    "AND object_id = ?",
                    (change_id, obj.kind, obj.object_id),
                ).fetchone()
                if row is None:
                    self._insert_object(change_id, obj)
                else:
                    self._conn.execute(
                        "UPDATE change_objects SET after_state = ? WHERE change_id = ? "
                        "AND object_kind = ? AND object_id = ?",
                        (self._put_state(obj.after), change_id, obj.kind, obj.object_id),
                    )
            if description is not None:
                self._conn.execute(
                    "UPDATE changes SET description = ? WHERE change_id = ?",
                    (description, change_id),
                )

    def change(self, change_id: int, *, with_objects: bool = True) -> ChangeRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT change_id, parent_id, created_at, description, kind, undoes, "
                "sensitive, label, app_version FROM changes WHERE change_id = ?",
                (change_id,),
            ).fetchone()
            if row is None:
                return None
            objects = tuple(self.change_objects(change_id)) if with_objects else ()
        return _record(row, objects)

    def change_objects(self, change_id: int) -> list[ObjectChange]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT co.object_kind, co.object_id, b.json, a.json FROM change_objects co "
                "LEFT JOIN states b ON b.state_id = co.before_state "
                "LEFT JOIN states a ON a.state_id = co.after_state "
                "WHERE co.change_id = ? ORDER BY co.rowid",
                (change_id,),
            ).fetchall()
        return [
            ObjectChange(
                kind=cast(ObjectKind, kind),
                object_id=str(object_id),
                before=None if before is None else json.loads(before),
                after=None if after is None else json.loads(after),
            )
            for kind, object_id, before, after in rows
        ]

    def children(self, change_id: int) -> list[int]:
        """The changes made right after *change_id*, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT change_id FROM changes WHERE parent_id = ? ORDER BY change_id",
                (change_id,),
            ).fetchall()
        return [int(r[0]) for r in rows]

    def base_change_id(self) -> int | None:
        """The base change: the root of the history (PRD 4.3)."""
        with self._lock:
            value = self._scalar(
                "SELECT change_id FROM changes WHERE parent_id IS NULL "
                "ORDER BY change_id DESC LIMIT 1"
            )
        return None if value is None else int(value)

    def ancestry(self, change_id: int) -> list[int]:
        """The changes from the base change to *change_id*, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "WITH RECURSIVE line(id, parent) AS ("
                " SELECT change_id, parent_id FROM changes WHERE change_id = ?"
                " UNION ALL"
                " SELECT c.change_id, c.parent_id FROM changes c JOIN line ON c.change_id ="
                " line.parent) SELECT id FROM line",
                (change_id,),
            ).fetchall()
        return [int(r[0]) for r in reversed(rows)]

    def max_change_id(self) -> int:
        """The largest change id ever used, removed ones included (``AUTOINCREMENT``)."""
        with self._lock:
            used = self._scalar("SELECT seq FROM sqlite_sequence WHERE name = 'changes'")
            present = self._scalar("SELECT MAX(change_id) FROM changes")
        return max(int(used or 0), int(present or 0))

    def latest_state(
        self, kind: ObjectKind, object_id: str, change_id: int | None
    ) -> tuple[bool, State | None]:
        """The state of one object after the last change that touched it on the line from
        the base change to *change_id*.

        Gives ``(False, None)`` when no change on the line touched the object, and
        ``(True, None)`` when the last one removed it."""
        if change_id is None:
            return False, None
        with self._lock:
            row = self._conn.execute(
                "WITH RECURSIVE line(id, parent, depth) AS ("
                " SELECT change_id, parent_id, 0 FROM changes WHERE change_id = ?"
                " UNION ALL"
                " SELECT c.change_id, c.parent_id, line.depth + 1 FROM changes c"
                " JOIN line ON c.change_id = line.parent)"
                " SELECT s.json FROM line"
                " JOIN change_objects co ON co.change_id = line.id"
                " LEFT JOIN states s ON s.state_id = co.after_state"
                " WHERE co.object_kind = ? AND co.object_id = ?"
                " ORDER BY line.depth LIMIT 1",
                (change_id, kind, object_id),
            ).fetchone()
        if row is None:
            return False, None
        return True, None if row[0] is None else json.loads(row[0])

    def change_index(self) -> list[tuple[int, int | None, str, str]]:
        """Every change's id, parent, description and kind, oldest first: what undo and
        redo need to name and walk the history without reading states."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT change_id, parent_id, description, kind FROM changes ORDER BY change_id"
            ).fetchall()
        return [
            (int(r[0]), None if r[1] is None else int(r[1]), str(r[2]), str(r[3])) for r in rows
        ]

    def change_details(self) -> list[tuple[int, str, bool, tuple[int, ...]]]:
        """Every change's id, time, sensitive flag and the changes it undid: what the
        history panel shows beside the change index (PRD 2.2)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT change_id, created_at, sensitive, undoes FROM changes ORDER BY change_id"
            ).fetchall()
        return [
            (int(r[0]), str(r[1]), bool(r[2]), tuple(int(v) for v in json.loads(r[3] or "[]")))
            for r in rows
        ]

    def touched_keys(self, change_ids: Iterable[int]) -> dict[int, set[ObjectKey]]:
        """The objects each of *change_ids* recorded: what the dependency rule compares
        (PRD 4.5). One query, whatever the number of changes."""
        ids = json.dumps([int(c) for c in change_ids])
        with self._lock:
            rows = self._conn.execute(
                "SELECT change_id, object_kind, object_id FROM change_objects "
                "WHERE change_id IN (SELECT value FROM json_each(?))",
                (ids,),
            ).fetchall()
        found: dict[int, set[ObjectKey]] = {}
        for change_id, kind, object_id in rows:
            found.setdefault(int(change_id), set()).add((cast(ObjectKind, kind), str(object_id)))
        return found

    def states_at(self, change_id: int) -> list[tuple[ObjectKey, State]]:
        """Every object that exists after *change_id*, in its state then: the newest state
        of each object on the line from the base change (thumbnails, PRD 2.2)."""
        with self._lock:
            rows = self._conn.execute(
                "WITH RECURSIVE line(id, parent, depth) AS ("
                " SELECT change_id, parent_id, 0 FROM changes WHERE change_id = ?"
                " UNION ALL"
                " SELECT c.change_id, c.parent_id, line.depth + 1 FROM changes c"
                " JOIN line ON c.change_id = line.parent)"
                " SELECT co.object_kind, co.object_id, s.json FROM line"
                " JOIN change_objects co ON co.change_id = line.id"
                " LEFT JOIN states s ON s.state_id = co.after_state"
                " ORDER BY line.depth, co.rowid",
                (change_id,),
            ).fetchall()
        seen: set[ObjectKey] = set()
        states: list[tuple[ObjectKey, State]] = []
        for kind, object_id, text in rows:
            key: ObjectKey = (cast(ObjectKind, kind), str(object_id))
            if key in seen:
                continue
            seen.add(key)
            if text is not None:
                states.append((key, json.loads(text)))
        return states

    def change_count(self) -> int:
        with self._lock:
            return int(self._scalar("SELECT COUNT(*) FROM changes") or 0)

    # ---- states and tiles ----

    def put_tiles(self, tiles: Iterable[Tile]) -> int:
        """Store each tile not already stored; gives how many were new."""
        added = 0
        with self._lock, self._conn:
            for tile in tiles:
                if self._has_tile(tile.hash):
                    continue
                self._conn.execute(
                    "INSERT INTO tiles(hash, width, height, png) VALUES (?, ?, ?, ?)",
                    (tile.hash, tile.width, tile.height, tile.png()),
                )
                added += 1
        return added

    def has_tile(self, digest: str) -> bool:
        with self._lock:
            return self._has_tile(digest)

    def tile_image(self, digest: str) -> QImage | None:
        with self._lock:
            row = self._conn.execute("SELECT png FROM tiles WHERE hash = ?", (digest,)).fetchone()
        return None if row is None else decode_png(bytes(row[0]))

    def tile_count(self) -> int:
        with self._lock:
            return int(self._scalar("SELECT COUNT(*) FROM tiles") or 0)

    def state_count(self) -> int:
        with self._lock:
            return int(self._scalar("SELECT COUNT(*) FROM states") or 0)

    def descendants(self, change_id: int, above_id: int | None = None) -> list[int]:
        """Every change made after *change_id* on any branch that starts from it. With
        *above_id*, only those reached through changes numbered above it: the changes
        made after a Save As that left the history out (step 7, decision B)."""
        floor = -1 if above_id is None else above_id
        with self._lock:
            rows = self._conn.execute(
                "WITH RECURSIVE below(id) AS ("
                " SELECT change_id FROM changes WHERE parent_id = ? AND change_id > ?"
                " UNION ALL"
                " SELECT c.change_id FROM changes c JOIN below ON c.parent_id = below.id"
                " WHERE c.change_id > ?)"
                " SELECT id FROM below",
                (change_id, floor, floor),
            ).fetchall()
        return [int(r[0]) for r in rows]

    def cut_at(
        self,
        change_id: int,
        description: str,
        *,
        keep_later: bool = True,
        above_id: int | None = None,
        compact: bool = True,
    ) -> None:
        """Make *change_id* the base change and delete everything before it (PRD 2.5, 2.7).

        The state after *change_id* becomes the new base change's after states. Every
        change before it, and every branch that does not start after it, is deleted; with
        *keep_later* False the changes after it go too (Clear History), and with *above_id*
        only the later changes numbered above it stay (:meth:`descendants`). Unused states and
        tiles are then deleted and the file compacted, so with ``secure_delete`` on, the
        removed content cannot be read from the raw bytes (PRD 3.3)."""
        states = self.states_at(change_id)
        later = self.descendants(change_id, above_id) if keep_later else []
        keep = {change_id, *later}
        keep_json = json.dumps(sorted(keep))
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM change_objects WHERE change_id = ?", (change_id,))
            self._conn.execute(
                "DELETE FROM change_objects WHERE change_id NOT IN "
                "(SELECT value FROM json_each(?))",
                (keep_json,),
            )
            # The cut point loses its parent first, so no kept change points at one gone
            self._conn.execute(
                "UPDATE changes SET parent_id = NULL, kind = 'base', description = ?, "
                "undoes = NULL, sensitive = 0 WHERE change_id = ?",
                (description, change_id),
            )
            self._conn.execute(
                "DELETE FROM changes WHERE change_id NOT IN (SELECT value FROM json_each(?))",
                (keep_json,),
            )
            for (kind, object_id), state in states:
                self._insert_object(change_id, ObjectChange(kind, object_id, None, state))
            saved = self._scalar("SELECT value FROM meta WHERE key = ?", (META_SAVED_CHANGE,))
            if saved and int(saved) not in keep:
                self._conn.execute(
                    "UPDATE meta SET value = '' WHERE key = ?", (META_SAVED_CHANGE,)
                )
        self.collect_garbage()
        if compact:
            self.compact()

    def close_as_file(self) -> None:
        """Close a copy for packing into an archive: one file, no write-ahead log."""
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.execute("PRAGMA journal_mode = DELETE")
        self.close()
        for suffix in ("-wal", "-shm"):
            Path(str(self._path) + suffix).unlink(missing_ok=True)

    def collect_garbage(self) -> None:
        """Delete every state no change object uses, then every tile no state uses."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM states WHERE state_id NOT IN ("
                " SELECT before_state FROM change_objects WHERE before_state IS NOT NULL"
                " UNION SELECT after_state FROM change_objects WHERE after_state IS NOT NULL)"
            )
            used: set[str] = set()
            for (text,) in self._conn.execute("SELECT json FROM states"):
                used.update(tile_references(json.loads(text)))
            stored = [str(r[0]) for r in self._conn.execute("SELECT hash FROM tiles")]
            self._conn.executemany(
                "DELETE FROM tiles WHERE hash = ?", [(h,) for h in stored if h not in used]
            )

    # ---- internal ----

    def _scalar(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        row = self._conn.execute(sql, params).fetchone()
        return None if row is None else row[0]

    def _has_tile(self, digest: str) -> bool:
        return self._scalar("SELECT 1 FROM tiles WHERE hash = ?", (digest,)) is not None

    def _put_state(self, state: State | None) -> int | None:
        if state is None:
            return None
        text = canonical_json(state)
        digest = state_hash(text)
        self._conn.execute(
            "INSERT OR IGNORE INTO states(hash, json) VALUES (?, ?)", (digest, text)
        )
        return int(self._scalar("SELECT state_id FROM states WHERE hash = ?", (digest,)))

    def _insert_object(self, change_id: int, obj: ObjectChange) -> None:
        self._conn.execute(
            "INSERT INTO change_objects(change_id, object_kind, object_id, before_state, "
            "after_state) VALUES (?, ?, ?, ?, ?)",
            (
                change_id,
                obj.kind,
                obj.object_id,
                self._put_state(obj.before),
                self._put_state(obj.after),
            ),
        )


def tile_references(value: Any) -> Iterator[str]:
    """Every tile hash a state names: the ``tiles`` list of each tile grid inside it."""
    if isinstance(value, dict):
        tiles = value.get("tiles")
        if isinstance(tiles, list) and "format" in value:
            yield from (str(h) for h in tiles)
        for child in value.values():
            yield from tile_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from tile_references(child)


def _record(row: tuple[Any, ...], objects: tuple[ObjectChange, ...]) -> ChangeRecord:
    change_id, parent_id, created_at, description, kind, undoes, sensitive, label, version = row
    return ChangeRecord(
        change_id=int(change_id),
        parent_id=None if parent_id is None else int(parent_id),
        created_at=str(created_at),
        description=str(description),
        kind=cast(ChangeKind, kind),
        undoes=tuple(int(u) for u in json.loads(undoes)) if undoes else (),
        sensitive=bool(sensitive),
        label=None if label is None else str(label),
        app_version=str(version),
        objects=objects,
    )

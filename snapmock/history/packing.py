"""Read ``history/history.db`` out of a ``.smk`` archive and write it back (Saved History
PRD Sections 3.1, 5.1, 5.3 and 5.6).

The entry is stored with no compression. The saved state hash ties a file's history to the
file's contents: it covers ``layers.json``, ``items.json``, and the manifest's canvas and
guide fields exactly as written, so a file edited outside Snapmockit is recognised at open.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from snapmock.history.records import canonical_json

if TYPE_CHECKING:
    from snapmock.history.store import HistoryStore

HISTORY_ENTRY = "history/history.db"
"""The archive entry that holds the history database."""


class HistorySource(Protocol):
    """What ``save_project`` needs from a document's history."""

    @property
    def document_id(self) -> str: ...

    def pack(self, state_hash: str) -> Path:
        """A consistent copy of the history database, marked as saved at the current
        change with *state_hash*. The caller deletes the file."""
        ...

    def saved(self, state_hash: str, path: Path) -> None:
        """The archive holding the copy was written to *path*."""
        ...


def _to_bytes(text: str | bytes) -> bytes:
    return text.encode("utf-8") if isinstance(text, str) else text


def file_state_hash(
    layers_text: str | bytes, items_text: str | bytes, canvas: Any, guides: Any
) -> str:
    """The saved state hash (PRD 5.6): SHA-256 over ``layers.json`` and ``items.json`` as
    written, and the manifest's canvas and guide fields."""
    digest = hashlib.sha256()
    digest.update(b"layers.json\0")
    digest.update(_to_bytes(layers_text))
    digest.update(b"\0items.json\0")
    digest.update(_to_bytes(items_text))
    digest.update(b"\0manifest\0")
    digest.update(canonical_json({"canvas": canvas, "guides": guides or []}).encode("utf-8"))
    return digest.hexdigest()


def archive_state_hash(zf: zipfile.ZipFile) -> str:
    """The saved state hash of an archive's contents as they are now."""
    manifest = json.loads(zf.read("manifest.json"))
    if not isinstance(manifest, dict):
        manifest = {}
    return file_state_hash(
        zf.read("layers.json"),
        zf.read("items.json"),
        manifest.get("canvas"),
        manifest.get("guides"),
    )


def has_history(zf: zipfile.ZipFile) -> bool:
    return HISTORY_ENTRY in zf.namelist()


def extract_history(path: Path, target: Path) -> bool:
    """Copy the archive's history database to *target*. False when it has none."""
    with zipfile.ZipFile(path, "r") as zf:
        if not has_history(zf):
            return False
        with zf.open(HISTORY_ENTRY) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
    return True


COPY_CHUNK = 1024 * 1024
"""Write the history in 1 MB pieces: ``ZipFile.write`` copies 8 KB at a time, which cost
a third of the packing time of a 50 MB history (step 9, decision A)."""


def write_history(zf: zipfile.ZipFile, database: Path) -> None:
    """Add *database* to an archive being written, uncompressed (PRD 3.1)."""
    info = zipfile.ZipInfo.from_file(database, HISTORY_ENTRY)
    info.compress_type = zipfile.ZIP_STORED
    size = database.stat().st_size
    with open(database, "rb") as src, zf.open(info, "w", force_zip64=size > 0x7FFFFFFF) as dst:
        shutil.copyfileobj(src, dst, COPY_CHUNK)


def copy_with_history(
    source: Path, target: Path, transform: Callable[[HistoryStore], None] | None
) -> None:
    """Copy the project file *source* to *target*, its history changed by *transform*
    first (Library Export in the project format, PRD 2.6 and 2.7). Every other entry is
    copied as it is, with its own compression; the new file is written beside *target*
    and renamed over it, as ``save_project`` does."""
    from snapmock.history.store import HistoryStore

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="snapmock-history-") as scratch:
        database = Path(scratch) / "history.db"
        carried = extract_history(source, database)
        if carried and transform is not None:
            store = HistoryStore(database)
            try:
                transform(store)
            finally:
                store.close_as_file()
        handle, temp_name = tempfile.mkstemp(suffix=".smk", dir=target.parent)
        os.close(handle)
        temp = Path(temp_name)
        try:
            with zipfile.ZipFile(source, "r") as src, zipfile.ZipFile(temp, "w") as dst:
                for info in src.infolist():
                    if info.filename == HISTORY_ENTRY:
                        continue
                    dst.writestr(info, src.read(info.filename), compress_type=info.compress_type)
                if carried:
                    write_history(dst, database)
            os.replace(temp, target)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise

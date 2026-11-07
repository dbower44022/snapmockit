"""Read ``history/history.db`` out of a ``.smk`` archive and write it back (Saved History
PRD Sections 3.1, 5.1, 5.3 and 5.6).

The entry is stored with no compression. The saved state hash ties a file's history to the
file's contents: it covers ``layers.json``, ``items.json``, and the manifest's canvas and
guide fields exactly as written, so a file edited outside Snapmockit is recognised at open.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Protocol

from snapmock.history.records import canonical_json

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


def write_history(zf: zipfile.ZipFile, database: Path) -> None:
    """Add *database* to an archive being written, uncompressed (PRD 3.1)."""
    zf.write(database, HISTORY_ENTRY, compress_type=zipfile.ZIP_STORED)

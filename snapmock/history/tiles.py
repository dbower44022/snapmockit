"""Image tiles for saved history (Saved History PRD Section 3.5).

A raster image in an object state is stored as its width, its height, and a grid of tile
hashes, row by row. Each tile is 256 by 256 pixels; edge tiles are smaller. A tile is named
by the SHA-256 hash of its size and raw pixels, so the same pixels are stored only once,
however many states use them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, cast

from PyQt6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt
from PyQt6.QtGui import QImage, QPainter

TILE_SIZE = 256
"""The side of a full tile, in pixels (PRD 3.5)."""

TILE_FORMAT = QImage.Format.Format_ARGB32
"""Tiles are hashed and stored as straight (not premultiplied) ARGB, which PNG keeps
exactly. An image in another format is converted back to its own format when joined."""


@dataclass(frozen=True)
class Tile:
    """One tile: its hash, its size, and its pixels."""

    hash: str
    width: int
    height: int
    image: QImage

    def png(self) -> bytes:
        """The tile as PNG bytes, the form the tiles table stores."""
        return encode_png(self.image)


@dataclass(frozen=True)
class TileGrid:
    """A raster image as an object state stores it: its size, its pixel format, and the
    hash of each tile, row by row."""

    width: int
    height: int
    format: int
    hashes: tuple[str, ...]

    @property
    def columns(self) -> int:
        return _count(self.width)

    @property
    def rows(self) -> int:
        return _count(self.height)

    def to_json(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "format": self.format,
            "tiles": list(self.hashes),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TileGrid:
        return cls(
            width=int(data["width"]),
            height=int(data["height"]),
            format=int(data["format"]),
            hashes=tuple(str(h) for h in data["tiles"]),
        )


def _count(extent: int) -> int:
    return max(0, (extent + TILE_SIZE - 1) // TILE_SIZE)


def tile_hash(image: QImage) -> str:
    """The SHA-256 of a tile's size and raw pixels. The size is part of the hash so two
    tiles of different shapes but the same bytes never share a name."""
    if image.format() != TILE_FORMAT:
        image = image.convertToFormat(TILE_FORMAT)
    digest = hashlib.sha256(f"{image.width()}x{image.height()}:".encode("ascii"))
    bits = image.constBits()
    if bits is not None:
        digest.update(bits.asstring(image.sizeInBytes()))
    return digest.hexdigest()


def tile_rects(width: int, height: int) -> Iterator[QRect]:
    """The tile rectangles of a *width* by *height* image, row by row."""
    for top in range(0, height, TILE_SIZE):
        for left in range(0, width, TILE_SIZE):
            yield QRect(left, top, min(TILE_SIZE, width - left), min(TILE_SIZE, height - top))


def split(image: QImage) -> tuple[TileGrid, list[Tile]]:
    """Cut *image* into tiles. Gives the grid and every tile, duplicates included."""
    source = image.convertToFormat(TILE_FORMAT)
    tiles: list[Tile] = []
    for rect in tile_rects(source.width(), source.height()):
        piece = source.copy(rect)
        tiles.append(Tile(tile_hash(piece), rect.width(), rect.height(), piece))
    grid = TileGrid(
        width=image.width(),
        height=image.height(),
        format=cast(int, image.format().value),
        hashes=tuple(t.hash for t in tiles),
    )
    return grid, tiles


def join(grid: TileGrid, fetch: Callable[[str], QImage | None]) -> QImage:
    """Rebuild the image *grid* describes, reading each tile through *fetch*.

    A tile *fetch* cannot supply is left transparent. The result is in the image's own
    pixel format, as it was split.
    """
    canvas = QImage(max(1, grid.width), max(1, grid.height), TILE_FORMAT)
    canvas.fill(Qt.GlobalColor.transparent)
    if grid.width > 0 and grid.height > 0:
        painter = QPainter(canvas)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        for rect, digest in zip(tile_rects(grid.width, grid.height), grid.hashes, strict=False):
            tile = fetch(digest)
            if tile is not None:
                painter.drawImage(QPoint(rect.left(), rect.top()), tile)
        painter.end()
    target = QImage.Format(grid.format)
    return canvas if target == TILE_FORMAT else canvas.convertToFormat(target)


def encode_png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data().data())


def decode_png(data: bytes) -> QImage | None:
    image = QImage()
    if not image.loadFromData(data, "PNG"):
        return None
    return image.convertToFormat(TILE_FORMAT)

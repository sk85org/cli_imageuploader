"""画像の検証・メタデータ除去まわりのテスト。"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin
from werkzeug.datastructures import FileStorage

from helpers import make_animated_gif, make_image_bytes, make_jpeg_with_exif
from images import (
    InvalidImageError,
    allowed_extensions,
    new_filename,
    resolve_upload_path,
    save_upload,
)

MAX_PIXELS = 50_000_000


def _storage(payload: bytes, filename: str) -> FileStorage:
    return FileStorage(stream=io.BytesIO(payload), filename=filename)


def test_allowed_extensions_depend_on_svg_flag() -> None:
    default = allowed_extensions()
    assert ".svg" not in default
    assert ".jpg" in default
    assert ".svg" in allowed_extensions(allow_svg=True)


def test_new_filename_is_unique_and_keeps_extension() -> None:
    first = new_filename(".jpg")
    second = new_filename(".jpg")

    assert first != second
    assert re.fullmatch(r"\d{8}-\d{2}-\d{2}-\d{2}-[A-Za-z0-9_-]{20}\.jpg", first)


def test_resolve_upload_path_rejects_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        resolve_upload_path(tmp_path, "../evil.png")
    with pytest.raises(ValueError):
        resolve_upload_path(tmp_path, "nested/evil.png")


def test_save_upload_strips_exif_and_applies_orientation(tmp_path: Path) -> None:
    filename = new_filename(".jpg")
    path = save_upload(
        _storage(make_jpeg_with_exif(), filename),
        tmp_path,
        filename,
        max_pixels=MAX_PIXELS,
    )

    raw = path.read_bytes()
    assert b"SECRET-LOCATION" not in raw

    with Image.open(path) as saved:
        assert saved.size == (20, 10)
        assert 0x010E not in saved.getexif()
        assert 0x0112 not in saved.getexif()


def test_save_upload_preserves_png_transparency(tmp_path: Path) -> None:
    image = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
    image.putpixel((0, 0), (0, 0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    filename = new_filename(".png")
    path = save_upload(
        _storage(buffer.getvalue(), filename),
        tmp_path,
        filename,
        max_pixels=MAX_PIXELS,
    )

    with Image.open(path) as saved:
        assert saved.convert("RGBA").getpixel((0, 0))[3] == 0


def test_save_upload_preserves_animation(tmp_path: Path) -> None:
    filename = new_filename(".gif")
    path = save_upload(
        _storage(make_animated_gif(), filename),
        tmp_path,
        filename,
        max_pixels=MAX_PIXELS,
    )

    with Image.open(path) as saved:
        assert saved.n_frames == 2


def test_save_upload_rejects_truncated_image(tmp_path: Path) -> None:
    payload = make_image_bytes()
    filename = new_filename(".png")
    with pytest.raises(InvalidImageError):
        save_upload(
            _storage(payload[: len(payload) // 3], filename),
            tmp_path,
            filename,
            max_pixels=MAX_PIXELS,
        )


def test_save_upload_rejects_unsupported_extension(tmp_path: Path) -> None:
    filename = new_filename(".bmp")
    with pytest.raises(InvalidImageError):
        save_upload(
            _storage(b"BM", filename),
            tmp_path,
            filename,
            max_pixels=MAX_PIXELS,
        )


def test_save_upload_rejects_corrupted_gif(tmp_path: Path) -> None:
    filename = new_filename(".gif")
    with pytest.raises(InvalidImageError):
        save_upload(
            _storage(b"GIF89a" + b"\x00" * 20, filename),
            tmp_path,
            filename,
            max_pixels=MAX_PIXELS,
        )


def test_save_upload_strips_png_text_and_exif(tmp_path: Path) -> None:
    image = Image.new("RGB", (4, 4), "red")
    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("Comment", "SECRET-TEXT")
    exif = Image.Exif()
    exif[0x010E] = "SECRET-EXIF"

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", pnginfo=pnginfo, exif=exif)

    filename = new_filename(".png")
    path = save_upload(
        _storage(buffer.getvalue(), filename),
        tmp_path,
        filename,
        max_pixels=MAX_PIXELS,
    )

    raw = path.read_bytes()
    assert b"SECRET-TEXT" not in raw
    assert b"SECRET-EXIF" not in raw


def test_save_upload_preserves_palette_transparency(tmp_path: Path) -> None:
    image = Image.new("P", (4, 4), 1)
    image.putpalette([255, 0, 0, 0, 0, 255] + [0, 0, 0] * 254)
    image.info["transparency"] = 0

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", transparency=0)

    filename = new_filename(".png")
    path = save_upload(
        _storage(buffer.getvalue(), filename),
        tmp_path,
        filename,
        max_pixels=MAX_PIXELS,
    )

    with Image.open(path) as saved:
        assert saved.info.get("transparency") == 0

"""テスト用の画像・リクエスト生成ヘルパー。"""

from __future__ import annotations

import io
from typing import Any

from flask.testing import FlaskClient
from PIL import Image
from werkzeug.test import TestResponse


def make_image_bytes(
    image_format: str = "PNG",
    size: tuple[int, int] = (16, 16),
    mode: str = "RGB",
    color: Any = "red",
    **save_options: Any,
) -> bytes:
    image = Image.new(mode, size, color)
    buffer = io.BytesIO()
    image.save(buffer, format=image_format, **save_options)
    return buffer.getvalue()


def make_jpeg_with_exif(
    description: str = "SECRET-LOCATION",
    orientation: int = 6,
    size: tuple[int, int] = (10, 20),
) -> bytes:
    image = Image.new("RGB", size, "red")
    exif = Image.Exif()
    exif[0x010E] = description  # ImageDescription
    exif[0x0112] = orientation  # Orientation
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def make_animated_gif(frame_count: int = 2, size: tuple[int, int] = (8, 8)) -> bytes:
    frames = [Image.new("RGB", size, (index * 80 % 256, 0, 0)) for index in range(frame_count)]
    buffer = io.BytesIO()
    frames[0].save(
        buffer,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return buffer.getvalue()


def upload_image(
    client: FlaskClient,
    payload: bytes,
    filename: str,
    headers: dict[str, str] | None = None,
) -> TestResponse:
    return client.post(
        "/api/upload",
        data={"file": (io.BytesIO(payload), filename)},
        headers=headers or {},
    )


def make_animated_webp(frame_count: int = 3, size: tuple[int, int] = (8, 8)) -> bytes:
    frames = [Image.new("RGB", size, (index * 80 % 256, 0, 0)) for index in range(frame_count)]
    buffer = io.BytesIO()
    frames[0].save(
        buffer,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return buffer.getvalue()


def make_apng(frame_count: int = 3, size: tuple[int, int] = (8, 8)) -> bytes:
    frames = [Image.new("RGB", size, (index * 80 % 256, 0, 0)) for index in range(frame_count)]
    buffer = io.BytesIO()
    frames[0].save(
        buffer,
        format="PNG",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return buffer.getvalue()

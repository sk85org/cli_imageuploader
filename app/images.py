"""アップロードされた画像の検証・メタデータ除去・保存。"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import struct
from datetime import UTC, datetime
from pathlib import Path
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError
from werkzeug.datastructures import FileStorage

logger = logging.getLogger(__name__)

# 拡張子 -> Pillow が報告するフォーマット名
RASTER_FORMATS: dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".gif": "GIF",
    ".webp": "WEBP",
}
SVG_EXTENSION = ".svg"

# 拡張子から期待するフォーマット -> Pillow が報告し得るフォーマット名
ACCEPTED_CONTENT_FORMATS: dict[str, frozenset[str]] = {
    "JPEG": frozenset({"JPEG", "MPO"}),  # MPO は JPEG の多画像拡張
    "PNG": frozenset({"PNG"}),
    "GIF": frozenset({"GIF"}),
    "WEBP": frozenset({"WEBP"}),
}
KNOWN_EXTENSIONS = frozenset({*RASTER_FORMATS, SVG_EXTENSION})

# SVG 内の DOCTYPE / 外部エンティティ宣言（XXE 対策として拒否する）
_FORBIDDEN_SVG_DECLARATION = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)

_INVALID_IMAGE_MESSAGE = "Invalid or corrupted image file. Cannot process."


class InvalidImageError(ValueError):
    """アップロードされた画像を安全に保存できない場合の例外。"""


def allowed_extensions(allow_svg: bool = False) -> frozenset[str]:
    """受け付ける拡張子の集合を返す。"""
    extensions = set(RASTER_FORMATS)
    if allow_svg:
        extensions.add(SVG_EXTENSION)
    return frozenset(extensions)


def new_filename(extension: str) -> str:
    """衝突しにくいサーバー生成のファイル名を作る。"""
    extension = extension.lower()
    if not extension.startswith("."):
        extension = f".{extension}"
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H-%M-%S")
    return f"{timestamp}-{secrets.token_urlsafe(15)}{extension}"


def resolve_upload_path(upload_dir: Path | str, filename: str) -> Path:
    """保存先ディレクトリ直下のパスを返す。

    ディレクトリの外を指すファイル名（``../`` など）は拒否する。
    """
    base = Path(upload_dir).resolve()
    path = (base / filename).resolve()
    if path.parent != base:
        raise ValueError(f"Invalid upload filename: {filename!r}")
    return path


def save_upload(
    file_storage: FileStorage,
    upload_dir: Path | str,
    filename: str,
    *,
    allow_svg: bool = False,
    max_pixels: int,
) -> Path:
    """アップロードを検証して保存し、保存先パスを返す。

    JPEG/PNG/WebP は再エンコードして EXIF・XMP・テキストなどのメタデータを
    除去する。GIF はアニメーションを保つため構造検証のみ行い、バイト列を
    そのまま保存する。SVG は ``allow_svg`` が真のときだけ受け付ける。

    Raises:
        InvalidImageError: 対応していない・壊れている・大きすぎる画像の場合。
        OSError: 保存先への書き込みに失敗した場合。
    """
    extension = Path(filename).suffix.lower()
    if extension not in allowed_extensions(allow_svg):
        raise InvalidImageError(f"Unsupported file format: {extension or 'none'}")

    destination = resolve_upload_path(upload_dir, filename)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if extension == SVG_EXTENSION:
        _save_svg(file_storage, destination)
    else:
        _save_raster(file_storage, destination, extension, max_pixels)
    return destination


def remove_upload_file(upload_dir: Path | str, filename: str) -> bool:
    """保存済みファイルを削除する。ファイルが存在した場合だけ True を返す。"""
    path = resolve_upload_path(upload_dir, filename)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def _temporary_path(destination: Path) -> Path:
    return destination.with_name(f".{destination.name}.tmp")


def _save_raster(
    file_storage: FileStorage,
    destination: Path,
    extension: str,
    max_pixels: int,
) -> None:
    expected_format = RASTER_FORMATS[extension]
    temporary = _temporary_path(destination)
    stream = file_storage.stream
    stream.seek(0)

    try:
        image = Image.open(stream)
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        EOFError,
        IndexError,
        ValueError,
        struct.error,
        Image.DecompressionBombError,
    ) as error:
        raise InvalidImageError(_INVALID_IMAGE_MESSAGE) from error

    try:
        with image:
            detected_format = (image.format or "").upper()
            if detected_format not in ACCEPTED_CONTENT_FORMATS[expected_format]:
                raise InvalidImageError(
                    f"File content ({detected_format or 'unknown'}) does not match "
                    f"extension {extension}."
                )
            if image.width * image.height > max_pixels:
                raise InvalidImageError("Image dimensions are too large.")
            if expected_format in ("PNG", "WEBP"):
                # APNG / アニメーション WebP を先頭フレームだけにするとデータ欠損に
                # なるため、明示的に拒否する（アニメーションは GIF のみ対応）。
                try:
                    frame_count = getattr(image, "n_frames", 1)
                except (OSError, ValueError, IndexError, struct.error) as error:
                    raise InvalidImageError(_INVALID_IMAGE_MESSAGE) from error
                if frame_count > 1:
                    label = "APNG" if expected_format == "PNG" else "Animated WebP"
                    raise InvalidImageError(
                        f"{label} is not supported. Upload it as GIF or a static image."
                    )

            # デコード時のエラーだけを「不正な画像」として扱う。
            # 保存時の OSError はディスク障害などなので呼び出し側で 500 にする。
            try:
                if expected_format == "GIF":
                    _validate_gif(image, max_pixels)
                else:
                    image.load()
            except InvalidImageError:
                raise
            except (
                UnidentifiedImageError,
                OSError,
                SyntaxError,
                EOFError,
                IndexError,
                ValueError,
                struct.error,
                Image.DecompressionBombError,
            ) as error:
                raise InvalidImageError(_INVALID_IMAGE_MESSAGE) from error

            if expected_format == "GIF":
                stream.seek(0)
                with temporary.open("wb") as output:
                    shutil.copyfileobj(stream, output)
            else:
                _reencode(image, temporary, expected_format)

        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _validate_gif(image: Image.Image, max_pixels: int) -> None:
    """GIF の全フレームを検証し、合計ピクセル数が上限以下か確認する。"""
    total_pixels = 0
    try:
        for frame in ImageSequence.Iterator(image):
            total_pixels += frame.width * frame.height
            if total_pixels > max_pixels:
                raise InvalidImageError("Image dimensions are too large.")
            frame.load()
    except Image.DecompressionBombError as error:
        raise InvalidImageError("Image dimensions are too large.") from error


def _reencode(image: Image.Image, destination: Path, image_format: str) -> None:
    """メタデータを落として画像を再エンコードする。

    ICC プロファイルだけは色味を保つため引き継ぐ。EXIF（撮影場所などを
    含む）・XMP・コメント・テキストチャンクは引き継がない。
    """
    ImageOps.exif_transpose(image, in_place=True)  # 回転情報をピクセルに反映
    icc_profile = image.info.get("icc_profile")
    transparency = image.info.get("transparency")
    image.info.clear()
    if image_format == "PNG" and transparency is not None:
        image.info["transparency"] = transparency

    save_options: dict[str, object] = {}
    if icc_profile:
        save_options["icc_profile"] = icc_profile

    if image_format == "JPEG":
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        try:
            # 元の量子化テーブルを保てれば再圧縮による劣化を抑えられる
            image.save(destination, format="JPEG", quality="keep", **save_options)
        except (OSError, ValueError):
            image.save(
                destination,
                format="JPEG",
                quality=90,
                optimize=True,
                **save_options,
            )
    elif image_format == "PNG":
        image.save(destination, format="PNG", optimize=True, **save_options)
    elif image_format == "WEBP":
        image.save(
            destination,
            format="WEBP",
            quality=90,
            method=4,
            **save_options,
        )
    else:  # pragma: no cover - 呼び出し側で拡張子を検証済み
        raise InvalidImageError(f"Unsupported image format: {image_format}")


def _save_svg(file_storage: FileStorage, destination: Path) -> None:
    """SVG を最小限の検証だけ行って保存する。

    SVG はスクリプトを含められるため、この関数はサニタイズを行わない。
    信頼できる送信元からのみ ``ALLOW_SVG=1`` を有効にすること。
    """
    stream = file_storage.stream
    stream.seek(0)
    payload = stream.read()

    if _FORBIDDEN_SVG_DECLARATION.search(payload):
        raise InvalidImageError("SVG must not contain DOCTYPE or ENTITY declarations.")
    try:
        # defusedxml は DTD・実体参照・外部参照を既定で拒否する
        root = SafeElementTree.fromstring(payload)
    except (ParseError, DefusedXmlException) as error:
        raise InvalidImageError("Invalid SVG file.") from error
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise InvalidImageError("Invalid SVG file: root element must be <svg>.")

    temporary = _temporary_path(destination)
    try:
        temporary.write_bytes(payload)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)

    logger.warning(
        "SVG はサニタイズせずに保存しました（信頼できる送信元のみ有効化してください）: %s",
        destination.name,
    )

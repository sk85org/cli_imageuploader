"""既存画像の取り込みと DB 登録を行う移行バッチ。

``images_old/``（Docker では ``/images_old``）の画像を ``images/`` にコピーし、
``images/`` 内の画像を DB に登録する。何度実行しても重複登録しない。
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import database
from config import BASE_DIR, resolve_db_path, resolve_upload_dir
from images import KNOWN_EXTENSIONS

logger = logging.getLogger(__name__)


def resolve_legacy_dir() -> Path:
    """旧画像ディレクトリの場所を返す。"""
    docker_path = Path("/images_old")
    if docker_path.is_dir():
        return docker_path
    return BASE_DIR / "images_old"


def _image_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in KNOWN_EXTENSIONS
    )


def copy_legacy_images(
    source_dir: Path | str,
    destination_dir: Path | str,
) -> tuple[int, int]:
    """旧ディレクトリから画像をコピーする。

    既存ファイルは上書きしない。戻り値は ``(コピー件数, 失敗件数)``。
    """
    source = Path(source_dir)
    destination = Path(destination_dir)

    if not source.is_dir():
        logger.info("移行元ディレクトリが見つかりません: %s", source)
        return 0, 0

    destination.mkdir(parents=True, exist_ok=True)
    copied = 0
    failed = 0
    for source_file in _image_files(source):
        target_file = destination / source_file.name
        if target_file.exists():
            continue
        try:
            shutil.copy2(source_file, target_file)
        except OSError:
            failed += 1
            logger.exception("画像のコピーに失敗しました: %s", source_file)
        else:
            copied += 1

    return copied, failed


def register_images(directory: Path | str, db_path: Path | str) -> int:
    """ディレクトリ内の画像を DB に登録し、新規登録件数を返す。"""
    filenames = [path.name for path in _image_files(Path(directory))]
    if not filenames:
        return 0
    return database.add_images(db_path, filenames)


def main() -> int:
    """バッチ処理のエントリポイント。"""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    upload_dir = resolve_upload_dir()
    db_path = resolve_db_path()
    legacy_dir = resolve_legacy_dir()

    copied, failed = copy_legacy_images(legacy_dir, upload_dir)
    logger.info(
        "移行元 %s から %d 件コピーしました（失敗 %d 件）",
        legacy_dir,
        copied,
        failed,
    )

    database.init_db(db_path)
    registered = register_images(upload_dir, db_path)
    logger.info(
        "画像 %d 件を新規登録しました（保存先: %s / DB: %s）",
        registered,
        upload_dir,
        db_path,
    )

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""移行バッチと DB 初期化のテスト。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import batch
import database


def _write(path: Path, content: bytes = b"dummy") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_register_images_is_idempotent(tmp_path: Path) -> None:
    upload_dir = tmp_path / "images"
    db_path = tmp_path / "db" / "images.db"
    upload_dir.mkdir()
    _write(upload_dir / "a.jpg")
    _write(upload_dir / "b.png")
    _write(upload_dir / "notes.txt")
    database.init_db(db_path)

    assert batch.register_images(upload_dir, db_path) == 2
    assert batch.register_images(upload_dir, db_path) == 0

    _, total = database.search_images(db_path, limit=100, offset=0)
    assert total == 2


def test_copy_legacy_images_skips_existing_and_non_images(tmp_path: Path) -> None:
    source = tmp_path / "images_old"
    destination = tmp_path / "images"
    _write(source / "new.jpg", b"new")
    _write(source / "existing.png", b"new-content")
    _write(source / "notes.txt", b"text")
    _write(destination / "existing.png", b"old-content")

    copied, failed = batch.copy_legacy_images(source, destination)

    assert (copied, failed) == (1, 0)
    assert (destination / "new.jpg").read_bytes() == b"new"
    assert (destination / "existing.png").read_bytes() == b"old-content"
    assert not (destination / "notes.txt").exists()


def test_copy_legacy_images_handles_missing_source(tmp_path: Path) -> None:
    assert batch.copy_legacy_images(tmp_path / "missing", tmp_path / "images") == (0, 0)


def test_init_db_removes_legacy_duplicates_and_adds_unique_index(tmp_path: Path) -> None:
    db_path = tmp_path / "db" / "images.db"
    db_path.parent.mkdir()
    conn = sqlite3.connect(db_path)
    conn.executescript(database.SCHEMA)
    conn.executemany(
        "INSERT INTO image_collection (filename) VALUES (?)",
        [("a.jpg",), ("a.jpg",), ("b.jpg",)],
    )
    conn.commit()
    conn.close()

    database.init_db(db_path)

    rows, total = database.search_images(db_path, limit=10, offset=0)
    assert total == 2
    assert {row["filename"] for row in rows} == {"a.jpg", "b.jpg"}

    # 一意インデックスにより、重複は追加されない
    assert database.add_images(db_path, ["a.jpg", "c.jpg"]) == 1
    _, total_after = database.search_images(db_path, limit=10, offset=0)
    assert total_after == 3


def test_add_images_ignores_duplicates_in_input(tmp_path: Path) -> None:
    db_path = tmp_path / "db" / "images.db"
    database.init_db(db_path)
    assert database.add_images(db_path, ["x.jpg", "x.jpg", "y.jpg"]) == 2
    assert database.add_images(db_path, []) == 0


def test_batch_main_registers_existing_images(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload_dir = tmp_path / "images"
    db_path = tmp_path / "db" / "images.db"
    upload_dir.mkdir()
    _write(upload_dir / "one.png")
    _write(upload_dir / "two.jpeg")

    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setattr(batch, "resolve_legacy_dir", lambda: tmp_path / "missing_old")

    assert batch.main() == 0

    rows, total = database.search_images(db_path, limit=10, offset=0)
    assert total == 2
    assert {row["filename"] for row in rows} == {"one.png", "two.jpeg"}

    # 2 回目は新規登録なし
    assert batch.main() == 0
    _, total_again = database.search_images(db_path, limit=10, offset=0)
    assert total_again == 2


def test_init_db_retries_after_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "db" / "images.db"
    real_init = database._init_db_once
    calls: list[int] = []

    def flaky_init(path: Path) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        real_init(path)

    monkeypatch.setattr(database, "_init_db_once", flaky_init)
    database.init_db(db_path)

    assert len(calls) == 2
    assert database.ping(db_path) is None

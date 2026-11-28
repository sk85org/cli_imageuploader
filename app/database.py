"""SQLite の接続管理と ``image_collection`` へのアクセス。"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS image_collection (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL
);
"""

UNIQUE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_image_collection_filename
    ON image_collection (filename);
"""


def escape_like(value: str) -> str:
    """LIKE 検索のワイルドカード文字をエスケープする。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def connect(db_path: Path | str) -> sqlite3.Connection:
    """1 リクエスト用の SQLite 接続を作る。

    WAL モードは :func:`init_db` で有効化する。接続ごとにロック待ち時間を
    設定し、複数の Gunicorn ワーカーで同時に書き込んでも即座に失敗しない
    ようにしている。
    """
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


INIT_ATTEMPTS = 5
INIT_RETRY_DELAY_SECONDS = 0.1


def init_db(db_path: Path | str) -> None:
    """スキーマ作成・重複整理・WAL 有効化を冪等に行う。

    旧バージョンでは同じファイル名が重複登録されていたため、既存データを
    整理したうえで ``filename`` に一意制約を付ける。複数のワーカーが同時に
    起動しても安全なように、一意インデックスは ``IF NOT EXISTS`` で作り、
    ロック競合時は短い間隔でリトライする。
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    for attempt in range(INIT_ATTEMPTS):
        try:
            _init_db_once(path)
            return
        except sqlite3.OperationalError as error:
            message = str(error).lower()
            is_locked = "locked" in message or "busy" in message
            if not is_locked or attempt == INIT_ATTEMPTS - 1:
                raise
            time.sleep(INIT_RETRY_DELAY_SECONDS * (attempt + 1))


def _init_db_once(path: Path) -> None:
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)

        index_exists = conn.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'index' AND name = 'idx_image_collection_filename'"
        ).fetchone()
        if index_exists is None:
            # 旧バージョンの重複を整理してから一意インデックスを付ける。
            # インデックスが既にあれば移行済みなので毎回の DELETE は行わない。
            conn.execute(
                "DELETE FROM image_collection WHERE id NOT IN "
                "(SELECT MIN(id) FROM image_collection GROUP BY filename)"
            )
            conn.execute(UNIQUE_INDEX)
        conn.commit()


def ping(db_path: Path | str) -> None:
    """データベースが書き込み可能かを確認する。

    ``SELECT 1`` だけでは読み取り専用の DB でも成功してしまうため、
    ``BEGIN IMMEDIATE`` で書き込みロックを取得できるか確認してロールバックする。
    """
    with closing(connect(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
        finally:
            conn.rollback()


def add_image(db_path: Path | str, filename: str) -> int:
    """画像を 1 件登録し、採番された ID を返す。"""
    with closing(connect(db_path)) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO image_collection (filename) VALUES (?)",
            (filename,),
        )
        return int(cursor.lastrowid)


def add_images(db_path: Path | str, filenames: list[str]) -> int:
    """ファイル名をまとめて登録し、新規に追加された件数を返す。

    既に登録済みのファイル名は無視する（冪等）。移行バッチから使う。
    """
    unique_names = list(dict.fromkeys(filenames))
    if not unique_names:
        return 0

    with closing(connect(db_path)) as conn, conn:
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO image_collection (filename) VALUES (?)",
            [(name,) for name in unique_names],
        )
        return conn.total_changes - before


def search_images(
    db_path: Path | str,
    query: str = "",
    *,
    limit: int,
    offset: int,
) -> tuple[list[sqlite3.Row], int]:
    """ファイル名の部分一致検索を行い、ページ分の行と総件数を返す。

    ``where`` は固定文字列、値はすべてプレースホルダーで渡すため、
    SQL インジェクションの心配はない。
    """
    where = ""
    params: list[object] = []
    if query:
        where = " WHERE filename LIKE ? ESCAPE '\\'"
        params.append(f"%{escape_like(query)}%")

    with closing(connect(db_path)) as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM image_collection{where}",  # noqa: S608
            params,
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT id, filename FROM image_collection{where} "  # noqa: S608
            "ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return list(rows), int(total)


def delete_image(db_path: Path | str, image_id: int) -> str | None:
    """レコードを削除し、削除したファイル名を返す。

    存在しなければ ``None``。``BEGIN IMMEDIATE`` で書き込みロックを先に取得
    するため、同時削除でも二重削除にならない。
    """
    with closing(connect(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT filename FROM image_collection WHERE id = ?",
                (image_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return None

            conn.execute("DELETE FROM image_collection WHERE id = ?", (image_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return str(row["filename"])


def restore_image(db_path: Path | str, image_id: int, filename: str) -> bool:
    """ファイル削除に失敗したときにレコードを復元する。"""
    with closing(connect(db_path)) as conn, conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO image_collection (id, filename) VALUES (?, ?)",
            (image_id, filename),
        )
        return cursor.rowcount > 0

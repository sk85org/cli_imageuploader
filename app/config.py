"""環境変数からアプリケーション設定を読み込む。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# リポジトリのルート（app/ の親ディレクトリ）
BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_MAX_UPLOAD_MB = 20
DEFAULT_MAX_IMAGE_PIXELS = 50_000_000
DEFAULT_PAGE_SIZE = 100
MIN_API_KEY_LENGTH = 32

# ドキュメントやサンプルに載っている既知のプレースホルダー
WEAK_API_KEYS = frozenset(
    {
        "change-me-to-a-long-random-string",
        "your-secret-key",
        "test-api-key",
    }
)


def _env_int(name: str, default: int, *, minimum: int | None = None) -> int:
    """整数の環境変数を読み込む。未設定なら default を返す。"""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} には整数を指定してください: {raw!r}") from error
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} は {minimum} 以上で指定してください: {value}")
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    """真偽値の環境変数を読み込む。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def resolve_upload_dir() -> Path:
    """画像の保存先を返す。

    優先順位: 環境変数 ``UPLOAD_DIR`` > ``/images``（Docker） >
    プロジェクト直下の ``images/``。
    """
    configured = os.environ.get("UPLOAD_DIR")
    if configured:
        return Path(configured).expanduser()

    docker_path = Path("/images")
    if docker_path.is_dir():
        return docker_path
    return BASE_DIR / "images"


def resolve_db_path() -> Path:
    """SQLite ファイルのパスを返す。

    優先順位: 環境変数 ``DB_PATH`` > ``/db/images.db``（Docker） >
    プロジェクト直下の ``db/images.db``。
    """
    configured = os.environ.get("DB_PATH")
    if configured:
        return Path(configured).expanduser()

    docker_dir = Path("/db")
    if docker_dir.is_dir():
        return docker_dir / "images.db"
    return BASE_DIR / "db" / "images.db"


@dataclass(frozen=True)
class Settings:
    """アプリケーションの実行時設定。"""

    api_key: str
    upload_dir: Path
    db_path: Path
    allow_svg: bool = False
    max_content_length: int = DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
    page_size: int = DEFAULT_PAGE_SIZE
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError("API_KEY を空にすることはできません。")
        if len(self.api_key) < MIN_API_KEY_LENGTH:
            raise ValueError(f"API_KEY は {MIN_API_KEY_LENGTH} 文字以上にしてください。")
        if self.api_key in WEAK_API_KEYS:
            raise ValueError(
                "API_KEY に既知のプレースホルダーは使用できません。"
                " ランダムな値に変更してください。"
            )
        if self.max_content_length <= 0:
            raise ValueError("max_content_length は正の値で指定してください。")
        if not 1 <= self.page_size <= DEFAULT_PAGE_SIZE:
            raise ValueError(f"page_size は 1〜{DEFAULT_PAGE_SIZE} で指定してください。")
        if self.max_image_pixels <= 0:
            raise ValueError("max_image_pixels は正の値で指定してください。")

        # 文字列で渡されても Path として扱えるようにする
        object.__setattr__(self, "upload_dir", Path(self.upload_dir))
        object.__setattr__(self, "db_path", Path(self.db_path))

    @classmethod
    def from_env(cls) -> Settings:
        """環境変数から設定を構築する。

        ``API_KEY`` は必須。未設定の場合は分かりやすいエラーで起動を止める。
        """
        api_key = os.environ.get("API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "API_KEY 環境変数が未設定です。"
                f" {MIN_API_KEY_LENGTH} 文字以上のランダム値が必要です。"
                " 例: API_KEY=\"$(python -c 'import secrets; "
                "print(secrets.token_urlsafe(32))')\" "
                "uv run flask --app app/main.py run --port 5050"
            )

        max_upload_mb = _env_int("MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB, minimum=1)
        max_image_pixels = _env_int("MAX_IMAGE_PIXELS", DEFAULT_MAX_IMAGE_PIXELS, minimum=1)
        return cls(
            api_key=api_key,
            upload_dir=resolve_upload_dir(),
            db_path=resolve_db_path(),
            allow_svg=_env_bool("ALLOW_SVG"),
            max_content_length=max_upload_mb * 1024 * 1024,
            max_image_pixels=max_image_pixels,
        )

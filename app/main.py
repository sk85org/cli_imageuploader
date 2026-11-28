"""画像アップロード API の Flask アプリケーション。"""

from __future__ import annotations

import logging
import os
import secrets
import sqlite3
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar, cast

from flask import Blueprint, Flask, Response, current_app, jsonify, request
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

import database
from config import Settings
from images import (
    InvalidImageError,
    allowed_extensions,
    new_filename,
    remove_upload_file,
    save_upload,
)

F = TypeVar("F", bound=Callable[..., Any])
MAX_QUERY_LENGTH = 200
MAX_SQLITE_INTEGER = 2**63 - 1
LOG_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
}

bp = Blueprint("imageuploader", __name__)


def _settings() -> Settings:
    """現在のアプリに紐付いた設定を返す。"""
    return cast(Settings, current_app.extensions["imageuploader_settings"])


def _error(message: str, status: int) -> tuple[Response, int]:
    """JSON 形式のエラーレスポンスを作る。"""
    return jsonify({"error": message}), status


def require_api_key(view: F) -> F:
    """``X-API-Key`` ヘッダーを検証するデコレーター。

    文字列同士ではなくバイト列で比較することで、非 ASCII のキーでも
    :func:`secrets.compare_digest` を安全に使える。
    """

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        expected = _settings().api_key.encode("utf-8")
        supplied = request.headers.get("X-API-Key", "").encode("utf-8")
        if not secrets.compare_digest(supplied, expected):
            return _error(
                "Unauthorized. Please provide a valid 'x-api-key' header.",
                401,
            )
        return view(*args, **kwargs)

    return cast(F, wrapper)


@bp.get("/")
def index() -> Response:
    """死活監視用の軽量なエンドポイント。"""
    return Response("running", mimetype="text/plain")


@bp.get("/api/health")
def health() -> tuple[Response, int]:
    """DB の書き込み可否と保存先の疎通も含めたヘルスチェック。"""
    settings = _settings()
    try:
        database.ping(settings.db_path)
        if not os.access(settings.upload_dir, os.W_OK):
            raise PermissionError(f"Upload directory is not writable: {settings.upload_dir}")
    except (sqlite3.Error, OSError):
        current_app.logger.exception("Health check failed")
        return jsonify({"status": "error"}), 503
    return jsonify({"status": "ok"}), 200


@bp.post("/api/upload")
@require_api_key
def upload_file() -> tuple[Response, int]:
    """画像を検証・保存し、メタデータを DB に登録する。"""
    settings = _settings()
    file = request.files.get("file")
    if file is None or not file.filename:
        return _error("file is required in form-data.", 400)

    extension = Path(file.filename).suffix.lower()
    if extension not in allowed_extensions(settings.allow_svg):
        allowed = ", ".join(
            sorted(ext.lstrip(".") for ext in allowed_extensions(settings.allow_svg))
        )
        return _error(
            f"Unsupported file format ({extension or 'none'}). Allowed: {allowed}",
            400,
        )

    filename = new_filename(extension)
    try:
        save_upload(
            file,
            settings.upload_dir,
            filename,
            allow_svg=settings.allow_svg,
            max_pixels=settings.max_image_pixels,
        )
    except InvalidImageError as error:
        return _error(str(error), 400)
    except OSError:
        current_app.logger.exception("Failed to store uploaded file %s", filename)
        return _error("Failed to store the uploaded file.", 500)

    try:
        image_id = database.add_image(settings.db_path, filename)
    except sqlite3.Error:
        current_app.logger.exception("Failed to register uploaded file %s", filename)
        try:
            (settings.upload_dir / filename).unlink(missing_ok=True)
        except OSError:
            current_app.logger.exception("Failed to clean up orphaned upload %s", filename)
        return _error("Failed to register the uploaded file.", 500)

    return (
        jsonify(
            {
                "message": "File uploaded successfully",
                "filename": filename,
                "_id": str(image_id),
            }
        ),
        200,
    )


@bp.get("/api/search")
def search() -> tuple[Response, int]:
    """ファイル名の部分一致検索。新しい順に最大 100 件返す。

    ブログの画像一覧取得用のため、読み取り専用の検索は未認証で公開する。
    """
    settings = _settings()

    query = request.args.get("filename", "").strip()
    if len(query) > MAX_QUERY_LENGTH:
        return _error(
            f"filename query must be {MAX_QUERY_LENGTH} characters or fewer.",
            400,
        )

    try:
        offset = int(request.args.get("offset", "0"))
    except (TypeError, ValueError, OverflowError):
        return _error("offset must be an integer value", 400)
    if offset < 0 or offset > MAX_SQLITE_INTEGER:
        return _error("offset must be between 0 and 9223372036854775807", 400)

    rows, total = database.search_images(
        settings.db_path,
        query=query,
        limit=settings.page_size,
        offset=offset,
    )
    images = [{"_id": str(row["id"]), "filename": row["filename"]} for row in rows]

    return (
        jsonify(
            {
                "results": images,
                "total": total,
                "count": len(images),
                "limit": settings.page_size,
                "offset": offset,
                "has_more": offset + len(images) < total,
            }
        ),
        200,
    )


@bp.delete("/api/images/<image_id>")
@require_api_key
def delete_image(image_id: str) -> tuple[Response, int]:
    """DB レコードとディスク上の画像を削除する。"""
    settings = _settings()
    if not image_id.isascii() or not image_id.isdigit() or image_id.startswith("0"):
        return _error("Invalid ID format", 400)
    try:
        parsed_id = int(image_id)
    except ValueError:
        return _error("Invalid ID format", 400)
    if parsed_id > MAX_SQLITE_INTEGER:
        return _error("Invalid ID format", 400)

    filename = database.delete_image(settings.db_path, parsed_id)
    if filename is None:
        return _error("Image not found", 404)

    try:
        existed = remove_upload_file(settings.upload_dir, filename)
    except (OSError, ValueError):
        current_app.logger.exception("Failed to delete file for image id %s", parsed_id)
        try:
            database.restore_image(settings.db_path, parsed_id, filename)
        except sqlite3.Error:
            current_app.logger.exception("Failed to restore DB record for image id %s", parsed_id)
        return _error("Failed to delete file from disk.", 500)

    if not existed:
        return (
            jsonify(
                {
                    "message": (f"Record deleted, but file {filename} was not found on disk"),
                    "id": str(parsed_id),
                }
            ),
            200,
        )
    return (
        jsonify(
            {
                "message": f"Image {filename} deleted successfully",
                "id": str(parsed_id),
            }
        ),
        200,
    )


def create_app(settings: Settings | None = None) -> Flask:
    """アプリケーションを作成する。

    Args:
        settings: テストなどで明示的に設定を渡す場合に指定する。
            省略時は環境変数から :class:`Settings` を構築する。
    """
    settings = settings or Settings.from_env()

    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=settings.max_content_length)
    # エラーメッセージを日本語で返しても \uXXXX にならないようにする
    app.json.ensure_ascii = False
    app.extensions["imageuploader_settings"] = settings
    app.logger.setLevel(LOG_LEVELS.get(os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO))

    # 保存先と DB を先に用意する（存在しなければ作成）
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    database.init_db(settings.db_path)

    app.register_blueprint(bp)

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(), camera=()",
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def handle_too_large(_: RequestEntityTooLarge) -> tuple[Response, int]:
        max_mb = max(1, settings.max_content_length // (1024 * 1024))
        return _error(f"Upload exceeds the maximum size of {max_mb} MB.", 413)

    @app.errorhandler(HTTPException)
    def handle_http_exception(
        error: HTTPException,
    ) -> tuple[Response, int] | Response:
        if request.path.startswith("/api/"):
            return _error(error.description or error.name, error.code or 500)
        return error.get_response()

    @app.errorhandler(Exception)
    def handle_unexpected(error: Exception) -> tuple[Response, int] | Response:
        app.logger.exception("Unhandled error on %s %s: %s", request.method, request.path, error)
        if request.path.startswith("/api/"):
            return _error("Internal server error.", 500)
        return Response("Internal Server Error", status=500, mimetype="text/plain")

    return app


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    create_app().run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5050")),
    )

"""API エンドポイントのテスト。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from flask.testing import FlaskClient

import database
from config import Settings
from helpers import (
    make_animated_gif,
    make_animated_webp,
    make_apng,
    make_image_bytes,
    upload_image,
)


def _upload_ok(
    client: FlaskClient,
    headers: dict[str, str],
    settings: Settings,
    **kwargs: Any,
) -> tuple[dict[str, Any], Path]:
    response = upload_image(
        client,
        make_image_bytes(**kwargs),
        "photo.png",
        headers,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    payload = response.get_json()
    path = settings.upload_dir / payload["filename"]
    return payload, path


def test_index(client: FlaskClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.get_data(as_text=True) == "running"
    assert response.mimetype == "text/plain"


def test_health(client: FlaskClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_health_reports_database_failure(
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "ping", fail)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.get_json() == {"status": "error"}


def test_health_reports_unwritable_upload_dir(
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import main as app_module

    monkeypatch.setattr(app_module.os, "access", lambda *args, **kwargs: False)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.get_json() == {"status": "error"}


def test_upload_requires_api_key(client: FlaskClient, settings: Settings) -> None:
    response = upload_image(client, make_image_bytes(), "photo.png")
    assert response.status_code == 401
    assert "x-api-key" in response.get_json()["error"]
    assert list(settings.upload_dir.iterdir()) == []


def test_upload_rejects_missing_file(
    client: FlaskClient,
    auth_headers: dict[str, str],
) -> None:
    response = client.post("/api/upload", data={}, headers=auth_headers)
    assert response.status_code == 400
    assert "file is required" in response.get_json()["error"]


def test_upload_rejects_unknown_extension(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    response = upload_image(client, b"hello", "notes.txt", auth_headers)
    assert response.status_code == 400
    assert "Unsupported file format" in response.get_json()["error"]
    assert list(settings.upload_dir.iterdir()) == []


def test_upload_saves_file_and_registers_record(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    payload, path = _upload_ok(client, auth_headers, settings)

    assert path.is_file()
    assert payload["message"] == "File uploaded successfully"
    assert payload["filename"].endswith(".png")
    assert len(payload["_id"]) > 0

    response = client.get("/api/search")
    data = response.get_json()
    assert data["total"] == 1
    assert data["count"] == 1
    assert data["has_more"] is False
    assert data["results"][0] == {"_id": payload["_id"], "filename": payload["filename"]}


def test_upload_rejects_spoofed_image(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    response = upload_image(client, b"<html>not an image</html>", "fake.jpg", auth_headers)
    assert response.status_code == 400
    assert "Invalid or corrupted image" in response.get_json()["error"]
    assert list(settings.upload_dir.iterdir()) == []


def test_upload_rejects_extension_content_mismatch(
    client: FlaskClient,
    auth_headers: dict[str, str],
) -> None:
    response = upload_image(client, make_image_bytes(), "photo.jpg", auth_headers)
    assert response.status_code == 400
    assert "does not match" in response.get_json()["error"]


def test_upload_enforces_request_size_limit(
    build_app: Any,
    auth_headers: dict[str, str],
) -> None:
    limited_client = build_app(max_content_length=256).test_client()
    response = upload_image(limited_client, b"x" * 2048, "big.png", auth_headers)
    assert response.status_code == 413
    assert "maximum size" in response.get_json()["error"]


def test_upload_rejects_too_many_pixels(
    build_app: Any,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    limited_client = build_app(max_image_pixels=100).test_client()
    response = upload_image(
        limited_client,
        make_image_bytes(size=(20, 20)),
        "large.png",
        auth_headers,
    )
    assert response.status_code == 400
    assert list(settings.upload_dir.iterdir()) == []


def test_upload_svg_is_disabled_by_default(
    client: FlaskClient,
    auth_headers: dict[str, str],
) -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="2" height="2"/></svg>'
    response = upload_image(client, svg, "icon.svg", auth_headers)
    assert response.status_code == 400
    assert "Unsupported file format" in response.get_json()["error"]


def test_upload_svg_when_enabled(
    build_app: Any,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    svg_client = build_app(allow_svg=True).test_client()
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="2" height="2"/></svg>'
    response = upload_image(svg_client, svg, "icon.svg", auth_headers)
    assert response.status_code == 200
    path = settings.upload_dir / response.get_json()["filename"]
    assert path.read_bytes() == svg


def test_upload_rejects_invalid_svg_when_enabled(
    build_app: Any,
    auth_headers: dict[str, str],
) -> None:
    svg_client = build_app(allow_svg=True).test_client()
    response = upload_image(svg_client, b"<html/>", "icon.svg", auth_headers)
    assert response.status_code == 400
    assert "Invalid SVG" in response.get_json()["error"]


def test_upload_rejects_svg_with_doctype(
    build_app: Any,
    auth_headers: dict[str, str],
) -> None:
    svg_client = build_app(allow_svg=True).test_client()
    svg = (
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>'
    )
    response = upload_image(svg_client, svg, "icon.svg", auth_headers)
    assert response.status_code == 400
    assert "DOCTYPE" in response.get_json()["error"]


def test_search_filters_by_filename(
    client: FlaskClient,
    settings: Settings,
) -> None:
    for name in ("alpha.jpg", "beta.jpg", "gamma.png"):
        database.add_image(settings.db_path, name)

    response = client.get(
        "/api/search",
        query_string={"filename": "alp"},
    )
    data = response.get_json()
    assert data["total"] == 1
    assert [item["filename"] for item in data["results"]] == ["alpha.jpg"]


def test_search_escapes_wildcards(
    client: FlaskClient,
    settings: Settings,
) -> None:
    for name in ("100%.jpg", "100_.jpg", "100x.jpg"):
        database.add_image(settings.db_path, name)

    percent = client.get("/api/search", query_string={"filename": "%"}).get_json()
    assert [item["filename"] for item in percent["results"]] == ["100%.jpg"]

    underscore = client.get("/api/search", query_string={"filename": "_"}).get_json()
    assert [item["filename"] for item in underscore["results"]] == ["100_.jpg"]


def test_search_pagination(
    build_app: Any,
    settings: Settings,
) -> None:
    paged_client = build_app(page_size=2).test_client()
    for index in range(3):
        database.add_image(settings.db_path, f"page-{index}.jpg")

    first = paged_client.get("/api/search").get_json()
    assert first["total"] == 3
    assert first["count"] == 2
    assert first["limit"] == 2
    assert first["offset"] == 0
    assert first["has_more"] is True

    second = paged_client.get("/api/search?offset=2").get_json()
    assert second["total"] == 3
    assert second["count"] == 1
    assert second["offset"] == 2
    assert second["has_more"] is False


def test_search_rejects_invalid_offset(
    client: FlaskClient,
) -> None:
    for raw in ("abc", "-1", "99999999999999999999"):
        response = client.get(f"/api/search?offset={raw}")
        assert response.status_code == 400, raw
        assert "offset" in response.get_json()["error"]


def test_search_rejects_overlong_query(
    client: FlaskClient,
) -> None:
    response = client.get(
        "/api/search",
        query_string={"filename": "a" * 201},
    )
    assert response.status_code == 400
    assert "200 characters" in response.get_json()["error"]


def test_delete_removes_record_and_file(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    payload, path = _upload_ok(client, auth_headers, settings)
    assert path.exists()

    response = client.delete(f"/api/images/{payload['_id']}", headers=auth_headers)
    assert response.status_code == 200
    assert payload["filename"] in response.get_json()["message"]
    assert not path.exists()
    assert client.get("/api/search").get_json()["total"] == 0

    again = client.delete(f"/api/images/{payload['_id']}", headers=auth_headers)
    assert again.status_code == 404


def test_delete_requires_api_key(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    payload, path = _upload_ok(client, auth_headers, settings)
    response = client.delete(f"/api/images/{payload['_id']}")
    assert response.status_code == 401
    assert path.exists()


def test_delete_rejects_invalid_id(
    client: FlaskClient,
    auth_headers: dict[str, str],
) -> None:
    for raw in ("abc", "0", "01", "-1", "+5", "1_0", "\u0661\u0662"):
        assert client.delete(f"/api/images/{raw}", headers=auth_headers).status_code == 400, raw
    assert client.delete("/api/images/9999", headers=auth_headers).status_code == 404
    assert (
        client.delete("/api/images/99999999999999999999", headers=auth_headers).status_code == 400
    )


def test_delete_restores_record_when_file_removal_fails(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import main as app_module

    payload, path = _upload_ok(client, auth_headers, settings)

    def fail_removal(*args: Any, **kwargs: Any) -> None:
        raise OSError("read-only filesystem")

    monkeypatch.setattr(app_module, "remove_upload_file", fail_removal)

    response = client.delete(f"/api/images/{payload['_id']}", headers=auth_headers)
    assert response.status_code == 500

    # DB レコードとファイルの両方が残っていること
    assert path.exists()
    _, total = database.search_images(settings.db_path, limit=10, offset=0)
    assert total == 1


def test_api_errors_are_json(client: FlaskClient) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.is_json
    assert "error" in response.get_json()


def test_security_headers(client: FlaskClient) -> None:
    response = client.get("/api/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "geolocation=()" in response.headers["Permissions-Policy"]


def test_uploaded_animated_gif_keeps_animation(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    response = upload_image(client, make_animated_gif(), "animation.gif", auth_headers)
    assert response.status_code == 200
    path = settings.upload_dir / response.get_json()["filename"]

    from PIL import Image

    with Image.open(path) as saved:
        assert saved.n_frames == 2


def test_upload_rejects_utf16_svg_with_entity(
    build_app: Any,
    auth_headers: dict[str, str],
) -> None:
    svg_client = build_app(allow_svg=True).test_client()
    svg = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>'
    ).encode("utf-16")
    response = upload_image(svg_client, svg, "icon.svg", auth_headers)
    assert response.status_code == 400
    assert "Invalid SVG" in response.get_json()["error"]


@pytest.mark.parametrize(
    ("factory", "filename", "label"),
    [
        (make_animated_webp, "animated.webp", "Animated WebP"),
        (make_apng, "animated.png", "APNG"),
    ],
)
def test_upload_rejects_animated_png_and_webp(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
    factory,
    filename: str,
    label: str,
) -> None:
    response = upload_image(client, factory(), filename, auth_headers)
    assert response.status_code == 400
    assert label in response.get_json()["error"]
    assert list(settings.upload_dir.iterdir()) == []


def test_upload_rejects_corrupt_gif(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
) -> None:
    response = upload_image(
        client,
        make_animated_gif()[:81],
        "corrupt.gif",
        auth_headers,
    )
    assert response.status_code == 400
    assert "Invalid or corrupted image" in response.get_json()["error"]
    assert list(settings.upload_dir.iterdir()) == []


def test_database_failure_removes_saved_file(
    client: FlaskClient,
    auth_headers: dict[str, str],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import main as app_module

    def fail(*args: Any, **kwargs: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(app_module.database, "add_image", fail)
    response = upload_image(client, make_image_bytes(), "photo.png", auth_headers)
    assert response.status_code == 500
    assert list(settings.upload_dir.iterdir()) == []


def test_search_is_public(client: FlaskClient) -> None:
    response = client.get("/api/search")
    assert response.status_code == 200
    assert response.get_json()["total"] == 0

"""設定読み込みのテスト。"""

from __future__ import annotations

from pathlib import Path

import pytest

from config import Settings, resolve_db_path, resolve_upload_dir


def test_from_env_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        Settings.from_env()


def test_from_env_reads_all_settings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("API_KEY", "secret-key-" + "x" * 32)
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db" / "images.db"))
    monkeypatch.setenv("MAX_UPLOAD_MB", "5")
    monkeypatch.setenv("MAX_IMAGE_PIXELS", "1234")
    monkeypatch.setenv("ALLOW_SVG", "1")

    settings = Settings.from_env()

    assert settings.api_key == "secret-key-" + "x" * 32
    assert settings.upload_dir == tmp_path / "uploads"
    assert settings.db_path == tmp_path / "db" / "images.db"
    assert settings.max_content_length == 5 * 1024 * 1024
    assert settings.max_image_pixels == 1234
    assert settings.allow_svg is True


def test_from_env_rejects_invalid_integer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "secret-key-" + "x" * 32)
    monkeypatch.setenv("MAX_UPLOAD_MB", "not-a-number")
    with pytest.raises(ValueError, match="MAX_UPLOAD_MB"):
        Settings.from_env()


def test_path_environment_overrides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "custom-images"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "custom.db"))

    assert resolve_upload_dir() == tmp_path / "custom-images"
    assert resolve_db_path() == tmp_path / "custom.db"


def test_settings_rejects_short_api_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="32"):
        Settings(
            api_key="short-key",
            upload_dir=tmp_path / "images",
            db_path=tmp_path / "db" / "images.db",
        )


def test_settings_rejects_weak_api_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="プレースホルダー"):
        Settings(
            api_key="change-me-to-a-long-random-string",
            upload_dir=tmp_path / "images",
            db_path=tmp_path / "db" / "images.db",
        )


def test_from_env_rejects_weak_api_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("API_KEY", "change-me-to-a-long-random-string")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "images"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db" / "images.db"))
    with pytest.raises(ValueError, match="プレースホルダー"):
        Settings.from_env()

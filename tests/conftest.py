"""pytest の共通フィクスチャ。"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient

APP_DIR = Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config import Settings
from main import create_app

TEST_API_KEY = "test-api-key-0123456789abcdef0123456789abcdef"


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        api_key=TEST_API_KEY,
        upload_dir=tmp_path / "images",
        db_path=tmp_path / "db" / "images.db",
    )


@pytest.fixture()
def app(settings: Settings) -> Flask:
    application = create_app(settings)
    application.config.update(TESTING=True)
    return application


@pytest.fixture()
def client(app: Flask) -> FlaskClient:
    return app.test_client()


@pytest.fixture()
def auth_headers() -> dict[str, str]:
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture()
def build_app(settings: Settings):
    """設定を差し替えたアプリを作るファクトリ。"""

    def factory(**overrides: Any) -> Flask:
        application = create_app(replace(settings, **overrides))
        application.config.update(TESTING=True)
        return application

    return factory

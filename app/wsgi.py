"""Gunicorn 用の WSGI エントリポイント。"""

from main import create_app

app = create_app()

"""Gunicorn の実行設定。

環境変数で調整できる。
- ``PORT``: 待ち受けポート（既定 8000）
- ``GUNICORN_WORKERS``: ワーカー数（既定 2）
- ``GUNICORN_TIMEOUT``: ワーカータイムアウト秒（既定 60）
- ``LOG_LEVEL``: ログレベル（既定 info）
"""

import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
# マスターでアプリを一度だけ読み込み、ワーカー起動時の DB 初期化競合を避ける
preload_app = True
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 30
keepalive = 5
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()

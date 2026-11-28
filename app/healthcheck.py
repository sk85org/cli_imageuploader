"""Docker の HEALTHCHECK 用スクリプト。"""

from __future__ import annotations

import http.client
import os
import sys


def main() -> int:
    """コンテナ内の /api/health が 200 を返せば 0 を返す。"""
    port = int(os.environ.get("PORT", "8000"))
    try:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET", "/api/health")
            response = connection.getresponse()
            return 0 if response.status == 200 else 1
        finally:
            connection.close()
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())

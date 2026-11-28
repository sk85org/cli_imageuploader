# Local Image Uploader API

`curl` などの CLI から画像をアップロード・検索・削除するための、軽量な Flask + SQLite 製 API サーバーです。
Docker Compose では nginx、アプリ、画像変換サービス（imaginary）をまとめて起動できます。

## 主な特徴

- **API キー認証**: アップロード・削除などの書き込み操作には `x-api-key` ヘッダーが必要（検索・画像配信は公開）
- **画像の検証とメタデータ除去**: Pillow で再エンコードし、EXIF（位置情報など）・XMP・コメントを除去
- **ページング検索**: ファイル名の部分一致検索を新しい順に最大 100 件返す
- **SQLite (WAL)**: 複数ワーカーからの同時アクセスに配慮した設定
- **Docker**: 非 root ユーザーで動作、ヘルスチェック付き
- **テスト**: pytest 59 件 / ruff による lint・format チェック

## ディレクトリ構成

```text
.
├── app/
│   ├── config.py          # 環境変数・設定
│   ├── database.py        # SQLite の接続とクエリ
│   ├── images.py          # 画像の検証・正規化・保存
│   ├── main.py            # Flask アプリ本体（ルーティング・認証）
│   ├── batch.py           # 既存画像の移行バッチ
│   ├── wsgi.py            # Gunicorn 用エントリポイント
│   ├── healthcheck.py     # Docker ヘルスチェック
│   └── gunicorn.conf.py   # Gunicorn 設定
├── tests/                 # pytest
├── templates/             # nginx テンプレート
├── Dockerfile
├── docker-compose.yml
├── nginx.conf
├── requirements.txt
├── requirements-dev.txt
└── pyproject.toml         # ruff / pytest 設定
```

## 必要な環境

- Docker Compose（Docker で動かす場合）
- Python 3.11 以上（推奨: 3.12）
- [uv](https://docs.astral.sh/uv/)（ローカル開発時。pip でも可）

---

## 🐳 Docker で起動する

### 1. API キーを用意する

`.env.example` をコピーし、十分に長いランダム値を `API_KEY` に設定します。

```bash
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
# 出力された値を .env の API_KEY= に貼り付ける（32文字以上）
```

`.env` は `.gitignore` で除外されています。**コミットしないでください。**

### 2. 起動する

```bash
mkdir -p images db
# Linux ではホストユーザーの UID/GID に合わせると権限エラーを避けやすい
export APP_UID="$(id -u)" APP_GID="$(id -g)"
docker compose up -d --build
export API_KEY="$(grep -E '^API_KEY=' .env | cut -d= -f2-)"
curl http://localhost:8587/api/health
# {"status":"ok"}
```

- API の入口は nginx の `http://<ホスト>:8587` です（既定は `0.0.0.0:8587`、ブログ配信用に公開）。ローカル限定にする場合は `.env` の `NGINX_BIND=127.0.0.1` を設定してください。
- アプリ本体（内部ポート 8000）と imaginary（内部 9000）はホストへ公開していません。外部公開は nginx の 8587 のみです。
- `API_KEY` が未設定・32文字未満・既知のプレースホルダーの場合、アプリは起動時にエラーになります（`.env.example` の値は必ず置き換えてください）。
- ログは `docker compose logs -f app` で確認できます。

### 3. 停止する

```bash
docker compose down
```

データはホスト側の `./images` と `./db` に残ります。

> **Linux で bind mount の権限エラーになる場合**
> コンテナ内のアプリは既定で UID/GID 1000 の非 root ユーザーで動作します。
> `.env` に `APP_UID` / `APP_GID` をホストユーザーの値（`id -u` / `id -g`）で設定するか、
> ホスト側で `sudo chown -R 1000:1000 images db` を実行してください。

---

## 💻 ローカルで起動する

```bash
uv venv --python 3.12
uv pip install -r requirements-dev.txt
source .venv/bin/activate

export API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
flask --app app/main.py run --port 5050
```

`flask --app app/main.py` は `create_app()` ファクトリを自動検出します。
メタデータ等の保存先は、実行時に `images/` と `db/` が自動生成されます。

Gunicorn で起動する場合:

```bash
export API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
gunicorn --chdir app --config app/gunicorn.conf.py wsgi:app
```

### テストと lint

```bash
pytest
ruff check .
ruff format --check .
pip-audit
```

自動整形する場合:

```bash
ruff format .
```

CI（GitHub Actions）では Python 3.11 / 3.12 の lint・format・テスト、`pip-audit` による依存関係監査、Docker イメージのビルド・compose 設定・nginx 設定の検証を実行します（`.github/workflows/ci.yml`）。

---

## ⚙️ 環境変数

| 変数 | 既定値 | 説明 |
| --- | --- | --- |
| `API_KEY` | （必須） | アップロード・削除用の API キー。32文字以上のランダム値。未設定・短すぎる・既知のプレースホルダーなら起動しない |
| `UPLOAD_DIR` | Docker: `/images` / ローカル: `images/` | 画像の保存先（ローカル・バッチ用。Docker では `/images` 固定） |
| `DB_PATH` | Docker: `/db/images.db` / ローカル: `db/images.db` | SQLite ファイル（ローカル・バッチ用。Docker では `/db/images.db` 固定） |
| `MAX_UPLOAD_MB` | `20` | リクエストボディの上限（MB）。nginx 側は 21 MB 固定 |
| `MAX_IMAGE_PIXELS` | `50000000` | 1 枚あたりの最大ピクセル数（展開爆弾対策） |
| `ALLOW_SVG` | `0` | `1` で SVG アップロードを許可（後述の注意を参照） |
| `LOG_LEVEL` | `INFO` | ログレベル |
| `GUNICORN_WORKERS` | `2` | Gunicorn のワーカー数（コンテナ内） |
| `GUNICORN_TIMEOUT` | `60` | ワーカータイムアウト秒（コンテナ内） |
| `PORT` | `8000` | Gunicorn の待ち受けポート（ローカル用。Docker は 8000 固定） |
| `HOST` | `127.0.0.1` | `python app/main.py` で直接起動した場合の待ち受けアドレス |
| `NGINX_BIND` | `0.0.0.0` | Docker の nginx 公開アドレス。`127.0.0.1` でローカル限定 |

`UPLOAD_DIR` / `DB_PATH` が未設定の場合、`/images`・`/db` が存在すればそれを使い、なければプロジェクト直下を使います。
Docker の app コンテナは `/tmp` が 64 MiB の tmpfs です。`MAX_UPLOAD_MB` を大きくする場合は `docker-compose.yml` の `tmpfs` サイズも増やしてください。

### データとバックアップ

- 画像: `images/`（Docker では `/images`）
- メタデータ: `db/images.db`（WAL モードのため `images.db-wal` / `images.db-shm` も生成される）
- バックアップは `images/` と `db/` を停止中にコピーするか、`sqlite3 db/images.db ".backup backup.db"` を使用してください。

---

## 🔒 認証

書き込み操作（アップロード・削除）は、次のヘッダーが必要です。読み取り専用の検索と画像配信はブログ用に未認証公開しています。

```http
x-api-key: <API_KEY>
```

- ヘッダーがない、または一致しない場合は `401 Unauthorized`（JSON）を返します。対象は `POST /api/upload` と `DELETE /api/images/<id>` です。
- 比較は `secrets.compare_digest` による定数時間比較です。
- `GET /api/search` と `/imaginary/` は未認証で利用できます（ブログの画像一覧・配信用）。`GET /` と `GET /api/health` も認証不要です。

---

## 🚀 API エンドポイント

アプリが返す API エラーは JSON（`{"error": "..."}`）で返ります。nginx 側の制限（21 MB 超の 413、レート制限の 429）は HTML になる場合があります。
以下の `curl` 例は Docker（`http://localhost:8587`）向けで、環境変数 `API_KEY` に `.env` と同じ値を設定している前提です。ローカル起動時はポートを `5050` に読み替えてください。

### 1. 死活監視

#### `GET /`

サーバーが起動しているかを確認します。認証不要。

```bash
curl http://localhost:8587/
# running
```

#### `GET /api/health`

DB の書き込み可否と画像保存先の書き込み可否も確認します。認証不要。

```bash
curl http://localhost:8587/api/health
# {"status":"ok"}
```

DB が読み取り専用・ロック中の場合や、`UPLOAD_DIR` に書き込めない場合は `503` と `{"status":"error"}` を返します。Docker のヘルスチェックはこのエンドポイントを使用しています。

---

### 2. 画像検索・一覧取得

#### `GET /api/search`

アップロードされた画像を新しい順（ID 降順）で返します。**未認証で公開**（ブログの画像一覧用）。

| クエリ | 既定値 | 説明 |
| --- | --- | --- |
| `filename` | なし | ファイル名の部分一致検索。最大 200 文字。`%` や `_` はリテラルとして扱われる |
| `offset` | `0` | スキップする件数。0 以上の整数 |

1 回の取得は最大 100 件です。

```bash
# 最新 100 件
curl "http://localhost:8587/api/search"

# ファイル名に 2026 を含むもの
curl "http://localhost:8587/api/search?filename=2026"

# 101 件目以降
curl "http://localhost:8587/api/search?offset=100"
```

レスポンス例:

```json
{
  "results": [
    {
      "_id": "1",
      "filename": "20260322-14-41-52-randomstring20chars.jpg"
    }
  ],
  "total": 1,
  "count": 1,
  "limit": 100,
  "offset": 0,
  "has_more": false
}
```

- `total`: 検索条件に一致する総件数
- `count`: 今回返した件数
- `has_more`: 次のページが存在するか

### 3. 画像のアップロード

#### `POST /api/upload`

画像を検証して保存し、メタデータを DB に登録します。**認証必須。**

| 項目 | 内容 |
| --- | --- |
| フォーム | `file`（multipart/form-data） |
| 対応形式 | `.jpg` `.jpeg` `.png` `.gif` `.webp`（`.svg` は `ALLOW_SVG=1` のときのみ） |
| サイズ上限 | 既定 20 MB（`MAX_UPLOAD_MB`）。nginx 側は 21 MB で制限 |
| ステータス | 200 / 400（形式・画像不正）/ 401 / 413（サイズ超過）/ 429（レート制限）/ 500 |

```bash
curl -H "x-api-key: $API_KEY" \
     -F "file=@/path/to/image.jpg" \
     http://localhost:8587/api/upload
```

レスポンス例:

```json
{
  "message": "File uploaded successfully",
  "filename": "20260322-14-41-52-randomstring20chars.jpg",
  "_id": "1"
}
```

ファイル名はサーバー側で `YYYYMMDD-HH-MM-SS-<ランダム文字列>.<拡張子>` に置き換えられます。

### 4. 画像の削除

#### `DELETE /api/images/<id>`

DB レコードとディスク上の画像を削除します。**認証必須。**

| ステータス | 内容 |
| --- | --- |
| 200 | 削除成功（ファイルが既に無い場合も 200） |
| 400 | ID が数値でない、0 以下、または SQLite の整数範囲外 |
| 401 | API キー不正 |
| 404 | レコードが存在しない |
| 500 | ファイル削除に失敗（DB レコードは復元されます） |

```bash
curl -X DELETE -H "x-api-key: $API_KEY" \
     http://localhost:8587/api/images/1
```

レスポンス例:

```json
{
  "message": "Image 20260322-14-41-52-randomstring20chars.jpg deleted successfully",
  "id": "1"
}
```

---

## 🖼 画像処理の仕様

| 形式 | 処理 |
| --- | --- |
| JPEG | EXIF の向きをピクセルに反映して再エンコード。EXIF/XMP/コメントを除去。画質は元の量子化テーブルを維持（失敗時は quality 90） |
| PNG | 再エンコードして EXIF/XMP/テキストを除去。透明度と ICC プロファイルは維持。APNG（アニメーション PNG）は 400 で拒否 |
| WebP | 再エンコード（quality 90）してメタデータを除去。ICC は維持。アニメーション WebP は 400 で拒否 |
| GIF | 全フレームを検証（合計ピクセル数も上限チェック）したうえで、アニメーションを保つため**バイト列をそのまま保存** |
| SVG | `ALLOW_SVG=1` のときのみ受付。XML として妥当で、ルート要素が `<svg>`、`DOCTYPE` / `ENTITY` を含まないことを検証（defusedxml 使用）。**サニタイズは行わない** |

- `MAX_IMAGE_PIXELS`（既定 50,000,000）を超える画像は 400 で拒否します。
- Pillow の展開爆弾（DecompressionBomb）エラーも 400 として扱います。
- アップロードされた画像をこのアプリ自身が直接配信するエンドポイントはありません。ブログ向けの配信は nginx 経由の `/imaginary/` が担当し、未認証で公開されます。

### SVG を有効にする場合の注意

SVG は JavaScript を含められるため、保存型 XSS のリスクがあります。
`ALLOW_SVG=1` は**信頼できるクライアントだけがアップロードする場合**に限定し、配信時は必ず `Content-Disposition: attachment` を付けるか、アプリとは別オリジンで配信してください。

---

## 🛠 自動移行 / バッチ処理 (`app/batch.py`)

既存の画像を新しい保存先・DB に登録するバッチです。**何度実行しても重複登録しません。**

1. `/images_old`（ローカルでは `images_old/`）から `images/` へ、既存ファイルを上書きせずコピー
2. `images/` 内の画像を `image_collection` テーブルに登録（登録済みはスキップ）
3. 旧 DB に重複レコードがある場合は、起動時の `init_db()` で整理して一意インデックスを付与

```bash
# Docker
docker compose exec app python batch.py

# ローカル（API_KEY は不要）
UPLOAD_DIR=./images DB_PATH=./db/images.db python app/batch.py
```

コピーに失敗したファイルがある場合、終了コードは `1` になります。

---

## 🔐 セキュリティに関する注意

1. **過去にコミットされた API キーを無効化してください。**
   旧 `docker-compose.yml` には API キーが直書きされており、git 履歴に残っています。リポジトリが公開されている場合は、この値を既に誰でも知っているものとして扱い、必ず新しいキーに変更してください。履歴から完全に消すには `git filter-repo` や BFG での履歴書き換えが必要です（共有済みリポジトリでは影響に注意してください）。
2. API キーは 32 文字以上のランダム値が必須です（`.env.example` の生成コマンド参照）。`.env` は `chmod 600` にしてください。
3. 本番では必ず TLS 終端（リバースプロキシ等）の内側で使用し、API キーを平文 HTTP で送らないでください。
4. ブログの画像配信のため、`GET /api/search` と `/imaginary/` は意図的に未認証公開しています。ファイル名は推測困難なランダム値ですが、検索で列挙できる点は仕様です。nginx でレート制限（API全体 10 req/s、アップロード 5 req/s、imaginary 10 req/s）をかけています。アクセス量に応じて `templates/default.conf.template` の `limit_req` を調整し、大量配信時は CDN / リバースプロキシのキャッシュを併用してください。
5. imaginary はブログ配信用に未認証公開しています。ホストへポートを公開せず、nginx 経由の `/imaginary/` のみに留めてください。URL からの画像取得（`-enable-url-source`）は SSRF の原因になるため有効にしていません。使用していない場合は compose から imaginary サービスを削除してください（`1.2.4` は古いイメージです）。変換結果はキャッシュしない設定のため、画像を削除すると imaginary 経由でも読めなくなります。nginx では GET/HEAD 以外を拒否し、レート制限もかけています。ブラウザの `<img>` から直接参照できます。
6. コンテナは非 root（既定 UID/GID 1000、`APP_UID` / `APP_GID` で変更可）で動作します。ボリュームの所有者に注意してください。
7. アプリは JSON エラーを返しますが、スタックトレースはレスポンスに含めずログにのみ出力します。

---

## 📝 旧バージョンからの変更点

- `docker-compose.yml` の API キー直書きを廃止し、`.env`（`API_KEY`）必須に変更
- アプリの内部ポートを 80 → 8000 に変更（nginx の upstream も更新）
- `GET /api/search` の `total` を「一致する総件数」に変更し、`count` / `limit` / `offset` / `has_more` を追加
- SVG は既定で拒否。必要な場合のみ `ALLOW_SVG=1`
- APNG / アニメーション WebP はサイレントなフレーム欠損を避けるため 400 で拒否（アニメーションは GIF のみ対応）
- 検索の `offset` に負数・巨大値を指定した場合は 400
- 削除 ID は ASCII の正の整数のみ受け付け（`01`、`+5`、`1_0` などは 400）
- アップロードは Flask 側でもサイズ上限（既定 20 MB）を適用
- nginx はアップロードを 21 MB・5 req/s（burst 10）、API全体を 10 req/s に制限し、imaginary の応答はキャッシュしない。検索と imaginary はブログ配信用に未認証公開
- ヘルスチェックは DB の書き込みロック取得と保存先の書き込み可否まで確認
- SQLite は WAL モード、重複ファイル名の一意制約、削除失敗時のロールバックを追加
- 依存関係を `requirements.txt` に固定し、ruff / pytest / CI を追加
- 旧 `app/main.py` の 1 ファイル構成を `config` / `database` / `images` / `main` に分割
- Gunicorn のエントリポイントを `main:app` から `wsgi:app` に変更（`app/wsgi.py` を追加）
- コンテナは UID/GID 1000 の非 root で動作（`APP_UID` / `APP_GID` で変更可）。Linux では初回起動前に `images` / `db` の所有者を合わせる
- app コンテナは read-only・cap_drop ALL・no-new-privileges・PID上限付き、コードは読み取り専用マウントで実行
- nginx を既定で `0.0.0.0:8587` に公開（`NGINX_BIND` で変更可）し、API全体・アップロード・imaginaryにレート制限を追加
- API キーは 32 文字以上を必須化し、既知のプレースホルダーを拒否
- 検索 API と imaginary は未認証公開（ブログ画像配信用）。書き込み操作のみ API キー必須
- Pillow を 13.0.0 に更新し、Python 最低バージョンを 3.11 に変更

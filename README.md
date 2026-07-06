# keep-to-obsidian

Google Keep の非アーカイブのメモを Markdown（画像・添付込み）に変換し、ローカルの Obsidian vault に書き込むツール。
macOS の launchd から1日1回動かす。

## 仕組み

```
launchd（毎日 3:00）→ scripts/run_sync.py
  ├ gkeepapi → Google Keep（非アーカイブのメモと添付）
  ├ vault に直接書く → google_keep_sync/<タイトル>.md、_assets/<keep_id>_<n>.<ext>
  └ 状態 → ~/.local/state/keep-to-obsidian/（index.json / keep_state.json）
```

同期は次の2つの原則で動く。

- 内容は Keep が正である。タイトルと本文は Keep から vault への一方向にしか反映しない。
- ファイルの有無は両方向で一致させる。片方にしか無いものはアーカイブし、削除は一切しない。

| 起きたこと | 同期の動き |
|---|---|
| Keep でメモをアーカイブ・削除した | vault のファイルを `archive/<年>/` へ移す |
| Keep でタイトル・本文を変えた | 同じファイルをリネームして上書きする |
| `google_keep_sync/` からファイルを移した・消した | Keep 側でメモをアーカイブする |
| `google_keep_sync/` に Keep と紐付かない `.md` がある | `archive/<年>/` へ移す |
| Obsidian でファイル名を変えた | frontmatter の `keep_id` で追い、紐付けを保つ |

どの Keep メモがどのファイルかは、index（`keep_id` → vault 内の相対パス）で管理する。
`<年>` は同期した時点の年（JST）である。

index があるのに `google_keep_sync/` に同期済みのファイルが1件も無いときは、何も書かずに止まる。
vault の指定を誤ったまま進むと、Keep の全メモをアーカイブしてしまうためである。

書き込みは次のように行い、既存のファイルを上書きしない。

- 作成・リネームする名前が使用中なら、`<名前>-<keep_id の先頭8文字>.md` にする。
- 同期の途中で同じ名前のファイルができたときは、エラーで止まる。それまでに作ったファイルの紐付けは index に保存する。
- `archive/<年>/` に同じ名前があれば `<名前> (<作成日>).md` にして移す。
- `_assets/` は追加のみで、同じ名前のファイルがあれば書かない。
- ファイルは一時ファイルに書いてから置き換えるので、Syncthing などが書きかけのファイルを拾わない。

`--notify-on-failure` を付けて実行すると、失敗したときに vault の `__inbox/` へ失敗ノートを書く。

## 認証

Keep の認証には、マスタートークン（`aas_et/...`）だけを使う。
パスワードでのログインはできない。
ブラウザで取得した `oauth_token` を、`gpsoauth` でマスタートークンに交換する。
クラウド上ではデータセンターの IP と reCAPTCHA に弾かれて取得できないので、手元のマシンで取得する。

## セットアップ

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# マスタートークンを取得する（初回だけ）
.venv/bin/pip install -r requirements-local.txt
.venv/bin/python scripts/get_keep_master_token.py --email <Keep の Gmail>

# 設定を書く（KEEP_EMAIL / KEEP_MASTER_TOKEN / VAULT_DIR）
cp .env.sample .env && chmod 600 .env

# 予定を確かめてから1回流し、launchd に登録する
.venv/bin/python scripts/run_sync.py --dry-run
.venv/bin/python scripts/run_sync.py
bash launchd/install.sh
```

マスタートークンを取得するときは、ブラウザで <https://accounts.google.com/EmbeddedSetup> を開いて Keep のアカウントでログインし、「同意する / I agree」を押す。
開発者ツールの Cookies にある `oauth_token`（`oauth2_4/...`）を、スクリプトのプロンプトに貼り付ける。

スクリプトはリポジトリ直下の `.env` を自動で読み込む。
シェルで export 済みの変数があれば、そちらが優先される。
`.env` と状態の `keep_state.json` はマスタートークンを含むので、Git 管理外に置いている。

## コマンド

| コマンド | 用途 |
|---|---|
| `scripts/run_sync.py` | 同期を1回実行する |
| `scripts/run_sync.py --dry-run` | 読むだけで、予定をログに出す |
| `scripts/run_local.py --out DIR` | 変換結果を DIR に出す（vault は使わない） |
| `scripts/get_keep_master_token.py` | マスタートークンを取得する |
| `scripts/migrate_index.py` | Drive 時代の index を vault 版へ変換する |
| `launchd/install.sh` | 毎日 3:00 の定期実行を登録する |
| `launchd/uninstall.sh` | 定期実行の登録を外す |

`run_sync.py` の主な引数は次のとおり。

| 引数 | 内容 |
|---|---|
| `--limit N` | N 件までにする（`archive/` への移動はしない） |
| `--archive ignore` | 片方にしか無いファイルを `archive/` へ移さない |
| `--no-attachments` | 添付を扱わない |
| `--state-dir DIR` | 状態の保存先を変える |
| `--notify-on-failure` | 失敗したら `__inbox/` に失敗ノートを書く |

定期実行のログは `~/Library/Logs/keep-to-obsidian/sync.log` に出る。
`launchctl kickstart gui/$(id -u)/local.keep-to-obsidian` で、すぐに1回動かせる。

## テスト

ネットワークと認証を使わないテストである。
pytest は使わず、各ファイルを直接実行する。

```sh
.venv/bin/python tests/test_markdown.py
.venv/bin/python tests/test_sync.py
.venv/bin/python tests/test_vault_client.py
.venv/bin/python tests/test_notify.py
```

## ディレクトリ構成

```
keep-to-obsidian/
├── requirements.txt          # 同期の依存（gkeepapi, requests）
├── requirements-local.txt    # マスタートークン取得用（gpsoauth）
├── .env.sample               # 環境変数の雛形（cp して .env を作る）
├── app/
│   ├── config.py             # 環境変数の読み込み（.env を含む）
│   ├── keep_client.py        # gkeepapi のラッパー
│   ├── models.py             # KeepNote 中間表現
│   ├── markdown.py           # KeepNote → Markdown（純粋関数）
│   ├── vault_client.py       # vault への書き込み（VaultClient / DryRunVault）
│   ├── state.py              # 状態の保存と、Drive 時代の index の変換
│   ├── sync.py               # 差分同期
│   └── notify.py             # 失敗ノート
├── scripts/                  # 実行するスクリプト
├── launchd/                  # 定期実行の登録・解除
└── tests/                    # オフラインテスト
```

## 経緯

2026-11 までは Cloud Functions（GCP）から Google Drive 上の vault へ書いていた。
vault の同期を Drive から Syncthing に変えたため、Mac mini の launchd から vault へ直接書く形に移した。
Drive 時代の index は `scripts/migrate_index.py` で変換できる。

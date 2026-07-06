"""設定の読み込み。

Keep の認証情報（:class:`Config`）と、書き込み先の vault（:class:`VaultConfig`）を
分けて保持する。値は環境変数から読む。ローカル実行では :func:`load_dotenv` が
``keep-to-obsidian/.env`` を環境変数へ読み込む。
"""
from __future__ import annotations

import logging
import os
import pathlib
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# 保存レイアウトの既定サブフォルダ名（vault ルート直下）
DEFAULT_NOTES_SUBDIR = "google_keep_sync"
DEFAULT_ASSETS_SUBDIR = "_assets"

# 状態（index / keep_state）の既定の保存先。リポジトリを clone し直しても消えないよう
# リポジトリの外に置く。keep_state はマスタートークンを含む。
DEFAULT_STATE_DIR = pathlib.Path.home() / ".local" / "state" / "keep-to-obsidian"

# keep-to-obsidian/.env（このパッケージの2つ上）をローカル実行時の既定の .env とする
_DEFAULT_DOTENV = pathlib.Path(__file__).resolve().parent.parent / ".env"


def load_dotenv(path: "str | os.PathLike | None" = None) -> bool:
    """ローカル実行用に ``.env`` を ``os.environ`` へ読み込む（依存ライブラリ無し）。

    - 既に環境にある変数は上書きしない（実環境/シェル export が優先）。
    - ``#`` 始まりの行・空行は無視。任意の ``export `` 前置や値の前後クォートを許容。
    - ``.env`` が無ければ何もしない。

    戻り値: 読み込んだ（ファイルが存在した）なら True。
    """
    p = pathlib.Path(path) if path is not None else _DEFAULT_DOTENV
    if not p.is_file():
        return False
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
    logger.info(".env を読み込みました: %s", p)
    return True


@dataclass
class Config:
    keep_email: str
    keep_master_token: str

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            keep_email=_require("KEEP_EMAIL"),
            keep_master_token=_require("KEEP_MASTER_TOKEN"),
        )


@dataclass
class VaultConfig:
    """書き込み先の Obsidian vault と、その中の保存レイアウト。

    ``vault_dir``（vault ルート）の直下に ``notes_subdir`` と ``assets_subdir`` を置き、
    メモ ``.md`` と添付をそれぞれ分けて保存する。
    """

    vault_dir: str  # vault ルートの絶対パス（Mac mini 上のローカルの vault）
    notes_subdir: str = DEFAULT_NOTES_SUBDIR  # メモ .md の保存先（vault_dir 直下）
    assets_subdir: str = DEFAULT_ASSETS_SUBDIR  # 添付の保存先（vault_dir 直下・フラット）

    @classmethod
    def from_env(cls) -> "VaultConfig":
        return cls(
            vault_dir=_require("VAULT_DIR"),
            notes_subdir=_optional("VAULT_NOTES_SUBDIR", DEFAULT_NOTES_SUBDIR),
            assets_subdir=_optional("VAULT_ASSETS_SUBDIR", DEFAULT_ASSETS_SUBDIR),
        )


def default_state_dir() -> pathlib.Path:
    """状態の保存先。環境変数 ``STATE_DIR`` があればそれ、無ければ既定の場所。"""
    value = os.environ.get("STATE_DIR", "").strip()
    return pathlib.Path(value).expanduser() if value else DEFAULT_STATE_DIR


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"環境変数 {name} が未設定です。")
    return value


def _optional(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default

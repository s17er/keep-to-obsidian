"""同期の状態（state）の永続化。

冪等同期に必要な状態を JSON ファイルで保存する。保持するのは次の3つ:

- ``index``      … ``keep_id -> {path, name, updated}``。冪等・差分判定の要。
                   ``path`` は vault ルートからの相対パス（例 ``google_keep_sync/メモ.md``）。
- ``keep_state`` … ``keep.dump()``（ノードデータ＋マスタートークン）。次回の
                   差分同期を速くする。**マスタートークンを含むため保存先は要保護**。
- ``tombstones`` … 旧仕様で Obsidian(Drive) 側の削除を記録した ``keep_id`` の集合
                   （``deleted.json``、JSON 配列）。現仕様では同期がこれらの Keep
                   メモをアーカイブしたあと空にする（移行用。新たには記録しない）。

保存先は既定でリポジトリの外（``config.DEFAULT_STATE_DIR``）。

Drive 時代の index（``{file_id, name, updated}``）は :func:`migrate_drive_index` で変換する。
"""
from __future__ import annotations

import json
import logging
import pathlib
import unicodedata
from typing import Optional, Protocol

logger = logging.getLogger(__name__)

INDEX_NAME = "index.json"
KEEP_STATE_NAME = "keep_state.json"
TOMBSTONE_NAME = "deleted.json"


class StateStore(Protocol):
    """index と keep_state を読み書きする最小インターフェイス。"""

    def load_index(self) -> dict: ...
    def save_index(self, index: dict) -> None: ...
    def load_keep_state(self) -> Optional[dict]: ...
    def save_keep_state(self, state: dict) -> None: ...
    def load_tombstones(self) -> set: ...
    def save_tombstones(self, ids: set) -> None: ...


class LocalStateStore:
    """ローカルディレクトリに JSON で保存する。

    ⚠️ keep_state にはマスタートークンが含まれる。ディレクトリはリポジトリの外か、
    Git 管理外（``.gitignore`` の ``_local_state/``）に置くこと。
    """

    def __init__(self, directory: "str | pathlib.Path"):
        self.dir = pathlib.Path(directory)

    def _read(self, name: str) -> Optional[dict]:
        path = self.dir / name
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, name: str, data: dict) -> None:
        # keep_state はマスタートークンを含むので、本人だけが読める権限にする
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.dir / name
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_index(self) -> dict:
        return self._read(INDEX_NAME) or {}

    def save_index(self, index: dict) -> None:
        self._write(INDEX_NAME, index)

    def load_keep_state(self) -> Optional[dict]:
        return self._read(KEEP_STATE_NAME)

    def save_keep_state(self, state: dict) -> None:
        self._write(KEEP_STATE_NAME, state)

    def load_tombstones(self) -> set:
        return set(self._read(TOMBSTONE_NAME) or [])

    def save_tombstones(self, ids: set) -> None:
        self._write(TOMBSTONE_NAME, sorted(ids))


def migrate_drive_index(old: dict, notes_subdir: str) -> dict:
    """Drive 時代の index（``file_id``）を vault 版（``path``）へ変換する（純粋関数）。

    Drive では ``google_keep_sync/`` 直下のファイルを file_id で追跡していたので、
    ``path`` は ``<notes_subdir>/<name>`` とみなす。変換済みのエントリはそのまま残す。
    """
    new: dict = {}
    for kid, entry in old.items():
        if "path" in entry:
            new[kid] = dict(entry)
            continue
        name = unicodedata.normalize("NFC", entry["name"])
        new[kid] = {
            "path": f"{notes_subdir}/{name}",
            "name": name,
            "updated": entry.get("updated", ""),
        }
    return new

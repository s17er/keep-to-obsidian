"""Obsidian vault（ローカルのディレクトリ）への書き込み。

Mac mini 上の vault に直接書く。vault は Syncthing で各端末と同期している。
ファイルとフォルダの ID は、vault ルートからの相対パス（``/`` 区切り・NFC）で表す。
vault ルートの ID は空文字列。

方針:

- 削除の操作は持たない。
- 既存のファイルを別のファイルで上書きしない。作成とリネームの先に同名があれば
  ``FileExistsError`` にする。``archive/<年>/`` への移動で同名があれば別名にする。
- 書き込みは同じフォルダの隠しファイルに書いてから rename する。Syncthing や Obsidian が
  書きかけのファイルを拾わないようにするため。
- ``_assets/`` は追加のみ（vault の運用ルール）。同名のファイルがあれば書かない。
- ファイル名は NFC に正規化して扱う。APFS は正規化の違うファイル名を同じファイルとして
  解決するので、NFC のパスでそのまま開ける。
"""
from __future__ import annotations

import logging
import os
import pathlib
import re
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

_JST = timezone(timedelta(hours=9))
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_KEEP_ID = re.compile(r"^keep_id:\s*(\S+)\s*$", re.M)
_CREATED = re.compile(r"^created:\s*(\S+)\s*$", re.M)


class NotFound(Exception):
    """対象のファイルが vault に無い。"""


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def join(parent_id: str, name: str) -> str:
    """フォルダの ID と名前から子の ID を作る。"""
    return f"{parent_id}/{name}" if parent_id else name


def basename(file_id: str) -> str:
    return file_id.rsplit("/", 1)[-1]


def dirname(file_id: str) -> str:
    return file_id.rsplit("/", 1)[0] if "/" in file_id else ""


def atomic_write(path: pathlib.Path, data: bytes) -> None:
    """同じフォルダの隠しファイルに書いてから ``path`` へ置き換える。"""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".k2o-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def parse_frontmatter_value(text: str, pattern: "re.Pattern[str]") -> Optional[str]:
    m = _FRONTMATTER.match(text)
    if not m:
        return None
    v = pattern.search(m.group(1))
    return v.group(1).strip("\"'") if v else None


class VaultClient:
    """vault ルート配下への保存に特化した薄いラッパー。"""

    def __init__(self, vault_dir: "str | os.PathLike"):
        root = pathlib.Path(vault_dir).expanduser()
        if not root.is_dir():
            raise RuntimeError(f"vault が見つかりません: {root}（VAULT_DIR を確認）")
        self.vault = root
        self.root_folder_id = ""

    def path(self, file_id: str) -> pathlib.Path:
        """ID から絶対パスを返す。"""
        return self.vault / file_id if file_id else self.vault

    def exists(self, file_id: str) -> bool:
        return self.path(file_id).exists()

    def ensure_folder(self, name: str, parent_id: str) -> str:
        """``parent_id`` 直下にサブフォルダを確保し、その ID を返す。"""
        folder = join(parent_id, nfc(name))
        p = self.path(folder)
        if not p.is_dir():
            p.mkdir()
            logger.info("フォルダ作成: %s/", folder)
        return folder

    def ensure_path(self, parts: Iterable[str], parent_id: Optional[str] = None) -> str:
        """``parent_id`` から ``parts`` のサブフォルダを順に確保し、最深部の ID を返す。"""
        current = self.root_folder_id if parent_id is None else parent_id
        for part in parts:
            current = self.ensure_folder(part, current)
        return current

    def list_files(self, parent_id: str) -> dict[str, str]:
        """``parent_id`` 直下のファイルを ``{file_id: name}`` で返す。

        サブフォルダと隠しファイル（``.DS_Store``、Syncthing や本モジュールの一時ファイル）は
        含めない。フォルダが無ければ空。
        """
        folder = self.path(parent_id)
        if not folder.is_dir():
            return {}
        files: dict[str, str] = {}
        with os.scandir(folder) as it:
            for entry in it:
                name = nfc(entry.name)
                if name.startswith((".", "~syncthing~")):
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                files[join(parent_id, name)] = name
        return files

    def read_keep_id(self, file_id: str) -> Optional[str]:
        """``.md`` の frontmatter から ``keep_id`` を読む。無ければ None。"""
        try:
            text = self.path(file_id).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return parse_frontmatter_value(text, _KEEP_ID)

    def create_text(self, name: str, parent_id: str, text: str) -> str:
        """``parent_id`` 直下に ``name`` を新規作成し、その ID を返す。同名があれば失敗する。"""
        file_id = join(parent_id, nfc(name))
        p = self.path(file_id)
        if p.exists():
            raise FileExistsError(f"作成先が既にあります: {file_id}")
        atomic_write(p, text.encode("utf-8"))
        logger.info("作成: %s", file_id)
        return file_id

    def update_text(self, file_id: str, text: str, name: Optional[str] = None) -> str:
        """既存ファイルの中身を書き換える。``name`` が今の名前と違えばリネームし、新しい ID を返す。"""
        p = self.path(file_id)
        if not p.is_file():
            raise NotFound(file_id)
        new_id = self._rename_target(file_id, name)
        atomic_write(p, text.encode("utf-8"))
        if new_id != file_id:
            os.rename(p, self.path(new_id))
            logger.info("更新: %s → %s", file_id, new_id)
        else:
            logger.info("更新: %s", file_id)
        return new_id

    def _rename_target(self, file_id: str, name: Optional[str]) -> str:
        """リネーム先の ID を返す。同名の別ファイルがあれば失敗する。"""
        if not name or nfc(name) == basename(file_id):
            return file_id
        new_id = join(dirname(file_id), nfc(name))
        new_p = self.path(new_id)
        # 大文字と小文字だけの違いなら、APFS では同じファイルを指す
        if new_p.exists() and not os.path.samefile(self.path(file_id), new_p):
            raise FileExistsError(f"リネーム先が既にあります: {new_id}")
        return new_id

    def move_dest(self, file_id: str, dest_folder: str, taken: Iterable[str] = ()) -> str:
        """``dest_folder`` へ移すときの移動先の ID を返す。

        同名があれば keep-triage と同じく ``<名前> (<作成日>).md`` にし、それも埋まって
        いれば ``<名前> (<作成日>) 2.md`` のように番号を付ける。作成日は frontmatter の
        ``created``（JST の日付）。読めなければ今日の日付。``taken`` は同じ実行内で
        既に割り当てた移動先。
        """
        taken = set(taken)
        name = basename(file_id)
        dest = join(dest_folder, name)
        if not self.exists(dest) and dest not in taken:
            return dest
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, ""
        suffix = f".{ext}" if ext else ""
        day = self._created_day(file_id)
        candidate, n = f"{stem} ({day}){suffix}", 2
        while self.exists(join(dest_folder, candidate)) or join(dest_folder, candidate) in taken:
            candidate, n = f"{stem} ({day}) {n}{suffix}", n + 1
        return join(dest_folder, candidate)

    def _created_day(self, file_id: str) -> str:
        try:
            text = self.path(file_id).read_text(encoding="utf-8")
            created = datetime.fromisoformat(parse_frontmatter_value(text, _CREATED) or "")
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            return created.astimezone(_JST).strftime("%Y-%m-%d")
        except (OSError, UnicodeDecodeError, ValueError):
            return datetime.now(_JST).strftime("%Y-%m-%d")

    def move_file(self, file_id: str, dest_folder: str) -> str:
        """ファイルを ``dest_folder`` へ移し、新しい ID を返す（例: ``archive/<年>/`` へ）。"""
        p = self.path(file_id)
        if not p.exists():
            raise NotFound(file_id)
        dest = self.move_dest(file_id, dest_folder)
        os.rename(p, self.path(dest))
        logger.info("移動: %s → %s", file_id, dest)
        return dest

    def add_file(self, name: str, parent_id: str, data: bytes) -> str:
        """``parent_id`` 直下にファイルを追加し、その ID を返す。同名があれば書かない。"""
        file_id = join(parent_id, nfc(name))
        p = self.path(file_id)
        if p.exists():
            return file_id
        atomic_write(p, data)
        logger.info("添付追加: %s", file_id)
        return file_id


class DryRunVault:
    """vault を読むだけで書かず、書き込みの予定をログに出す（``--dry-run`` 用）。

    :class:`VaultClient` と同じメソッドを持ち、戻り値（ID）も実行した場合と同じものを返す。
    """

    def __init__(self, inner: VaultClient):
        self._inner = inner
        self.root_folder_id = inner.root_folder_id
        self._moved_to: set[str] = set()

    def ensure_folder(self, name: str, parent_id: str) -> str:
        folder = join(parent_id, nfc(name))
        if not self._inner.path(folder).is_dir():
            logger.info("[dry-run] フォルダ作成: %s/", folder)
        return folder

    def ensure_path(self, parts: Iterable[str], parent_id: Optional[str] = None) -> str:
        current = self.root_folder_id if parent_id is None else parent_id
        for part in parts:
            current = self.ensure_folder(part, current)
        return current

    def list_files(self, parent_id: str) -> dict[str, str]:
        return self._inner.list_files(parent_id)

    def read_keep_id(self, file_id: str) -> Optional[str]:
        return self._inner.read_keep_id(file_id)

    def create_text(self, name: str, parent_id: str, text: str) -> str:
        file_id = join(parent_id, nfc(name))
        if self._inner.exists(file_id):
            raise FileExistsError(f"作成先が既にあります: {file_id}")
        logger.info("[dry-run] 作成: %s", file_id)
        return file_id

    def update_text(self, file_id: str, text: str, name: Optional[str] = None) -> str:
        if not self._inner.path(file_id).is_file():
            raise NotFound(file_id)
        new_id = self._inner._rename_target(file_id, name)
        if new_id != file_id:
            logger.info("[dry-run] 更新: %s → %s", file_id, new_id)
        else:
            logger.info("[dry-run] 更新: %s", file_id)
        return new_id

    def move_file(self, file_id: str, dest_folder: str) -> str:
        if not self._inner.exists(file_id):
            raise NotFound(file_id)
        dest = self._inner.move_dest(file_id, dest_folder, self._moved_to)
        self._moved_to.add(dest)
        logger.info("[dry-run] 移動: %s → %s", file_id, dest)
        return dest

    def add_file(self, name: str, parent_id: str, data: bytes) -> str:
        file_id = join(parent_id, nfc(name))
        if not self._inner.exists(file_id):
            logger.info("[dry-run] 添付追加: %s", file_id)
        return file_id

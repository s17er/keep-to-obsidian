"""Google Keep へのアクセス（gkeepapi ラッパー）。

- マスタートークンで認証（短命 OAuth トークンは gkeepapi が自動更新）。
- 任意で前回の state(dump) を復元して差分同期。
- 非アーカイブ・非ゴミ箱のメモを列挙し、変換用 KeepNote に正規化。
- 画像/添付 blob のダウンロード。
- Obsidian 側に無くなったメモのアーカイブ（Keep への唯一の書き込み。削除はしない）。
"""
from __future__ import annotations

import logging
from typing import Iterator

import gkeepapi
import requests
from gkeepapi import node

from app.models import KeepNote

logger = logging.getLogger(__name__)

_CONTENT_TYPE_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/heic": ".heic",
}


def authenticate(email, master_token, state=None):
    """マスタートークンで認証し、同期済みの Keep インスタンスを返す。

    state（前回の keep.dump()）があれば復元して差分同期する。
    """
    keep = gkeepapi.Keep()
    keep.authenticate(email, master_token, state=state)
    logger.info("Keep 認証・同期完了")
    return keep


def iter_active_notes(keep) -> Iterator["node.TopLevelNode"]:
    """非アーカイブ・非ゴミ箱のメモ（テキスト/リスト）を列挙する。"""
    for n in keep.all():
        if n.archived or n.trashed:
            continue
        yield n


def to_keep_note(n) -> KeepNote:
    """gkeepapi ノードを変換用の KeepNote に正規化する。"""
    is_list = isinstance(n, node.List)
    items = []
    text = ""
    if is_list:
        items = [(it.text, bool(it.checked)) for it in n.items]
    else:
        text = n.text or ""
    return KeepNote(
        id=n.id,
        title=n.title or "",
        text=text,
        is_list=is_list,
        items=items,
        labels=[label.name for label in n.labels.all()],
        color=getattr(n.color, "name", str(n.color)),
        pinned=bool(n.pinned),
        created=n.timestamps.created,
        updated=n.timestamps.updated,
    )


def blobs(n) -> list:
    """メモに添付された画像/描画/音声などの blob ノードを返す。"""
    found = getattr(n, "blobs", None)
    if found is not None:
        return list(found)
    result = []
    for attr in ("images", "drawings", "audio"):
        result.extend(getattr(n, attr, []) or [])
    return result


def download_blob(keep, blob) -> tuple:
    """blob をダウンロードし (bytes, 拡張子) を返す。URL は短命なので即取得する。"""
    url = keep.getMediaLink(blob)
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
    ext = _CONTENT_TYPE_EXT.get(content_type, ".bin")
    return resp.content, ext


def archive_note(n) -> None:
    """メモをアーカイブ状態にする（削除はしない）。サーバーへの反映は :func:`sync`。"""
    n.archived = True


def sync(keep) -> None:
    """ローカルの変更（アーカイブ）を Keep に反映する。"""
    keep.sync()
    logger.info("Keep へ変更を反映しました")


def dump_state(keep) -> dict:
    """次回の差分同期用に state をシリアライズする。"""
    return keep.dump()

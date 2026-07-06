"""同期の失敗を vault の ``__inbox/`` にノートで知らせる（launchd の定期実行用）。

vault は Syncthing で各端末に届くので、どの端末の Obsidian からでも気づける。
ノートは1日1ファイル（``__inbox/YYMMDD-keep-to-obsidian 同期失敗.md``）。同じ日に
2回以上失敗したら、同じノートに追記する（vault の運用ルール: 同じ日付・同じ対象は追記）。
"""
from __future__ import annotations

import logging
import pathlib
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.vault_client import atomic_write

logger = logging.getLogger(__name__)

INBOX_DIR = "__inbox"
LOG_FILE = "~/Library/Logs/keep-to-obsidian/sync.log"
_JST = timezone(timedelta(hours=9))
_MAX_MESSAGE = 2000


def failure_note_path(vault_dir: "str | pathlib.Path", now: datetime) -> pathlib.Path:
    vault = pathlib.Path(vault_dir).expanduser()
    return vault / INBOX_DIR / f"{now:%y%m%d}-keep-to-obsidian 同期失敗.md"


def write_failure_note(
    vault_dir: "str | pathlib.Path", error: BaseException, now: Optional[datetime] = None
) -> Optional[pathlib.Path]:
    """失敗を知らせるノートを作る（その日のノートがあれば追記する）。

    vault の ``__inbox/`` が無ければ何もせず None を返す（VAULT_DIR の誤りで
    別の場所にフォルダを作らないため）。
    """
    now = now or datetime.now(_JST)
    path = failure_note_path(vault_dir, now)
    if not path.parent.is_dir():
        logger.error("失敗ノートを書けません（%s が無い）", path.parent)
        return None

    stamp = now.strftime("%Y-%m-%dT%H:%M:%S")
    message = f"{type(error).__name__}: {error}".strip()[:_MAX_MESSAGE]
    section = f"## {now:%H:%M:%S}\n\n```\n{message.replace('```', '` ` `')}\n```\n"

    if path.exists():
        text = path.read_text(encoding="utf-8")
        text = _set_updated(text, stamp).rstrip("\n") + "\n\n" + section
    else:
        text = (
            "---\n"
            "tags: [keep-to-obsidian, alert]\n"
            f"created: {stamp}\n"
            "---\n\n"
            "# keep-to-obsidian 同期失敗\n\n"
            "Mac mini の定期同期（launchd）が失敗した。\n"
            f"ログは Mac mini の `{LOG_FILE}` にある。\n"
            "対処は keep-to-obsidian の運用マニュアルの「障害対応」を見る。\n"
            "このノートは、読んで対処したら消してよい。\n\n" + section
        )
    atomic_write(path, text.encode("utf-8"))
    logger.info("失敗ノートを書きました: %s", path)
    return path


def _set_updated(text: str, stamp: str) -> str:
    """frontmatter の ``updated`` を ``stamp`` にする（無ければ足す）。"""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return text
    body = m.group(1)
    if re.search(r"^updated:", body, re.M):
        body = re.sub(r"^updated:.*$", f"updated: {stamp}", body, flags=re.M)
    else:
        body += f"\nupdated: {stamp}"
    return f"---\n{body}\n---\n" + text[m.end():]

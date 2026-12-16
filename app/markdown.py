"""KeepNote を Obsidian 向け Markdown へ変換する（純粋関数・I/O 無し・gkeepapi 非依存）。"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Sequence

from app.models import KeepNote

# Obsidian / OS のファイル名に使えない、またはリンクで問題になる文字
_INVALID_FILENAME = re.compile(r'[\\/:*?"<>|#^\[\]]')


def note_to_markdown(note: KeepNote, attachment_names: Sequence[str] = ()) -> str:
    """メモ1件を frontmatter 付き Markdown 文字列へ変換する。

    attachment_names: 末尾に Obsidian Wikilink 埋め込み（``![[name]]``）する
    添付ファイル名一覧。添付は vault 内の添付フォルダ（例 ``_assets/``）に置き、
    Obsidian がファイル名で解決するため、ここではパスではなく一意なファイル名を渡す。
    """
    sections = [_frontmatter(note), _body(note)]
    if attachment_names:
        sections.append("\n".join(f"![[{name}]]" for name in attachment_names))
    return "\n\n".join(s for s in sections if s).rstrip() + "\n"


def filename_for(note: KeepNote) -> str:
    """メモから .md ファイル名を生成する（タイトル優先、無ければ keep_id）。

    vault 側の一覧と突き合わせるため NFC に正規化する。
    """
    title = unicodedata.normalize("NFC", note.title or "").strip()
    name = _INVALID_FILENAME.sub("_", title)
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    return f"{name}.md" if name else f"{note.id}.md"


def _frontmatter(note: KeepNote) -> str:
    tags = ", ".join(_yaml_str(label) for label in note.labels)
    lines = [
        "---",
        f"title: {_yaml_str(_one_line(note.title))}",
        f"created: {_iso(note.created)}",
        f"updated: {_iso(note.updated)}",
        f"keep_id: {note.id}",
        f"tags: [{tags}]",
        f"color: {note.color}",
        f"pinned: {str(note.pinned).lower()}",
        "source: google-keep",
        "---",
    ]
    return "\n".join(lines)


def _body(note: KeepNote) -> str:
    if note.is_list:
        return "\n".join(
            f"- [{'x' if checked else ' '}] {text}" for text, checked in note.items
        )
    return note.text or ""


def _one_line(s: str) -> str:
    """改行を半角空白に置き換えて1行にする。空行と、各行の前後の空白は捨てる。

    Keep のタイトルには、貼り付けた文字列の改行が残ることがある。
    """
    lines = (line.strip() for line in (s or "").splitlines())
    return " ".join(line for line in lines if line)


def _yaml_str(s: str) -> str:
    """YAML の二重引用符の文字列にする。改行などの制御文字はエスケープする。

    JSON の文字列は YAML としても正しい。keep-triage は title と tags を JSON として読む。
    """
    return json.dumps(s or "", ensure_ascii=False)


def _iso(dt) -> str:
    return dt.isoformat() if dt else ""

#!/usr/bin/env python3
"""markdown 変換のオフラインテスト（gkeepapi 不要）。

実行: python tests/test_markdown.py
"""
from __future__ import annotations

import datetime
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app import markdown  # noqa: E402
from app.models import KeepNote  # noqa: E402


def test_text_note():
    note = KeepNote(
        id="abc123",
        title="買い物リスト",
        text="牛乳を買う\n卵も",
        labels=["生活", "todo"],
        color="RED",
        pinned=True,
        created=datetime.datetime(2026, 6, 1, 9, 0, 0),
        updated=datetime.datetime(2026, 6, 2, 10, 30, 0),
    )
    md = markdown.note_to_markdown(note)
    assert 'title: "買い物リスト"' in md
    assert "keep_id: abc123" in md
    assert 'tags: ["生活", "todo"]' in md
    assert "color: RED" in md
    assert "pinned: true" in md
    assert "created: 2026-06-01T09:00:00" in md
    assert "updated: 2026-06-02T10:30:00" in md
    assert "source: google-keep" in md
    assert "牛乳を買う" in md


def test_list_note():
    note = KeepNote(
        id="list9",
        title="TODO",
        is_list=True,
        items=[("done item", True), ("pending", False)],
    )
    md = markdown.note_to_markdown(note)
    assert "- [x] done item" in md
    assert "- [ ] pending" in md


def test_attachments():
    note = KeepNote(id="img1", title="写真")
    md = markdown.note_to_markdown(note, ["img1_0.png", "img1_1.jpg"])
    # Obsidian Wikilink 埋め込み（_assets 内の一意ファイル名で参照）
    assert "![[img1_0.png]]" in md
    assert "![[img1_1.jpg]]" in md
    assert "![](" not in md  # 旧 Markdown 形式は使わない


def test_yaml_escaping():
    note = KeepNote(id="x", title='quote " and : colon')
    md = markdown.note_to_markdown(note)
    assert 'title: "quote \\" and : colon"' in md


def _title_line(title: str) -> str:
    """frontmatter の2行目（title の行）を返す。title が複数行に割れていれば失敗する。"""
    lines = markdown.note_to_markdown(KeepNote(id="x", title=title)).split("\n")
    assert lines[1].startswith("title: ") and lines[2].startswith("created: "), lines[:4]
    return lines[1]


def test_title_newline_is_removed():
    # 先頭の改行で title が2行に割れ、keep-triage が読めなくなった（work-371）
    assert _title_line("\n大阪の日帰り温泉") == 'title: "大阪の日帰り温泉"'
    assert _title_line("1行目\r\n 2行目\n\n3行目\n") == 'title: "1行目 2行目 3行目"'
    assert _title_line("a\u2028b\x85c") == 'title: "a b c"'
    assert _title_line("\n") == 'title: ""'
    # 改行以外の空白（全角空白など）は変えない
    assert _title_line("全角　空白  2つ") == 'title: "全角　空白  2つ"'


def test_frontmatter_strings_are_json():
    # keep-triage は title と tags を JSON として読む
    title = 'タブ\t と \\ と " と \x07'
    assert json.loads(_title_line(title)[len("title: "):]) == title
    md = markdown.note_to_markdown(KeepNote(id="x", title="t", labels=["a\nb", 'c"d']))
    tags = next(line for line in md.split("\n") if line.startswith("tags: "))
    assert json.loads(tags[len("tags: "):]) == ["a\nb", 'c"d']


def test_filename_sanitize():
    assert markdown.filename_for(KeepNote(id="x", title="a/b:c")) == "a_b_c.md"
    assert markdown.filename_for(KeepNote(id="xyz", title="")) == "xyz.md"
    assert markdown.filename_for(KeepNote(id="x", title="  ")) == "x.md"


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok: {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

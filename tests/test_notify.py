#!/usr/bin/env python3
"""失敗ノート（notify）のテスト（一時ディレクトリを vault に見立てる）。

実行: python tests/test_notify.py
"""
from __future__ import annotations

import pathlib
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app import notify  # noqa: E402

JST = timezone(timedelta(hours=9))


def _vault(with_inbox=True):
    root = pathlib.Path(tempfile.mkdtemp(prefix="k2o-notify-"))
    if with_inbox:
        (root / "__inbox").mkdir()
    return root


def test_failure_note_is_created_then_appended():
    root = _vault()
    t1 = datetime(2026, 11, 23, 3, 0, 5, tzinfo=JST)
    t2 = datetime(2026, 11, 23, 9, 30, 0, tzinfo=JST)

    path = notify.write_failure_note(root, RuntimeError("1回目"), now=t1)
    assert path == root / "__inbox" / "261123-keep-to-obsidian 同期失敗.md"
    text = path.read_text(encoding="utf-8")
    assert "created: 2026-11-23T03:00:05" in text and "updated:" not in text
    assert "## 03:00:05" in text and "RuntimeError: 1回目" in text

    assert notify.write_failure_note(root, ValueError("2回目"), now=t2) == path
    text = path.read_text(encoding="utf-8")
    assert "updated: 2026-11-23T09:30:00" in text
    assert text.index("1回目") < text.index("## 09:30:00") < text.index("2回目")
    assert len(list((root / "__inbox").iterdir())) == 1  # 同じ日は1ファイル
    shutil.rmtree(root)


def test_failure_note_skipped_without_inbox():
    root = _vault(with_inbox=False)
    assert notify.write_failure_note(root, RuntimeError("x")) is None
    assert list(root.iterdir()) == []  # フォルダを勝手に作らない
    shutil.rmtree(root)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok: {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

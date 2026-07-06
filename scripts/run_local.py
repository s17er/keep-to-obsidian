#!/usr/bin/env python3
"""ローカル検証: Keep から取得 → Markdown 化 → 指定ディレクトリへ出力（vault・状態は使わない）。

環境変数:
  KEEP_EMAIL          個人 Gmail
  KEEP_MASTER_TOKEN   STEP1 で取得したマスタートークン（aas_et/...）

使い方（keep-to-obsidian/.env は自動で読み込まれる。手動 export 不要）:
  python scripts/run_local.py --out ./_local_out
"""
from __future__ import annotations

import argparse
import logging
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app import keep_client, markdown  # noqa: E402
from app.config import (  # noqa: E402
    DEFAULT_ASSETS_SUBDIR,
    DEFAULT_NOTES_SUBDIR,
    Config,
    load_dotenv,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("run_local")


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep→Markdown ローカル検証")
    parser.add_argument("--out", default="./_local_out", help="出力ディレクトリ")
    parser.add_argument(
        "--no-attachments",
        action="store_true",
        help="画像/添付のダウンロードをスキップ",
    )
    args = parser.parse_args()

    load_dotenv()  # keep-to-obsidian/.env を自動読み込み（既存の環境変数が優先）
    config = Config.from_env()
    out = pathlib.Path(args.out)
    notes_dir = out / DEFAULT_NOTES_SUBDIR  # vault と同じレイアウトを再現
    assets_dir = out / DEFAULT_ASSETS_SUBDIR
    notes_dir.mkdir(parents=True, exist_ok=True)

    keep = keep_client.authenticate(config.keep_email, config.keep_master_token)

    used_names: set[str] = set()
    count = 0
    for n in keep_client.iter_active_notes(keep):
        note = keep_client.to_keep_note(n)

        attach_names = []
        if not args.no_attachments:
            for i, blob in enumerate(keep_client.blobs(n)):
                try:
                    data, ext = keep_client.download_blob(keep, blob)
                except Exception as e:
                    logger.warning("添付DL失敗 note=%s: %s", note.id, e)
                    continue
                filename = f"{note.id}_{i}{ext}"  # _assets/ フラット保存・一意名
                assets_dir.mkdir(parents=True, exist_ok=True)
                (assets_dir / filename).write_bytes(data)
                attach_names.append(filename)

        name = _unique(markdown.filename_for(note), used_names, note.id)
        (notes_dir / name).write_text(
            markdown.note_to_markdown(note, attach_names), encoding="utf-8"
        )
        count += 1

    logger.info(
        "完了: %d 件を %s/ に出力（添付は %s/）",
        count,
        notes_dir,
        assets_dir,
    )
    return 0


def _unique(name: str, used: set, note_id: str) -> str:
    if name not in used:
        used.add(name)
        return name
    stem = name[:-3] if name.endswith(".md") else name
    alt = f"{stem}-{note_id[:8]}.md"
    used.add(alt)
    return alt


if __name__ == "__main__":
    raise SystemExit(main())

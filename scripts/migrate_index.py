#!/usr/bin/env python3
"""Drive 時代の index.json（file_id）を vault 版（path）に変換し、状態の保存先へ置く。

Cloud Functions の GCS に残っていた index.json から移行するために使う（1回だけ）。
index を作り直すと、keep-triage で google_keep_sync/ の外へ移したメモが新規として
取り込み直され、今あるファイルは紐付かない .md として archive/<年>/ へ移る。
変換すれば、そうしたメモは初回の同期で Keep 側でアーカイブされる。

使い方:
  python scripts/migrate_index.py <旧 index.json> [--tombstones <deleted.json>]

変換後の index と vault を突き合わせた結果を表示する。既に index があれば上書きしない
（--force で上書き）。続けて `python scripts/run_sync.py --dry-run` で結果を確かめる。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.config import VaultConfig, default_state_dir, load_dotenv  # noqa: E402
from app.state import INDEX_NAME, LocalStateStore, migrate_drive_index  # noqa: E402
from app.vault_client import VaultClient  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Drive 版 index を vault 版へ変換する")
    parser.add_argument("old_index", help="Drive 時代の index.json")
    parser.add_argument("--tombstones", help="Drive 時代の deleted.json（あれば引き継ぐ）")
    parser.add_argument("--state-dir", default=None, help="変換先（既定: run_sync.py と同じ）")
    parser.add_argument("--force", action="store_true", help="既存の index を上書きする")
    args = parser.parse_args()

    load_dotenv()
    vault_config = VaultConfig.from_env()
    vault = VaultClient(vault_config.vault_dir)
    state_dir = pathlib.Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    store = LocalStateStore(state_dir)
    if (state_dir / INDEX_NAME).exists() and not args.force:
        print(f"既に index があります: {state_dir / INDEX_NAME}（上書きするなら --force）")
        return 1

    old = json.loads(pathlib.Path(args.old_index).read_text(encoding="utf-8"))
    index = migrate_drive_index(old, vault_config.notes_subdir)
    present = vault.list_files(vault_config.notes_subdir)

    print(f"index {len(index)} 件を変換しました。")
    for kid, entry in sorted(index.items(), key=lambda kv: kv[1]["path"]):
        if entry["path"] in present:
            mark = "あり"
        else:
            mark = "無し → 名前を変えたファイルが無ければ、初回の同期で Keep 側をアーカイブ"
        print(f"  {entry['path']}  [{mark}]  keep_id={kid}")
    known = {e["path"] for e in index.values()}
    unknown = sorted(p for p in present if p not in known and p.endswith(".md"))
    for path in unknown:
        print(f"  {path}  [index に無い → keep_id が合わなければ archive/<年>/ へ]")

    store.save_index(index)
    if args.tombstones:
        ids = json.loads(pathlib.Path(args.tombstones).read_text(encoding="utf-8"))
        store.save_tombstones(set(ids))
        print(f"tombstone {len(ids)} 件を引き継ぎました。")
    print(f"保存しました: {state_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

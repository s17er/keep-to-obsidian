#!/usr/bin/env python3
"""Keep → Obsidian vault の差分同期を1回実行する（本番も手動もこのスクリプト）。

Mac mini の launchd が毎日起動する（launchd/install.sh で登録）。手動でも同じように動く。
index / keep_state を保存し、2回目以降は差分のみ反映する（重複生成しない・更新は
同一ファイルへ上書き・アーカイブ落ちは archive/<年>/ へ・google_keep_sync/ から
移動/削除されたメモは Keep 側でアーカイブ）。

状態の保存先（既定 ~/.local/state/keep-to-obsidian/）の keep_state は keep.dump()＝
マスタートークンを含む。

環境変数（keep-to-obsidian/.env を自動読み込み。export 済みの値が優先）:
  KEEP_EMAIL / KEEP_MASTER_TOKEN / VAULT_DIR
  任意: VAULT_NOTES_SUBDIR / VAULT_ASSETS_SUBDIR / STATE_DIR

使い方:
  python scripts/run_sync.py --dry-run   # 何をするかを表示するだけ（何も書かない）
  python scripts/run_sync.py --limit 3   # 数件だけ（limit 時は archive/ への移動を抑止）
  python scripts/run_sync.py             # 全件。もう一度流すと skipped になり重複しない
"""
from __future__ import annotations

import argparse
import logging
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app import notify, sync  # noqa: E402
from app.config import (  # noqa: E402
    Config,
    VaultConfig,
    default_state_dir,
    load_dotenv,
)
from app.state import LocalStateStore  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("run_sync")


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep→Obsidian vault 差分同期")
    parser.add_argument("--limit", type=int, default=0, help="処理するメモの上限（0=全件）")
    parser.add_argument("--no-attachments", action="store_true", help="添付を扱わない")
    parser.add_argument(
        "--archive",
        choices=[sync.ARCHIVE_MOVE, sync.ARCHIVE_IGNORE],
        default=sync.ARCHIVE_MOVE,
        help="Keep 側に無いメモ・紐付かない .md の扱い（既定: move=archive/<年>/へ移動）",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="状態(index/keep_state)の保存先（既定: $STATE_DIR か ~/.local/state/keep-to-obsidian）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Keep と vault を読むだけで、作成・更新・移動・Keep のアーカイブの予定を表示する",
    )
    parser.add_argument(
        "--notify-on-failure",
        action="store_true",
        help="失敗したら vault の __inbox/ に失敗ノートを書く（launchd の定期実行用）",
    )
    args = parser.parse_args()

    load_dotenv()
    state_dir = pathlib.Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    try:
        config = Config.from_env()
        vault_config = VaultConfig.from_env()
        result = sync.run(
            config,
            vault_config,
            LocalStateStore(state_dir),
            limit=args.limit,
            no_attachments=args.no_attachments,
            archive=args.archive,
            dry_run=args.dry_run,
        )
    except Exception as e:
        logger.exception("同期失敗")
        vault_dir = os.environ.get("VAULT_DIR", "").strip()
        if args.notify_on_failure and vault_dir:
            notify.write_failure_note(vault_dir, e)
        return 1
    logger.info("結果: %s（状態: %s）", result.summary(), state_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

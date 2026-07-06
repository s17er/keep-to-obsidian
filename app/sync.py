"""冪等な差分同期（Keep ⇄ Obsidian vault のファイル一覧を一致させる）。

index（``keep_id -> {path, name, updated}``。``path`` は vault ルートからの相対パス）を
突き合わせ、新規作成 / 更新 / スキップ を判定する。更新でタイトルが変わったときは
同じファイルをリネームするので、重複は生まれない。

Obsidian 側で ``google_keep_sync/`` 直下のままファイル名を変えたノートは、frontmatter の
``keep_id`` で見つけて紐付けを保つ（:func:`relink_renamed`）。

片方にしか無いものは**アーカイブする（削除は一切しない）**:

- Keep 側に無い（アーカイブ/ゴミ箱落ち）メモのファイル → ``archive/<年>/`` へ移動。
- ``google_keep_sync/`` 直下に無い（別フォルダへ移動・削除された）メモ → Keep 側でアーカイブ。
  Keep でアーカイブ解除すれば次回また取り込まれる。
- ``google_keep_sync/`` にあるが Keep のメモと紐付かない ``.md`` → ``archive/<年>/`` へ移動。

``run()`` は I/O を伴うが、判定ロジックは純粋関数 :func:`plan_action` /
:func:`unique_name` / :func:`relink_renamed` に切り出してオフラインテスト可能にしている。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from app import keep_client, markdown
from app.config import Config, VaultConfig
from app.state import StateStore
from app.vault_client import DryRunVault, NotFound, VaultClient

logger = logging.getLogger(__name__)

ARCHIVE_DIR = "archive"  # アーカイブ落ちの移動先ルート（この下に年フォルダ archive/<yyyy>/）

# Keep 側に無いメモ・紐付かないファイルの扱い（どちらも削除はしない）
ARCHIVE_MOVE = "move"  # archive/<年>/ へ移動（既定）
ARCHIVE_IGNORE = "ignore"  # 何もしない（残す）

# 年フォルダ名は所有者のカレンダー年（JST）で決める
_JST = timezone(timedelta(hours=9))


@dataclass
class SyncResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    archived: int = 0  # Keep 側に無くなり index から外した件数（ファイルは archive/<年>/ へ）
    keep_archived: int = 0  # Obsidian 側に無く、Keep 側でアーカイブした件数
    orphaned: int = 0  # Keep と紐付かず archive/<年>/ へ移した .md の件数
    relinked: int = 0  # Obsidian 側で名前が変わり、keep_id で紐付け直した件数

    def summary(self) -> str:
        return (
            f"created={self.created} updated={self.updated} "
            f"skipped={self.skipped} archived={self.archived} "
            f"keep_archived={self.keep_archived} orphaned={self.orphaned} "
            f"relinked={self.relinked}"
        )


def plan_action(entry: "dict | None", note_updated_iso: str) -> str:
    """index エントリと現在の updated から取るべき操作を決める（純粋関数）。

    戻り値: ``"create"`` / ``"update"`` / ``"skip"``。
    """
    if entry is None:
        return "create"
    if entry.get("updated") == note_updated_iso:
        return "skip"
    return "update"


def unique_name(base: str, taken: set, keep_id: str) -> str:
    """ファイル名が ``taken``（使用中の名前）と衝突したら keep_id を後置する（純粋関数）。"""
    if base not in taken:
        return base
    stem = base[:-3] if base.endswith(".md") else base
    return f"{stem}-{keep_id[:8]}.md"


def check_index_format(index: dict) -> None:
    """Drive 時代の index（``file_id``）のまま読み込んでいないかを確かめる。"""
    legacy = [kid for kid, e in index.items() if "path" not in e]
    if legacy:
        raise RuntimeError(
            f"index が旧形式（Drive の file_id）です（{len(legacy)} 件）。"
            "scripts/migrate_index.py で変換してください。"
        )


def relink_renamed(
    index: dict, present: dict, read_keep_id: Callable[[str], Optional[str]]
) -> int:
    """index のパスにファイルが無いメモを、frontmatter の ``keep_id`` で探して紐付け直す。

    Obsidian 側で ``google_keep_sync/`` 直下のままファイル名を変えたノートを追跡するため。
    候補は ``present`` の ``.md`` のうち、どの index エントリのパスでもないもの。
    同じ keep_id の候補が複数ある（複製、Syncthing の競合コピーなど）ときは、パスの昇順で
    最初の1つを採る。残りは紐付かない ``.md`` として扱われる。

    ``index`` をその場で書き換え、紐付け直した件数を返す。
    """
    missing = {kid for kid, e in index.items() if e["path"] not in present}
    if not missing:
        return 0
    claimed = {e["path"] for e in index.values()}
    found: dict[str, str] = {}
    for path in sorted(present):
        if path in claimed or not path.endswith(".md"):
            continue
        kid = read_keep_id(path)
        if kid in missing and kid not in found:
            found[kid] = path
    for kid, path in found.items():
        logger.info("名前が変わったノートを紐付け直す: %s → %s", index[kid]["path"], path)
        index[kid] = {**index[kid], "path": path, "name": present[path]}
    return len(found)


def run(
    config: Config,
    vault_config: VaultConfig,
    state: StateStore,
    *,
    limit: int = 0,
    no_attachments: bool = False,
    archive: str = ARCHIVE_MOVE,
    dry_run: bool = False,
) -> SyncResult:
    """1回分の同期を実行して結果を返す。

    limit>0（部分実行）のときは ``archive/<年>/`` への移動を抑止する（取得が一部のため、
    未取得メモを誤ってアーカイブ落ち扱いしないように）。Keep 側のアーカイブは
    上限までに処理したメモにだけ行う（件数も上限に含める）。

    dry_run のときは Keep と vault を読むだけにする。vault・Keep・状態のどれにも書かず、
    予定をログに出す。添付はダウンロードしない。
    """
    if archive not in (ARCHIVE_MOVE, ARCHIVE_IGNORE):
        raise ValueError(
            f"未対応のアーカイブ戦略です: {archive!r}（move / ignore のみ。削除はしない）"
        )
    result = SyncResult()
    index = state.load_index()
    check_index_format(index)
    keep_state = state.load_keep_state()
    # 旧仕様で Obsidian 側削除を記録した keep_id。Keep 側をアーカイブして役目を終える
    legacy_tombstones = state.load_tombstones()

    keep = keep_client.authenticate(
        config.keep_email, config.keep_master_token, state=keep_state
    )
    vault = VaultClient(vault_config.vault_dir)
    if dry_run:
        vault = DryRunVault(vault)
    root = vault.root_folder_id
    notes_folder = vault.ensure_folder(vault_config.notes_subdir, root)
    assets_folder = (
        None
        if no_attachments or dry_run
        else vault.ensure_folder(vault_config.assets_subdir, root)
    )
    # 添付は名前（<keep_id>_<n>）が既にあれば再ダウンロードしない
    assets = (
        {}
        if assets_folder is None
        else {n.rsplit(".", 1)[0]: n for n in vault.list_files(assets_folder).values()}
    )

    # Obsidian 側の現状。別フォルダへ移動・削除されたファイルはここに無い
    present = vault.list_files(notes_folder)
    result.relinked = relink_renamed(index, present, vault.read_keep_id)
    known = {e["path"] for e in index.values()}
    if index and not known & present.keys():
        # フォルダ設定の誤りなどで一覧が空振りすると、Keep の全メモをアーカイブしてしまう
        raise RuntimeError(
            f"{vault_config.notes_subdir}/ に同期済みのファイルが1件も見つかりません。"
            "Keep の一括アーカイブを避けるため中止します（VAULT_DIR の設定を確認）。"
        )

    # ファイル名の決定を安定させるため keep_id 順で処理する
    nodes = sorted(keep_client.iter_active_notes(keep), key=lambda n: n.id)

    seen: set[str] = set()
    taken = set(present.values())  # google_keep_sync/ 直下で使用中のファイル名
    to_archive = []  # Obsidian 側に無いため Keep 側でアーカイブするノード
    try:
        for node in nodes:
            processed = result.created + result.updated + result.skipped + len(to_archive)
            if limit and processed >= limit:
                break
            note = keep_client.to_keep_note(node)
            seen.add(note.id)
            entry = index.get(note.id)
            if note.id in legacy_tombstones or (entry and entry["path"] not in present):
                to_archive.append(node)
                continue
            updated_iso = note.updated.isoformat() if note.updated else ""

            action = plan_action(entry, updated_iso)
            if action == "skip":
                result.skipped += 1
                continue

            own = present[entry["path"]] if entry else None
            name = unique_name(markdown.filename_for(note), taken - {own}, note.id)
            attach_names = _save_attachments(vault, keep, node, note, assets_folder, assets)
            md = markdown.note_to_markdown(note, attach_names)
            if action == "update":
                try:
                    path = vault.update_text(entry["path"], md, name=name)
                except NotFound:
                    # 一覧の取得後に Obsidian 側で移動・削除された。Keep 側をアーカイブする
                    logger.warning("vault にノートが見つかりません keep_id=%s", note.id)
                    to_archive.append(node)
                    continue
                result.updated += 1
            else:  # create
                path = vault.create_text(name, notes_folder, md)
                result.created += 1
            taken.discard(own)
            taken.add(name)
            index[note.id] = {"path": path, "name": name, "updated": updated_iso}

        if limit:
            logger.info("limit 指定のため archive/ への移動はスキップしました。")
        else:
            year = str(datetime.now(_JST).year)
            result.archived = _process_archived(
                vault, index, seen, present, root, archive, year
            )
            result.orphaned = _process_orphans(vault, present, known, root, archive, year)
    except Exception:
        if not dry_run:
            # 途中で止まっても、ここまでに作成・更新したファイルの紐付けは残す。残さないと次回、
            # それらが紐付かない .md として archive/ へ移り、同じメモが作り直される
            state.save_index(index)
            logger.error("途中で止まったため、ここまでの index を保存しました")
        raise

    if dry_run:
        for node in to_archive:
            logger.info("[dry-run] Keep でアーカイブ: %s「%s」", node.id, node.title)
        result.keep_archived = len(to_archive)
        logger.info("[dry-run] 完了（何も書き込んでいません）: %s", result.summary())
        return result

    # Keep への反映が失敗しても次回やり直せるよう、index を先に保存しておく
    state.save_index(index)
    if to_archive:
        for node in to_archive:
            keep_client.archive_note(node)
        keep_client.sync(keep)
        for node in to_archive:
            index.pop(node.id, None)
        result.keep_archived = len(to_archive)
        logger.info("Obsidian 側に無いメモ %d 件を Keep でアーカイブ", len(to_archive))
        state.save_index(index)
    if legacy_tombstones and not limit:
        state.save_tombstones(set())
    state.save_keep_state(keep_client.dump_state(keep))
    logger.info("同期完了: %s", result.summary())
    return result


def _save_attachments(vault, keep, node, note, assets_folder, assets) -> list[str]:
    """添付を _assets/ 直下に <keep_id>_<n>.<ext> で保存し、埋め込み用の名前を返す。

    同じ名前の添付が既にあればダウンロードも書き込みもしない（_assets/ は追加のみ）。
    """
    if assets_folder is None:
        return []
    names: list[str] = []
    for i, blob in enumerate(keep_client.blobs(node)):
        stem = f"{note.id}_{i}"
        if stem not in assets:
            try:
                data, ext = keep_client.download_blob(keep, blob)
            except Exception as e:  # noqa: BLE001 — 1件の添付失敗で全体を止めない
                logger.warning("添付DL失敗 note=%s: %s", note.id, e)
                continue
            vault.add_file(f"{stem}{ext}", assets_folder, data)
            assets[stem] = f"{stem}{ext}"
        names.append(assets[stem])
    return names


def _process_archived(vault, index, seen, present, root, archive, year) -> int:
    """index にあるが今回の集合に無いメモを処理し、index から取り除く。

    ARCHIVE_MOVE の移動先は ``archive/<year>/``（year は4桁の年文字列）。
    Obsidian 側で既に別フォルダへ移動・削除されたファイルには触れない。
    """
    stale = [kid for kid in index if kid not in seen]
    if not stale:
        return 0
    for kid in stale:
        path = index.pop(kid)["path"]
        if archive == ARCHIVE_MOVE and path in present:
            folder = vault.ensure_path([ARCHIVE_DIR, year], root)
            vault.move_file(path, folder)
    logger.info("アーカイブ落ち %d 件を処理（%s）", len(stale), archive)
    return len(stale)


def _process_orphans(vault, present, known, root, archive, year) -> int:
    """``google_keep_sync/`` にあるが Keep のメモと紐付かない ``.md`` を処理する。

    ARCHIVE_MOVE なら ``archive/<year>/`` へ移動する（.md 以外とサブフォルダは対象外）。
    """
    if archive != ARCHIVE_MOVE:
        return 0
    orphans = [p for p, name in present.items() if p not in known and name.endswith(".md")]
    for path in orphans:
        folder = vault.ensure_path([ARCHIVE_DIR, year], root)
        vault.move_file(path, folder)
    if orphans:
        logger.info("Keep と紐付かない .md %d 件を archive/%s/ へ移動", len(orphans), year)
    return len(orphans)

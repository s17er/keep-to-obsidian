#!/usr/bin/env python3
"""sync の判定ロジックと run() のオフラインテスト（ネットワーク・認証不要）。

実行: python tests/test_sync.py
"""
from __future__ import annotations

import pathlib
import shutil
import stat
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from datetime import datetime, timezone  # noqa: E402

from app import keep_client, sync  # noqa: E402
from app.config import Config, VaultConfig  # noqa: E402
from app.models import KeepNote  # noqa: E402
from app.state import LocalStateStore, migrate_drive_index  # noqa: E402
from app.vault_client import NotFound, VaultClient  # noqa: E402

NOTES = "google_keep_sync"


def test_plan_action_create():
    assert sync.plan_action(None, "2026-06-16T00:00:00") == "create"


def test_plan_action_skip_when_unchanged():
    entry = {"path": f"{NOTES}/a.md", "name": "a.md", "updated": "2026-06-16T00:00:00"}
    assert sync.plan_action(entry, "2026-06-16T00:00:00") == "skip"


def test_plan_action_update_when_newer():
    entry = {"path": f"{NOTES}/a.md", "name": "a.md", "updated": "2026-06-16T00:00:00"}
    assert sync.plan_action(entry, "2026-06-17T09:00:00") == "update"


def test_unique_name_no_collision():
    assert sync.unique_name("メモ.md", set(), "abcd1234ef") == "メモ.md"


def test_unique_name_collision_suffixes_keep_id():
    taken = {"メモ.md"}
    assert sync.unique_name("メモ.md", taken, "abcd1234ef") == "メモ-abcd1234.md"
    # 同じ keep_id なら毎回同じ名前（taken は変更しない）
    assert sync.unique_name("メモ.md", taken, "abcd1234ef") == "メモ-abcd1234.md"
    assert taken == {"メモ.md"}


# --- 状態 ---------------------------------------------------------------------


def _tmp():
    return pathlib.Path(tempfile.mkdtemp(prefix="k2o-test-"))


def test_local_state_roundtrip():
    tmp = _tmp()
    store = LocalStateStore(tmp / "state")
    # 未作成時は空 index / keep_state は None
    assert store.load_index() == {}
    assert store.load_keep_state() is None
    idx = {"keepid1": {"path": f"{NOTES}/a.md", "name": "a.md", "updated": "t1"}}
    store.save_index(idx)
    store.save_keep_state({"version": 1})
    assert store.load_index() == idx
    assert store.load_keep_state() == {"version": 1}
    # keep_state はマスタートークンを含むので本人だけが読める
    mode = (tmp / "state" / "keep_state.json").stat().st_mode
    assert stat.S_IMODE(mode) == 0o600
    shutil.rmtree(tmp)


def test_local_state_tombstone_roundtrip():
    tmp = _tmp()
    store = LocalStateStore(tmp)
    assert store.load_tombstones() == set()  # 未作成時は空集合
    store.save_tombstones({"a", "b"})
    assert store.load_tombstones() == {"a", "b"}
    shutil.rmtree(tmp)


def test_migrate_drive_index():
    old = {
        "k1": {"file_id": "f1", "name": "買い物.md", "updated": "t1"},
        "k2": {"path": f"{NOTES}/済み.md", "name": "済み.md", "updated": "t2"},
    }
    assert migrate_drive_index(old, NOTES) == {
        "k1": {"path": f"{NOTES}/買い物.md", "name": "買い物.md", "updated": "t1"},
        "k2": {"path": f"{NOTES}/済み.md", "name": "済み.md", "updated": "t2"},
    }


def test_check_index_format_rejects_drive_index():
    try:
        sync.check_index_format({"k1": {"file_id": "f1", "name": "a.md", "updated": "t"}})
    except RuntimeError:
        return
    raise AssertionError("Drive 版の index は受け付けないはず")


# --- relink_renamed（Obsidian 側でのファイル名の変更を追う） ------------------


def test_relink_renamed_follows_keep_id():
    index = {"k1": _entry("old.md"), "k2": _entry("b.md")}
    present = {f"{NOTES}/new.md": "new.md", f"{NOTES}/b.md": "b.md"}
    ids = {f"{NOTES}/new.md": "k1"}
    assert sync.relink_renamed(index, present, ids.get) == 1
    assert index["k1"]["path"] == f"{NOTES}/new.md" and index["k1"]["name"] == "new.md"
    assert index["k1"]["updated"] == _T1  # updated は変えない（次の同期は skip）


def test_relink_renamed_picks_first_duplicate():
    index = {"k1": _entry("old.md")}
    present = {f"{NOTES}/x.md": "x.md", f"{NOTES}/a.md": "a.md"}
    ids = {f"{NOTES}/x.md": "k1", f"{NOTES}/a.md": "k1"}  # 複製・競合コピー
    assert sync.relink_renamed(index, present, ids.get) == 1
    assert index["k1"]["path"] == f"{NOTES}/a.md"


def test_relink_renamed_reads_nothing_when_all_present():
    index = {"k1": _entry("a.md")}

    def read(path):
        raise AssertionError("全件そろっていれば frontmatter を読まない")

    assert sync.relink_renamed(index, {f"{NOTES}/a.md": "a.md"}, read) == 0


# --- run() をオフラインで回すための最小フェイク群 ----------------------------


class FakeVault:
    """sync.run が必要とする最小の vault の振る舞い（呼び出しを記録する）。"""

    def __init__(self, present=None, update_raises=None, keep_ids=None):
        self.root_folder_id = ""
        self._present = present or {}  # google_keep_sync/ 直下: path -> name
        self._update_raises = update_raises or {}  # path -> Exception
        self._keep_ids = keep_ids or {}  # path -> frontmatter の keep_id
        self.created = []  # 作成された path
        self.updated = []  # (path, 更新後の path)
        self.ensure_path_calls = []  # ensure_path に渡された parts
        self.moved = []  # (path, 移動先フォルダ)

    def ensure_folder(self, name, parent_id):
        return f"{parent_id}/{name}" if parent_id else name

    def ensure_path(self, parts, parent_id=None):
        self.ensure_path_calls.append(list(parts))
        return "/".join(parts)

    def list_files(self, parent_id):
        return dict(self._present) if parent_id == NOTES else {}

    def read_keep_id(self, path):
        return self._keep_ids.get(path)

    def create_text(self, name, parent_id, text):
        path = f"{parent_id}/{name}"
        self.created.append(path)
        return path

    def update_text(self, path, text, name=None):
        if path in self._update_raises:
            raise self._update_raises[path]
        new = f"{path.rsplit('/', 1)[0]}/{name}" if name else path
        self.updated.append((path, new))
        return new

    def move_file(self, path, dest_folder):
        self.moved.append((path, dest_folder))
        return f"{dest_folder}/{path.rsplit('/', 1)[-1]}"

    def add_file(self, name, parent_id, data):
        return f"{parent_id}/{name}"


class FakeKeep:
    """Keep 側への書き込み（アーカイブと反映）を記録する。"""

    def __init__(self, sync_raises=None):
        self._sync_raises = sync_raises
        self.archived = []  # archive_note された keep_id
        self.synced = False

    def archive_note(self, node):
        self.archived.append(node.id)

    def sync(self, keep):
        if self._sync_raises:
            raise self._sync_raises
        self.synced = True


def _run_with_fakes(state, nodes, vault, fake_keep=None, **kwargs):
    """keep_client / VaultClient を差し替えて sync.run を回す。

    ``vault`` は FakeVault か、一時ディレクトリの本物の VaultClient。
    """
    fake_keep = fake_keep or FakeKeep()
    saved = {
        "authenticate": keep_client.authenticate,
        "iter_active_notes": keep_client.iter_active_notes,
        "to_keep_note": keep_client.to_keep_note,
        "archive_note": keep_client.archive_note,
        "sync": keep_client.sync,
        "dump_state": keep_client.dump_state,
        "VaultClient": sync.VaultClient,
    }
    keep_client.authenticate = lambda *a, **k: object()
    keep_client.iter_active_notes = lambda keep: list(nodes)
    keep_client.to_keep_note = lambda n: n  # node はすでに KeepNote
    keep_client.archive_note = fake_keep.archive_note
    keep_client.sync = fake_keep.sync
    keep_client.dump_state = lambda keep: {}
    sync.VaultClient = lambda vault_dir: vault
    cfg = Config(keep_email="e", keep_master_token="t")
    vcfg = VaultConfig(vault_dir="unused")
    kwargs.setdefault("no_attachments", True)
    try:
        return sync.run(cfg, vcfg, state, **kwargs)
    finally:
        keep_client.authenticate = saved["authenticate"]
        keep_client.iter_active_notes = saved["iter_active_notes"]
        keep_client.to_keep_note = saved["to_keep_note"]
        keep_client.archive_note = saved["archive_note"]
        keep_client.sync = saved["sync"]
        keep_client.dump_state = saved["dump_state"]
        sync.VaultClient = saved["VaultClient"]


def _note(nid, updated_month, title=None):
    return KeepNote(
        id=nid,
        title=nid if title is None else title,
        updated=datetime(2026, updated_month, 1, tzinfo=timezone.utc),
    )


_T1 = "2026-01-01T00:00:00+00:00"  # _note(..., 1) の updated（変化なし＝skip）


def _entry(name):
    return {"path": f"{NOTES}/{name}", "name": name, "updated": _T1}


def _p(name):
    return f"{NOTES}/{name}"


def _fresh_state():
    return LocalStateStore(_tmp())


def test_run_archives_keep_when_moved_in_obsidian():
    state = _fresh_state()
    # n2 のファイルは Obsidian 側で別フォルダへ移動済み（google_keep_sync/ に無い）
    state.save_index({"n1": _entry("n1.md"), "n2": _entry("n2.md")})
    vault = FakeVault(present={_p("n1.md"): "n1.md"})
    keep = FakeKeep()

    # n2 は Keep 側で更新もされているが、移動先のファイルは上書きしない
    result = _run_with_fakes(state, [_note("n1", 1), _note("n2", 2)], vault, keep)

    assert result.keep_archived == 1
    assert keep.archived == ["n2"] and keep.synced
    assert vault.updated == [] and vault.created == [] and vault.moved == []
    assert set(state.load_index()) == {"n1"}  # Keep のアーカイブ後に index から外す


def test_run_archives_keep_when_file_vanishes_before_update():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    # 一覧取得のあとに移動・削除され、更新が NotFound になる
    vault = FakeVault(
        present={_p("n1.md"): "n1.md"}, update_raises={_p("n1.md"): NotFound(_p("n1.md"))}
    )
    keep = FakeKeep()

    result = _run_with_fakes(state, [_note("n1", 2)], vault, keep)

    assert result.keep_archived == 1 and result.updated == 0
    assert keep.archived == ["n1"]
    assert vault.created == []  # Obsidian に再作成しない
    assert state.load_index() == {}


def test_run_archives_keep_for_legacy_tombstone():
    state = _fresh_state()
    state.save_tombstones({"n1", "gone"})  # 旧仕様で記録された Obsidian 側削除
    keep = FakeKeep()

    result = _run_with_fakes(state, [_note("n1", 1)], FakeVault(), keep)

    assert result.keep_archived == 1 and result.created == 0
    assert keep.archived == ["n1"]
    assert state.load_tombstones() == set()  # Keep 側をアーカイブしたので役目を終える


def test_run_keeps_index_when_keep_sync_fails():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md"), "n2": _entry("n2.md")})
    vault = FakeVault(present={_p("n1.md"): "n1.md"})
    keep = FakeKeep(sync_raises=RuntimeError("keep down"))

    try:
        _run_with_fakes(state, [_note("n1", 1), _note("n2", 1), _note("n3", 1)], vault, keep)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Keep への反映失敗は再送出されるはず")

    index = state.load_index()
    assert "n2" in index  # 次回またアーカイブを試みられるよう残す
    assert "n3" in index  # 今回作成したファイルの紐付けは保存済み（重複作成しない）


def test_run_archives_to_year_folder():
    state = _fresh_state()
    # index に old があるが今回の Keep 集合には無い → アーカイブ落ち
    state.save_index({"old": _entry("old.md")})
    vault = FakeVault(present={_p("old.md"): "old.md"})

    result = _run_with_fakes(state, [], vault)  # Keep 側は空

    assert result.archived == 1
    expected_year = str(datetime.now(sync._JST).year)
    assert vault.ensure_path_calls == [["archive", expected_year]]
    assert vault.moved == [(_p("old.md"), f"archive/{expected_year}")]
    assert "old" not in state.load_index()


def test_run_leaves_already_moved_file_on_keep_archive():
    state = _fresh_state()
    # old は Keep 側でアーカイブ済み、ファイルも Obsidian 側で別フォルダへ移動済み
    state.save_index({"n1": _entry("n1.md"), "old": _entry("old.md")})
    vault = FakeVault(present={_p("n1.md"): "n1.md"})

    result = _run_with_fakes(state, [_note("n1", 1)], vault)

    assert result.archived == 1
    assert vault.moved == []  # 移動先のファイルには触れない
    assert set(state.load_index()) == {"n1"}


def test_run_moves_orphan_md_to_archive():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    # Keep と紐付かない .md と、.md 以外のファイルがある
    vault = FakeVault(
        present={_p("n1.md"): "n1.md", _p("手作り.md"): "手作り.md", _p("x.png"): "x.png"}
    )

    result = _run_with_fakes(state, [_note("n1", 1)], vault)

    assert result.orphaned == 1
    assert [m[0] for m in vault.moved] == [_p("手作り.md")]


def test_run_aborts_when_no_synced_file_in_folder():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    keep = FakeKeep()

    try:
        _run_with_fakes(state, [_note("n1", 1)], FakeVault(present={_p("x.md"): "x.md"}), keep)
    except RuntimeError:
        pass
    else:
        raise AssertionError("同期済みファイルが1件も無ければ中止するはず")
    assert keep.archived == []  # Keep を一括アーカイブしない


def test_run_rejects_drive_index():
    state = _fresh_state()
    state.save_index({"n1": {"file_id": "f1", "name": "n1.md", "updated": _T1}})
    keep = FakeKeep()
    try:
        _run_with_fakes(state, [_note("n1", 1)], FakeVault(), keep)
    except RuntimeError:
        pass
    else:
        raise AssertionError("移行していない index では動かないはず")
    assert keep.archived == []


def test_run_rejects_delete_strategy():
    state = _fresh_state()
    try:
        _run_with_fakes(state, [], FakeVault(), archive="delete")
    except ValueError:
        return
    raise AssertionError("削除戦略は受け付けないはず")


def test_run_follows_rename_in_obsidian():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    # Obsidian 側で n1.md を「名前を変えた.md」にリネームした
    vault = FakeVault(
        present={_p("名前を変えた.md"): "名前を変えた.md"},
        keep_ids={_p("名前を変えた.md"): "n1"},
    )
    keep = FakeKeep()

    result = _run_with_fakes(state, [_note("n1", 1)], vault, keep)

    assert result.relinked == 1 and result.skipped == 1
    assert keep.archived == [] and vault.moved == []  # アーカイブも orphan 扱いもしない
    assert state.load_index()["n1"]["path"] == _p("名前を変えた.md")


def test_run_renamed_note_is_renamed_back_when_keep_changes():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    vault = FakeVault(present={_p("別名.md"): "別名.md"}, keep_ids={_p("別名.md"): "n1"})

    result = _run_with_fakes(state, [_note("n1", 2)], vault)

    # Keep が変わると、Keep のタイトルの名前に戻して上書きする（Drive のときと同じ）
    assert result.relinked == 1 and result.updated == 1
    assert vault.updated == [(_p("別名.md"), _p("n1.md"))]


def test_run_new_note_does_not_take_orphan_name():
    state = _fresh_state()
    state.save_index({"n1": _entry("n1.md")})
    # 紐付かない「メモ.md」があるところへ、同じタイトルの新しいメモが来る
    vault = FakeVault(present={_p("n1.md"): "n1.md", _p("メモ.md"): "メモ.md"})

    result = _run_with_fakes(state, [_note("n1", 1), _note("n2abcdefgh", 1, "メモ")], vault)

    assert vault.created == [_p("メモ-n2abcdef.md")]  # 上書きしない
    assert result.orphaned == 1 and vault.moved[0][0] == _p("メモ.md")


def test_run_saves_partial_index_when_it_stops_midway():
    state = _fresh_state()
    vault = FakeVault()
    original = vault.create_text

    def create_text(name, parent_id, text):
        if name == "n2.md":  # 同期の途中で同名のファイルができた
            raise FileExistsError(name)
        return original(name, parent_id, text)

    vault.create_text = create_text
    try:
        _run_with_fakes(state, [_note("n1", 1), _note("n2", 1)], vault)
    except FileExistsError:
        pass
    else:
        raise AssertionError("上書きせずに止まるはず")
    # 止まる前に作った n1 の紐付けは残す（次回 orphan 扱いで作り直さない）
    assert set(state.load_index()) == {"n1"}


# --- 一時ディレクトリの vault で通しで動かす ---------------------------------


def _real_vault():
    root = _tmp()
    (root / "vault").mkdir()
    return root, VaultClient(root / "vault")


def test_run_on_real_vault_creates_then_skips_then_renames():
    root, vault = _real_vault()
    state = LocalStateStore(root / "state")
    notes = vault.path(NOTES)

    r1 = _run_with_fakes(state, [_note("n1", 1, "買い物")], vault)
    assert r1.created == 1 and (notes / "買い物.md").is_file()

    r2 = _run_with_fakes(state, [_note("n1", 1, "買い物")], vault)
    assert r2.skipped == 1 and r2.created == 0

    r3 = _run_with_fakes(state, [_note("n1", 2, "買い物リスト")], vault)
    assert r3.updated == 1
    assert not (notes / "買い物.md").exists() and (notes / "買い物リスト.md").is_file()
    assert state.load_index()["n1"]["path"] == _p("買い物リスト.md")
    shutil.rmtree(root)


def test_run_on_real_vault_archives_with_unique_name():
    root, vault = _real_vault()
    state = LocalStateStore(root / "state")
    _run_with_fakes(state, [_note("n1", 1, "メモ")], vault)
    year = str(datetime.now(sync._JST).year)
    archive = vault.path(f"archive/{year}")
    archive.mkdir(parents=True)
    (archive / "メモ.md").write_text("別のノート", encoding="utf-8")

    result = _run_with_fakes(state, [], vault)  # Keep 側でアーカイブされた

    assert result.archived == 1
    assert (archive / "メモ.md").read_text(encoding="utf-8") == "別のノート"  # 上書きしない
    assert len(list(archive.glob("メモ (*).md"))) == 1
    shutil.rmtree(root)


def test_dry_run_writes_nothing():
    root, vault = _real_vault()
    state = LocalStateStore(root / "state")
    _run_with_fakes(state, [_note("n1", 1), _note("n2", 1)], vault)
    index_before = state.load_index()
    (vault.path(_p("n2.md"))).rename(vault.path("n2-moved.md"))  # Obsidian 側で移動
    before = sorted(p.relative_to(root) for p in root.rglob("*"))
    keep = FakeKeep()

    result = _run_with_fakes(
        state, [_note("n1", 2, "改名"), _note("n2", 1), _note("n3", 1)], vault, keep, dry_run=True
    )

    assert result.updated == 1 and result.created == 1 and result.keep_archived == 1
    assert keep.archived == [] and not keep.synced  # Keep に書かない
    assert sorted(p.relative_to(root) for p in root.rglob("*")) == before  # vault に書かない
    assert state.load_index() == index_before  # 状態も保存しない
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

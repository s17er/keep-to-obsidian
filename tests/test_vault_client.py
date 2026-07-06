#!/usr/bin/env python3
"""VaultClient / DryRunVault のテスト（一時ディレクトリを vault に見立てる）。

実行: python tests/test_vault_client.py
"""
from __future__ import annotations

import pathlib
import shutil
import sys
import tempfile
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.vault_client import DryRunVault, NotFound, VaultClient  # noqa: E402

N = "google_keep_sync"


def _vault():
    root = pathlib.Path(tempfile.mkdtemp(prefix="k2o-vault-"))
    v = VaultClient(root)
    v.ensure_folder(N, "")
    return root, v


def _md(keep_id="k1", created="2026-08-19T05:00:01.270000+00:00"):
    return f"---\ntitle: \"t\"\ncreated: {created}\nkeep_id: {keep_id}\n---\n\n本文\n"


def _snapshot(root):
    return sorted((str(p.relative_to(root)), p.read_bytes() if p.is_file() else b"")
                  for p in root.rglob("*"))


def test_missing_vault_is_error():
    try:
        VaultClient("/nonexistent/k2o-vault")
    except RuntimeError:
        return
    raise AssertionError("vault が無ければ中止するはず")


def test_ensure_path_creates_nested_folders():
    root, v = _vault()
    assert v.ensure_path(["archive", "2026"]) == "archive/2026"
    assert (root / "archive" / "2026").is_dir()
    assert v.ensure_path(["archive", "2026"]) == "archive/2026"  # 2回目もそのまま
    shutil.rmtree(root)


def test_list_files_skips_hidden_temp_and_folders():
    root, v = _vault()
    d = root / N
    for name in ["a.md", ".DS_Store", ".syncthing.a.md.tmp", "~syncthing~b.md.tmp", "x.png"]:
        (d / name).write_text("x", encoding="utf-8")
    (d / "sub").mkdir()
    assert v.list_files(N) == {f"{N}/a.md": "a.md", f"{N}/x.png": "x.png"}
    assert v.list_files("無いフォルダ") == {}
    shutil.rmtree(root)


def test_list_files_normalizes_to_nfc():
    root, v = _vault()
    nfd = unicodedata.normalize("NFD", "パン.md")
    (root / N / nfd).write_text("x", encoding="utf-8")
    nfc = unicodedata.normalize("NFC", "パン.md")
    assert v.list_files(N) == {f"{N}/{nfc}": nfc}
    assert v.path(f"{N}/{nfc}").is_file()  # NFC のパスでも開ける
    shutil.rmtree(root)


def test_create_text_refuses_to_overwrite():
    root, v = _vault()
    assert v.create_text("メモ.md", N, "1") == f"{N}/メモ.md"
    try:
        v.create_text("メモ.md", N, "2")
    except FileExistsError:
        pass
    else:
        raise AssertionError("同名があれば作成しないはず")
    assert (root / N / "メモ.md").read_text(encoding="utf-8") == "1"
    assert [p.name for p in (root / N).iterdir()] == ["メモ.md"]  # 一時ファイルも残らない
    shutil.rmtree(root)


def test_update_text_rewrites_and_renames():
    root, v = _vault()
    fid = v.create_text("a.md", N, "1")
    assert v.update_text(fid, "2") == fid
    assert (root / N / "a.md").read_text(encoding="utf-8") == "2"
    assert v.update_text(fid, "3", name="b.md") == f"{N}/b.md"
    assert not (root / N / "a.md").exists()
    assert (root / N / "b.md").read_text(encoding="utf-8") == "3"
    shutil.rmtree(root)


def test_update_text_refuses_to_rename_onto_other_file():
    root, v = _vault()
    a = v.create_text("a.md", N, "a")
    v.create_text("b.md", N, "b")
    try:
        v.update_text(a, "a2", name="b.md")
    except FileExistsError:
        pass
    else:
        raise AssertionError("別のファイルの名前にはリネームしないはず")
    assert (root / N / "a.md").read_text(encoding="utf-8") == "a"  # 書く前に止める
    assert (root / N / "b.md").read_text(encoding="utf-8") == "b"
    shutil.rmtree(root)


def test_update_text_missing_is_not_found():
    root, v = _vault()
    try:
        v.update_text(f"{N}/無い.md", "x")
    except NotFound:
        return
    finally:
        shutil.rmtree(root)
    raise AssertionError("無いファイルの更新は NotFound のはず")


def test_move_file_avoids_overwrite_like_keep_triage():
    root, v = _vault()
    archive = v.ensure_path(["archive", "2026"])
    (root / archive / "メモ.md").write_text("先客", encoding="utf-8")
    (root / archive / "メモ (2026-08-19).md").write_text("先客2", encoding="utf-8")
    fid = v.create_text("メモ.md", N, _md(created="2026-08-19T05:00:01+00:00"))

    # 作成日は JST の日付（2026-08-19T05:00Z = 08-19 14:00 JST）
    assert v.move_file(fid, archive) == f"{archive}/メモ (2026-08-19) 2.md"
    assert (root / archive / "メモ.md").read_text(encoding="utf-8") == "先客"
    assert not (root / N / "メモ.md").exists()
    shutil.rmtree(root)


def test_add_file_never_overwrites():
    root, v = _vault()
    assets = v.ensure_folder("_assets", "")
    assert v.add_file("k_0.png", assets, b"new") == "_assets/k_0.png"
    v.add_file("k_0.png", assets, b"changed")
    assert (root / "_assets" / "k_0.png").read_bytes() == b"new"  # _assets/ は追加のみ
    shutil.rmtree(root)


def test_read_keep_id():
    root, v = _vault()
    fid = v.create_text("a.md", N, _md(keep_id="1a01.abc"))
    assert v.read_keep_id(fid) == "1a01.abc"
    nofm = v.create_text("b.md", N, "keep_id: x\n")  # frontmatter の外は読まない
    assert v.read_keep_id(nofm) is None
    assert v.read_keep_id(f"{N}/無い.md") is None
    shutil.rmtree(root)


def test_dry_run_vault_changes_nothing():
    root, v = _vault()
    a = v.create_text("a.md", N, _md())
    v.create_text("b.md", N, _md())
    before = _snapshot(root)
    d = DryRunVault(v)

    assert d.ensure_path(["archive", "2026"]) == "archive/2026"
    assert d.create_text("c.md", N, "x") == f"{N}/c.md"
    assert d.update_text(a, "x", name="a2.md") == f"{N}/a2.md"
    # 同じ実行内の移動先の重なりも、本番と同じく別名にする
    assert d.move_file(a, "archive/2026") == "archive/2026/a.md"
    (root / N / "dup").mkdir()
    (root / N / "dup" / "a.md").write_text(_md(), encoding="utf-8")
    assert d.move_file(f"{N}/dup/a.md", "archive/2026").startswith("archive/2026/a (")
    (root / N / "dup" / "a.md").unlink()
    (root / N / "dup").rmdir()
    d.add_file("k_0.png", "_assets", b"x")

    try:
        d.create_text("b.md", N, "x")
    except FileExistsError:
        pass
    else:
        raise AssertionError("dry-run でも同名の作成は失敗するはず")
    assert _snapshot(root) == before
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

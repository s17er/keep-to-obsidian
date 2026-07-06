#!/usr/bin/env python3
"""Google Keep のマスタートークンをローカルで1回だけ取得するスクリプト。

このトークンは Cloud 上では取得できない（DC IP / reCAPTCHA / デバイス検証で弾かれる）。
信頼済みの個人マシン + ブラウザで取得し、keep-to-obsidian/.env の KEEP_MASTER_TOKEN に保存する。

取得手順:
  1. ブラウザで https://accounts.google.com/EmbeddedSetup を開く
     （Keep を使う Google アカウントでログイン）
  2. 「同意する / I agree」をクリック（読み込みが終わらなくてもよい）
  3. 開発者ツール → Application/Storage → Cookies →
     `oauth_token`（値は `oauth2_4/...` で始まる）の値をコピー
  4. このスクリプトを実行し、メールアドレスと oauth_token を入力する

出力されたマスタートークン（`aas_et/...`）はパスワード同等に厳重管理すること。
"""
import argparse
import getpass
import secrets
import sys

try:
    import gpsoauth
except ImportError:
    sys.exit(
        "gpsoauth が未インストールです。`pip install -r requirements-local.txt` を実行してください。"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Keep のマスタートークンを取得")
    parser.add_argument("--email", help="Keep を使う Google アカウントのメールアドレス")
    parser.add_argument(
        "--android-id",
        help="デバイスID（16桁hex）。省略時はランダム生成。再取得時は同じ値を使うのが無難。",
    )
    args = parser.parse_args()

    email = args.email or input("メールアドレス: ").strip()
    if not email:
        return _fail("メールアドレスが空です。")

    oauth_token = getpass.getpass(
        "oauth_token クッキーの値（oauth2_4/ で始まる。入力は非表示）: "
    ).strip()
    if not oauth_token:
        return _fail("oauth_token が空です。")

    android_id = args.android_id or secrets.token_hex(8)

    print(
        f"\nandroid_id = {android_id}  （再取得時に同じ値が必要になる場合があるので控えておくこと）",
        file=sys.stderr,
    )
    print("exchange_token を実行中...", file=sys.stderr)

    res = gpsoauth.exchange_token(email, oauth_token, android_id)
    token = res.get("Token")
    if not token:
        return _fail(f"マスタートークンの取得に失敗しました。レスポンス: {res}")

    print("\n=== Google Keep マスタートークン（厳重管理 / コミット禁止） ===")
    print(token)
    print("=============================================================")
    print(
        "\n次の手順: このトークンを keep-to-obsidian/.env の KEEP_MASTER_TOKEN に書きます。",
        file=sys.stderr,
    )
    return 0


def _fail(msg: str) -> int:
    print(f"エラー: {msg}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

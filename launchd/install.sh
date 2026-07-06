#!/usr/bin/env bash
# Mac mini の launchd（LaunchAgent）に、毎日の同期を登録する。
#
# 前提:
#   - keep-to-obsidian/.venv に依存をインストール済み（pip install -r requirements.txt）
#   - keep-to-obsidian/.env に KEEP_EMAIL / KEEP_MASTER_TOKEN / VAULT_DIR が入っている
#   - 状態（index）を移行済み、または初回の同期として問題ない
#
# 使い方:
#   bash launchd/install.sh
#   （HOUR / MINUTE / STATE_DIR / LOG_DIR / LABEL を環境変数で上書き可。再実行すると登録し直す）
#
# 手動で1回動かす:  launchctl kickstart gui/$(id -u)/local.keep-to-obsidian
# 登録を外す:      bash launchd/uninstall.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"   # keep-to-obsidian/
LABEL="${LABEL:-local.keep-to-obsidian}"
HOUR="${HOUR:-3}"
MINUTE="${MINUTE:-0}"
STATE_DIR="${STATE_DIR:-$HOME/.local/state/keep-to-obsidian}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/keep-to-obsidian}"
PYTHON="$HERE/.venv/bin/python"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

[ -x "$PYTHON" ] || { echo "見つかりません: $PYTHON（.venv を作ってください）" >&2; exit 1; }
[ -f "$HERE/.env" ] || { echo "見つかりません: $HERE/.env" >&2; exit 1; }

mkdir -p "$LOG_DIR" "$(dirname "$PLIST")"
mkdir -p -m 700 "$STATE_DIR"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$HERE/scripts/run_sync.py</string>
    <string>--state-dir</string>
    <string>$STATE_DIR</string>
    <string>--notify-on-failure</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$HERE</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>$HOUR</integer>
    <key>Minute</key>
    <integer>$MINUTE</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/sync.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/sync.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF
plutil -lint "$PLIST" >/dev/null

DOMAIN="gui/$(id -u)"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl enable "$DOMAIN/$LABEL"

echo "登録しました: $LABEL（毎日 $(printf '%02d:%02d' "$HOUR" "$MINUTE")）"
echo "  plist: $PLIST"
echo "  ログ : $LOG_DIR/sync.log"
echo "手動で1回動かす: launchctl kickstart $DOMAIN/$LABEL"
echo "状態を見る     : launchctl print $DOMAIN/$LABEL | grep -E 'state|last exit'"

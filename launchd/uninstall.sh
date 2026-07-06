#!/usr/bin/env bash
# launchd に登録した毎日の同期を外す。状態（index）とログは消さない。
#
# 使い方:
#   bash launchd/uninstall.sh   （LABEL を環境変数で上書き可）
set -euo pipefail

LABEL="${LABEL:-local.keep-to-obsidian}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$PLIST"
echo "登録を外しました: $LABEL"

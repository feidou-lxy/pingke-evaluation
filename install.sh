#!/usr/bin/env bash
#
# pingke-evaluation 技能 · 一键安装脚本
# 用法：
#   bash <(curl -sL https://raw.githubusercontent.com/feidou-lxy/pingke-evaluation/main/install.sh)
#
# 可用环境变量覆盖源仓库：
#   REPO=https://github.com/其他账号/pingke-evaluation BRANCH=main bash <(curl -sL <install.sh地址>)
#
set -euo pipefail

REPO="${REPO:-https://github.com/feidou-lxy/pingke-evaluation}"
BRANCH="${BRANCH:-main}"
NAME="pingke-evaluation"
DEST="$HOME/.workbuddy/skills/$NAME"

echo "📦 正在从 $REPO (分支 $BRANCH) 下载技能包…"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

TGZ="$TMP/$NAME.tgz"
if command -v curl >/dev/null 2>&1; then
  curl --http1.1 --retry 3 --retry-delay 2 -fsSL "$REPO/archive/refs/heads/$BRANCH.tar.gz" -o "$TGZ"
elif command -v wget >/dev/null 2>&1; then
  wget -q -t 3 -T 30 -O "$TGZ" "$REPO/archive/refs/heads/$BRANCH.tar.gz"
else
  echo "❌ 需要 curl 或 wget，请先安装其中之一。" >&2
  exit 1
fi

tar -xzf "$TGZ" -C "$TMP"
# GitHub 归档顶层目录形如 <repo>-<branch>/
SRC="$(find "$TMP" -maxdepth 1 -type d -name "${NAME}-*" | head -n1)"
if [ -z "$SRC" ]; then
  echo "❌ 解压后未找到 $NAME 目录，请检查仓库地址/分支是否正确。" >&2
  exit 1
fi

mkdir -p "$HOME/.workbuddy/skills"
rm -rf "$DEST"
mv "$SRC" "$DEST"

echo "✅ 技能已安装到：$DEST"
echo
echo "下一步（按技能自身 SKILL.md 准备你的账号/凭据后运行）："
echo "  参考 $DEST/SKILL.md 的说明。"
echo
echo "详细说明见仓库 README.md 与技能内 SKILL.md。"

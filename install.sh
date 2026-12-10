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

fail_download() {
  echo "❌ 技能包下载失败（网络或 GitHub 暂时不可用）。" >&2
  if [ -d "$DEST" ]; then
    echo "   你电脑上已安装的版本没有被动过，可以继续用；请稍后重新运行本命令更新。" >&2
  else
    echo "   请检查网络后重新运行本命令。" >&2
  fi
  exit 1
}

TGZ="$TMP/$NAME.tgz"
URL="$REPO/archive/refs/heads/$BRANCH.tar.gz"
if command -v curl >/dev/null 2>&1; then
  # GitHub 归档接口偶发瞬时 502 / 空响应：多试几次；curl 较新时任何错误都重试
  RETRY=(--retry 6 --retry-delay 3)
  if curl --help all 2>/dev/null | grep -q -- '--retry-all-errors'; then
    RETRY+=(--retry-all-errors)
  fi
  curl --http1.1 "${RETRY[@]}" -fsSL "$URL" -o "$TGZ" || fail_download
elif command -v wget >/dev/null 2>&1; then
  wget -q -t 6 -T 30 -O "$TGZ" "$URL" || fail_download
else
  echo "❌ 需要 curl 或 wget，请先安装其中之一。" >&2
  exit 1
fi
[ -s "$TGZ" ] || fail_download
tar -xzf "$TGZ" -C "$TMP" || { echo "❌ 技能包解压失败，请重新运行本命令。" >&2; exit 1; }
# GitHub 归档顶层目录形如 <repo>-<branch>/
SRC="$(find "$TMP" -maxdepth 1 -type d -name "${NAME}-*" | head -n1)"
if [ -z "$SRC" ]; then
  echo "❌ 解压后未找到 $NAME 目录，请检查仓库地址/分支是否正确。" >&2
  exit 1
fi

mkdir -p "$HOME/.workbuddy/skills"
# 先把旧版挪到临时目录，新版就位后再删：中途出错不会留下「没有技能」的状态
if [ -d "$DEST" ]; then
  mv "$DEST" "$TMP/old"
fi
if ! mv "$SRC" "$DEST"; then
  if [ -d "$TMP/old" ]; then mv "$TMP/old" "$DEST"; fi
  echo "❌ 安装失败，已恢复原来的版本。请重试；仍有问题请联系维护人。" >&2
  exit 1
fi

# 自检：确认技能文件完好、报告模板未被改动、把关有效
if command -v python3 >/dev/null 2>&1 && python3 "$DEST/scripts/selftest.py" >"$TMP/selftest.log" 2>&1; then
  echo "✅ 技能已安装到：${DEST}（自检全部通过）"
else
  echo "⚠️ 技能已放到 ${DEST}，但自检没有通过：文件可能不完整。" >&2
  echo "   请重新运行本安装命令；仍有问题请联系维护人。" >&2
  [ -f "$TMP/selftest.log" ] && grep '✗' "$TMP/selftest.log" >&2 || true
fi
echo
echo "下一步：新开一个 WorkBuddy 对话，贴上讲题视频链接，说出你是谁（联席 / 评委 / 主讲）即可。"
echo
echo "详细说明见仓库 README.md 与技能内 SKILL.md。"

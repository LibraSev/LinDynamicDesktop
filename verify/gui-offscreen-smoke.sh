#!/usr/bin/env bash
#
# GUI 无头冒烟测试：offscreen 平台下跑 --self-test，验证窗口能构建、
# 主题能加载、预览和时间线都出得来，且主线程没有长时间停顿。
# 测试主题现场生成，不依赖本机素材。
#
#   ./verify/gui-offscreen-smoke.sh [ddw-gui 入口路径]
#   DDW_BIN=/usr/local/bin/ddw ./verify/gui-offscreen-smoke.sh
set -uo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ENTRY="${1:-$REPO/gui/ddw_gui.py}"
DDW_BIN="${DDW_BIN:-$REPO/target/debug/ddw}"
PY=/usr/bin/python3
[[ -x "$PY" ]] || { echo "需要 /usr/bin/python3（带 PyQt6）" >&2; exit 2; }
[[ -f "$ENTRY" ]] || { echo "找不到入口: $ENTRY" >&2; exit 2; }
[[ -x "$DDW_BIN" ]] || { echo "找不到 ddw 二进制: $DDW_BIN（先 cargo build）" >&2; exit 2; }

pass=0
fail=0
ok() { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass + 1)); }
no() { printf '  \033[31mFAIL\033[0m %s\n' "$1"; fail=$((fail + 1)); }

V="$(mktemp -d)"
trap 'rm -rf "$V"' EXIT
mkdir -p "$V"/{home,cfg,cache,data,run,themes}

THEME="$V/themes/Fixture.ddw"
"$PY" "$REPO/verify/make-fixture-theme.py" "$THEME" \
  --display-name "Fixture Theme" >/dev/null || { echo "生成 fixture 失败" >&2; exit 2; }

mkdir -p "$V/data/ddw/themes"
cp "$THEME" "$V/data/ddw/themes/Fixture.ddw"

GUI_ENV=(
  env -i HOME="$V/home" PATH=/usr/bin:/bin
  XDG_CONFIG_HOME="$V/cfg" XDG_CACHE_HOME="$V/cache"
  XDG_DATA_HOME="$V/data" XDG_RUNTIME_DIR="$V/run"
  QT_QPA_PLATFORM=offscreen PYTHONPATH="$REPO" DDW_BIN="$DDW_BIN"
  DDW_GUI_INSTANCE="smoke-$$-$RANDOM"
  DDW_LANG=en
)

# timeout 不能直接包裹 shell 函数，所以把超时作为第一个参数传进来。
gui_run() {
  local limit="$1"; shift
  "${GUI_ENV[@]}" timeout "$limit" "$PY" "$ENTRY" "$@"
}

echo "==> 隔离目录: $V"
echo "==> 入口: $ENTRY"
echo "==> 测试主题: $THEME"

echo
echo "--- 自检：冷缓存 ---"
out="$(gui_run 240 --self-test --theme "$THEME" 2>&1)"; code=$?
echo "$out" | sed 's/^/    /'
[[ $code -eq 0 ]] && ok "退出码 0" || no "退出码 $code"
echo "$out" | grep -q "SELFTEST OK" && ok "自检通过" || no "自检未通过"
echo "$out" | grep -qE "preview=1" && ok "预览图已渲染" || no "预览图为空"
if echo "$out" | grep -qoE "timeline=[0-9]+"; then
  slices=$(echo "$out" | grep -oE "timeline=[0-9]+" | cut -d= -f2)
  [[ "$slices" -ge 14 ]] && ok "时间线 $slices 格（>=14）" || no "时间线只有 $slices 格"
else
  no "自检输出缺少 timeline 字段"
fi
if echo "$out" | grep -qoE "stall_ms=[0-9]+"; then
  stall=$(echo "$out" | grep -oE "stall_ms=[0-9]+" | cut -d= -f2)
  [[ "$stall" -lt 500 ]] && ok "主线程最大停顿 ${stall}ms（<500）" || no "主线程停顿 ${stall}ms 过大"
else
  no "自检输出缺少 stall_ms 字段"
fi
if echo "$out" | grep -qoE "icon_sizes=[0-9]+"; then
  icon_sizes=$(echo "$out" | grep -oE "icon_sizes=[0-9]+" | cut -d= -f2)
  [[ "$icon_sizes" -ge 8 ]] && ok "图标 $icon_sizes 个尺寸（>=8）" || no "图标只有 $icon_sizes 个尺寸"
else
  no "自检输出缺少 icon_sizes 字段"
fi

echo
echo "--- 自检：热缓存（应复用已解压主题）---"
out="$(gui_run 240 --self-test --theme "$THEME" 2>&1)"; code=$?
echo "$out" | sed 's/^/    /'
[[ $code -eq 0 ]] && ok "退出码 0" || no "退出码 $code"
echo "$out" | grep -q "SELFTEST OK" && ok "自检通过" || no "自检未通过"

echo
echo "--- 单实例 ---"
"${GUI_ENV[@]}" "$PY" "$ENTRY" >"$V/first.log" 2>&1 &
FIRST=$!
sleep 3
if kill -0 "$FIRST" 2>/dev/null; then
  ok "第一个实例在运行"
  second="$(gui_run 20 2>&1)"; scode=$?
  echo "$second" | sed 's/^/    /'
  [[ $scode -eq 0 ]] && ok "第二个实例正常退出（码 0）" || no "第二个实例退出码 $scode"
  echo "$second" | grep -q "already running" && ok "第二个实例唤醒了已有窗口" || no "缺少唤醒提示"
  # 中文 locale 归一化回归：zh_CN.UTF-8 应当被识别为 zh-CN
  zh="$( "${GUI_ENV[@]}" DDW_LANG=zh_CN.UTF-8 timeout 20 "$PY" "$ENTRY" 2>&1 )"
  echo "$zh" | grep -q "已在运行" && ok "zh_CN.UTF-8 归一化到 zh-CN" || no "中文界面未生效"
  kill -0 "$FIRST" 2>/dev/null && ok "第一个实例未被第二个顶掉" || no "第一个实例意外退出"
else
  no "第一个实例未能启动（见 $V/first.log）"
  sed 's/^/    /' "$V/first.log"
fi
kill -TERM "$FIRST" 2>/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do
  kill -0 "$FIRST" 2>/dev/null || break
  sleep 0.3
done
if kill -0 "$FIRST" 2>/dev/null; then
  no "SIGTERM 后未在 3s 内退出"
  kill -9 "$FIRST" 2>/dev/null
else
  ok "SIGTERM 后干净退出"
fi

echo
printf '结果: \033[32m%d 通过\033[0m, \033[31m%d 失败\033[0m\n' "$pass" "$fail"
[[ $fail -eq 0 ]]

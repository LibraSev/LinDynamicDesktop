#!/usr/bin/env bash
#
# CLI 隔离冒烟测试：真实系统零写入，也不依赖任何外部素材。
#
# 所有 XDG_* 重定向到临时目录，并把 plasma-apply-wallpaperimage 换成记录型桩，
# 这样即使 apply 真的跑起来也不会改到你的桌面配置。
#
#   ./verify/isolated-cli-smoke.sh [ddw 二进制路径]
#   DDW_BIN=/usr/local/bin/ddw ./verify/isolated-cli-smoke.sh
set -uo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
DDW="${1:-${DDW_BIN:-$REPO/target/debug/ddw}}"

PY=/usr/bin/python3
[[ -x "$PY" ]] || PY=$(command -v python3)
[[ -n "${PY:-}" ]] || { echo "需要 python3" >&2; exit 2; }

pass=0
fail=0
check() {
  local label="$1"; shift
  if "$@" >/dev/null 2>&1; then
    printf '  \033[32mPASS\033[0m %s\n' "$label"; pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m %s\n' "$label"; fail=$((fail + 1))
  fi
}
assert_json() {
  local label="$1" json="$2" expr="$3"
  if printf '%s' "$json" | "$PY" -c "import sys,json;d=json.load(sys.stdin);assert $expr" 2>/dev/null; then
    printf '  \033[32mPASS\033[0m %s\n' "$label"; pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m %s\n' "$label"; fail=$((fail + 1))
  fi
}

[[ -x "$DDW" ]] || { echo "找不到 ddw 二进制: $DDW（先 cargo build）" >&2; exit 2; }

V="$(mktemp -d)"
trap 'rm -rf "$V"' EXIT
mkdir -p "$V"/{home,cfg,cache,data,run,bin,themes}

cp "$REPO/verify/fake-bin/plasma-apply-wallpaperimage" "$V/bin/"
chmod +x "$V/bin/plasma-apply-wallpaperimage"
TRACE="$V/trace.log"
export DDW_TRACE="$TRACE"

# 测试素材现场生成，不依赖本机是否装了真实主题包
ODD_META="$V/themes/OddMeta.ddw"     # 元数据叫 OddMeta.json，不是 theme.json
STD_META="$V/themes/StdMeta.ddw"     # 标准 theme.json
"$PY" "$REPO/verify/make-fixture-theme.py" "$ODD_META" --metadata auto \
  --display-name "Odd Metadata Fixture" >/dev/null || { echo "生成 fixture 失败" >&2; exit 2; }
"$PY" "$REPO/verify/make-fixture-theme.py" "$STD_META" \
  --display-name "Standard Fixture" >/dev/null || { echo "生成 fixture 失败" >&2; exit 2; }

run_ddw() {
  env -i HOME="$V/home" PATH="$V/bin:/usr/bin:/bin" \
    XDG_CONFIG_HOME="$V/cfg" XDG_CACHE_HOME="$V/cache" \
    XDG_DATA_HOME="$V/data" XDG_RUNTIME_DIR="$V/run" \
    DDW_TRACE="$TRACE" DDW_LANG=en "$DDW" "$@"
}

echo "==> 隔离目录: $V"
echo "==> 二进制:   $DDW"

# 记录真实配置的指纹，最后确认没被写过
real_lock="$HOME/.config/kscreenlockerrc"
real_lock_before=""
[[ -f "$real_lock" ]] && real_lock_before="$(stat -c '%Y:%s' "$real_lock")"

echo
echo "--- 主题元数据兼容 ---"
out="$(run_ddw info --json "$ODD_META" 2>/dev/null)"
assert_json "元数据名为主题名也能加载" "$out" \
  "d['four_segments'] is True and len({e['image_id'] for e in d['timeline']})==16"
assert_json "读到 displayName" "$out" "d['display_name'].startswith('Odd Metadata')"

out="$(run_ddw info --json "$STD_META" 2>/dev/null)"
assert_json "标准 theme.json 可加载" "$out" \
  "d['four_segments'] is True and len({e['image_id'] for e in d['timeline']})==16"

marker=$(ls -d "$V/cache/ddw/themes"/StdMeta-*/.ddw_extracted_ok 2>/dev/null | head -1)
check "解压缓存标记已生成" test -f "$marker"
check "sidecar 记录了选中的元数据" test -s "$(dirname "$marker")/.ddw_metadata"

before=$(stat -c %Y "$(dirname "$marker")" 2>/dev/null)
run_ddw info --json "$STD_META" >/dev/null 2>&1
after=$(stat -c %Y "$(dirname "$marker")" 2>/dev/null)
check "二次运行复用缓存（未重新解压）" test "$before" = "$after"

echo
echo "--- 配置与壁纸应用（桩）---"
run_ddw set "$STD_META" >/dev/null 2>&1
check "set 写入隔离配置" grep -q "theme_path" "$V/cfg/ddw/config.toml"
check "set 调用了桌面壁纸命令" grep -q plasma-apply-wallpaperimage "$TRACE"

run_ddw apply --desktop-only >/dev/null 2>&1
check "apply --desktop-only 成功" test $? -eq 0

run_ddw apply --lock-only >/dev/null 2>&1
check "锁屏配置写入隔离目录" test -f "$V/cfg/kscreenlockerrc"
check "锁屏写了 DynamicMode=0（否则被昼夜调度覆盖）" \
  grep -q "DynamicMode=0" "$V/cfg/kscreenlockerrc"
check "锁屏 Image 指向缓存图片" grep -q "Image=file://" "$V/cfg/kscreenlockerrc"

echo
echo "--- 暂停 / 恢复 / 守护进程 ---"
run_ddw pause >/dev/null 2>&1
check "pause 写入 paused = true" grep -q "^paused = true" "$V/cfg/ddw/config.toml"
run_ddw resume >/dev/null 2>&1
check "resume 清除 paused" bash -c "! grep -q '^paused = true' '$V/cfg/ddw/config.toml'"

run_ddw reload >/dev/null 2>&1
check "无 daemon 时 reload 正常返回" test $? -eq 0

env -i HOME="$V/home" PATH="$V/bin:/usr/bin:/bin" XDG_CONFIG_HOME="$V/cfg" \
  XDG_CACHE_HOME="$V/cache" XDG_DATA_HOME="$V/data" XDG_RUNTIME_DIR="$V/run" \
  "$DDW" daemon >"$V/daemon1.log" 2>&1 &
D1=$!
sleep 1.5
if run_ddw daemon 2>"$V/second.err"; then
  printf '  \033[31mFAIL\033[0m 第二个 daemon 未被拒绝\n'; fail=$((fail + 1))
else
  if grep -q "already running" "$V/second.err"; then
    printf '  \033[32mPASS\033[0m 第二个 daemon 被 flock 拒绝\n'; pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m 拒绝原因不符预期\n'; fail=$((fail + 1))
  fi
fi
kill -TERM "$D1" 2>/dev/null
wait "$D1" 2>/dev/null
sleep 0.5
check "daemon 退出后清理 pid 文件" bash -c "! test -f '$V/run/ddw.pid'"

echo
echo "--- 真实系统未被污染 ---"
if [[ -n "$real_lock_before" ]]; then
  check "真实 kscreenlockerrc 未被修改" \
    test "$(stat -c '%Y:%s' "$real_lock")" = "$real_lock_before"
else
  echo "  (跳过：用户没有 kscreenlockerrc)"
fi
check "真实桌面未出现测试主题路径" \
  bash -c "! grep -q 'ddw/cache/ddw/themes' '$HOME/.config/plasma-org.kde.plasma.desktop-appletsrc' 2>/dev/null"

echo
printf '结果: \033[32m%d 通过\033[0m, \033[31m%d 失败\033[0m\n' "$pass" "$fail"
[[ $fail -eq 0 ]]

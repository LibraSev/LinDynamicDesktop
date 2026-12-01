#!/usr/bin/env bash
#
# 桌面集成自检：确认启动器 / 任务栏能拿到 LinDynamicDesktop 的图标。
#
# 必须在**真实图形会话**里运行。图标主题路径由 Qt 的 platform theme 注入，
# offscreen 平台下 themeSearchPaths() 只剩 ":/icons" —— 也就是说
# "图标解析坏了"这件事在无头环境里根本复现不出来，只能在这里验。
#
#   ./verify/check-desktop-integration.sh
set -uo pipefail

PY=/usr/bin/python3
[[ -x "$PY" ]] || PY=$(command -v python3)
[[ -n "${PY:-}" ]] || { echo "需要 python3" >&2; exit 2; }

# 窗口图标那一项要在独立进程里 import gui.widgets，得知道仓库在哪
REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export DDW_REPO="$REPO"

pass=0
fail=0
ok() { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass + 1)); }
no() { printf '  \033[31mFAIL\033[0m %s\n' "$1"; fail=$((fail + 1)); }
hint() { printf '        \033[33m→\033[0m %s\n' "$1"; }
info() { printf '  \033[36m··\033[0m %s\n' "$1"; }

echo "==> LinDynamicDesktop 桌面集成自检"
if [[ -z "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]]; then
  echo "    警告：没有检测到图形会话（WAYLAND_DISPLAY / DISPLAY 都为空）。" >&2
  echo "    Qt 图标解析检查会失败，这是环境限制，不是配置问题。" >&2
fi

# ---------------------------------------------------------------------------
# 1. 找到 .desktop
# ---------------------------------------------------------------------------
DESKTOP=""
for candidate in \
  "${XDG_DATA_HOME:-$HOME/.local/share}/applications/ddw-gui.desktop" \
  "$HOME/.local/share/applications/ddw-gui.desktop" \
  "/usr/share/applications/ddw-gui.desktop"; do
  if [[ -f "$candidate" ]]; then
    DESKTOP="$candidate"
    break
  fi
done

echo
echo "--- .desktop 文件 ---"
if [[ -z "$DESKTOP" ]]; then
  no "找不到 ddw-gui.desktop"
  hint "先运行 ./install.sh；装好后应位于 ~/.local/share/applications/"
  printf '\n结果: \033[32m%d 通过\033[0m, \033[31m%d 失败\033[0m\n' "$pass" "$fail"
  exit 1
fi
ok "已安装：$DESKTOP"
info "修改时间：$(stat -c '%y' "$DESKTOP")"

if command -v desktop-file-validate >/dev/null 2>&1; then
  if desktop-file-validate "$DESKTOP" >/dev/null 2>&1; then
    ok "desktop-file-validate 通过"
  else
    no "desktop-file-validate 报错"
    desktop-file-validate "$DESKTOP" 2>&1 | sed 's/^/        /'
  fi
fi

# ---------------------------------------------------------------------------
# 2. Icon= 的取值与解析
# ---------------------------------------------------------------------------
echo
echo "--- 图标解析 ---"
theme=$(kreadconfig6 --file kdeglobals --group Icons --key Theme 2>/dev/null || true)
info "当前图标主题：${theme:-（未设置）}"

icon_value=$(sed -n 's/^Icon=//p' "$DESKTOP" | head -1)
if [[ -z "$icon_value" ]]; then
  no "desktop 文件里没有 Icon= 行"
  icon_value=""
else
  info "Icon= $icon_value"
fi

if [[ "$icon_value" == /* ]]; then
  # 绝对路径：不依赖主题查找，最稳
  if [[ -f "$icon_value" ]]; then
    ok "绝对路径图标存在"
  else
    no "绝对路径图标不存在：$icon_value"
    hint "重新运行 ./install.sh 可修复（路径随 \$HOME 变化而失效）"
  fi
elif [[ -n "$icon_value" ]]; then
  # 图标名：要依赖主题查找，链路更脆
  found=$(kiconfinder6 "$icon_value" 2>/dev/null | head -1 || true)
  if [[ -n "$found" && -f "$found" ]]; then
    ok "按名字解析到：$found"
  else
    no "按名字找不到 '$icon_value'"
    hint "图标主题 '${theme:-未知}' 里没有它，且 hicolor 回退未命中"
    hint "把 Icon= 改成绝对路径，或重新运行 ./install.sh"
  fi
fi

# 真正让 Qt 加载一次（这条会暴露主题/缓存问题）
if [[ -n "$icon_value" ]]; then
  qt_out=$("$PY" - "$icon_value" <<'PY_CHECK' 2>&1
import sys

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

app = QApplication([])
value = sys.argv[1]
icon = QIcon(value) if value.startswith("/") else QIcon.fromTheme(value)
if icon.isNull():
    print("NULL")
    raise SystemExit(1)

sizes = sorted({s.width() for s in icon.availableSizes() if s.width() > 0})
# SVG 没有固定尺寸表（availableSizes 为空），要实际渲染一次才知道行不行
rendered = icon.pixmap(QSize(96, 96))
print("OK sizes=" + ",".join(str(s) for s in sizes) +
      f" render={rendered.width()}x{rendered.height()}")
PY_CHECK
) || true

  case "$qt_out" in
    OK\ sizes=*)
      sizes=$(echo "$qt_out" | sed -n 's/.*sizes=\([^ ]*\).*/\1/p')
      render=$(echo "$qt_out" | sed -n 's/.*render=\([0-9]*x[0-9]*\).*/\1/p')
      if [[ -z "$sizes" ]]; then
        ok "Qt 可加载（矢量，无固定尺寸表）"
      else
        ok "Qt 可加载，内置尺寸：$sizes"
      fi
      rw=${render%x*}
      rh=${render#*x}
      if [[ "$rw" =~ ^[0-9]+$ ]] && (( rw >= 96 && rh >= 96 )); then
        if [[ "$render" == "96x96" ]]; then
          ok "按 96px 渲染成功（任务栏尺寸）"
        else
          ok "按 96px 渲染成功，实际 ${render}（含 DPR 放大，更清晰）"
        fi
      else
        no "按 96px 渲染异常（得到 ${render:-未知}）"
      fi
      ;;
    NULL)
      no "Qt 加载失败（节点为空）"
      hint "若 Icon= 是名字，说明主题查找没命中；改成绝对路径最稳"
      ;;
    *)
      no "Qt 检查未通过"
      echo "$qt_out" | head -5 | sed 's/^/        /'
      ;;
  esac
fi

# ---------------------------------------------------------------------------
# 3. KDE sycoca 是否已刷新
# ---------------------------------------------------------------------------
echo
echo "--- KDE 应用缓存 ---"
if ! command -v kbuildsycoca6 >/dev/null 2>&1; then
  info "非 KDE 环境（没有 kbuildsycoca6），跳过"
else
  sycoca=$(ls -t "${XDG_CACHE_HOME:-$HOME/.cache}"/ksycoca6* 2>/dev/null | head -1 || true)
  if [[ -z "$sycoca" ]]; then
    no "找不到 sycoca 数据库"
    hint "运行 kbuildsycoca6 --noincremental"
  elif [[ "$sycoca" -nt "$DESKTOP" ]]; then
    ok "sycoca 比 .desktop 新（Kickoff 已能读到本次安装）"
  else
    no "sycoca 比 .desktop 旧，Kickoff / 任务栏可能还在用旧缓存"
    hint "运行：kbuildsycoca6 --noincremental"
  fi
fi

# ---------------------------------------------------------------------------
# 4. 窗口图标（任务栏拿不到 KService 图标时的兜底）
# ---------------------------------------------------------------------------
echo
echo "--- 窗口图标 ---"
win_out=$("$PY" - <<'PY_WINDOW' 2>&1
import os
import sys

repo = os.environ.get("DDW_REPO")
if repo:
    sys.path.insert(0, repo)

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

app = QApplication([])
try:
    from gui.widgets import create_app_icon
except Exception as exc:  # noqa: BLE001
    print(f"IMPORT {exc}")
    raise SystemExit(0)

icon = create_app_icon()
sizes = sorted({s.width() for s in icon.availableSizes()})
print("SIZES " + ",".join(str(s) for s in sizes))
PY_WINDOW
) || true

case "$win_out" in
  SIZES*)
    sizes="${win_out#SIZES }"
    count=$(echo "$sizes" | tr ',' '\n' | grep -c .)
    if (( count >= 8 )); then
      ok "进程内图标有 $count 个尺寸：$sizes"
    else
      no "进程内图标只有 $count 个尺寸（预期 8+）"
    fi
    ;;
  *)
    info "无法在独立进程里检查（需要 DDW_REPO 指向仓库根目录）"
    info "可忽略：offscreen 冒烟测试已覆盖这一项"
    ;;
esac

echo
printf '结果: \033[32m%d 通过\033[0m, \033[31m%d 失败\033[0m\n' "$pass" "$fail"
if (( fail > 0 )); then
  echo
  echo "若图标仍未更新，依次尝试："
  echo "  1) kbuildsycoca6 --noincremental"
  echo "  2) 重新登录会话（面板会重建图标缓存）"
  echo "  3) 把 .desktop 的 Icon= 改成图标文件的绝对路径"
  exit 1
fi
exit 0

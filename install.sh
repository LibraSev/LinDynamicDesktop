#!/usr/bin/env bash
#
# LinDynamicDesktop 安装 / 卸载脚本
#
#   ./install.sh                    构建并把 ddw 与 ddw-gui 装到 ~/.local
#   ./install.sh --service          额外安装并启用 systemd 用户服务
#   ./install.sh --autostart        额外添加登录自启项
#   ./install.sh --dry-run          只打印将要做的事，不写任何文件
#   ./install.sh --uninstall        卸载（可加 --dry-run 预览）
#
# 只写用户级目录（$PREFIX 与 $XDG_CONFIG_HOME）。/etc 与 /var/lib/ddw 属于
# 需要 sudo 的一次性初始化，脚本绝不自动改动，只在卸载时打印回滚命令。
set -euo pipefail

PREFIX="${HOME}/.local"
DO_BUILD=1
DO_SERVICE=0
DO_AUTOSTART=0
DO_UNINSTALL=0
DRY_RUN=0

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="ddw.service"
DESKTOP_ID="ddw-gui.desktop"

die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
warn() { printf '\033[33mwarn:\033[0m %s\n' "$*" >&2; }
info() { printf '\033[36m==>\033[0m %s\n' "$*"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix) PREFIX="${2:-}"; [[ -n "$PREFIX" ]] || die "--prefix 需要一个路径"; shift 2 ;;
    --prefix=*) PREFIX="${1#*=}"; shift ;;
    --no-build) DO_BUILD=0; shift ;;
    --service) DO_SERVICE=1; shift ;;
    --autostart) DO_AUTOSTART=1; shift ;;
    --uninstall) DO_UNINSTALL=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "未知参数: $1（用 --help 查看用法）" ;;
  esac
done

BIN_DIR="$PREFIX/bin"
LIB_DIR="$PREFIX/lib/ddw"
APP_DIR="$PREFIX/share/applications"
ICON_ROOT="$PREFIX/share/icons/hicolor"
ICON_DIR="$ICON_ROOT/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
# .desktop 的 Icon= 用这个绝对路径，不走图标主题查找
ICON_PATH="$ICON_DIR/ddw.svg"

# 执行或仅打印
run() {
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '  [dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

# ---------------------------------------------------------------------------
# 卸载
# ---------------------------------------------------------------------------
if [[ $DO_UNINSTALL -eq 1 ]]; then
  info "卸载 LinDynamicDesktop（prefix=$PREFIX）"

  if command -v systemctl >/dev/null 2>&1; then
    run systemctl --user disable --now "$SERVICE_NAME" || warn "停用服务失败（可能未安装）"
  fi
  if [[ -x "$BIN_DIR/ddw" ]]; then
    run "$BIN_DIR/ddw" service uninstall || warn "移除 systemd 单元失败"
  fi

  run rm -f "$BIN_DIR/ddw" "$BIN_DIR/ddw-gui"
  run rm -rf "$LIB_DIR"
  run rm -f "$APP_DIR/$DESKTOP_ID"
  run rm -f "$ICON_DIR/ddw.svg"
  for size in 16 22 24 32 48 64 96 128 256; do
    run rm -f "$ICON_ROOT/${size}x${size}/apps/ddw.png"
  done
  run rm -f "$AUTOSTART_DIR/$DESKTOP_ID"

  echo
  info "用户数据保持不动（如需清理由你决定）"
  echo "    配置：${XDG_CONFIG_HOME:-$HOME/.config}/ddw/config.toml"
  echo "    缓存：${XDG_CACHE_HOME:-$HOME/.cache}/ddw（约等于解压后的主题体积）"
  echo "    主题库：${XDG_DATA_HOME:-$HOME/.local/share}/ddw/themes"
  echo "    清缓存可用：ddw clear-cache"
  echo
  info "登录界面相关的系统改动需要手动回滚（脚本不自动动 /etc 与 /var）："
  cat <<'ROLLBACK'
    sudo systemctl disable --now ddw-login-refresh.timer
    sudo systemctl disable --now ddw-login.service
    sudo rm -f /etc/systemd/system/ddw-login.service \
               /etc/systemd/system/ddw-login-refresh.service \
               /etc/systemd/system/ddw-login-refresh.timer
    sudo systemctl daemon-reload
    # 恢复登录界面配置（用安装时生成的带时间戳备份）
    sudo cp -f /etc/plasmalogin.conf.ddw.bak.<时间戳> /etc/plasmalogin.conf
    sudo chown nobody:nobody /etc/plasmalogin.conf
    sudo rm -rf /var/lib/ddw
ROLLBACK
  exit 0
fi

# ---------------------------------------------------------------------------
# 预检
# ---------------------------------------------------------------------------
info "预检"

[[ -d "$SCRIPT_DIR/src" && -f "$SCRIPT_DIR/Cargo.toml" ]] \
  || die "请在仓库根目录运行本脚本（找不到 src/ 与 Cargo.toml）"

PYTHON="${DDW_PYTHON:-/usr/bin/python3}"
[[ -x "$PYTHON" ]] || die "缺少 $PYTHON"
"$PYTHON" -c 'import PyQt6.QtWidgets' >/dev/null 2>&1 \
  || die "$PYTHON 里没有 PyQt6。Arch Linux: sudo pacman -S python-pyqt6"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || die "$PYTHON 版本过低（需要 >= 3.10）"
info "Python: $PYTHON ($("$PYTHON" -c 'import platform;print(platform.python_version())'))"

for tool in plasma-apply-wallpaperimage kwriteconfig6; do
  command -v "$tool" >/dev/null 2>&1 || warn "找不到 $tool，设置桌面/锁屏壁纸会失败"
done

# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------
if [[ $DO_BUILD -eq 1 ]]; then
  command -v cargo >/dev/null 2>&1 || die "找不到 cargo（Arch: sudo pacman -S rust）"
  info "构建 release 二进制（cargo build --release --locked）"
  run cargo build --release --locked --manifest-path "$SCRIPT_DIR/Cargo.toml"
else
  info "跳过构建（--no-build）"
fi

SOURCE_BIN="$SCRIPT_DIR/target/release/ddw"
if [[ $DO_BUILD -eq 1 || $DRY_RUN -eq 0 ]]; then
  [[ -x "$SOURCE_BIN" ]] || die "找不到 $SOURCE_BIN，请先不带 --no-build 运行一次"
fi

# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------
info "安装到 $PREFIX"

run install -d "$BIN_DIR" "$LIB_DIR" "$APP_DIR" "$ICON_DIR"
run install -Dm755 "$SOURCE_BIN" "$BIN_DIR/ddw"

# GUI 源码与词表（只匹配 *.py / *.json，天然排除 __pycache__）
if [[ $DRY_RUN -eq 1 ]]; then
  printf '  [dry-run] copy %s/gui/*.py -> %s/gui/\n' "$SCRIPT_DIR" "$LIB_DIR"
  printf '  [dry-run] copy %s/locales/*.json -> %s/locales/\n' "$SCRIPT_DIR" "$LIB_DIR"
else
  install -d "$LIB_DIR/gui" "$LIB_DIR/locales"
  for source in "$SCRIPT_DIR"/gui/*.py; do
    install -Dm644 "$source" "$LIB_DIR/gui/$(basename "$source")"
  done
  for source in "$SCRIPT_DIR"/locales/*.json; do
    install -Dm644 "$source" "$LIB_DIR/locales/$(basename "$source")"
  done
  [[ -f "$LIB_DIR/locales/en.json" ]] || die "词表未安装到 $LIB_DIR/locales"
fi

# 启动器：解释器锁定为系统 Python —— PATH 上的 python3 未必带 PyQt6
LAUNCHER="$BIN_DIR/ddw-gui"
if [[ $DRY_RUN -eq 1 ]]; then
  printf '  [dry-run] write launcher %s (exec %s %s/gui/ddw_gui.py)\n' \
    "$LAUNCHER" "$PYTHON" "$LIB_DIR"
else
  cat > "$LAUNCHER" <<LAUNCHER_EOF
#!/bin/sh
# ddw-gui 启动器：固定使用系统 Python（PyQt6 由 pacman 提供）
PY="\${DDW_PYTHON:-$PYTHON}"
if [ ! -x "\$PY" ]; then
  echo "ddw-gui: 找不到 \$PY" >&2
  exit 1
fi
exec "\$PY" "$LIB_DIR/gui/ddw_gui.py" "\$@"
LAUNCHER_EOF
  chmod 755 "$LAUNCHER"
fi

# 图标：SVG（矢量）供图标主题查找，多尺寸 PNG 供固定尺寸取用
ICON_SIZES="16 22 24 32 48 64 96 128 256"
run install -Dm644 "$SCRIPT_DIR/assets/ddw.svg" "$ICON_PATH"

if [[ $DRY_RUN -eq 1 ]]; then
  printf '  [dry-run] render PNG icons {%s} -> %s/<N>x<N>/apps/ddw.png\n' "$ICON_SIZES" "$ICON_ROOT"
else
  # PNG 由 gui/widgets.py 的渲染函数生成，和运行时窗口图标是同一份几何，
  # 不会出现"安装的图标"与"进程内画的图标"两套图形各自漂移。
  "$PYTHON" - "$SCRIPT_DIR" "$ICON_ROOT" $ICON_SIZES <<'PY_ICONS'
import os
import pathlib
import sys

repo = sys.argv[1]
root = pathlib.Path(sys.argv[2])
sizes = [int(value) for value in sys.argv[3:]]

sys.path.insert(0, repo)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

_app = QApplication([])

from gui.widgets import save_app_icon_png  # noqa: E402

for size in sizes:
    target_dir = root / f"{size}x{size}" / "apps"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "ddw.png"
    if not save_app_icon_png(size, str(target)):
        raise SystemExit(f"failed to write {target}")
PY_ICONS
  info "已生成 ${ICON_SIZES// /, } 像素的 PNG 图标"
fi

# .desktop：Icon 用绝对路径，绕开图标主题查找
DESKTOP_TMP="$(mktemp)"
sed -e "s|@EXEC@|$BIN_DIR/ddw-gui|g" -e "s|@ICON_PATH@|$ICON_PATH|g" \
  "$SCRIPT_DIR/assets/ddw-gui.desktop.in" > "$DESKTOP_TMP"
run install -Dm644 "$DESKTOP_TMP" "$APP_DIR/$DESKTOP_ID"
rm -f "$DESKTOP_TMP"

if command -v update-desktop-database >/dev/null 2>&1; then
  run update-desktop-database "$APP_DIR" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  run gtk-update-icon-cache -q -t -f "$ICON_ROOT" || true
fi
# KDE 的 Kickoff / 任务栏读的是 sycoca 数据库，不是 .desktop 文件本身。
# 不重建的话，新装的 .desktop 会一直沿用旧缓存——表现就是"启动器里还是默认文件图标"。
if command -v kbuildsycoca6 >/dev/null 2>&1; then
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '  [dry-run] kbuildsycoca6 --noincremental\n'
  else
    info "刷新 KDE 应用缓存（kbuildsycoca6）"
    kbuildsycoca6 --noincremental >/dev/null 2>&1 \
      || warn "kbuildsycoca6 执行失败；若启动器图标未更新，请手动运行一次"
  fi
fi

# KDE 的图标缓存（icon-cache.kcache）会把"查不到"这个结果也缓存下来。
# 如果它比图标文件旧，就一直显示默认文件图标 —— 这里是纯粹的缓存，删掉会自建。
KDE_ICON_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/icon-cache.kcache"
if [[ -f "$KDE_ICON_CACHE" && "$ICON_PATH" -nt "$KDE_ICON_CACHE" ]]; then
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '  [dry-run] rm -f %s（图标缓存比图标旧，需重建）\n' "$KDE_ICON_CACHE"
  else
    info "图标缓存比图标旧，删除以强制重建"
    rm -f "$KDE_ICON_CACHE"
  fi
fi

# ---------------------------------------------------------------------------
# 可选集成
# ---------------------------------------------------------------------------
if [[ $DO_AUTOSTART -eq 1 ]]; then
  info "添加登录自启"
  run install -d "$AUTOSTART_DIR"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '  [dry-run] write %s\n' "$AUTOSTART_DIR/$DESKTOP_ID"
  else
    sed -e "s|@EXEC@|$BIN_DIR/ddw-gui|g" -e "s|@ICON_PATH@|$ICON_PATH|g" \
      "$SCRIPT_DIR/assets/ddw-gui.desktop.in" > "$AUTOSTART_DIR/$DESKTOP_ID"
    printf 'X-GNOME-Autostart-enabled=true\n' >> "$AUTOSTART_DIR/$DESKTOP_ID"
  fi
fi

if [[ $DO_SERVICE -eq 1 ]]; then
  info "安装 systemd 用户服务"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '  [dry-run] %s/ddw service install --enable\n' "$BIN_DIR"
  else
    if "$BIN_DIR/ddw" service install --enable; then
      info "服务已启用"
    else
      warn "服务安装成功但启用失败（当前会话可能没有 systemd user bus）"
      echo "    请在新登录的桌面会话里执行："
      echo "      systemctl --user enable --now $SERVICE_NAME"
    fi
  fi
fi

# ---------------------------------------------------------------------------
# 收尾
# ---------------------------------------------------------------------------
echo
info "完成"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    warn "$BIN_DIR 不在 PATH 中，所以直接敲 \`ddw\` 会提示找不到命令"
    echo "    临时生效：export PATH=\"$BIN_DIR:\$PATH\""
    echo "    bash/zsh：echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc"
    echo "    fish：    fish_add_path \$HOME/.local/bin"
    echo "    （桌面菜单里的 LinDynamicDesktop 图标不受影响，它用的是绝对路径）"
    echo
    ;;
esac
cat <<EOF
  下一步：
    1) 准备一个 .ddw 主题包（WinDynamicDesktop 格式）
    2) $BIN_DIR/ddw set ~/下载/你的主题.ddw
    3) $BIN_DIR/ddw-gui            # 打开图形界面
    4) $BIN_DIR/ddw service install --enable   # 让它在登录后自动运行

  命令速查：ddw --help
  登录界面同步（一次性 sudo）：ddw service print-login-setup
  卸载：$SCRIPT_DIR/install.sh --uninstall
EOF

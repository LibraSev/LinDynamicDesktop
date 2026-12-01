#!/usr/bin/env bash
# 在跑任何会触碰真实桌面配置的验收（L5 手测）之前先执行本脚本。
# 它把 ddw 可能写到的用户级配置原样复制到 ~/.local/state/ddw/backup-<时间戳>/，
# 并打印恢复命令。本脚本只读源文件，不修改任何系统状态。
set -euo pipefail

TS="$(date +%Y%m%d-%H%M%S)"
DEST="${XDG_STATE_HOME:-$HOME/.local/state}/ddw/backup-$TS"
mkdir -p "$DEST"

FILES=(
  "$HOME/.config/plasma-org.kde.plasma.desktop-appletsrc"
  "$HOME/.config/kscreenlockerrc"
  "$HOME/.config/ddw/config.toml"
)

saved=0
for f in "${FILES[@]}"; do
  if [[ -f "$f" ]]; then
    # 不用 cp -a：部分文件系统（如 overlay/网络盘）不允许保留时间戳，会整体失败。
    cp -f "$f" "$DEST/$(basename "$f")"
    touch -r "$f" "$DEST/$(basename "$f")" 2>/dev/null || true
    printf '  saved  %s\n' "$f"
    saved=$((saved + 1))
  else
    printf '  skip   %s (不存在)\n' "$f"
  fi
done

# /etc 与 /var 属 root，只在存在时提示用户自行备份，不尝试 sudo。
if [[ -f /etc/plasmalogin.conf ]]; then
  printf '  note   /etc/plasmalogin.conf 存在，属主 %s；如需回滚请手动 sudo cp -a 备份\n' \
    "$(stat -c '%U:%G' /etc/plasmalogin.conf)"
fi

echo
echo "已备份 $saved 个文件到: $DEST"
echo
echo "恢复命令："
for f in "${FILES[@]}"; do
  if [[ -f "$DEST/$(basename "$f")" ]]; then
    echo "  cp -f \"$DEST/$(basename "$f")\" \"$f\""
  fi
done
echo "  # 桌面壁纸恢复后如未生效：plasmashell --replace >/dev/null 2>&1 &"

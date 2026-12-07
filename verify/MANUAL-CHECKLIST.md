# 真实桌面会话手测清单

自动化测试（`verify/*.sh`）覆盖了主题解析、CLI、GUI 构建、单实例与线程收尾，
但**托盘、真实壁纸、锁屏、登录界面只能在有 plasmashell 的图形会话里验证**。

## 开始之前

```bash
./verify/snapshot-kde-configs.sh      # 备份会被改写的 KDE 配置
```

它会打印恢复命令。手测出问题时按那几行 `cp -f` 还原即可。

## 清单

逐条打勾，异常写进「备注」列。

| # | 步骤 | 预期 | ✔ | 备注 |
|---|---|---|---|---|
| 1 | `ddw-gui` | 窗口出现；**启动器里、任务栏里、托盘里都显示双色日月图标**（不是默认文件图标） | ☐ | 图标不显示先跑 `./verify/check-desktop-integration.sh` |
| 1b | `DDW_LANG=en ddw-gui` 与 `DDW_LANG=zh-CN ddw-gui` 各启动一次 | 窗口标题、菜单、按钮、托盘、设置对话框全部为对应语言；`ddw info` 输出同步切换 | ☐ | 语言在进程启动时读取，需重启 |
| 1c | `./verify/check-i18n.sh`、`./verify/check-theme-colors.sh` 与 `./verify/check-service-status.py` | 三者均 0 失败 | ☐ | 新增文案/颜色/状态后必跑 |
| 1d | 设置 → 外观 → 主题选「深色」 | 菜单栏、托盘菜单、24 小时时间线、太阳条、徽章全部变深色，无浅色块；切换后立即生效 | ☐ | 再切「浅色」与「跟随系统」各验证一次 |
| 1e | 设置 → 服务 → 勾选「开机自启（守护进程）」 | `systemctl --user is-enabled ddw.service` 变 `enabled`；重登后守护进程自动在后台运行、不弹窗口 | ☐ | 只建登录符号链接，不会立刻启动 |
| 1f | 取消勾选 | 变 `disabled`，**当前运行中的守护进程不被停止** | ☐ | 启停用同一页的「启动 / 停止」 |
| 1g | 未安装服务时打开设置 → 服务 | 自启开关禁用，提示「请先安装服务。」 | ☐ | 先 `ddw service uninstall` 再开设置 |
| 1h | 三处状态一致性：运行中执行 `rm -f $XDG_RUNTIME_DIR/ddw.pid` | 状态栏、设置页、托盘菜单都仍显示「运行中」（systemd 说 active） | ☐ | 之后 `systemctl --user restart ddw.service` |
| 1i | 无主题时观察状态栏 | 「未配置主题」出现在自己的格子，守护进程格仍显示真实状态 | ☐ | 30s 定时器不得覆盖守护进程格 |
| 1j | 注销后重新登录（Wayland 会话） | `journalctl --user -u ddw.service -b` 中**没有** `ordering cycle`，且 `systemctl --user is-active ddw.service` 为 `active` | ☐ | 单元若同时 `WantedBy=plasma-workspace.target` 与 `After=graphical-session.target`，systemd 会丢弃启动任务 |
| 1k | 在时段边界前 1~2 分钟登录（例如日出段 07:29） | 桌面上出现的是当前时段的图，不是上一个时段；日志中 `plasma-apply-wallpaperimage exited successfully but plasmashell did not pick up` 最多出现 1~2 次后即成功 | ☐ | 守护进程常比 plasmashell 早几百毫秒启动，`desktops()` 为空时该命令会「成功但空转」，必须靠回读 appletsrc 触发重试 |
| 2 | 选中 Zelda（元数据名为主题名） | 不冻结；预览与 20 格时间线在数秒内出现 | ☐ | 首次要解压，记录秒数 |
| 3 | 点时间线第 3 格 | 预览与说明文字变化，**桌面壁纸不变** | ☐ | |
| 4 | 点「立即应用当前时段」 | 桌面壁纸变化（< 2s） | ☐ | |
| 5 | 关闭窗口 | 窗口消失，进程仍在，托盘图标还在 | ☐ | 首次会弹一次通知 |
| 6 | 点托盘图标 | 窗口重新出现 | ☐ | |
| 7 | 托盘 → 切换主题 → Catalina | 桌面变化，托盘 tooltip 更新 | ☐ | |
| 8 | 托盘 → 暂停自动切换 | 状态栏显示「已暂停」，图标变灰带斜杠 | ☐ | |
| 9 | 暂停后跨过 `ddw info` 里的 `next_update` | 壁纸**没有**变化 | ☐ | |
| 10 | 托盘 → 恢复；或 `ddw resume` | 立即补切到当前时段 | ☐ | |
| 11 | `Meta+L` 锁屏 | 锁屏背景 = 当前时段图片 | ☐ | 验证 `DynamicMode=0` 生效 |
| 12 | `systemctl --user status ddw.service` | `active (running)`，日志显示当前切片 | ☐ | |
| 13 | `kill -9 $(pgrep -f 'ddw daemon')` | 5s 内被 `Restart=on-failure` 拉起 | ☐ | |
| 14 | 设置 → 城市预设 Shanghai → 保存并应用 | 太阳时刻随之改变，`ddw info` 与之一致 | ☐ | |
| 15 | 设置 → 切换「按固定时间」06:00/18:00 | 时间线按固定时间划分 | ☐ | |
| 16 | 设置 → 壁纸 → 填充模式 `preserveAspectCrop` | 桌面壁纸按裁剪填充 | ☐ | |
| 17 | 导入一个外部 `.ddw` | 出现在列表并显示对角日夜缩略图 | ☐ | |
| 18 | 移除该主题 | 从列表消失，`~/.local/share/ddw/themes` 下文件被删 | ☐ | |
| 19 | 登录界面初始化（一次性 sudo） | 脚本成功；`/var/lib/ddw/login.jpg` 权限 644 | ☐ | 需 `sudo` |
| 20 | 注销 → 登录界面 | 显示当前时段图片 | ☐ | 冷启动可测 `ddw-login.service` |

## 收尾

```bash
# 确认没有把测试路径写进真实配置
grep -n "ddw/cache" ~/.config/plasma-org.kde.plasma.desktop-appletsrc || echo "干净"
```

如需还原壁纸配置，用 `snapshot-kde-configs.sh` 打印的命令，然后：

```bash
plasmashell --replace >/dev/null 2>&1 &
```

## 已知的非缺陷行为

- **壁纸按 activity 生效**：切换 Plasma activity 会看到该 activity 自己的旧壁纸
- **托盘不显示**：部分纯 Wayland 组合缺 StatusNotifier，此时关窗即退出（状态栏有提示）
- **首次加载慢**：Mojave 首次要解压 132MB，之后走 `~/.cache/ddw/themes` 缓存

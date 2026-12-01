# DDW — 动态桌面壁纸

按太阳位置把一天切成 **日出 / 白天 / 日落 / 夜晚** 四段，在每个时段内按时间
均分轮换 [WinDynamicDesktop](https://github.com/t1m0thyj/WinDynamicDesktop) 主题包
（`.ddw`）里的图片，并同步到 KDE Plasma 的 **桌面、锁屏、登录界面**。

- 目标环境：Arch Linux + KDE Plasma 6（Wayland / X11 均可）
- 自带太阳位置计算（SunCalc 移植），无需联网也能算日出日落
- 已实测主题：Big Sur、Catalina、Mojave Desert、Zelda: Wind Waker

```
$ ddw info
Theme:   Mojave_Desert (/home/user/Themes/Mojave_Desert.ddw)
Mode:    Solar | Lat: 39.9042, Lon: 116.4074 | Date: 2026-12-01
Solar:   Dawn=06:47 Sunrise=07:17 GoldenEnd=07:59 Noon=12:04 GoldenStart=16:09 Sunset=16:51 Dusk=17:21
Current: [白天] Mojave_Desert_3.jpg -> next switch at 2026-12-01 10:02:03

24-hour Schedule:
   夜晚   11-30 17:21 ~ 12-01 00:04  (id= 9) Mojave_Desert_9.jpg
   日出   12-01 06:47 ~ 12-01 07:23  (id= 1) Mojave_Desert_1.jpg
=> 白天   12-01 07:59 ~ 12-01 10:02  (id= 3) Mojave_Desert_3.jpg
```

## 依赖

| 用途 | Arch 包 | 说明 |
|---|---|---|
| 构建 | `rust`（cargo ≥ 1.85） | 项目使用 edition 2024 |
| 图形界面 | `python-pyqt6`、`qt6-wayland` | GUI 必需 |
| 桌面壁纸 | `plasma-desktop` | 提供 `plasma-apply-wallpaperimage` |
| 锁屏壁纸 | `kscreenlocker` | 提供 `kwriteconfig6` |

```bash
sudo pacman -S rust python-pyqt6 qt6-wayland
```

> **注意**：Arch 的 PyQt6 装在系统 Python 里（`/usr/bin/python3`）。如果你 PATH
> 上的 `python3` 是 pyenv / conda / venv，`import PyQt6` 会失败。安装脚本生成的
> 启动器已经固定使用 `/usr/bin/python3`，一般无需操心。

## 安装

```bash
./install.sh                 # 构建并安装到 ~/.local
./install.sh --service       # 同时安装并启用 systemd 用户服务
./install.sh --autostart     # 同时添加登录自启项
./install.sh --dry-run       # 只看会做什么，不写文件
```

安装内容：`~/.local/bin/ddw`、`~/.local/bin/ddw-gui`、`~/.local/lib/ddw/gui/`、
`~/.local/share/applications/ddw-gui.desktop`、`~/.local/share/icons/.../ddw.svg`。

如果 `~/.local/bin` 不在你的 `PATH` 里（很多 Arch 默认配置都不含），直接敲 `ddw`
会提示找不到命令。脚本会检测并提示，手动加一行即可：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc   # bash
fish_add_path $HOME/.local/bin                            # fish
```

桌面菜单里的「DDW 动态桌面」不受影响——`.desktop` 里写的是绝对路径。

手动安装也可以：

```bash
cargo build --release --locked
install -Dm755 target/release/ddw ~/.local/bin/ddw
```

## 快速开始

```bash
ddw set ~/下载/Mojave_Desert.ddw     # 设为当前主题并立即应用
ddw service install --enable         # 登录后自动运行（systemd 用户服务）
ddw-gui                              # 打开图形界面
```

## 命令速查

| 命令 | 作用 |
|---|---|
| `ddw set <路径>` | 设为当前主题，保存配置，立即应用，并通知 daemon 重载 |
| `ddw set <路径> --no-apply` | 只更新配置与缓存，不改壁纸 |
| `ddw apply` | 按当前时刻应用一次 |
| `ddw apply --desktop-only` | 只改桌面 |
| `ddw apply --lock-only` | 只改锁屏（`kscreenlockerrc`） |
| `ddw apply --login-only` | 只更新登录界面图（`/var/lib/ddw/login.jpg`） |
| `ddw info [路径] [--date YYYY-MM-DD]` | 查看主题信息、太阳时刻、24 小时时间线 |
| `ddw info --json` | 结构化输出（GUI 与脚本使用） |
| `ddw daemon` | 前台运行事件驱动守护进程（timerfd + signalfd） |
| `ddw reload` | 通知运行中的 daemon 重载配置（SIGHUP） |
| `ddw pause` / `ddw resume` | 暂停 / 恢复自动切换（daemon 仍在运行） |
| `ddw locate [--save]` | 通过 IP 大致定位，写入经纬度 |
| `ddw service install [--enable]` | 安装 systemd 用户单元 |
| `ddw service uninstall` | 停用并移除单元 |
| `ddw service print-login-setup` | 打印登录界面的一次性 sudo 初始化脚本 |
| `ddw clear-cache` | 清空 `~/.cache/ddw/themes` 解压缓存 |
| `ddw gui` | 启动图形界面 |

## 图形界面

```
┌───────────────┬──────────────────────────────────────────┐
│ 搜索主题…      │ 黎明 06:47 日出 07:17 晨金 07:59 正午 …  │
│ ┌───────────┐ │ ┌──────────────────────────────────────┐ │
│ │ ▪ Mojave  │ │ │                                      │ │
│ │ ▪ Zelda   │ │ │           壁纸预览（当前时段）          │ │
│ │ ▪ Big Sur │ │ │                                      │ │
│ └───────────┘ │ └──────────────────────────────────────┘ │
│ [导入][移除]   │ Mojave · 白天 · 第 3/7 张   [立即应用][设为当前] │
│               │ 时间线（点击只预览，不改桌面）              │
└───────────────┴──────────────────────────────────────────┘
```

- **托盘**：图标带时段色环，右键可快速切主题、暂停自动切换、控制服务、退出
- **关窗不退出**：程序留在托盘；从托盘菜单「退出」才真正结束
- **暂停**：写入 `config.toml` 的 `paused = true`，daemon 停止自动切换，
  但 `ddw apply` 仍然可用
- 没有系统托盘的环境（部分 Wayland 组合）会自动退化为「关窗即退出」，
  状态栏会明确提示

图形界面启动失败时的排查顺序：`python3 -c "import PyQt6"` 是否成功 →
`/usr/bin/python3` 是否有 PyQt6 → `DDW_BIN` 是否指向可用的 `ddw`。

## 主题格式与兼容规则

`.ddw` 就是一个 zip：一个 JSON 描述文件 + 若干按编号命名的图片。

```json
{
  "imageFilename": "Mojave_Desert_*.jpg",
  "imageCredits": "Apple",
  "sunriseImageList": [2, 3, 4],
  "dayImageList": [5, 6, 7, 8, 9, 10, 11],
  "sunsetImageList": [1, 12, 13],
  "nightImageList": [14, 15, 16]
}
```

- 只有 `dayImageList` + `nightImageList` 的主题自动降级为两段式
- 可选字段：`displayName`（界面展示名）、`dayHighlight` / `nightHighlight`（缩略图用）

**元数据文件名不强制是 `theme.json`。** 判定顺序：

1. 根目录有 `theme.json` → 直接用它；**它解析失败就报错，不会偷偷换成别的 json**
2. 否则尝试根目录下所有 `*.json`：恰好一个能解析成合法主题就用它
3. 多个都能解析 → 优先取「文件名主干 = 主题名」的那个，否则报歧义要求改名
4. 根目录没有 → 允许单层包裹结构（`主题包/theme.json`）

这也是为什么 `Zelda_Wind_Waker_Outset_Island.json` 这种命名能直接加载。

安全约束：`imageFilename` 必须相对、不能含 `..`；解压有总大小上限
（默认 3 GiB，可用 `DDW_MAX_EXTRACT_BYTES` 调整）；zip 里的符号链接会被跳过。

## 锁屏与登录界面

- **锁屏**：`kwriteconfig6` 写入 `~/.config/kscreenlockerrc` 的
  `[Greeter][Wallpaper][org.kde.image][General]`，同时写 `DynamicMode=0`
  （否则会被 Plasma 自带的昼夜调度覆盖）
- **登录界面**：需要一次性 sudo 初始化。Plasma Login Manager 要求配置指向一个
  固定的、plasmalogin 用户可读的路径：

```bash
ddw service print-login-setup > /tmp/ddw-login.sh
bash /tmp/ddw-login.sh          # 会提示 sudo
```

脚本会：创建 `/var/lib/ddw`（属主是你）、生成当前时段图片、时间戳备份
`/etc/plasmalogin.conf`、写入 `file:///var/lib/ddw/login.jpg`、回读校验、
恢复原属主、安装开机前置的 `ddw-login.service`。**之后日常切换不需要 root。**

回滚命令脚本会直接打印出来（含 `chown nobody:nobody` 与 `/var/lib/ddw` 清理）。

## 守护进程

`ddw daemon` 用 `timerfd`（`CLOCK_REALTIME` + `TFD_TIMER_ABSTIME` +
`TFD_TIMER_CANCEL_ON_SET`）等待下一次切片，用 `signalfd` 处理 `SIGHUP`（重载）与
`SIGTERM`/`SIGINT`（退出）。系统时间跳变（含休眠唤醒）会被 `ECANCELED` 捕获并立即重算。

```bash
systemctl --user status ddw.service
journalctl --user -u ddw.service -n 50
```

## 故障排查

| 现象 | 原因与处理 |
|---|---|
| `ddw apply` 报 `desktop wallpaper command exited with ...` | 没有运行中的 plasmashell，或不在图形会话里。`plasmashell --replace &` 后重试 |
| 改了主题但桌面没变 | 壁纸按 activity 生效；切换 activity 会看到旧图。属 Plasma 行为 |
| 锁屏没变 | 检查 `~/.config/kscreenlockerrc` 里 `DynamicMode=0` 与 `Image=` 两项 |
| 登录界面还是旧图 | 未执行一次性初始化，或 `/var/lib/ddw` 不可写；运行 `ddw info` 看 `login_sync_initialized` |
| GUI 起不来，提示缺 PyQt6 | 用 `/usr/bin/python3`，或 `DDW_PYTHON=/usr/bin/python3 ddw-gui` |
| 托盘图标不显示 | Wayland 需要 StatusNotifier 支持；此时关窗即退出，属预期行为 |
| `ddw info` 第一次很慢 | 正在解压主题（Mojave 132MB），之后走缓存 |
| 缓存占空间 | `ddw clear-cache`；三套 Apple 主题解压后约 360MB |

## 开发与验证

```bash
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test                      # 19 个单测
/usr/bin/python3 -m compileall -q gui

./verify/isolated-cli-smoke.sh   # 隔离环境跑 CLI（真实系统零写入）
./verify/gui-offscreen-smoke.sh  # offscreen 跑 GUI 自检 + 单实例
```

> **测试隔离是硬要求**：`verify/*.sh` 会把 `XDG_CONFIG_HOME`、`XDG_CACHE_HOME`、
> `XDG_DATA_HOME`、`XDG_RUNTIME_DIR` 全部重定向到临时目录，并把
> `plasma-apply-wallpaperimage` 换成只写日志的桩。原因是真实命令会通过
> plasmashell / `XDG_CONFIG_HOME` 改写你的
> `~/.config/plasma-org.kde.plasma.desktop-appletsrc`——只隔离 `HOME` 是不够的。

真实桌面会话里的手测清单见 [`verify/MANUAL-CHECKLIST.md`](verify/MANUAL-CHECKLIST.md)。
跑手测前先执行 `./verify/snapshot-kde-configs.sh` 备份会被修改的配置。

### 太阳模型

`solar.rs` 是 SunCalc / NOAA 公式的移植，三个关键高度角：

| 事件 | 太阳高度角 |
|---|---|
| 民用晨昏（dawn / dusk） | −6° |
| 日出 / 日落（含大气折射与日面上缘） | −0.833° |
| 黄金时刻分界（golden hour） | +6° |

极昼 / 极夜由正午太阳高度判定，此时自动降级：白天用 `dayImageList`，
夜晚用 `nightImageList`。

## 卸载

```bash
./install.sh --uninstall
```

只删用户级安装的文件。配置、缓存、主题库会保留并打印路径；
`/etc/plasmalogin.conf`、`/var/lib/ddw`、`/etc/systemd/system/ddw-login.service`
属于系统改动，脚本只打印回滚命令，不会自动执行。

## 许可证

仓库当前未附许可证文件，如需分发请先补充。

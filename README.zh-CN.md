[English](README.md) | **简体中文**

# LinDynamicDesktop — 动态桌面壁纸

> **LinDynamicDesktop**（简称 LinDD）：把 [WinDynamicDesktop](https://github.com/t1m0thyj/WinDynamicDesktop)
> 的主题体验带到 Linux / KDE Plasma。`Lin` 对 `Win`，主题格式与调度逻辑保持一致。
> 命令行工具仍叫 `ddw`，配置路径与 systemd 单元沿用旧名，升级不会丢配置。

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Arch%20Linux%20%7C%20KDE%20Plasma%206-1793d1.svg)](#依赖)
[![Rust](https://img.shields.io/badge/rust-2024%20edition-dea584.svg)](https://www.rust-lang.org/)
[![Python](https://img.shields.io/badge/python-%E2%89%A53.10-3776ab.svg)](requirements.txt)

按太阳位置把一天切成 **日出 / 白天 / 日落 / 夜晚** 四段，在每个时段内按时间
均分轮换 [WinDynamicDesktop](https://github.com/t1m0thyj/WinDynamicDesktop) 主题包
（`.ddw`）里的图片，并同步到 KDE Plasma 的 **桌面、锁屏、登录界面**。

Rust 写的命令行 + 守护进程，PyQt6 写的图形界面。太阳位置本地计算，**离线可用**。
目标环境：Arch Linux + KDE Plasma 6（Wayland / X11 均可）。

![界面截图](docs/screenshot.png)

## 特性

- **四段式调度**：日出/白天/日落/夜晚，每段的图片按时间均分，切换点精确到秒；
  只有白天/夜晚两段列表的主题自动降级
- **真实天文计算**：SunCalc 公式移植，算出民用晨昏（−6°）、日出日落（−0.833°）、
  黄金时刻（+6°）与太阳正午；支持极昼极夜降级
- **无轮询**：守护进程用 `timerfd` + `signalfd` 等待下一次切片，休眠唤醒与系统
  改时间会被 `TFD_TIMER_CANCEL_ON_SET` 捕获并立即重算
- **三处同步**：桌面（`plasma-apply-wallpaperimage`）、锁屏（`kscreenlockerrc`）、
  登录界面（`/var/lib/ddw`，一次性 sudo 初始化后日常免 root）
- **图形界面**：主题库、实时预览、太阳时刻条、24 小时时间线、系统托盘常驻；
  外观支持跟随系统 / 深色 / 浅色；设置 → 服务可查看守护进程状态并开关开机自启；
  所有重活（解压、解码、systemctl）都在工作线程
- **主题兼容**：`theme.json` 不是硬性要求，元数据叫 `主题名.json` 也能加载
- **CLI 完备**：`info --json` 给脚本和 GUI 用，状态全部可查询

## 依赖

| 用途 | Arch 包 | 说明 |
|---|---|---|
| 构建 | `rust`（cargo ≥ 1.85） | 使用 edition 2024 |
| 图形界面 | `python-pyqt6`、`qt6-wayland` | GUI 必需 |
| 桌面壁纸 | `plasma-desktop` | 提供 `plasma-apply-wallpaperimage` |
| 锁屏壁纸 | `kscreenlocker` | 提供 `kwriteconfig6` |

```bash
sudo pacman -S rust python-pyqt6 qt6-wayland
```

> Arch 的 PyQt6 装在系统 Python 里（`/usr/bin/python3`）。如果你的 `python3`
> 来自 pyenv / conda / venv，`import PyQt6` 会失败。安装脚本生成的启动器已固定
> 使用 `/usr/bin/python3`，一般无需操心。

## 安装

```bash
git clone https://github.com/<your-username>/LinDynamicDesktop.git
cd LinDynamicDesktop
./install.sh                 # 构建并安装到 ~/.local
./install.sh --service       # 同时安装并启用 systemd 用户服务
./install.sh --autostart     # 同时添加登录自启项
./install.sh --dry-run       # 只看会做什么，不写文件
```

安装内容：`~/.local/bin/ddw`、`~/.local/bin/ddw-gui`、`~/.local/lib/ddw/gui/`、
`~/.local/share/applications/ddw-gui.desktop`、`~/.local/share/icons/.../ddw.svg`。

如果 `~/.local/bin` 不在你的 `PATH` 里（Arch 默认配置通常不含），直接敲 `ddw`
会提示找不到命令。脚本会检测并提示，手动加一行即可：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc   # bash
fish_add_path $HOME/.local/bin                            # fish
```

桌面菜单里的「LinDynamicDesktop 动态桌面」不受影响——`.desktop` 里写的是绝对路径。

## 快速开始

```bash
ddw set ~/下载/Mojave_Desert.ddw     # 设为当前主题并立即应用
ddw service install --enable         # 登录后自动运行
ddw-gui                              # 打开图形界面
```

## 命令速查

| 命令 | 作用 |
|---|---|
| `ddw set <路径>` | 设为当前主题，保存配置，立即应用，并通知守护进程重载 |
| `ddw set <路径> --no-apply` | 只更新配置与缓存，不改壁纸 |
| `ddw apply` | 按当前时刻应用一次 |
| `ddw apply --desktop-only` | 只改桌面 |
| `ddw apply --lock-only` | 只改锁屏（`kscreenlockerrc`） |
| `ddw apply --login-only` | 只更新登录界面图（`/var/lib/ddw/login.jpg`） |
| `ddw info [路径] [--date YYYY-MM-DD]` | 主题信息、太阳时刻、24 小时时间线 |
| `ddw info --json` | 结构化输出（GUI 与脚本使用） |
| `ddw daemon` | 前台运行事件驱动守护进程 |
| `ddw reload` | 通知运行中的守护进程重载配置（SIGHUP） |
| `ddw pause` / `ddw resume` | 暂停 / 恢复自动切换（进程仍在运行） |
| `ddw locate [--save]` | 通过 IP 大致定位，写入经纬度 |
| `ddw service install [--enable]` | 安装 systemd 用户单元 |
| `ddw service uninstall` | 停用并移除单元 |
| `ddw service print-login-setup` | 打印登录界面的一次性 sudo 初始化脚本 |
| `ddw clear-cache` | 清空 `~/.cache/ddw/themes` 解压缓存 |
| `ddw gui` | 启动图形界面 |

输出示例：

```
$ ddw info
Theme:   Mojave_Desert (~/下载/Mojave_Desert.ddw)
Mode:    Solar | Lat: <latitude>, Lon: <longitude> | Date: 2026-12-01
Solar:   Dawn=06:47 Sunrise=07:17 GoldenEnd=07:59 Noon=12:04 GoldenStart=16:09 Sunset=16:51 Dusk=17:21
Current: [白天] Mojave_Desert_3.jpg -> next switch at 2026-12-01 10:02:03

24-hour Schedule:
   夜晚   11-30 17:21 ~ 12-01 00:04  (id= 9) Mojave_Desert_9.jpg
   日出   12-01 06:47 ~ 12-01 07:23  (id= 1) Mojave_Desert_1.jpg
=> 白天   12-01 07:59 ~ 12-01 10:02  (id= 3) Mojave_Desert_3.jpg
```

## 图形界面

左侧是主题库（带日夜对角分割缩略图），右侧是当前时段预览、太阳时刻条和
24 小时时间线。点时间线只预览，不会改桌面。

- **托盘**：图标带时段色环；右键可快速切主题、暂停自动切换、控制服务、退出
- **关窗不退出**：程序留在托盘；从托盘菜单「退出」才真正结束
- **暂停**：写入 `config.toml` 的 `paused = true`，守护进程停止自动切换，
  但 `ddw apply` 仍然可用
- 没有系统托盘的环境（部分 Wayland 组合）会自动退化为「关窗即退出」，状态栏有提示

界面卡顿的来源主要是主线程解码：单张 4K JPEG 全量解码约 200ms，16 格时间线
就是 3 秒。这里用 `QImageReader` 在解码阶段缩放（约 100ms/张），并把所有解码
放到工作线程（`QImage` 可跨线程，`QPixmap` 不行），实测主线程最大停顿 < 250ms。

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
- **登录界面**：需要一次性 sudo 初始化。Plasma Login Manager 要求配置指向固定的、
  plasmalogin 用户可读的路径：

```bash
ddw service print-login-setup > /tmp/ddw-login.sh
bash /tmp/ddw-login.sh          # 会提示 sudo
```

脚本会：创建 `/var/lib/ddw`（属主是你）、生成当前时段图片、时间戳备份
`/etc/plasmalogin.conf`、写入 `file:///var/lib/ddw/login.jpg`、回读校验、
恢复原属主，并安装三个系统单元：

- `ddw-login.service`：开机时在登录管理器之前跑一次，保证首次启动的登录屏就是当前时段
- `ddw-login-refresh.service`：`Type=oneshot`，以你的用户身份执行
  `ddw apply --login-only`（`HOME` 显式指向你的家目录）
- `ddw-login-refresh.timer`：每 15 分钟触发上面的 service，`Persistent=true` 保证
  开机/休眠后补跑

定时器是为「很久没人登录」的场景准备的：没有用户会话就没有守护进程，缺了它登录屏
会停在你注销前最后写入的那个时段。已装过旧版本的用户重跑一次初始化脚本即可补装
`ddw-login-refresh.{service,timer}`，重复执行是安全的（配置会重新做时间戳备份）。
**之后日常切换不需要 root。**

排查登录屏刷新问题时看 `systemctl status ddw-login-refresh.timer` 与
`journalctl -u ddw-login-refresh.service -n 20`；脚本最后会打印回滚命令（含
`chown nobody:nobody` 与 `/var/lib/ddw` 清理）。

## 守护进程

`ddw daemon` 用 `timerfd`（`CLOCK_REALTIME` + `TFD_TIMER_ABSTIME` +
`TFD_TIMER_CANCEL_ON_SET`）等待下一次切片，用 `signalfd` 处理 `SIGHUP`（重载）与
`SIGTERM`/`SIGINT`（退出）。pid 文件用 `flock` 保护：进程被 `kill -9` 时内核自动
释放锁，不会留下需要人工清理的僵尸文件，也不会误让第二个实例跑起来。

```bash
systemctl --user status ddw.service
journalctl --user -u ddw.service -n 50
```

### 启动顺序

两条排序规则都来自真实开机的教训：

- **单元里绝对不能加 `After=graphical-session.target`。** 本单元由
  `plasma-workspace.target` 拉起（`WantedBy`），而 KDE 里该 target 本身是
  `Before=graphical-session.target`。加上这一行就构成
  `ddw → plasma-workspace → graphical-session → ddw` 的排序环，systemd 会直接
  `Job ddw.service/start deleted to break ordering cycle`——表现为「登录后守护进程
  根本没起来，但 `is-enabled` 一直是 `enabled`」，看着像自启失效。正确写法只保留
  `After=plasma-plasmashell.service`；从写过旧模板的版本升级后，请再跑一次
  `ddw service install --enable`。
- **桌面壁纸可能在登录后一两秒才切换。** 守护进程通常比 plasmashell 加载完 QML 早
  几百毫秒，这个窗口里 `plasma-apply-wallpaperimage` 遍历到的是空 `desktops()` 数组，
  却仍然以 0 退出。所以只在启动路径上，守护进程会在应用后回读
  `plasma-org.kde.plasma.desktop-appletsrc`，确认 `Image=file://…` 真的指向目标图，
  否则重试（最多 5 次，间隔 1/2/4/8 s）。正常时段切换不做该检查，那时 plasmashell
  必定已就绪。

### 开机自启（设置 → 服务）

勾选「开机自启（守护进程）」等价于 `systemctl --user enable ddw.service`：只建立登录
自启的符号链接，不会立刻启动进程；取消勾选（`disable`）也不会停掉正在运行的守护进程
——启停请用同一页的「启动 / 停止」。

它与 `install.sh --autostart` 是两套机制：后者生成 `~/.config/autostart/ddw-gui.desktop`，
登录后打开图形界面窗口。按需选择，也可以同时使用。

状态栏、设置页与托盘共用同一套判定：pid 文件指向存活的 `ddw` **或** systemd 报告单元
active 即算「运行中」；systemd 不可达时三处统一显示「状态未知」，不再各说一套。

## 故障排查

| 现象 | 原因与处理 |
|---|---|
| `ddw apply` 报 `desktop wallpaper command exited with ...` | 没有运行中的 plasmashell，或不在图形会话里。`plasmashell --replace &` 后重试 |
| 改了主题但桌面没变 | 壁纸按 activity 生效；切换 activity 会看到旧图。属 Plasma 行为 |
| 登录后桌面还是上一时段的图 | 守护进程启动时 plasmashell 尚未就绪。启动路径会回读配置并重试，十几秒内自愈；若一直不变，先确认 `systemctl --user is-active ddw.service` |
| 勾了「开机自启」但登录后守护进程没运行 | 单元存在排序环，systemd 丢弃了启动任务。`journalctl --user -u ddw.service -b` 里能看到 `ordering cycle`；重跑 `ddw service install --enable` 重写单元，再 `systemctl --user daemon-reload` |
| 锁屏没变 | 检查 `~/.config/kscreenlockerrc` 里 `DynamicMode=0` 与 `Image=` 两项 |
| 登录界面还是旧图 | 未执行一次性初始化，或 `/var/lib/ddw` 不可写；`ddw info` 看 `login_sync_initialized`。若只是长时间无人登录后停在旧图，检查 `systemctl status ddw-login-refresh.timer`（见「锁屏与登录界面」） |
| GUI 起不来，提示缺 PyQt6 | 用 `/usr/bin/python3`，或 `DDW_PYTHON=/usr/bin/python3 ddw-gui` |
| 托盘图标不显示 | Wayland 需要 StatusNotifier 支持；此时关窗即退出，属预期行为 |
| 启动器 / 任务栏显示默认「文件」图标 | KDE 的 sycoca 或图标缓存陈旧。运行 `kbuildsycoca6 --noincremental`；仍不行就跑 `./verify/check-desktop-integration.sh` 精确定位是哪一环断了 |
| `ddw info` 第一次很慢 | 正在解压主题（Mojave 132MB），之后走缓存 |
| 缓存占空间 | `ddw clear-cache`；三套 Apple 主题解压后约 360MB |

## 界面语言

命令行、图形界面与桌面菜单项都支持中英文。启动时按 `DDW_LANG` → `LC_ALL` →
`LC_MESSAGES` → `LANG` 的顺序解析，都取不到就用英文；`zh_CN.UTF-8`、`zh`、
`zh-Hans` 都会归一到 `zh-CN`。

```bash
ddw info                    # 跟随系统语言
DDW_LANG=zh-CN ddw info     # 单条命令强制中文
DDW_LANG=en ddw-gui         # 图形界面强制英文
```

想长期生效，把 `DDW_LANG` 写进 shell 配置，或写进 `~/.config/environment.d/ddw.conf`
（systemd 用户会话会读取）：

```ini
DDW_LANG=zh-CN
```

几点说明：

- 设置里的「外观」页可同时配置主题（跟随系统 / 深色 / 浅色，立即生效）与界面语言。
- 语言在进程启动时读取一次，切换后需要重启 `ddw-gui` 才生效。
- 错误信息、`[ddw]` 守护进程日志、systemd 单元描述、生成的登录界面初始化脚本
  **保持英文**，这样日志仍可 grep、issue 也好对照。
- `--json` 输出与语言无关：`segment` 始终是 `sunrise|day|sunset|night`。
- `ddw --help` 与 clap 生成的用法说明目前仍是英文；运行时输出已本地化。
- 新增语言只需往 `locales/` 放一个 JSON 并在 `src/i18n.rs` 加一行；
  `./verify/check-i18n.sh` 会校验 key 对齐、占位符一致与未使用项。

## 开发与验证

```bash
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test                       # 34 个单测
/usr/bin/python3 -m compileall -q gui

./verify/isolated-cli-smoke.sh   # 隔离环境跑 CLI（真实系统零写入）
./verify/gui-offscreen-smoke.sh  # offscreen 跑 GUI 自检 + 单实例
./verify/check-desktop-integration.sh   # 图标/启动器集成（必须在真实图形会话里跑）
./verify/check-i18n.sh           # 词表校验：key 对齐、占位符、未使用项
./verify/check-theme-colors.sh   # 禁止 stylesheet 里硬编码颜色
./verify/check-service-status.py # 守护进程状态模型：状态栏/设置页/托盘结论一致
./verify/make-screenshot.py <主题> docs/screenshot.png --lang zh-CN
./verify/make-screenshot.py <主题> docs/screenshot-en.png --lang en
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

## 鸣谢

这个项目站在不少人的肩膀上：

- **[WinDynamicDesktop](https://github.com/t1m0thyj/WinDynamicDesktop)**（t1m0thyj，MPL-2.0）
  —— 整个想法的源头。`.ddw` 主题格式、四段式时段划分、按太阳位置调度，
  都是从它那里学来的。本项目是独立实现（Rust + Python），没有复制其源码；
  如果你要移植它的 C# 代码，请注意那些文件必须继续以 MPL-2.0 发布，
  详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **[SunCalc](https://github.com/mourner/suncalc)**（Volodymyr Agafonkin，BSD-2-Clause）
  —— `src/solar.rs` 的天文计算是它的移植。日出日落能精确到分钟，靠的是这份公式。
- **Apple** —— macOS Mojave 起的动态桌面是这类工具共同的灵感来源；
  README 截图里的主题素材版权属 Apple。
- **[Matt Vince](https://www.mattvince.com/product/zelda-windwaker-dynamic-wallpaper-mac-osx)**
  —— Zelda: Wind Waker 主题的原始美术；`.ddw` 打包 by
  [@switch64](https://github.com/switch64)。
- **KDE 社区** —— Plasma 6 的 `plasma-apply-wallpaperimage`、`kwriteconfig6`、
  Plasma Login Manager 让"改三处壁纸"这件事变得可行。
- **[Qt](https://www.qt.io/) / [PyQt6](https://riverbankcomputing.com/software/pyqt/)**、
  **Rust 生态**（`clap`、`serde`、`chrono`、`zip`、`toml`、`anyhow`、`libc`）
  —— 工具链本身。
- **[Gemini](https://gemini.google.com/)**（Google）—— 在架构讨论、代码审阅与
  问题排查中提供了大量帮助。
- **[WorkBuddy](https://www.workbuddy.cn/)** —— 本项目的开发搭档：从代码实现、
  测试用例到文档整理，全程参与协作。

> 部分代码与文档由 AI 编程助手辅助完成，所有改动均经人工审阅与测试验证。

## 许可证

本项目代码以 [MIT](LICENSE) 发布。

`src/solar.rs` 作为 SunCalc 的移植，按 BSD-2-Clause 保留其声明；
主题包与壁纸素材**不随本项目分发**，版权归各自作者。
完整说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 卸载

```bash
./install.sh --uninstall
```

只删用户级安装的文件。配置、缓存、主题库会保留并打印路径；
`/etc/plasmalogin.conf`、`/var/lib/ddw`、`/etc/systemd/system/ddw-login{,-refresh}.{service,timer}`
属于系统改动，脚本只打印回滚命令，不会自动执行。
卸载时如需一并移除登录屏相关内容，参考 `ddw service print-login-setup` 末尾打印的命令：
停用并删除 `/etc/systemd/system/ddw-login.service`、`ddw-login-refresh.service`、
`ddw-login-refresh.timer`，恢复 `/etc/plasmalogin.conf` 的时间戳备份，并清理
`/var/lib/ddw`。

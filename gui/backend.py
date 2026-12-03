"""Backend helpers bridging ddw-gui with the Rust `ddw` CLI, TOML config, and systemd."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
import tomllib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import i18n
from .i18n import tr

from PyQt6.QtCore import QObject, QThread, pyqtSignal

DEFAULT_LAT = 39.9042
DEFAULT_LON = 116.4074
DEFAULT_SUNRISE = "06:30"
DEFAULT_SUNSET = "18:30"
DEFAULT_TRANSITION_MINUTES = 60
DEFAULT_LOGIN_WALLPAPER_PATH = "/var/lib/ddw/login.jpg"
SERVICE_NAME = "ddw.service"

# 守护进程状态的唯一判定结果（状态栏 / 设置页 / 托盘共用，避免三处各说一套）
DAEMON_RUNNING = "running"
DAEMON_STOPPED = "stopped"
DAEMON_NOT_INSTALLED = "not_installed"
DAEMON_UNKNOWN = "unknown"

# systemd 会输出的词；只接受白名单，其余（含 stderr 原文）一律视为 unknown。
_RUNNING_STATES = frozenset({"active", "activating", "reloading"})
_ACTIVE_STATES = frozenset(
    {"active", "activating", "reloading", "inactive", "deactivating", "failed"}
)
_ENABLED_STATES = frozenset(
    {"enabled", "enabled-runtime", "static", "disabled", "masked"}
)
_BUS_ERROR_HINTS = (
    "failed to connect to user scope bus",
    "failed to connect to bus",
    "no medium found",
)

SERVICE_STATE_KEYS: dict[str, str] = {
    "active": "gui.svcstate.active",
    "activating": "gui.svcstate.activating",
    "reloading": "gui.svcstate.reloading",
    "inactive": "gui.svcstate.inactive",
    "deactivating": "gui.svcstate.deactivating",
    "failed": "gui.svcstate.failed",
    "enabled": "gui.svcstate.enabled",
    "enabled-runtime": "gui.svcstate.enabled_runtime",
    "static": "gui.svcstate.static",
    "disabled": "gui.svcstate.disabled",
    "masked": "gui.svcstate.masked",
    "not-installed": "gui.svcstate.not_installed",
    "unknown": "gui.svcstate.unknown",
}

# 只存词表 key，显示时再 tr()：模块导入早于语言初始化，不能在这里固化译文。
CITY_PRESETS: list[tuple[str, float, float]] = [
    ("gui.city.beijing", 39.9042, 116.4074),
    ("gui.city.shanghai", 31.2304, 121.4737),
    ("gui.city.guangzhou", 23.1291, 113.2644),
    ("gui.city.shenzhen", 22.5431, 114.0579),
    ("gui.city.chengdu", 30.5728, 104.0668),
    ("gui.city.hangzhou", 30.2741, 120.1551),
    ("gui.city.wuhan", 30.5928, 114.3055),
    ("gui.city.xian", 34.3416, 108.9398),
    ("gui.city.nanjing", 32.0603, 118.7969),
    ("gui.city.chongqing", 29.5630, 106.5516),
    ("gui.city.taipei", 25.0330, 121.5654),
    ("gui.city.hong_kong", 22.3193, 114.1694),
    ("gui.city.tokyo", 35.6762, 139.6503),
    ("gui.city.singapore", 1.3521, 103.8198),
    ("gui.city.london", 51.5074, -0.1278),
    ("gui.city.new_york", 40.7128, -74.0060),
    ("gui.city.san_francisco", 37.7749, -122.4194),
]

FILL_MODE_OPTIONS: list[tuple[str, str]] = [
    ("", "gui.fill.default"),
    ("preserveAspectCrop", "gui.fill.preserve_aspect_crop"),
    ("preserveAspectFit", "gui.fill.preserve_aspect_fit"),
    ("stretch", "gui.fill.stretch"),
    ("pad", "gui.fill.pad"),
    ("tile", "gui.fill.tile"),
    ("tileVertically", "gui.fill.tile_vertically"),
    ("tileHorizontally", "gui.fill.tile_horizontally"),
]


@dataclass
class DdwConfig:
    theme_path: str | None = None
    mode: str = "solar"
    paused: bool = False
    latitude: float = DEFAULT_LAT
    longitude: float = DEFAULT_LON
    sunrise: str = DEFAULT_SUNRISE
    sunset: str = DEFAULT_SUNSET
    transition_minutes: int = DEFAULT_TRANSITION_MINUTES
    fill_mode: str | None = None
    command: list[str] | None = None
    sync_lock_screen: bool = True
    sync_login_screen: bool = True
    login_wallpaper_path: str = DEFAULT_LOGIN_WALLPAPER_PATH
    language: str = ""
    theme: str = ""


@dataclass
class ThemeEntry:
    name: str
    path: Path
    in_library: bool
    is_active: bool = False
    credits: str | None = None
    four_segments: bool = False
    day_highlight_path: Path | None = None
    night_highlight_path: Path | None = None
    info_payload: dict[str, Any] | None = None
    error: str | None = None
    display_name: str | None = None

    @property
    def label(self) -> str:
        """界面展示名：优先主题自带的 displayName，其次文件名。"""
        return self.display_name or self.name


@dataclass
class ServiceStatus:
    installed: bool
    active_state: str
    enabled_state: str
    daemon_pid: int | None
    pid_running: bool
    unit_path: Path
    pid_is_ddw: bool = False

    @property
    def running(self) -> bool:
        """systemd 说 active 也算运行中：pid 文件可能因会话不同而读不到。"""
        return self.pid_is_ddw or self.active_state in _RUNNING_STATES

    @property
    def daemon_state(self) -> str:
        if self.running:
            return DAEMON_RUNNING
        if not self.installed:
            return DAEMON_NOT_INSTALLED
        if self.active_state == "unknown":
            return DAEMON_UNKNOWN
        return DAEMON_STOPPED

    @property
    def autostart_enabled(self) -> bool:
        return self.enabled_state == "enabled"

    @property
    def autostart_can_toggle(self) -> bool:
        return self.installed and self.enabled_state not in (
            "static",
            "masked",
            "not-installed",
            "unknown",
        )


def localize_service_state(state: str) -> str:
    """把 systemd 的英文状态词换成当前语言；未知词原样返回。"""
    key = SERVICE_STATE_KEYS.get(state)
    return tr(key) if key else state


def format_daemon_state(status: ServiceStatus, surface: str = "bar") -> str:
    """三处共用的守护进程文案。surface 只影响详略，结论永远一致。"""
    state = status.daemon_state
    settings = surface == "settings"
    if state == DAEMON_RUNNING:
        if status.pid_is_ddw and status.daemon_pid:
            key = (
                "gui.settings.running_with_pid"
                if settings
                else "gui.status.daemon_running"
            )
            return tr(key, pid=status.daemon_pid)
        key = (
            "gui.settings.running_nopid" if settings else "gui.status.daemon_running_nopid"
        )
        return tr(key)
    if state == DAEMON_STOPPED:
        return tr("gui.settings.not_running" if settings else "gui.status.daemon_stopped")
    if state == DAEMON_NOT_INSTALLED:
        return tr(
            "gui.settings.not_installed" if settings else "gui.status.daemon_not_installed"
        )
    return tr(
        "gui.settings.running_unknown" if settings else "gui.status.daemon_unknown"
    )


def config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "ddw"
    return Path.home() / ".config" / "ddw"


def config_path() -> Path:
    return config_dir() / "config.toml"


def cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "ddw" / "themes"
    return Path.home() / ".cache" / "ddw" / "themes"


def themes_library_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "ddw" / "themes"
    return Path.home() / ".local" / "share" / "ddw" / "themes"


def pid_path() -> Path:
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "ddw.pid"
    return Path("/tmp") / f"ddw-{os.geteuid()}.pid"


def user_unit_path() -> Path:
    # 与 src/service.rs 对齐：systemd --user 读的是 $XDG_CONFIG_HOME/systemd/user。
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "systemd" / "user" / SERVICE_NAME


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def format_bytes(num_bytes: int) -> str:
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"


def is_login_sync_initialized(login_wallpaper_path: str = DEFAULT_LOGIN_WALLPAPER_PATH) -> bool:
    target = Path(login_wallpaper_path).expanduser()
    parent = target.parent
    if not parent.is_dir():
        return False
    return os.access(parent, os.W_OK | os.X_OK)


def _zip_json_depth_ok(path: Path) -> bool:
    """归档里是否存在可作为主题元数据的 *.json（只读中央目录，不解压）。

    与 Rust 侧规则保持一致：根层，或单层包裹目录里的 *.json 都算候选。
    这里只做"看起来像主题"的初筛，真正的语义校验交给 `ddw info` 当唯一裁判，
    避免两套规则漂移成"CLI 能加载、GUI 说非法"。
    """
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                stripped = name.rstrip("/")
                if not stripped or not stripped.lower().endswith(".json"):
                    continue
                if stripped.count("/") <= 1:
                    return True
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return False
    return False


def is_valid_theme_source(path: Path) -> bool:
    if path.is_file():
        return path.suffix.lower() == ".ddw" and _zip_json_depth_ok(path)
    return _is_theme_dir(path)


def find_ddw_binary() -> Path | None:
    env_bin = os.environ.get("DDW_BIN")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return p

    which = shutil.which("ddw")
    if which:
        return Path(which)

    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        Path.home() / ".local" / "bin" / "ddw",
        repo_root / "target" / "release" / "ddw",
        repo_root / "target" / "debug" / "ddw",
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def load_config(path: Path | None = None) -> DdwConfig:
    target = path or config_path()
    if not target.is_file():
        return DdwConfig()

    try:
        with target.open("rb") as fh:
            raw = tomllib.load(fh)
    except (OSError, ValueError, TypeError):
        return DdwConfig()

    location = raw.get("location") or {}
    schedule = raw.get("schedule") or {}
    wallpaper = raw.get("wallpaper") or {}

    mode = str(raw.get("mode", "solar")).lower()
    if mode not in ("solar", "schedule"):
        mode = "solar"

    language = str(raw.get("language", "") or "").strip()
    if language not in ("", "en", "zh-CN"):
        language = ""
    theme = str(raw.get("theme", "") or "").strip()
    if theme not in ("", "dark", "light"):
        theme = ""

    fill_mode = wallpaper.get("fill_mode")
    if isinstance(fill_mode, str) and not fill_mode.strip():
        fill_mode = None

    command = wallpaper.get("command")
    if isinstance(command, list):
        command = [str(item) for item in command]
    else:
        command = None

    return DdwConfig(
        theme_path=raw.get("theme_path"),
        mode=mode,
        paused=bool(raw.get("paused", False)),
        latitude=float(location.get("latitude", DEFAULT_LAT)),
        longitude=float(location.get("longitude", DEFAULT_LON)),
        sunrise=str(schedule.get("sunrise", DEFAULT_SUNRISE)),
        sunset=str(schedule.get("sunset", DEFAULT_SUNSET)),
        transition_minutes=int(schedule.get("transition_minutes", DEFAULT_TRANSITION_MINUTES)),
        fill_mode=fill_mode,
        command=command,
        sync_lock_screen=bool(wallpaper.get("sync_lock_screen", True)),
        sync_login_screen=bool(wallpaper.get("sync_login_screen", True)),
        login_wallpaper_path=str(
            wallpaper.get("login_wallpaper_path", DEFAULT_LOGIN_WALLPAPER_PATH)
        ),
        language=language,
        theme=theme,
    )


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"


def serialize_config(cfg: DdwConfig) -> str:
    lines: list[str] = []
    if cfg.theme_path:
        lines.append(f"theme_path = {_toml_str(cfg.theme_path)}")
    lines.append(f"mode = {_toml_str(cfg.mode)}")
    if cfg.paused:
        lines.append("paused = true")
    if cfg.language:
        lines.append(f"language = {_toml_str(cfg.language)}")
    if cfg.theme:
        lines.append(f"theme = {_toml_str(cfg.theme)}")
    lines.append("")

    lines.append("[location]")
    lines.append(f"latitude = {cfg.latitude:.6f}")
    lines.append(f"longitude = {cfg.longitude:.6f}")
    lines.append("")

    lines.append("[schedule]")
    lines.append(f"sunrise = {_toml_str(cfg.sunrise)}")
    lines.append(f"sunset = {_toml_str(cfg.sunset)}")
    lines.append(f"transition_minutes = {int(cfg.transition_minutes)}")
    lines.append("")

    lines.append("[wallpaper]")
    if cfg.fill_mode:
        lines.append(f"fill_mode = {_toml_str(cfg.fill_mode)}")
    if cfg.command:
        arr = ", ".join(_toml_str(part) for part in cfg.command)
        lines.append(f"command = [{arr}]")
    lines.append(f"sync_lock_screen = {_toml_bool(cfg.sync_lock_screen)}")
    lines.append(f"sync_login_screen = {_toml_bool(cfg.sync_login_screen)}")
    lines.append(f"login_wallpaper_path = {_toml_str(cfg.login_wallpaper_path)}")
    lines.append("")

    return "\n".join(lines)


def save_config(cfg: DdwConfig, path: Path | None = None) -> Path:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # GUI 是全量重写配置，会丢掉用户手写的注释；首次覆盖前留一份原样备份。
    backup = target.with_suffix(target.suffix + ".ddw-bak")
    if target.is_file() and not backup.exists():
        with contextlib.suppress(OSError):
            shutil.copy2(target, backup)
    content = serialize_config(cfg)
    tmp = target.with_suffix(".toml.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)
    return target


def set_paused(enabled: bool) -> Path:
    cfg = load_config()
    cfg.paused = enabled
    return save_config(cfg)


def _is_theme_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        entries = list(path.iterdir())
    except OSError:
        return False

    if _has_json_metadata(entries):
        return True
    # 与 Rust 侧一致：允许"外层目录里套一层主题目录"的结构。
    subdirs = [e for e in entries if e.is_dir() and not e.name.startswith(".")]
    if len(subdirs) == 1:
        try:
            return _has_json_metadata(list(subdirs[0].iterdir()))
        except OSError:
            return False
    return False


def _has_json_metadata(entries: list[Path]) -> bool:
    for entry in entries:
        try:
            if (
                entry.is_file()
                and entry.suffix.lower() == ".json"
                and entry.stat().st_size < 256 * 1024
            ):
                return True
        except OSError:
            continue
    return False


def discover_themes(active_theme_path: str | None = None) -> list[ThemeEntry]:
    lib_dir = themes_library_dir()
    entries: list[ThemeEntry] = []
    seen: set[Path] = set()

    active_resolved: Path | None = None
    if active_theme_path:
        try:
            active_resolved = Path(active_theme_path).expanduser().resolve()
        except OSError:
            active_resolved = Path(active_theme_path).expanduser()

    if lib_dir.is_dir():
        for item in sorted(lib_dir.iterdir(), key=lambda p: p.name.lower()):
            if item.name.startswith("."):
                continue
            if item.is_file() and item.suffix.lower() == ".ddw":
                resolved = item.resolve()
                seen.add(resolved)
                entries.append(
                    ThemeEntry(
                        name=item.stem,
                        path=resolved,
                        in_library=True,
                        is_active=(active_resolved == resolved),
                    )
                )
            elif _is_theme_dir(item):
                resolved = item.resolve()
                seen.add(resolved)
                entries.append(
                    ThemeEntry(
                        name=item.name,
                        path=resolved,
                        in_library=True,
                        is_active=(active_resolved == resolved),
                    )
                )

    if active_resolved and active_resolved.exists() and active_resolved not in seen:
        entries.insert(
            0,
            ThemeEntry(
                name=active_resolved.stem if active_resolved.is_file() else active_resolved.name,
                path=active_resolved,
                in_library=False,
                is_active=True,
            ),
        )

    return entries


def import_theme_to_library(source: Path, copy_to_library: bool = True) -> Path:
    src = Path(source).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(tr("gui.error.theme_missing", path=src))

    if not copy_to_library:
        return src

    lib_dir = themes_library_dir()
    lib_dir.mkdir(parents=True, exist_ok=True)
    dest = lib_dir / src.name

    if dest.exists() and _same_inode(src, dest):
        return dest.resolve()
    if _is_within(dest, src) or _is_within(lib_dir, src):
        raise ValueError(tr("gui.error.library_nested"))

    # 目标已存在时先整体挪走再复制：复制失败可以原样还原，
    # 而不是像以前那样直接 rmtree 把用户库里的主题删掉。
    staged: Path | None = None
    if dest.exists():
        staged = lib_dir / f".{dest.name}.old-{int(time.time() * 1000)}"
        dest.rename(staged)

    try:
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
    except Exception:
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    dest.unlink()
        if staged is not None:
            staged.rename(dest)
        raise

    if staged is not None:
        if staged.is_dir():
            shutil.rmtree(staged, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                staged.unlink()

    return dest.resolve()


def _same_inode(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_ino == b.stat().st_ino and a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except (ValueError, OSError):
        return False
    return True


def remove_library_theme(target: Path) -> None:
    lib_dir = themes_library_dir().resolve()
    resolved = target.expanduser().resolve()
    if lib_dir not in resolved.parents:
        raise PermissionError(tr("gui.error.remove_outside_library"))
    if resolved.is_dir():
        shutil.rmtree(resolved)
    elif resolved.is_file():
        resolved.unlink()


class DdwCliError(RuntimeError):
    """Raised when invoking the `ddw` CLI fails."""


class DdwCli:
    """Thin subprocess wrapper around the Rust `ddw` CLI."""

    def __init__(self, binary: Path | None = None) -> None:
        self.binary = binary or find_ddw_binary()

    def ensure_binary(self) -> Path:
        if self.binary is None or not self.binary.is_file():
            self.binary = find_ddw_binary()
        if self.binary is None:
            raise DdwCliError(tr("gui.error.ddw_missing"))
        return self.binary

    def run(self, args: list[str], timeout: int = 30) -> str:
        binary = self.ensure_binary()
        # 把界面语言传给 CLI，这样它的人类可读输出与界面保持一致；
        # `--json` 路径不受影响（字段都是语言中立的枚举）。
        env = {**os.environ, "DDW_LANG": i18n.locale()}
        try:
            proc = subprocess.run(
                [str(binary), *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise DdwCliError(
                tr("gui.error.cli_timeout", args=" ".join(args), timeout=timeout)
            ) from exc
        except OSError as exc:
            raise DdwCliError(tr("gui.error.cli_spawn", binary=binary, error=exc)) from exc

        if proc.returncode != 0:
            msg = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise DdwCliError(msg)
        return proc.stdout

    def info(self, theme_path: Path | None = None, date: str | None = None) -> dict[str, Any]:
        args = ["info", "--json"]
        if theme_path is not None:
            args.append(str(theme_path))
        if date:
            args.extend(["--date", date])
        # 首次访问一个未解压的主题要解包上百 MB，给足余量。
        raw = self.run(args, timeout=120)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DdwCliError(tr("gui.error.json_info", error=exc)) from exc

    def set_theme(self, theme_path: Path, no_apply: bool = False) -> str:
        args = ["set", str(theme_path)]
        if no_apply:
            args.append("--no-apply")
        # 解压 132MB + 桌面应用失败时最多重试 15s。
        return self.run(args, timeout=120)

    def apply(
        self,
        desktop_only: bool = False,
        lock_only: bool = False,
        login_only: bool = False,
    ) -> str:
        args = ["apply"]
        if desktop_only:
            args.append("--desktop-only")
        elif lock_only:
            args.append("--lock-only")
        elif login_only:
            args.append("--login-only")
        return self.run(args, timeout=90)

    def reload_daemon(self) -> str:
        return self.run(["reload"], timeout=10)

    def locate(self, save: bool = False) -> dict[str, Any]:
        args = ["locate", "--json"]
        if save:
            args.append("--save")
        raw = self.run(args, timeout=15)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DdwCliError(tr("gui.error.json_locate", error=exc)) from exc

    def clear_cache(self) -> str:
        return self.run(["clear-cache"], timeout=15)

    def service_install(self, enable: bool = True) -> str:
        args = ["service", "install"]
        if enable:
            args.append("--enable")
        return self.run(args, timeout=20)

    def service_uninstall(self) -> str:
        return self.run(["service", "uninstall"], timeout=20)

    def print_login_setup(self) -> str:
        return self.run(["service", "print-login-setup"], timeout=10)

    def pause(self) -> str:
        return self.run(["pause"], timeout=15)

    def resume(self) -> str:
        return self.run(["resume"], timeout=15)


def theme_display_name(payload: dict[str, Any] | None, fallback: str) -> str:
    if not payload:
        return fallback
    label = payload.get("display_name") or payload.get("theme_name")
    return str(label) if label else fallback


def reveal_in_file_manager(path: Path) -> None:
    """在文件管理器里定位该主题（对目录无效时退回打开父目录）。"""
    target = Path(path).expanduser()
    folder = target if target.is_dir() else target.parent
    subprocess.Popen(
        ["xdg-open", str(folder)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def is_ddw_process(pid: int) -> bool:
    """确认某个 pid 真的是 ddw，避免 pid 被复用时误判成"守护进程在运行"。"""
    if pid <= 0:
        return False
    with contextlib.suppress(OSError):
        if Path(f"/proc/{pid}/exe").resolve().name == "ddw":
            return True
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip() == "ddw"
    except OSError:
        return False


def query_service_status() -> ServiceStatus:
    unit = user_unit_path()
    active_state = _query_active_state()
    enabled_state = _query_enabled_state(unit)
    installed = (
        unit.is_file()
        or enabled_state not in ("not-installed", "unknown")
        or active_state in _RUNNING_STATES
    )

    daemon_pid: int | None = None
    pid_running = False
    pid_is_ddw = False
    pfile = pid_path()
    if pfile.is_file():
        try:
            pid = int(pfile.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            pid = 0
        if pid > 0:
            daemon_pid = pid
            try:
                os.kill(pid, 0)
                pid_running = True
            except OSError:
                pid_running = False
            # pid 存活不代表就是 ddw —— 崩溃后 pid 可能已被系统复用。
            pid_is_ddw = pid_running and is_ddw_process(pid)

    return ServiceStatus(
        installed=installed,
        active_state=active_state,
        enabled_state=enabled_state,
        daemon_pid=daemon_pid,
        pid_running=pid_running,
        unit_path=unit,
        pid_is_ddw=pid_is_ddw,
    )


def _run_systemctl_query(args: list[str]) -> str:
    """只取 stdout 首行；失败返回空串。stderr 绝不能当成状态显示。"""
    try:
        proc = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = proc.stdout.strip()
    return out.splitlines()[0].strip() if out else ""


def _query_active_state() -> str:
    state = _run_systemctl_query(["is-active", SERVICE_NAME])
    return state if state in _ACTIVE_STATES else "unknown"


def _query_enabled_state(unit: Path) -> str:
    state = _run_systemctl_query(["is-enabled", SERVICE_NAME])
    if state in _ENABLED_STATES:
        return state
    # systemd 用户实例不可用时（无 DBus / 非图形会话）退回符号链接判断。
    if _has_wants_symlink(unit.parent):
        return "enabled"
    if not unit.is_file():
        return "not-installed"
    return "unknown"


def _has_wants_symlink(unit_dir: Path) -> bool:
    for wants in unit_dir.glob("*.wants"):
        link = wants / SERVICE_NAME
        if link.is_symlink() or link.exists():
            return True
    return False


def _friendly_systemctl_error(action: str, stderr: str) -> str:
    detail = (stderr.strip().splitlines() or [""])[0].strip()
    if any(hint in detail.lower() for hint in _BUS_ERROR_HINTS):
        return tr("gui.error.systemd_no_bus")
    return tr(
        "gui.error.systemctl",
        action=action,
        error=detail or localize_service_state("unknown"),
    )


def systemd_available() -> bool:
    return shutil.which("systemctl") is not None


def set_service_enabled(enabled: bool) -> str:
    """登录自启：只 enable/disable 单元，不启动进程，也不停止正在运行的守护进程。"""
    action = "enable" if enabled else "disable"
    if shutil.which("systemctl") is None:
        raise DdwCliError(tr("gui.error.systemd_no_bus"))
    try:
        proc = subprocess.run(
            ["systemctl", "--user", action, SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DdwCliError(tr("gui.error.systemctl_timeout", action=action)) from exc
    except OSError as exc:
        raise DdwCliError(tr("gui.error.systemctl", action=action, error=exc)) from exc
    if proc.returncode != 0:
        raise DdwCliError(
            _friendly_systemctl_error(action, proc.stderr.strip() or proc.stdout.strip())
        )
    return tr("gui.settings.autostart.on" if enabled else "gui.settings.autostart.off")


def control_user_service(action: str) -> str:
    if action not in ("start", "stop", "restart"):
        raise ValueError(f"Unsupported systemctl action: {action}")
    try:
        proc = subprocess.run(
            ["systemctl", "--user", action, SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DdwCliError(tr("gui.error.systemctl_timeout", action=action)) from exc
    except OSError as exc:
        raise DdwCliError(tr("gui.error.systemctl", action=action, error=exc)) from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise DdwCliError(_friendly_systemctl_error(action, detail))
    return proc.stdout.strip() or tr("gui.status.systemctl_done", action=action, unit=SERVICE_NAME)


def fetch_service_logs(lines: int = 50) -> str:
    try:
        proc = subprocess.run(
            ["journalctl", "--user", "-u", SERVICE_NAME, "-n", str(lines), "--no-pager"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        out = proc.stdout.strip()
        if out:
            return out
        err = proc.stderr.strip()
        return err or tr("gui.log.empty")
    except subprocess.TimeoutExpired:
        return tr("gui.error.systemctl_timeout", action="journalctl")
    except OSError as exc:
        return tr("gui.log.journalctl_failed", error=exc)


class WorkerTask(QThread):
    """Background QThread running a callable and emitting result or error."""

    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Any], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        else:
            self.finished_ok.emit(result)

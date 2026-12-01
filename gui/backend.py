"""Backend helpers bridging ddw-gui with the Rust `ddw` CLI, TOML config, and systemd."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QObject, QThread, pyqtSignal

DEFAULT_LAT = 39.9042
DEFAULT_LON = 116.4074
DEFAULT_SUNRISE = "06:30"
DEFAULT_SUNSET = "18:30"
DEFAULT_TRANSITION_MINUTES = 60
DEFAULT_LOGIN_WALLPAPER_PATH = "/var/lib/ddw/login.jpg"
SERVICE_NAME = "ddw.service"

CITY_PRESETS: list[tuple[str, float, float]] = [
    ("北京 (Beijing)", 39.9042, 116.4074),
    ("上海 (Shanghai)", 31.2304, 121.4737),
    ("广州 (Guangzhou)", 23.1291, 113.2644),
    ("深圳 (Shenzhen)", 22.5431, 114.0579),
    ("成都 (Chengdu)", 30.5728, 104.0668),
    ("杭州 (Hangzhou)", 30.2741, 120.1551),
    ("武汉 (Wuhan)", 30.5928, 114.3055),
    ("西安 (Xi'an)", 34.3416, 108.9398),
    ("南京 (Nanjing)", 32.0603, 118.7969),
    ("重庆 (Chongqing)", 29.5630, 106.5516),
    ("台北 (Taipei)", 25.0330, 121.5654),
    ("香港 (Hong Kong)", 22.3193, 114.1694),
    ("东京 (Tokyo)", 35.6762, 139.6503),
    ("新加坡 (Singapore)", 1.3521, 103.8198),
    ("伦敦 (London)", 51.5074, -0.1278),
    ("纽约 (New York)", 40.7128, -74.0060),
    ("旧金山 (San Francisco)", 37.7749, -122.4194),
]

FILL_MODE_OPTIONS: list[tuple[str, str]] = [
    ("", "默认（跟随 Plasma 设置）"),
    ("preserveAspectCrop", "缩放并裁剪 (preserveAspectCrop)"),
    ("preserveAspectFit", "保持比例适应 (preserveAspectFit)"),
    ("stretch", "拉伸填充 (stretch)"),
    ("pad", "居中 (pad)"),
    ("tile", "平铺 (tile)"),
    ("tileVertically", "垂直平铺 (tileVertically)"),
    ("tileHorizontally", "水平平铺 (tileHorizontally)"),
]


@dataclass
class DdwConfig:
    theme_path: str | None = None
    mode: str = "solar"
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


@dataclass
class ServiceStatus:
    installed: bool
    active_state: str
    enabled_state: str
    daemon_pid: int | None
    pid_running: bool
    unit_path: Path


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
    return Path.home() / ".config" / "systemd" / "user" / SERVICE_NAME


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


def is_valid_theme_source(path: Path) -> bool:
    if path.is_file() and path.suffix.lower() == ".ddw":
        return True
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

    with target.open("rb") as fh:
        raw = tomllib.load(fh)

    location = raw.get("location") or {}
    schedule = raw.get("schedule") or {}
    wallpaper = raw.get("wallpaper") or {}

    mode = str(raw.get("mode", "solar")).lower()
    if mode not in ("solar", "schedule"):
        mode = "solar"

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
    content = serialize_config(cfg)
    tmp = target.with_suffix(".toml.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)
    return target


def _is_theme_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    if (path / "theme.json").is_file():
        return True
    try:
        return any(
            child.is_file() and child.name.lower() == "theme.json"
            for child in path.iterdir()
        )
    except OSError:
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
    src = source.expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"主题路径不存在: {src}")

    if not copy_to_library:
        return src

    lib_dir = themes_library_dir()
    lib_dir.mkdir(parents=True, exist_ok=True)
    dest = lib_dir / src.name
    if src == dest.resolve() if dest.exists() else False:
        return dest.resolve()

    if src.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
    else:
        shutil.copy2(src, dest)
    return dest.resolve()


def remove_library_theme(target: Path) -> None:
    lib_dir = themes_library_dir().resolve()
    resolved = target.expanduser().resolve()
    if lib_dir not in resolved.parents:
        raise PermissionError("仅允许删除主题库目录中的主题文件")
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
            raise DdwCliError(
                "未找到 `ddw` 可执行文件。请先执行 `cargo build --release` "
                "或将 `ddw` 安装到 ~/.local/bin/ddw。"
            )
        return self.binary

    def run(self, args: list[str], timeout: int = 30) -> str:
        binary = self.ensure_binary()
        try:
            proc = subprocess.run(
                [str(binary), *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DdwCliError(f"执行 `ddw {' '.join(args)}` 超时（{timeout}s）") from exc
        except OSError as exc:
            raise DdwCliError(f"无法启动 `{binary}`: {exc}") from exc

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
        raw = self.run(args, timeout=30)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DdwCliError(f"解析 `ddw info --json` 输出失败: {exc}") from exc

    def set_theme(self, theme_path: Path, no_apply: bool = False) -> str:
        args = ["set", str(theme_path)]
        if no_apply:
            args.append("--no-apply")
        return self.run(args, timeout=30)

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
        return self.run(args, timeout=30)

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
            raise DdwCliError(f"解析 `ddw locate --json` 输出失败: {exc}") from exc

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


def query_service_status() -> ServiceStatus:
    unit = user_unit_path()
    installed = unit.is_file()

    active_state = _run_systemctl_state(["is-active", SERVICE_NAME], default="unknown")
    enabled_state = _run_systemctl_state(["is-enabled", SERVICE_NAME], default="disabled")

    daemon_pid: int | None = None
    pid_running = False
    pfile = pid_path()
    if pfile.is_file():
        try:
            pid = int(pfile.read_text(encoding="utf-8").strip())
            if pid > 0:
                daemon_pid = pid
                os.kill(pid, 0)
                pid_running = True
        except (ValueError, OSError):
            pid_running = False

    return ServiceStatus(
        installed=installed,
        active_state=active_state,
        enabled_state=enabled_state,
        daemon_pid=daemon_pid,
        pid_running=pid_running,
        unit_path=unit,
    )


def _run_systemctl_state(args: list[str], default: str) -> str:
    try:
        proc = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = proc.stdout.strip() or proc.stderr.strip()
        return out.splitlines()[0] if out else default
    except OSError:
        return default


def control_user_service(action: str) -> str:
    if action not in ("start", "stop", "restart"):
        raise ValueError(f"Unsupported systemctl action: {action}")
    proc = subprocess.run(
        ["systemctl", "--user", action, SERVICE_NAME],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise DdwCliError(f"systemctl --user {action} 失败: {msg}")
    return proc.stdout.strip() or f"已执行 systemctl --user {action} {SERVICE_NAME}"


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
        return err or "暂无 ddw.service 日志记录。"
    except OSError as exc:
        return f"无法调用 journalctl: {exc}"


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

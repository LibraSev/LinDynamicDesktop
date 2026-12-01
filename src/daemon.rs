use crate::config::{self, Config};
use crate::scheduler;
use crate::setter::{self, ApplyTargets};
use crate::theme::{self, LoadedTheme};
use anyhow::{Context, Result, bail};
use chrono::{DateTime, Local};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Seek, SeekFrom, Write};
use std::mem;
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::io::{AsRawFd, RawFd};
use std::path::PathBuf;

/// 对 pid 文件取非阻塞独占锁，成功代表当前没有 daemon 持有它。
fn try_lock_exclusive(file: &File) -> io::Result<()> {
    let rc = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
    if rc == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

fn unlock(file: &File) {
    unsafe {
        libc::flock(file.as_raw_fd(), libc::LOCK_UN);
    }
}

struct PidFileGuard {
    path: PathBuf,
    file: File,
}

impl PidFileGuard {
    fn acquire() -> Result<Self> {
        let path = config::pid_path()?;
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let mut file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(&path)
            .with_context(|| format!("failed to open pid file {}", path.display()))?;

        // 用 flock 而不是"文件存在即认为在运行"：进程被 kill -9 时内核会自动释放锁，
        // 不会留下需要人工清理的僵尸 pid 文件；同时天然阻止第二个 daemon 启动。
        if try_lock_exclusive(&file).is_err() {
            bail!(
                "another ddw daemon is already running (holds {}); refusing to start a second instance",
                path.display()
            );
        }

        file.set_len(0)?;
        file.seek(SeekFrom::Start(0))?;
        writeln!(file, "{}", std::process::id())?;
        file.sync_all()?;

        Ok(Self { path, file })
    }
}

impl Drop for PidFileGuard {
    fn drop(&mut self) {
        // 仅当文件内容仍是自己的 pid 才删除，避免误删后继实例写下的 pid 文件。
        let still_mine = fs::read_to_string(&self.path)
            .ok()
            .and_then(|s| s.trim().parse::<u32>().ok())
            .is_some_and(|pid| pid == std::process::id());
        if still_mine {
            let _ = fs::remove_file(&self.path);
        }
        unlock(&self.file);
    }
}

struct OwnedFd(RawFd);

impl Drop for OwnedFd {
    fn drop(&mut self) {
        if self.0 >= 0 {
            unsafe {
                libc::close(self.0);
            }
        }
    }
}

/// 进程是否确实是 ddw 本体，用于避免 pid 被复用时信号打到无关进程上。
fn process_looks_like_ddw(pid: libc::pid_t) -> bool {
    if let Ok(exe) = fs::read_link(format!("/proc/{pid}/exe"))
        && let Some(name) = exe.file_name().and_then(|n| n.to_str())
        && name == "ddw"
    {
        return true;
    }
    fs::read_to_string(format!("/proc/{pid}/comm"))
        .map(|comm| comm.trim() == "ddw")
        .unwrap_or(false)
}

/// Sends SIGHUP to a running `ddw daemon` instance if one exists.
pub fn notify_reload() -> bool {
    let Ok(path) = config::pid_path() else {
        return false;
    };
    let Ok(file) = File::open(&path) else {
        return false;
    };

    // 能立刻拿到锁，说明没有 daemon 持有它 —— 这是崩溃残留，清掉且不发信号。
    if try_lock_exclusive(&file).is_ok() {
        unlock(&file);
        let _ = fs::remove_file(&path);
        return false;
    }

    let Ok(raw) = fs::read_to_string(&path) else {
        return false;
    };
    let Ok(pid) = raw.trim().parse::<libc::pid_t>() else {
        return false;
    };
    if pid <= 0 || pid as u32 == std::process::id() {
        return false;
    }
    // pid 可能已被系统复用给别的进程，必须确认身份后再发信号。
    if !process_looks_like_ddw(pid) {
        return false;
    }
    unsafe { libc::kill(pid, libc::SIGHUP) == 0 }
}

pub fn run_daemon() -> Result<()> {
    let _pid_guard = PidFileGuard::acquire()?;

    let timer_fd = create_realtime_timerfd()?;
    let signal_fd = create_signalfd()?;

    let mut cfg = Config::load()?;
    let mut loaded_theme: Option<LoadedTheme> = load_configured_theme(&cfg);
    let mut last_applied_path: Option<PathBuf> = None;
    let mut startup_phase = true;
    let mut paused_logged = false;

    eprintln!("[ddw] daemon started (pid={})", std::process::id());

    loop {
        let now = Local::now();
        let next_wake = match &loaded_theme {
            // 暂停期间完全不碰壁纸，但保留每小时唤醒一次，便于 SIGHUP 之外的自愈。
            Some(_) if cfg.paused => {
                if !paused_logged {
                    eprintln!(
                        "[ddw] auto-switching paused; leave it with `ddw resume` or the GUI toggle"
                    );
                    paused_logged = true;
                }
                now + chrono::Duration::hours(1)
            }
            Some(theme) => {
                paused_logged = false;
                match scheduler::evaluate(theme, &cfg, now) {
                    Ok(decision) => {
                        let should_apply = last_applied_path.as_ref() != Some(&decision.image_path);
                        if should_apply {
                            let targets = ApplyTargets::all_enabled(&cfg.wallpaper);
                            match setter::apply_wallpaper(
                                &decision.image_path,
                                &cfg.wallpaper,
                                targets,
                                startup_phase,
                            ) {
                                Ok(report) => {
                                    eprintln!(
                                        "[ddw] {} | {} ({}/{}) -> {} | next: {}",
                                        now.format("%H:%M:%S"),
                                        decision.segment.label_zh(),
                                        decision.slice_index + 1,
                                        decision.slice_count,
                                        decision.image_filename,
                                        decision.next_update.format("%Y-%m-%d %H:%M:%S")
                                    );
                                    for w in report.warnings {
                                        eprintln!("[ddw] warning: {w}");
                                    }
                                    last_applied_path = Some(decision.image_path.clone());
                                }
                                Err(e) => {
                                    eprintln!("[ddw] error applying wallpaper: {e:#}");
                                }
                            }
                        } else {
                            eprintln!(
                                "[ddw] {} | unchanged ({}) | next: {}",
                                now.format("%H:%M:%S"),
                                decision.image_filename,
                                decision.next_update.format("%Y-%m-%d %H:%M:%S")
                            );
                        }
                        // Add +1 second margin so we wake strictly inside the next slice
                        decision.next_update + chrono::Duration::seconds(1)
                    }
                    Err(e) => {
                        eprintln!("[ddw] schedule evaluation error: {e:#}");
                        now + chrono::Duration::seconds(60)
                    }
                }
            }
            None => {
                eprintln!(
                    "[ddw] no theme configured yet; waiting for SIGHUP (run `ddw set <path.ddw>`)"
                );
                now + chrono::Duration::seconds(3600)
            }
        };

        startup_phase = false;
        arm_timerfd(timer_fd.0, next_wake)?;

        match wait_for_event(timer_fd.0, signal_fd.0)? {
            DaemonEvent::TimerFired => {
                // Normal slice transition or immediate wake after suspend-to-RAM
            }
            DaemonEvent::ClockJumped => {
                eprintln!("[ddw] system clock jump detected; recalculating schedule");
            }
            DaemonEvent::Reload => {
                eprintln!("[ddw] SIGHUP received; reloading config and theme");
                match Config::load() {
                    Ok(new_cfg) => {
                        cfg = new_cfg;
                        loaded_theme = load_configured_theme(&cfg);
                        last_applied_path = None; // Force re-apply after config/theme reload
                    }
                    Err(e) => {
                        eprintln!("[ddw] failed to reload config: {e:#}");
                    }
                }
            }
            DaemonEvent::Shutdown => {
                eprintln!("[ddw] shutdown signal received; exiting cleanly");
                return Ok(());
            }
        }
    }
}

fn load_configured_theme(cfg: &Config) -> Option<LoadedTheme> {
    let path = cfg.theme_path.as_ref()?;
    match theme::load_theme(path) {
        Ok(t) => Some(t),
        Err(e) => {
            eprintln!("[ddw] failed to load theme {}: {e:#}", path.display());
            None
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum DaemonEvent {
    TimerFired,
    ClockJumped,
    Reload,
    Shutdown,
}

fn create_realtime_timerfd() -> Result<OwnedFd> {
    let fd = unsafe {
        libc::timerfd_create(libc::CLOCK_REALTIME, libc::TFD_NONBLOCK | libc::TFD_CLOEXEC)
    };
    if fd < 0 {
        bail!("timerfd_create failed: {}", io::Error::last_os_error());
    }
    Ok(OwnedFd(fd))
}

fn arm_timerfd(fd: RawFd, target: DateTime<Local>) -> Result<()> {
    let now_secs = Local::now().timestamp();
    let target_secs = target.timestamp().max(now_secs + 1);

    let spec = libc::itimerspec {
        it_interval: libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        },
        it_value: libc::timespec {
            tv_sec: target_secs,
            tv_nsec: 0,
        },
    };

    let flags = libc::TFD_TIMER_ABSTIME | libc::TFD_TIMER_CANCEL_ON_SET;
    let rc = unsafe { libc::timerfd_settime(fd, flags, &spec, std::ptr::null_mut()) };
    if rc < 0 {
        bail!("timerfd_settime failed: {}", io::Error::last_os_error());
    }
    Ok(())
}

fn create_signalfd() -> Result<OwnedFd> {
    unsafe {
        let mut mask: libc::sigset_t = mem::zeroed();
        libc::sigemptyset(&mut mask);
        libc::sigaddset(&mut mask, libc::SIGHUP);
        libc::sigaddset(&mut mask, libc::SIGTERM);
        libc::sigaddset(&mut mask, libc::SIGINT);

        if libc::sigprocmask(libc::SIG_BLOCK, &mask, std::ptr::null_mut()) < 0 {
            bail!("sigprocmask failed: {}", io::Error::last_os_error());
        }

        let fd = libc::signalfd(-1, &mask, libc::SFD_NONBLOCK | libc::SFD_CLOEXEC);
        if fd < 0 {
            bail!("signalfd failed: {}", io::Error::last_os_error());
        }
        Ok(OwnedFd(fd))
    }
}

fn wait_for_event(timer_fd: RawFd, signal_fd: RawFd) -> Result<DaemonEvent> {
    let mut fds = [
        libc::pollfd {
            fd: timer_fd,
            events: libc::POLLIN,
            revents: 0,
        },
        libc::pollfd {
            fd: signal_fd,
            events: libc::POLLIN,
            revents: 0,
        },
    ];

    loop {
        let rc = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as libc::nfds_t, -1) };
        if rc < 0 {
            let err = io::Error::last_os_error();
            if err.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            bail!("poll failed: {err}");
        }

        if (fds[1].revents & libc::POLLIN) != 0 {
            let mut info: libc::signalfd_siginfo = unsafe { mem::zeroed() };
            let n = unsafe {
                libc::read(
                    signal_fd,
                    (&mut info as *mut libc::signalfd_siginfo).cast(),
                    mem::size_of::<libc::signalfd_siginfo>(),
                )
            };
            if n == mem::size_of::<libc::signalfd_siginfo>() as isize {
                match info.ssi_signo as i32 {
                    libc::SIGHUP => return Ok(DaemonEvent::Reload),
                    libc::SIGTERM | libc::SIGINT => return Ok(DaemonEvent::Shutdown),
                    _ => {}
                }
            }
        }

        if (fds[0].revents & (libc::POLLIN | libc::POLLERR)) != 0 {
            let mut expirations: u64 = 0;
            let n = unsafe {
                libc::read(
                    timer_fd,
                    (&mut expirations as *mut u64).cast(),
                    mem::size_of::<u64>(),
                )
            };
            if n < 0 {
                let err = io::Error::last_os_error();
                if err.raw_os_error() == Some(libc::ECANCELED) {
                    return Ok(DaemonEvent::ClockJumped);
                }
                if err.kind() == io::ErrorKind::WouldBlock {
                    continue;
                }
                bail!("timerfd read failed: {err}");
            }
            return Ok(DaemonEvent::TimerFired);
        }
    }
}

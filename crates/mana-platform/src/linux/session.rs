//! Display session detection and safe subprocess helpers for Linux.

use crate::error::{PlatformError, PlatformResult};
use crate::types::DisplaySession;
use std::env;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::{Command, Stdio};

/// Detect the current graphical display session from process environment variables.
pub fn detect_session() -> DisplaySession {
    let xdg_session_type = env::var("XDG_SESSION_TYPE").ok();
    let wayland_display = env::var("WAYLAND_DISPLAY").ok();
    let display = env::var("DISPLAY").ok();
    detect_session_from_env(
        xdg_session_type.as_deref(),
        wayland_display.as_deref(),
        display.as_deref(),
    )
}

/// Pure helper for detecting [`DisplaySession`] from explicit environment values.
pub fn detect_session_from_env(
    xdg_session_type: Option<&str>,
    wayland_display: Option<&str>,
    display: Option<&str>,
) -> DisplaySession {
    if let Some(session_type) = xdg_session_type
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_ascii_lowercase)
    {
        match session_type.as_str() {
            "wayland" => return DisplaySession::Wayland,
            "x11" => return DisplaySession::X11,
            "tty" | "headless" | "unspecified" => return DisplaySession::Headless,
            _ => {}
        }
    }

    if wayland_display
        .map(str::trim)
        .is_some_and(|s| !s.is_empty())
    {
        return DisplaySession::Wayland;
    }

    if display.map(str::trim).is_some_and(|s| !s.is_empty()) {
        return DisplaySession::X11;
    }

    DisplaySession::Headless
}

/// Check whether an executable named `program` exists in `PATH`.
pub fn command_exists(program: &str) -> bool {
    if program.is_empty() {
        return false;
    }
    let path = Path::new(program);
    if path.components().count() > 1 {
        return is_executable_file(path);
    }
    let Some(paths) = env::var_os("PATH") else {
        return false;
    };
    env::split_paths(&paths).any(|dir| is_executable_file(&dir.join(program)))
}

fn is_executable_file(path: &Path) -> bool {
    std::fs::metadata(path)
        .map(|meta| meta.is_file() && (meta.permissions().mode() & 0o111 != 0))
        .unwrap_or(false)
}

/// Execute a command without a shell and return trimmed stdout on success.
pub fn run_command(program: &str, args: &[&str]) -> PlatformResult<String> {
    let output = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .output()
        .map_err(|err| map_spawn_error(program, err))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
        let detail = if !stderr.is_empty() {
            stderr
        } else if !stdout.is_empty() {
            stdout
        } else {
            format!("کد خروج {:?}", output.status.code())
        };
        return Err(PlatformError::OsError(format!(
            "اجرای «{program}» ناموفق بود: {detail}"
        )));
    }

    Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
}

/// Execute a command and send `input` on stdin without invoking a shell.
pub fn run_command_with_stdin(program: &str, args: &[&str], input: &str) -> PlatformResult<()> {
    use std::io::Write;

    let mut child = Command::new(program)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|err| map_spawn_error(program, err))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(input.as_bytes())?;
    }

    let output = child.wait_with_output()?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        let detail = if stderr.is_empty() {
            format!("کد خروج {:?}", output.status.code())
        } else {
            stderr
        };
        return Err(PlatformError::OsError(format!(
            "اجرای «{program}» ناموفق بود: {detail}"
        )));
    }

    Ok(())
}

/// Spawn a detached GUI or helper process with null stdio and without a shell.
pub fn spawn_detached(program: &str, args: &[&str]) -> PlatformResult<()> {
    Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|err| map_spawn_error(program, err))?;
    Ok(())
}

fn map_spawn_error(program: &str, err: std::io::Error) -> PlatformError {
    match err.kind() {
        std::io::ErrorKind::NotFound => PlatformError::MissingDependency(program.to_string()),
        std::io::ErrorKind::PermissionDenied => {
            PlatformError::PermissionDenied(format!("اجازه اجرای «{program}» وجود ندارد."))
        }
        _ => PlatformError::Io(err),
    }
}

/// Return the user's home directory from `HOME`.
pub fn home_dir() -> PlatformResult<std::path::PathBuf> {
    env::var_os("HOME")
        .filter(|h| !h.is_empty())
        .map(std::path::PathBuf::from)
        .ok_or_else(|| PlatformError::NotFound("متغیر محیطی HOME تنظیم نشده است.".to_string()))
}

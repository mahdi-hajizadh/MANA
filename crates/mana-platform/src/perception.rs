//! Cross-platform pure-Rust helpers for screen capture, UI tree parsing,
//! key-combo validation, and safety checks.

use crate::error::{PlatformError, PlatformResult};
use crate::types::{UiBounds, UiElement, UiTree};
use std::io::Read;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const PNG_SIGNATURE: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
const BASE64_ALPHABET: &[u8; 64] =
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// Parse `(width, height)` in pixels from a PNG byte slice by reading its `IHDR` chunk.
///
/// Returns `None` if the signature is missing, the header is truncated, the first chunk
/// is not `IHDR`, or either dimension is zero.
pub fn parse_png_dimensions(bytes: &[u8]) -> Option<(u32, u32)> {
    if bytes.len() < 24 {
        return None;
    }
    if &bytes[0..8] != PNG_SIGNATURE {
        return None;
    }
    let chunk_len = u32::from_be_bytes(bytes[8..12].try_into().ok()?);
    if chunk_len < 13 || &bytes[12..16] != b"IHDR" {
        return None;
    }
    let width = u32::from_be_bytes(bytes[16..20].try_into().ok()?);
    let height = u32::from_be_bytes(bytes[20..24].try_into().ok()?);
    if width == 0 || height == 0 {
        return None;
    }
    Some((width, height))
}

/// Encode arbitrary bytes as standard RFC 4648 base64 with `=` padding.
pub fn encode_base64(input: &[u8]) -> String {
    if input.is_empty() {
        return String::new();
    }
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = u32::from(chunk[0]);
        let b1 = if chunk.len() > 1 {
            u32::from(chunk[1])
        } else {
            0
        };
        let b2 = if chunk.len() > 2 {
            u32::from(chunk[2])
        } else {
            0
        };
        let triple = (b0 << 16) | (b1 << 8) | b2;

        out.push(BASE64_ALPHABET[((triple >> 18) & 0x3F) as usize] as char);
        out.push(BASE64_ALPHABET[((triple >> 12) & 0x3F) as usize] as char);
        if chunk.len() > 1 {
            out.push(BASE64_ALPHABET[((triple >> 6) & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(BASE64_ALPHABET[(triple & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

/// Canonicalize a single key name for safety checks and cross-platform mapping.
pub fn normalize_key_name(key: &str) -> String {
    match key.trim().to_ascii_lowercase().as_str() {
        "control" | "ctrl" | "lctrl" | "rctrl" | "ctrl_l" | "ctrl_r" => "ctrl".to_string(),
        "alt" | "lalt" | "ralt" | "alt_l" | "alt_r" | "option" | "menu" => "alt".to_string(),
        "shift" | "lshift" | "rshift" | "shift_l" | "shift_r" => "shift".to_string(),
        "super" | "super_l" | "super_r" | "win" | "lwin" | "rwin" | "meta" | "logo" | "cmd"
        | "command" => "super".to_string(),
        "return" | "enter" => "enter".to_string(),
        "esc" | "escape" => "escape".to_string(),
        "del" | "delete" => "delete".to_string(),
        "bs" | "backspace" => "backspace".to_string(),
        "pgup" | "pageup" | "page_up" => "pageup".to_string(),
        "pgdn" | "pagedown" | "page_down" => "pagedown".to_string(),
        "spacebar" | "space" => "space".to_string(),
        other => other.to_string(),
    }
}

/// Validate that a key combination is non-empty, bounded, and free of control characters.
pub fn validate_key_combo(keys: &[String]) -> PlatformResult<Vec<String>> {
    if keys.is_empty() {
        return Err(PlatformError::InvalidInput(
            "ترکیب کلید نمی‌تواند خالی باشد.".to_string(),
        ));
    }
    if keys.len() > 8 {
        return Err(PlatformError::InvalidInput(
            "تعداد کلیدها در یک ترکیب بیش از حد مجاز (۸ کلید) است.".to_string(),
        ));
    }
    let mut normalized = Vec::with_capacity(keys.len());
    for raw in keys {
        if raw.chars().any(|c| c.is_control()) {
            return Err(PlatformError::InvalidInput(
                "نام کلید شامل کاراکتر کنترلی نامعتبر است.".to_string(),
            ));
        }
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return Err(PlatformError::InvalidInput(
                "نام کلید در ترکیب نمی‌تواند خالی باشد.".to_string(),
            ));
        }
        normalized.push(normalize_key_name(trimmed));
    }
    Ok(normalized)
}

/// Return `true` when `keys` represents a high-risk/disruptive shortcut that requires confirmation.
///
/// Covered combos: `Alt+F4`, `Ctrl+W`, `Ctrl+Q`, `Ctrl+Shift+Q`, `Ctrl+Shift+W`,
/// `Ctrl+Alt+Delete`, `Ctrl+Alt+Backspace`, `Ctrl+Shift+Delete`, `Super+L`,
/// `Super+Q`, `Super+Shift+Q`, `Super+Shift+E`, and `Ctrl+Alt+F1..F12`.
pub fn is_dangerous_key_combo(keys: &[String]) -> bool {
    let norm: Vec<String> = keys.iter().map(|k| normalize_key_name(k)).collect();
    let has = |name: &str| norm.iter().any(|k| k == name);
    let has_vt_fn = norm.iter().any(|k| {
        k.strip_prefix('f')
            .and_then(|n| n.parse::<u8>().ok())
            .is_some_and(|n| (1..=12).contains(&n))
    });

    if has("alt") && has("f4") {
        return true;
    }
    if has("ctrl") && (has("w") || has("q")) {
        return true;
    }
    if has("ctrl") && has("alt") && (has("delete") || has("backspace") || has_vt_fn) {
        return true;
    }
    if has("ctrl") && has("shift") && has("delete") {
        return true;
    }
    if has("super") && (has("l") || has("q")) {
        return true;
    }
    if has("super") && has("shift") && has("e") {
        return true;
    }
    false
}

/// Validate `keys` and enforce `confirmed == true` for dangerous combinations.
pub fn check_key_combo_safety(keys: &[String], confirmed: bool) -> PlatformResult<Vec<String>> {
    let normalized = validate_key_combo(keys)?;
    if is_dangerous_key_combo(&normalized) && !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!(
            "press_key_combo:{}",
            keys.join("+")
        )));
    }
    Ok(normalized)
}

/// Validate pointer coordinates and enforce `confirmed == true` for synthetic clicks.
pub fn check_click_safety(x: i32, y: i32, confirmed: bool) -> PlatformResult<()> {
    validate_coordinates(x, y)?;
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!(
            "click_at:{x},{y}"
        )));
    }
    Ok(())
}

/// Validate that screen coordinates are non-negative.
pub fn validate_coordinates(x: i32, y: i32) -> PlatformResult<()> {
    if x < 0 || y < 0 {
        return Err(PlatformError::InvalidInput(format!(
            "مختصات صفحه نمی‌تواند منفی باشد: ({x}, {y})"
        )));
    }
    Ok(())
}

/// Truncate a list of [`UiElement`]s to at most `max_elements`.
///
/// Returns `(truncated_elements, was_truncated)`.
pub fn truncate_ui_elements(
    mut elements: Vec<UiElement>,
    max_elements: usize,
) -> (Vec<UiElement>, bool) {
    if elements.len() > max_elements {
        elements.truncate(max_elements);
        (elements, true)
    } else {
        (elements, false)
    }
}

/// Parse tab-delimited UI tree records emitted by platform accessibility helpers.
///
/// Record formats:
/// - `APP\t<app_name>\t<window_title>`
/// - `TRUNCATED\t1`
/// - `EL\t<id>\t<role>\t<name>\t<value>\t<x,y,w,h>\t<enabled:0|1>\t<focused:0|1>\t<children_count>`
pub fn parse_ui_tree_lines(
    output: &str,
    fallback_window_title: String,
    screen_width: u32,
    screen_height: u32,
    max_elements: usize,
) -> UiTree {
    let mut app_name = String::new();
    let mut window_title = fallback_window_title;
    let mut elements = Vec::new();
    let mut reported_truncated = false;

    for raw_line in output.lines() {
        let line = raw_line.trim_end_matches('\r');
        if line.is_empty() {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        match parts.first().copied() {
            Some("APP") => {
                if let Some(app) = parts.get(1) {
                    if !app.trim().is_empty() {
                        app_name = app.trim().to_string();
                    }
                }
                if let Some(title) = parts.get(2) {
                    if !title.trim().is_empty() {
                        window_title = title.trim().to_string();
                    }
                }
            }
            Some("TRUNCATED") => {
                reported_truncated = true;
            }
            Some("EL") if parts.len() >= 9 => {
                let bounds = parse_bounds_field(parts[5]);
                let value = {
                    let v = parts[4].trim();
                    if v.is_empty() {
                        None
                    } else {
                        Some(v.to_string())
                    }
                };
                elements.push(UiElement {
                    id: parts[1].trim().to_string(),
                    role: parts[2].trim().to_string(),
                    name: parts[3].trim().to_string(),
                    value,
                    bounds,
                    enabled: parts[6].trim() != "0",
                    focused: parts[7].trim() == "1",
                    children_count: parts[8].trim().parse::<usize>().unwrap_or(0),
                });
            }
            _ => {}
        }
    }

    let (elements, hit_cap) = truncate_ui_elements(elements, max_elements);
    UiTree {
        app_name,
        window_title,
        screen_width,
        screen_height,
        elements,
        truncated: reported_truncated || hit_cap,
    }
}

fn parse_bounds_field(raw: &str) -> Option<UiBounds> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let mut nums = trimmed.split(',').map(|s| s.trim().parse::<i32>().ok());
    let x = nums.next()??;
    let y = nums.next()??;
    let width = nums.next()??;
    let height = nums.next()??;
    if width < 0 || height < 0 {
        return None;
    }
    Some(UiBounds {
        x,
        y,
        width,
        height,
    })
}

/// Run an already-configured [`Command`] with a hard wall-clock timeout and deadlock-free pipe reads.
pub fn run_command_with_timeout(
    mut cmd: Command,
    label: &str,
    timeout: Duration,
) -> PlatformResult<String> {
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let mut child = cmd.spawn().map_err(|err| match err.kind() {
        std::io::ErrorKind::NotFound => PlatformError::MissingDependency(label.to_string()),
        std::io::ErrorKind::PermissionDenied => {
            PlatformError::PermissionDenied(format!("اجازه اجرای «{label}» وجود ندارد."))
        }
        _ => PlatformError::Io(err),
    })?;

    let mut stdout_pipe = child.stdout.take();
    let mut stderr_pipe = child.stderr.take();

    let stdout_handle = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut pipe) = stdout_pipe {
            let _ = pipe.read_to_end(&mut buf);
        }
        buf
    });
    let stderr_handle = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut pipe) = stderr_pipe {
            let _ = pipe.read_to_end(&mut buf);
        }
        buf
    });

    let deadline = Instant::now() + timeout;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(PlatformError::OsError(format!(
                        "اجرای «{label}» پس از {} میلی‌ثانیه منقضی شد (timeout).",
                        timeout.as_millis()
                    )));
                }
                thread::sleep(Duration::from_millis(15));
            }
            Err(err) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(PlatformError::Io(err));
            }
        }
    };

    let stdout_bytes = stdout_handle.join().unwrap_or_default();
    let stderr_bytes = stderr_handle.join().unwrap_or_default();

    if !status.success() {
        let stderr = String::from_utf8_lossy(&stderr_bytes).trim().to_string();
        let stdout = String::from_utf8_lossy(&stdout_bytes).trim().to_string();
        let detail = if !stderr.is_empty() {
            stderr
        } else if !stdout.is_empty() {
            stdout
        } else {
            format!("کد خروج {:?}", status.code())
        };
        return Err(PlatformError::OsError(format!(
            "اجرای «{label}» ناموفق بود: {detail}"
        )));
    }

    Ok(String::from_utf8_lossy(&stdout_bytes).trim().to_string())
}

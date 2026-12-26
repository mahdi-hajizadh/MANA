//! Linux screen capture, AT-SPI UI tree inspection, and X11/Wayland GUI input helpers.

use crate::error::{PlatformError, PlatformResult};
use crate::linux::clipboard::active_window_title;
use crate::linux::session::{command_exists, run_command};
use crate::perception::{
    check_click_safety, check_key_combo_safety, encode_base64, normalize_key_name,
    parse_png_dimensions, parse_ui_tree_lines, run_command_with_timeout, validate_coordinates,
};
use crate::types::{
    ClickKind, CursorPosition, DisplaySession, MouseButton, ScreenCapture, UiTree,
};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;

const ATSPI_SCRIPT: &str = r#"
import sys

def clean(s):
    if s is None:
        return ""
    return str(s).replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()

max_depth = int(sys.argv[1]) if len(sys.argv) > 1 else 6
max_elements = int(sys.argv[2]) if len(sys.argv) > 2 else 150

Atspi = None
try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi as _Atspi
    Atspi = _Atspi
except Exception:
    pass

if Atspi is None:
    print("FALLBACK\tno_atspi")
    sys.exit(0)

try:
    desktop = Atspi.get_desktop(0)
except Exception:
    print("FALLBACK\tno_bus")
    sys.exit(0)

if desktop is None:
    print("FALLBACK\tno_desktop")
    sys.exit(0)

def has_state(obj, state):
    try:
        ss = obj.get_state_set()
        return ss.contains(state)
    except Exception:
        return False

target_app = ""
target_win = None
target_title = ""

try:
    app_count = desktop.get_child_count()
except Exception:
    app_count = 0

for i in range(app_count):
    try:
        app = desktop.get_child_at_index(i)
        if app is None:
            continue
        aname = clean(app.get_name())
        win_count = app.get_child_count()
    except Exception:
        continue
    for j in range(win_count):
        try:
            win = app.get_child_at_index(j)
            if win is None:
                continue
            if has_state(win, Atspi.StateType.ACTIVE) or has_state(win, Atspi.StateType.FOCUSED):
                target_app = aname
                target_win = win
                target_title = clean(win.get_name())
                break
            if target_win is None:
                target_app = aname
                target_win = win
                target_title = clean(win.get_name())
        except Exception:
            continue
    if target_win is not None and (has_state(target_win, Atspi.StateType.ACTIVE) or has_state(target_win, Atspi.StateType.FOCUSED)):
        break

print(f"APP\t{target_app}\t{target_title}")
if target_win is None:
    sys.exit(0)

count = 0
truncated = False
stack = [(target_win, 0)]

while stack:
    node, depth = stack.pop()
    if count >= max_elements:
        truncated = True
        break
    try:
        role = clean(node.get_role_name())
        name = clean(node.get_name())
        enabled = 1 if has_state(node, Atspi.StateType.ENABLED) else 0
        focused = 1 if has_state(node, Atspi.StateType.FOCUSED) else 0
        cc = max(0, int(node.get_child_count()))
    except Exception:
        continue

    value = ""
    try:
        ti = node.get_text_iface()
        if ti is not None:
            length = min(int(ti.get_character_count()), 120)
            if length > 0:
                value = clean(ti.get_text(0, length))
    except Exception:
        pass
    if not value:
        try:
            vi = node.get_value_iface()
            if vi is not None:
                value = clean(vi.get_current_value())
        except Exception:
            pass

    bounds_str = ""
    try:
        ci = node.get_component_iface()
        if ci is not None:
            rect = ci.get_extents(Atspi.CoordType.SCREEN)
            if rect.width >= 0 and rect.height >= 0:
                bounds_str = f"{rect.x},{rect.y},{rect.width},{rect.height}"
    except Exception:
        pass

    print(f"EL\tel_{count}\t{role}\t{name}\t{value}\t{bounds_str}\t{enabled}\t{focused}\t{cc}")
    count += 1

    if depth < max_depth and cc > 0:
        children = []
        for idx in range(min(cc, 200)):
            try:
                child = node.get_child_at_index(idx)
                if child is not None:
                    children.append((child, depth + 1))
            except Exception:
                continue
        if cc > 200:
            truncated = True
        for item in reversed(children):
            stack.append(item)

if truncated:
    print("TRUNCATED\t1")
"#;

/// Return whether at least one screenshot CLI tool is available for `session`.
pub fn can_capture_screen(session: DisplaySession) -> bool {
    match session {
        DisplaySession::Wayland => {
            command_exists("grim")
                || command_exists("gnome-screenshot")
                || command_exists("spectacle")
                || command_exists("scrot")
        }
        DisplaySession::X11 => {
            command_exists("gnome-screenshot")
                || command_exists("spectacle")
                || command_exists("scrot")
                || command_exists("import")
                || command_exists("grim")
        }
        DisplaySession::Headless | DisplaySession::Windows | DisplaySession::Unknown => false,
    }
}

/// Return whether an accessibility tree inspection runtime is available on `session`.
pub fn can_inspect_ui_tree(session: DisplaySession) -> bool {
    matches!(session, DisplaySession::X11 | DisplaySession::Wayland) && command_exists("python3")
}

/// Return whether full pointer + keyboard GUI automation is available for `session`.
pub fn can_gui_input(session: DisplaySession) -> bool {
    match session {
        DisplaySession::X11 => command_exists("xdotool"),
        DisplaySession::Wayland => command_exists("ydotool"),
        DisplaySession::Headless | DisplaySession::Windows | DisplaySession::Unknown => false,
    }
}

/// Read a PNG screenshot file, parse its IHDR dimensions, and encode it as base64.
pub fn build_screen_capture_from_path(path: PathBuf) -> PlatformResult<ScreenCapture> {
    let bytes = fs::read(&path)?;
    let (width, height) = parse_png_dimensions(&bytes).ok_or_else(|| {
        PlatformError::OsError(format!(
            "فایل اسکرین‌شات PNG معتبر نیست: {}",
            path.display()
        ))
    })?;
    Ok(ScreenCapture {
        width,
        height,
        mime_type: "image/png".to_string(),
        png_base64: encode_base64(&bytes),
        saved_path: Some(path),
    })
}

/// Capture the primary screen as a [`ScreenCapture`] using the session's screenshot tool.
pub fn capture_screen(
    session: DisplaySession,
    take_screenshot: impl FnOnce() -> PlatformResult<PathBuf>,
) -> PlatformResult<ScreenCapture> {
    if matches!(
        session,
        DisplaySession::Headless | DisplaySession::Unknown
    ) {
        return Err(PlatformError::Unsupported(
            "گرفتن تصویر صفحه در نشست headless پشتیبانی نمی‌شود (screen capture unsupported in headless session)."
                .to_string(),
        ));
    }
    let path = take_screenshot()?;
    build_screen_capture_from_path(path)
}

/// Inspect the active window's AT-SPI accessibility tree with strict timeout and caps.
pub fn inspect_ui_tree(
    session: DisplaySession,
    max_depth: usize,
    max_elements: usize,
) -> PlatformResult<UiTree> {
    let fallback_title = active_window_title(session).unwrap_or_default();
    let (screen_width, screen_height) = detect_screen_dimensions(session).unwrap_or((0, 0));

    if max_elements == 0
        || matches!(
            session,
            DisplaySession::Headless | DisplaySession::Unknown
        )
        || !command_exists("python3")
    {
        return Ok(UiTree {
            app_name: String::new(),
            window_title: fallback_title,
            screen_width,
            screen_height,
            elements: Vec::new(),
            truncated: false,
        });
    }

    let effective_depth = max_depth.min(20);
    let effective_max = max_elements.min(500);
    let mut cmd = Command::new("python3");
    cmd.arg("-c")
        .arg(ATSPI_SCRIPT)
        .arg(effective_depth.to_string())
        .arg(effective_max.to_string());

    match run_command_with_timeout(cmd, "python3-atspi", Duration::from_secs(4)) {
        Ok(stdout) => Ok(parse_ui_tree_lines(
            &stdout,
            fallback_title,
            screen_width,
            screen_height,
            effective_max,
        )),
        Err(err) => {
            tracing::warn!(%err, "AT-SPI inspection unavailable; returning empty fallback tree");
            Ok(UiTree {
                app_name: String::new(),
                window_title: fallback_title,
                screen_width,
                screen_height,
                elements: Vec::new(),
                truncated: false,
            })
        }
    }
}

/// Parse `xdotool getmouselocation --shell` output into [`CursorPosition`].
pub fn parse_xdotool_mouse_location(output: &str) -> PlatformResult<CursorPosition> {
    let mut x: Option<i32> = None;
    let mut y: Option<i32> = None;
    for line in output.lines() {
        let line = line.trim();
        if let Some(val) = line.strip_prefix("X=") {
            x = val.trim().parse::<i32>().ok();
        } else if let Some(val) = line.strip_prefix("Y=") {
            y = val.trim().parse::<i32>().ok();
        }
    }
    match (x, y) {
        (Some(x), Some(y)) => Ok(CursorPosition { x, y }),
        _ => Err(PlatformError::OsError(format!(
            "خروجی نامعتبر از xdotool getmouselocation: «{}»",
            output.trim()
        ))),
    }
}

/// Parse primary screen dimensions from `xrandr --current` or `wlr-randr` output.
pub fn parse_screen_dimensions(output: &str) -> Option<(u32, u32)> {
    // xrandr header line: "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum ..."
    for line in output.lines() {
        if let Some(idx) = line.find("current ") {
            let rest = &line[idx + "current ".len()..];
            let part = rest.split(',').next().unwrap_or(rest);
            let mut dims = part.split('x').map(|s| s.trim().parse::<u32>().ok());
            if let (Some(Some(w)), Some(Some(h))) = (dims.next(), dims.next()) {
                if w > 0 && h > 0 {
                    return Some((w, h));
                }
            }
        }
    }
    // wlr-randr / xrandr active mode line containing "1920x1080" and "(current)" or "*"
    for line in output.lines() {
        if !(line.contains("current") || line.contains('*')) {
            continue;
        }
        for tok in line.split_whitespace() {
            if let Some((w_s, h_s)) = tok.split_once('x') {
                if let (Ok(w), Ok(h)) = (w_s.parse::<u32>(), h_s.parse::<u32>()) {
                    if w > 0 && h > 0 {
                        return Some((w, h));
                    }
                }
            }
        }
    }
    None
}

fn detect_screen_dimensions(session: DisplaySession) -> Option<(u32, u32)> {
    let (tool, args): (&str, &[&str]) = match session {
        DisplaySession::Wayland if command_exists("wlr-randr") => ("wlr-randr", &[]),
        DisplaySession::X11 | DisplaySession::Wayland if command_exists("xrandr") => {
            ("xrandr", &["--current"])
        }
        _ => return None,
    };
    let mut cmd = Command::new(tool);
    cmd.args(args);
    let out = run_command_with_timeout(cmd, tool, Duration::from_secs(2)).ok()?;
    parse_screen_dimensions(&out)
}

/// Return current pointer position on X11; gracefully reports unsupported on Wayland.
pub fn get_cursor_position(session: DisplaySession) -> PlatformResult<CursorPosition> {
    match session {
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای دریافت موقعیت ماوس در X11 نصب نیست.".to_string(),
                ));
            }
            let out = run_command("xdotool", &["getmouselocation", "--shell"])?;
            parse_xdotool_mouse_location(&out)
        }
        DisplaySession::Wayland => Err(PlatformError::Unsupported(
            "دریافت موقعیت جهانی ماوس روی Wayland پشتیبانی نمی‌شود (Wayland does not expose global cursor coordinates)."
                .to_string(),
        )),
        _ => Err(PlatformError::Unsupported(
            "دریافت موقعیت ماوس در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Click at `(x, y)` on X11 (`xdotool`) or Wayland (`ydotool`).
pub fn click_at(
    session: DisplaySession,
    x: i32,
    y: i32,
    button: MouseButton,
    kind: ClickKind,
    confirmed: bool,
) -> PlatformResult<()> {
    check_click_safety(x, y, confirmed)?;
    match session {
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای کلیک روی صفحه در X11 نصب نیست.".to_string(),
                ));
            }
            let x_s = x.to_string();
            let y_s = y.to_string();
            let btn = match button {
                MouseButton::Left => "1",
                MouseButton::Middle => "2",
                MouseButton::Right => "3",
            };
            let repeat = match kind {
                ClickKind::Single => "1",
                ClickKind::Double => "2",
            };
            run_command(
                "xdotool",
                &["mousemove", "--sync", &x_s, &y_s, "click", "--repeat", repeat, btn],
            )?;
            Ok(())
        }
        DisplaySession::Wayland => {
            if !command_exists("ydotool") {
                return Err(PlatformError::Unsupported(
                    "کلیک خودکار در نشست Wayland نیازمند ابزار ydotool (و سرویس ydotoold) است که نصب نیست (install ydotool/ydotoold for Wayland pointer input)."
                        .to_string(),
                ));
            }
            let x_s = x.to_string();
            let y_s = y.to_string();
            run_command("ydotool", &["mousemove", "--absolute", "-x", &x_s, "-y", &y_s])?;
            let code = match button {
                MouseButton::Left => "0xC0",
                MouseButton::Right => "0xC1",
                MouseButton::Middle => "0xC2",
            };
            let count = match kind {
                ClickKind::Single => 1,
                ClickKind::Double => 2,
            };
            for _ in 0..count {
                run_command("ydotool", &["click", code])?;
            }
            Ok(())
        }
        _ => Err(PlatformError::Unsupported(
            "کلیک خودکار در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Scroll at `(x, y)` on X11 (`xdotool`) or Wayland (`ydotool`).
///
/// Positive `delta_y` scrolls down; negative `delta_y` scrolls up.
/// Positive `delta_x` scrolls right; negative `delta_x` scrolls left.
pub fn scroll_at(
    session: DisplaySession,
    x: i32,
    y: i32,
    delta_x: i32,
    delta_y: i32,
) -> PlatformResult<()> {
    validate_coordinates(x, y)?;
    if delta_x == 0 && delta_y == 0 {
        return Ok(());
    }
    match session {
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای اسکرول در X11 نصب نیست.".to_string(),
                ));
            }
            let x_s = x.to_string();
            let y_s = y.to_string();
            run_command("xdotool", &["mousemove", "--sync", &x_s, &y_s])?;
            if delta_y != 0 {
                let btn = if delta_y > 0 { "5" } else { "4" };
                let repeat = delta_y.abs().clamp(1, 20).to_string();
                run_command("xdotool", &["click", "--repeat", &repeat, btn])?;
            }
            if delta_x != 0 {
                let btn = if delta_x > 0 { "7" } else { "6" };
                let repeat = delta_x.abs().clamp(1, 20).to_string();
                run_command("xdotool", &["click", "--repeat", &repeat, btn])?;
            }
            Ok(())
        }
        DisplaySession::Wayland => {
            if !command_exists("ydotool") {
                return Err(PlatformError::Unsupported(
                    "اسکرول خودکار در نشست Wayland نیازمند ابزار ydotool (و سرویس ydotoold) است که نصب نیست (install ydotool/ydotoold for Wayland scroll input)."
                        .to_string(),
                ));
            }
            let x_s = x.to_string();
            let y_s = y.to_string();
            run_command("ydotool", &["mousemove", "--absolute", "-x", &x_s, "-y", &y_s])?;
            // ydotool wheel: positive y scrolls up, so negate our positive-down delta_y.
            let wx = delta_x.clamp(-20, 20).to_string();
            let wy = (-delta_y.clamp(-20, 20)).to_string();
            run_command("ydotool", &["mousemove", "--wheel", "--", "-x", &wx, "-y", &wy])?;
            Ok(())
        }
        _ => Err(PlatformError::Unsupported(
            "اسکرول خودکار در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Map a normalized key name to its X11/xkb keysym name (for `xdotool` and `wtype`).
pub fn map_x11_keysym(key: &str) -> String {
    let norm = normalize_key_name(key);
    match norm.as_str() {
        "ctrl" => "ctrl".to_string(),
        "alt" => "alt".to_string(),
        "shift" => "shift".to_string(),
        "super" => "super".to_string(),
        "enter" => "Return".to_string(),
        "escape" => "Escape".to_string(),
        "tab" => "Tab".to_string(),
        "space" => "space".to_string(),
        "backspace" => "BackSpace".to_string(),
        "delete" => "Delete".to_string(),
        "insert" => "Insert".to_string(),
        "home" => "Home".to_string(),
        "end" => "End".to_string(),
        "pageup" => "Prior".to_string(),
        "pagedown" => "Next".to_string(),
        "up" => "Up".to_string(),
        "down" => "Down".to_string(),
        "left" => "Left".to_string(),
        "right" => "Right".to_string(),
        other if other.starts_with('f') && other[1..].parse::<u8>().is_ok() => {
            format!("F{}", &other[1..])
        }
        other => other.to_string(),
    }
}

/// Map a normalized key name to a Linux `input-event-codes.h` keycode (for `ydotool key`).
pub fn map_linux_evdev_code(key: &str) -> Option<u16> {
    let norm = normalize_key_name(key);
    let code = match norm.as_str() {
        "escape" => 1,
        "1" => 2,
        "2" => 3,
        "3" => 4,
        "4" => 5,
        "5" => 6,
        "6" => 7,
        "7" => 8,
        "8" => 9,
        "9" => 10,
        "0" => 11,
        "backspace" => 14,
        "tab" => 15,
        "q" => 16,
        "w" => 17,
        "e" => 18,
        "r" => 19,
        "t" => 20,
        "y" => 21,
        "u" => 22,
        "i" => 23,
        "o" => 24,
        "p" => 25,
        "enter" => 28,
        "ctrl" => 29,
        "a" => 30,
        "s" => 31,
        "d" => 32,
        "f" => 33,
        "g" => 34,
        "h" => 35,
        "j" => 36,
        "k" => 37,
        "l" => 38,
        "shift" => 42,
        "z" => 44,
        "x" => 45,
        "c" => 46,
        "v" => 47,
        "b" => 48,
        "n" => 49,
        "m" => 50,
        "alt" => 56,
        "space" => 57,
        "f1" => 59,
        "f2" => 60,
        "f3" => 61,
        "f4" => 62,
        "f5" => 63,
        "f6" => 64,
        "f7" => 65,
        "f8" => 66,
        "f9" => 67,
        "f10" => 68,
        "f11" => 87,
        "f12" => 88,
        "home" => 102,
        "up" => 103,
        "pageup" => 104,
        "left" => 105,
        "right" => 106,
        "end" => 107,
        "down" => 108,
        "pagedown" => 109,
        "insert" => 110,
        "delete" => 111,
        "super" => 125,
        _ => return None,
    };
    Some(code)
}

/// Send a keyboard shortcut on X11 (`xdotool`) or Wayland (`wtype` / `ydotool`).
pub fn press_key_combo(
    session: DisplaySession,
    keys: &[String],
    confirmed: bool,
) -> PlatformResult<()> {
    let normalized = check_key_combo_safety(keys, confirmed)?;
    match session {
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای ارسال ترکیب کلید در X11 نصب نیست.".to_string(),
                ));
            }
            let combo = normalized
                .iter()
                .map(|k| map_x11_keysym(k))
                .collect::<Vec<_>>()
                .join("+");
            run_command("xdotool", &["key", "--clearmodifiers", &combo])?;
            Ok(())
        }
        DisplaySession::Wayland => {
            if command_exists("wtype") {
                let mut args: Vec<String> = Vec::new();
                let mut modifiers: Vec<&str> = Vec::new();
                let mut regular: Vec<String> = Vec::new();
                for k in &normalized {
                    if matches!(k.as_str(), "ctrl" | "alt" | "shift" | "super") {
                        modifiers.push(match k.as_str() {
                            "super" => "logo",
                            other => other,
                        });
                    } else {
                        regular.push(map_x11_keysym(k));
                    }
                }
                for m in &modifiers {
                    args.push("-M".to_string());
                    args.push((*m).to_string());
                }
                for r in &regular {
                    args.push("-k".to_string());
                    args.push(r.clone());
                }
                for m in modifiers.iter().rev() {
                    args.push("-m".to_string());
                    args.push((*m).to_string());
                }
                let refs: Vec<&str> = args.iter().map(String::as_str).collect();
                run_command("wtype", &refs)?;
                return Ok(());
            }
            if command_exists("ydotool") {
                let mut codes = Vec::with_capacity(normalized.len());
                for k in &normalized {
                    let code = map_linux_evdev_code(k).ok_or_else(|| {
                        PlatformError::Unsupported(format!("کلید پشتیبانی نمی‌شود در ydotool: {k}"))
                    })?;
                    codes.push(code);
                }
                let mut args: Vec<String> = Vec::with_capacity(codes.len() * 2 + 1);
                args.push("key".to_string());
                for code in &codes {
                    args.push(format!("{code}:1"));
                }
                for code in codes.iter().rev() {
                    args.push(format!("{code}:0"));
                }
                let refs: Vec<&str> = args.iter().map(String::as_str).collect();
                run_command("ydotool", &refs)?;
                return Ok(());
            }
            Err(PlatformError::Unsupported(
                "ارسال ترکیب کلید در نشست Wayland نیازمند ابزار wtype یا ydotool است که نصب نیست (install wtype or ydotool for Wayland key combos)."
                    .to_string(),
            ))
        }
        _ => Err(PlatformError::Unsupported(
            "ارسال ترکیب کلید در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

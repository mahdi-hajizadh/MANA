//! Clipboard, synthetic typing, and window control across Wayland and X11.

use crate::error::{PlatformError, PlatformResult};
use crate::linux::session::{command_exists, run_command, run_command_with_stdin};
use crate::types::{DisplaySession, WindowAction};

/// Return whether clipboard reading tools are available for `session`.
pub fn can_read_clipboard(session: DisplaySession) -> bool {
    match session {
        DisplaySession::Wayland => command_exists("wl-paste"),
        DisplaySession::X11 => command_exists("xclip") || command_exists("xsel"),
        DisplaySession::Headless | DisplaySession::Windows | DisplaySession::Unknown => false,
    }
}

/// Return whether synthetic text typing tools are available for `session`.
pub fn can_type_text(session: DisplaySession) -> bool {
    match session {
        DisplaySession::Wayland => command_exists("wtype"),
        DisplaySession::X11 => command_exists("xdotool"),
        DisplaySession::Headless | DisplaySession::Windows | DisplaySession::Unknown => false,
    }
}

/// Return whether active window control is supported on `session`.
pub fn can_control_windows(session: DisplaySession) -> bool {
    match session {
        DisplaySession::X11 => command_exists("xdotool") || command_exists("wmctrl"),
        DisplaySession::Wayland
        | DisplaySession::Headless
        | DisplaySession::Windows
        | DisplaySession::Unknown => false,
    }
}

/// Read text from the system clipboard.
pub fn get_clipboard(session: DisplaySession) -> PlatformResult<String> {
    match session {
        DisplaySession::Wayland => {
            if !command_exists("wl-paste") {
                return Err(PlatformError::MissingDependency(
                    "ابزار wl-paste (بسته wl-clipboard) برای خواندن کلیپ‌بورد در Wayland نصب نیست."
                        .to_string(),
                ));
            }
            run_command("wl-paste", &["--no-newline"])
        }
        DisplaySession::X11 => {
            if command_exists("xclip") {
                return run_command("xclip", &["-selection", "clipboard", "-o"]);
            }
            if command_exists("xsel") {
                return run_command("xsel", &["--clipboard", "--output"]);
            }
            Err(PlatformError::MissingDependency(
                "ابزار xclip یا xsel برای خواندن کلیپ‌بورد در X11 نصب نیست.".to_string(),
            ))
        }
        _ => Err(PlatformError::Unsupported(
            "دسترسی به کلیپ‌بورد در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Write text to the system clipboard.
pub fn set_clipboard(session: DisplaySession, text: &str) -> PlatformResult<()> {
    match session {
        DisplaySession::Wayland => {
            if !command_exists("wl-copy") {
                return Err(PlatformError::MissingDependency(
                    "ابزار wl-copy (بسته wl-clipboard) برای نوشتن در کلیپ‌بورد در Wayland نصب نیست."
                        .to_string(),
                ));
            }
            run_command_with_stdin("wl-copy", &[], text)
        }
        DisplaySession::X11 => {
            if command_exists("xclip") {
                return run_command_with_stdin("xclip", &["-selection", "clipboard"], text);
            }
            if command_exists("xsel") {
                return run_command_with_stdin("xsel", &["--clipboard", "--input"], text);
            }
            Err(PlatformError::MissingDependency(
                "ابزار xclip یا xsel برای نوشتن در کلیپ‌بورد در X11 نصب نیست.".to_string(),
            ))
        }
        _ => Err(PlatformError::Unsupported(
            "نوشتن در کلیپ‌بورد در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Type text into the currently focused window.
pub fn type_text(session: DisplaySession, text: &str) -> PlatformResult<()> {
    if text.is_empty() {
        return Ok(());
    }
    match session {
        DisplaySession::Wayland => {
            if command_exists("wtype") {
                run_command("wtype", &["--", text])?;
                Ok(())
            } else {
                Err(PlatformError::Unsupported(
                    "تایپ مستقیم در نشست Wayland به دلیل مدل امنیتی Wayland نیازمند ابزار wtype است که نصب نیست."
                        .to_string(),
                ))
            }
        }
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای تایپ مستقیم در X11 نصب نیست.".to_string(),
                ));
            }
            run_command("xdotool", &["type", "--clearmodifiers", "--", text])?;
            Ok(())
        }
        _ => Err(PlatformError::Unsupported(
            "تایپ مستقیم در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Retrieve the title of the currently active window.
pub fn active_window_title(session: DisplaySession) -> PlatformResult<String> {
    match session {
        DisplaySession::Wayland => Err(PlatformError::Unsupported(
            "دریافت عنوان پنجره فعال روی Wayland به دلیل مدل امنیتی Wayland پشتیبانی نمی‌شود."
                .to_string(),
        )),
        DisplaySession::X11 => {
            if !command_exists("xdotool") {
                return Err(PlatformError::MissingDependency(
                    "ابزار xdotool برای خواندن عنوان پنجره فعال در X11 نصب نیست.".to_string(),
                ));
            }
            run_command("xdotool", &["getactivewindow", "getwindowname"])
        }
        _ => Err(PlatformError::Unsupported(
            "خواندن عنوان پنجره فعال در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

/// Minimize, maximize, or restore the currently active window.
pub fn control_window(session: DisplaySession, action: WindowAction) -> PlatformResult<()> {
    match session {
        DisplaySession::Wayland => Err(PlatformError::Unsupported(
            "کنترل پنجره‌های دیگر روی Wayland به دلیل مدل امنیتی Wayland پشتیبانی نمی‌شود."
                .to_string(),
        )),
        DisplaySession::X11 => match action {
            WindowAction::Minimize => {
                if !command_exists("xdotool") {
                    return Err(PlatformError::MissingDependency(
                        "ابزار xdotool برای کوچک کردن پنجره در X11 نصب نیست.".to_string(),
                    ));
                }
                run_command("xdotool", &["getactivewindow", "windowminimize"])?;
                Ok(())
            }
            WindowAction::Maximize => {
                if !command_exists("wmctrl") {
                    return Err(PlatformError::MissingDependency(
                        "ابزار wmctrl برای بزرگ کردن پنجره در X11 نصب نیست.".to_string(),
                    ));
                }
                run_command(
                    "wmctrl",
                    &["-r", ":ACTIVE:", "-b", "add,maximized_vert,maximized_horz"],
                )?;
                Ok(())
            }
            WindowAction::Restore => {
                if !command_exists("wmctrl") {
                    return Err(PlatformError::MissingDependency(
                        "ابزار wmctrl برای بازگرداندن اندازه پنجره در X11 نصب نیست.".to_string(),
                    ));
                }
                run_command(
                    "wmctrl",
                    &[
                        "-r",
                        ":ACTIVE:",
                        "-b",
                        "remove,maximized_vert,maximized_horz",
                    ],
                )?;
                Ok(())
            }
        },
        _ => Err(PlatformError::Unsupported(
            "کنترل پنجره در نشست headless پشتیبانی نمی‌شود.".to_string(),
        )),
    }
}

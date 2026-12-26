//! Native Linux [`SystemBackend`] implementation.
//!
//! Integrates PipeWire (`wpctl` / `pactl`), sysfs backlight, `zbus` D-Bus
//! (`login1`, `UPower`, MPRIS), freedesktop `.desktop` discovery, Wayland/X11
//! clipboard & input helpers, XDG directories, Trash, and screenshots.

pub mod audio;
pub mod clipboard;
pub mod dbus;
pub mod desktop_apps;
pub mod display;
pub mod gui;
pub mod session;

use crate::error::{PlatformError, PlatformResult};
use crate::indexer::FileIndexer;
use crate::jalali::current_datetime_info;
use crate::types::{
    AppEntry, BatteryInfo, ClickKind, CursorPosition, DateTimeInfo, DisplaySession, FileHit,
    MediaAction, MouseButton, PlatformCapabilities, PowerAction, ScreenCapture, UiTree,
    UserFolder, WindowAction,
};
use crate::SystemBackend;
use chrono::Local;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};

/// Linux OS backend implementation.
#[derive(Debug, Clone)]
pub struct LinuxBackend {
    session: DisplaySession,
}

impl Default for LinuxBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl LinuxBackend {
    /// Create a [`LinuxBackend`] detecting the active graphical session from the environment.
    pub fn new() -> Self {
        Self {
            session: session::detect_session(),
        }
    }

    /// Create a [`LinuxBackend`] pinned to a specific [`DisplaySession`] (useful in tests).
    pub fn with_session(session: DisplaySession) -> Self {
        Self { session }
    }

    /// Return the detected [`DisplaySession`].
    pub fn session(&self) -> DisplaySession {
        self.session
    }
}

impl SystemBackend for LinuxBackend {
    fn capabilities(&self) -> PlatformCapabilities {
        PlatformCapabilities {
            os: "linux".to_string(),
            session: self.session,
            can_control_volume: audio::can_control_volume(),
            can_control_brightness: display::can_control_brightness(),
            can_control_windows: clipboard::can_control_windows(self.session),
            can_type_text: clipboard::can_type_text(self.session),
            can_read_clipboard: clipboard::can_read_clipboard(self.session),
            has_native_indexer: true,
            screen_capture: gui::can_capture_screen(self.session),
            ui_tree_inspection: gui::can_inspect_ui_tree(self.session),
            gui_input: gui::can_gui_input(self.session),
        }
    }

    fn get_volume(&self) -> PlatformResult<u8> {
        audio::get_volume()
    }

    fn set_volume(&self, percent: u8) -> PlatformResult<u8> {
        audio::set_volume(percent)
    }

    fn toggle_mute(&self) -> PlatformResult<bool> {
        audio::toggle_mute()
    }

    fn get_brightness(&self) -> PlatformResult<u8> {
        display::get_brightness()
    }

    fn set_brightness(&self, percent: u8) -> PlatformResult<u8> {
        display::set_brightness(percent)
    }

    fn lock_screen(&self) -> PlatformResult<()> {
        dbus::lock_screen()
    }

    fn power_action(&self, action: PowerAction, confirmed: bool) -> PlatformResult<()> {
        dbus::power_action(action, confirmed)
    }

    fn battery_info(&self) -> PlatformResult<BatteryInfo> {
        dbus::battery_info()
    }

    fn datetime_info(&self) -> DateTimeInfo {
        current_datetime_info()
    }

    fn get_clipboard(&self) -> PlatformResult<String> {
        clipboard::get_clipboard(self.session)
    }

    fn set_clipboard(&self, text: &str) -> PlatformResult<()> {
        clipboard::set_clipboard(self.session, text)
    }

    fn type_text(&self, text: &str) -> PlatformResult<()> {
        clipboard::type_text(self.session, text)
    }

    fn active_window_title(&self) -> PlatformResult<String> {
        clipboard::active_window_title(self.session)
    }

    fn control_window(&self, action: WindowAction) -> PlatformResult<()> {
        clipboard::control_window(self.session, action)
    }

    fn media_control(&self, action: MediaAction) -> PlatformResult<()> {
        dbus::media_control(action)
    }

    fn list_apps(&self) -> PlatformResult<Vec<AppEntry>> {
        desktop_apps::list_apps()
    }

    fn launch_app(&self, name_or_id: &str) -> PlatformResult<String> {
        desktop_apps::launch_app(name_or_id)
    }

    fn close_app(&self, name_or_id: &str, confirmed: bool) -> PlatformResult<bool> {
        desktop_apps::close_app(name_or_id, confirmed)
    }

    fn find_files(
        &self,
        query: &str,
        extension: Option<&str>,
        max_results: usize,
    ) -> PlatformResult<Vec<FileHit>> {
        if max_results == 0 {
            return Ok(Vec::new());
        }
        let roots = default_search_roots();
        let indexer = FileIndexer::new(roots.clone());
        let hits = indexer.search(query, extension, max_results)?;
        if !hits.is_empty() {
            return Ok(hits);
        }

        // Optional acceleration/fallback via `fd`/`fdfind` when installed.
        if let Some(fd_bin) = ["fd", "fdfind"].into_iter().find(|c| session::command_exists(c)) {
            return search_with_fd(fd_bin, &roots, query, extension, max_results);
        }

        Ok(hits)
    }

    fn open_path(&self, path: &Path) -> PlatformResult<()> {
        if !path.exists() {
            return Err(PlatformError::NotFound(format!(
                "مسیر پیدا نشد: {}",
                path.display()
            )));
        }
        let path_str = path.to_str().ok_or_else(|| {
            PlatformError::InvalidInput("مسیر فایل شامل کاراکتر غیر UTF-8 است.".to_string())
        })?;
        session::spawn_detached("xdg-open", &[path_str])
    }

    fn open_folder(&self, folder: UserFolder) -> PlatformResult<PathBuf> {
        let dir = resolve_user_folder(folder)?;
        if !dir.exists() {
            return Err(PlatformError::NotFound(format!(
                "پوشه کاربری پیدا نشد: {}",
                dir.display()
            )));
        }
        let dir_str = dir.to_str().ok_or_else(|| {
            PlatformError::InvalidInput("مسیر پوشه شامل کاراکتر غیر UTF-8 است.".to_string())
        })?;
        session::spawn_detached("xdg-open", &[dir_str])?;
        Ok(dir)
    }

    fn print_file(&self, path: &Path, copies: u32, confirmed: bool) -> PlatformResult<()> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(format!(
                "print_file:{}",
                path.display()
            )));
        }
        if copies == 0 {
            return Err(PlatformError::InvalidInput(
                "تعداد نسخه‌های چاپ باید حداقل ۱ باشد.".to_string(),
            ));
        }
        if !path.is_file() {
            return Err(PlatformError::NotFound(format!(
                "فایل قابل چاپ پیدا نشد: {}",
                path.display()
            )));
        }
        let path_str = path.to_str().ok_or_else(|| {
            PlatformError::InvalidInput("مسیر فایل شامل کاراکتر غیر UTF-8 است.".to_string())
        })?;
        let copies_str = copies.to_string();
        session::run_command("lp", &["-n", &copies_str, "--", path_str])?;
        Ok(())
    }

    fn open_url(&self, url: &str) -> PlatformResult<()> {
        let validated = validate_http_url(url)?;
        session::spawn_detached("xdg-open", &[validated])
    }

    fn open_settings(&self, page: Option<&str>) -> PlatformResult<()> {
        if session::command_exists("gnome-control-center") {
            let panel = page.and_then(map_gnome_settings_panel);
            return match panel {
                Some(p) => session::spawn_detached("gnome-control-center", &[p]),
                None => session::spawn_detached("gnome-control-center", &[]),
            };
        }
        if session::command_exists("systemsettings") {
            return session::spawn_detached("systemsettings", &[]);
        }
        if session::command_exists("xfce4-settings-manager") {
            return session::spawn_detached("xfce4-settings-manager", &[]);
        }
        Err(PlatformError::MissingDependency(
            "برنامه تنظیمات دسکتاپ (gnome-control-center / systemsettings / xfce4-settings-manager) پیدا نشد."
                .to_string(),
        ))
    }

    fn empty_recycle_bin(&self, confirmed: bool) -> PlatformResult<()> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(
                "empty_recycle_bin".to_string(),
            ));
        }
        let trash_dir = xdg_data_home()?.join("Trash");
        empty_trash_dir(&trash_dir)
    }

    fn take_screenshot(&self) -> PlatformResult<PathBuf> {
        let pictures_dir = resolve_user_folder(UserFolder::Pictures)
            .or_else(|_| session::home_dir().map(|h| h.join("Pictures")))?;
        let out_dir = pictures_dir.join("Mana");
        fs::create_dir_all(&out_dir)?;

        let timestamp = Local::now().format("%Y%m%d_%H%M%S");
        let out_path = out_dir.join(format!("screenshot_{timestamp}.png"));
        let out_str = out_path.to_str().ok_or_else(|| {
            PlatformError::InvalidInput("مسیر اسکرین‌شات شامل کاراکتر غیر UTF-8 است.".to_string())
        })?;

        let candidates: Vec<(&str, Vec<&str>)> = match self.session {
            DisplaySession::Wayland => vec![
                ("grim", vec![out_str]),
                ("gnome-screenshot", vec!["-f", out_str]),
                ("spectacle", vec!["-b", "-n", "-o", out_str]),
            ],
            _ => vec![
                ("gnome-screenshot", vec!["-f", out_str]),
                ("spectacle", vec!["-b", "-n", "-o", out_str]),
                ("scrot", vec![out_str]),
                ("import", vec!["-window", "root", out_str]),
                ("grim", vec![out_str]),
            ],
        };

        let mut last_err = None;
        for (tool, args) in candidates {
            if !session::command_exists(tool) {
                continue;
            }
            match session::run_command(tool, &args) {
                Ok(_) => return Ok(out_path),
                Err(err) => last_err = Some(err),
            }
        }

        if let Some(err) = last_err {
            return Err(err);
        }

        Err(PlatformError::MissingDependency(
            "هیچ ابزار اسکرین‌شاتی (grim / gnome-screenshot / spectacle / scrot / import) نصب نیست."
                .to_string(),
        ))
    }

    fn capture_screen(&self) -> PlatformResult<ScreenCapture> {
        gui::capture_screen(self.session, || self.take_screenshot())
    }

    fn inspect_ui_tree(&self, max_depth: usize, max_elements: usize) -> PlatformResult<UiTree> {
        gui::inspect_ui_tree(self.session, max_depth, max_elements)
    }

    fn get_cursor_position(&self) -> PlatformResult<CursorPosition> {
        gui::get_cursor_position(self.session)
    }

    fn click_at(
        &self,
        x: i32,
        y: i32,
        button: MouseButton,
        kind: ClickKind,
        confirmed: bool,
    ) -> PlatformResult<()> {
        gui::click_at(self.session, x, y, button, kind, confirmed)
    }

    fn scroll_at(&self, x: i32, y: i32, delta_x: i32, delta_y: i32) -> PlatformResult<()> {
        gui::scroll_at(self.session, x, y, delta_x, delta_y)
    }

    fn press_key_combo(&self, keys: &[String], confirmed: bool) -> PlatformResult<()> {
        gui::press_key_combo(self.session, keys, confirmed)
    }
}

/// Validate that a URL is a non-empty `http://` or `https://` URL without whitespace/control chars.
pub fn validate_http_url(url: &str) -> PlatformResult<&str> {
    let trimmed = url.trim();
    if !(trimmed.starts_with("http://") || trimmed.starts_with("https://")) {
        return Err(PlatformError::InvalidInput(
            "آدرس وب باید با http:// یا https:// شروع شود.".to_string(),
        ));
    }
    if trimmed.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(PlatformError::InvalidInput(
            "آدرس وب نباید شامل فاصله یا کاراکتر کنترلی باشد.".to_string(),
        ));
    }
    Ok(trimmed)
}

/// Safely empty the `files` and `info` subdirectories of a freedesktop Trash directory.
pub fn empty_trash_dir(trash_dir: &Path) -> PlatformResult<()> {
    for sub in ["files", "info"] {
        let dir = trash_dir.join(sub);
        if !dir.is_dir() {
            continue;
        }
        for entry in fs::read_dir(&dir)? {
            let entry = entry?;
            let path = entry.path();
            let file_type = entry.file_type()?;
            if file_type.is_dir() {
                fs::remove_dir_all(&path)?;
            } else {
                fs::remove_file(&path)?;
            }
        }
    }
    Ok(())
}

fn xdg_data_home() -> PlatformResult<PathBuf> {
    if let Some(val) = env::var_os("XDG_DATA_HOME").filter(|v| !v.is_empty()) {
        return Ok(PathBuf::from(val));
    }
    Ok(session::home_dir()?.join(".local/share"))
}

fn resolve_user_folder(folder: UserFolder) -> PlatformResult<PathBuf> {
    let home = session::home_dir()?;
    let (xdg_key, default_name) = match folder {
        UserFolder::Desktop => ("XDG_DESKTOP_DIR", "Desktop"),
        UserFolder::Documents => ("XDG_DOCUMENTS_DIR", "Documents"),
        UserFolder::Downloads => ("XDG_DOWNLOAD_DIR", "Downloads"),
        UserFolder::Pictures => ("XDG_PICTURES_DIR", "Pictures"),
        UserFolder::Music => ("XDG_MUSIC_DIR", "Music"),
        UserFolder::Videos => ("XDG_VIDEOS_DIR", "Videos"),
    };

    let config_file = env::var_os("XDG_CONFIG_HOME")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| home.join(".config"))
        .join("user-dirs.dirs");

    if let Ok(content) = fs::read_to_string(config_file) {
        for line in content.lines() {
            let line = line.trim();
            if let Some(val) = line.strip_prefix(xdg_key).and_then(|r| r.strip_prefix('=')) {
                let unquoted = val.trim().trim_matches('"');
                if let Some(rel) = unquoted.strip_prefix("$HOME/") {
                    return Ok(home.join(rel));
                }
                if Path::new(unquoted).is_absolute() {
                    return Ok(PathBuf::from(unquoted));
                }
            }
        }
    }

    Ok(home.join(default_name))
}

fn default_search_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    for folder in [
        UserFolder::Desktop,
        UserFolder::Documents,
        UserFolder::Downloads,
        UserFolder::Pictures,
        UserFolder::Music,
        UserFolder::Videos,
    ] {
        if let Ok(p) = resolve_user_folder(folder) {
            if p.is_dir() && !roots.contains(&p) {
                roots.push(p);
            }
        }
    }
    if roots.is_empty() {
        if let Ok(home) = session::home_dir() {
            roots.push(home);
        }
    }
    roots
}

fn search_with_fd(
    fd_bin: &str,
    roots: &[PathBuf],
    query: &str,
    extension: Option<&str>,
    max_results: usize,
) -> PlatformResult<Vec<FileHit>> {
    let max_str = max_results.to_string();
    let mut args = vec![
        "--fixed-strings".to_string(),
        "--ignore-case".to_string(),
        "--max-results".to_string(),
        max_str,
    ];
    if let Some(ext) = extension
        .map(|e| e.trim().trim_start_matches('.'))
        .filter(|e| !e.is_empty())
    {
        args.push("--extension".to_string());
        args.push(ext.to_string());
    }
    args.push(query.to_string());
    for root in roots {
        if let Some(s) = root.to_str() {
            args.push(s.to_string());
        }
    }

    let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
    let output = session::run_command(fd_bin, &arg_refs)?;
    let mut hits = Vec::new();

    for line in output.lines().take(max_results) {
        let path = PathBuf::from(line.trim());
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        let meta = fs::metadata(&path).ok();
        let size_bytes = meta.as_ref().map_or(0, |m| m.len());
        let modified_unix = meta
            .and_then(|m| m.modified().ok())
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| d.as_secs() as i64);

        hits.push(FileHit {
            path,
            name,
            size_bytes,
            modified_unix,
        });
    }

    Ok(hits)
}

fn map_gnome_settings_panel(page: &str) -> Option<&'static str> {
    match page.trim().to_lowercase().as_str() {
        "wifi" | "wi-fi" | "وای‌فای" | "وایفای" => Some("wifi"),
        "network" | "شبکه" => Some("network"),
        "bluetooth" | "بلوتوث" => Some("bluetooth"),
        "sound" | "audio" | "volume" | "صدا" => Some("sound"),
        "display" | "screen" | "brightness" | "نمایش" | "نمایشگر" => Some("display"),
        "power" | "battery" | "باتری" | "برق" => Some("power"),
        "privacy" | "حریم خصوصی" => Some("privacy"),
        "keyboard" | "کیبورد" | "صفحه‌کلید" => Some("keyboard"),
        "mouse" | "touchpad" | "ماوس" => Some("mouse"),
        "about" | "system" | "درباره" | "سیستم" => Some("system"),
        _ => None,
    }
}

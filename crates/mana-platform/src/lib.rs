//! Cross-platform OS abstraction for Mana v1.0.
//!
//! Provides a unified [`SystemBackend`] trait with native implementations for
//! Windows (`windows-rs`) and Linux (`zbus` D-Bus, PipeWire, sysfs, `.desktop`),
//! plus a fast native Rust file indexer (`indexer`) and deterministic [`MockBackend`].

pub mod error;
pub mod indexer;
pub mod input_guard;
pub mod jalali;
pub mod mock;
pub mod perception;
pub mod types;

#[cfg(target_os = "linux")]
pub mod linux;
#[cfg(target_os = "windows")]
pub mod windows;

pub use error::{PlatformError, PlatformResult};
pub use input_guard::*;
pub use mock::MockBackend;
pub use types::*;

use std::path::{Path, PathBuf};

/// Unified operating-system control interface implemented per OS.
pub trait SystemBackend: Send + Sync {
    fn capabilities(&self) -> PlatformCapabilities;

    // Audio volume
    fn get_volume(&self) -> PlatformResult<u8>;
    fn set_volume(&self, percent: u8) -> PlatformResult<u8>;
    fn toggle_mute(&self) -> PlatformResult<bool>;

    // Display brightness
    fn get_brightness(&self) -> PlatformResult<u8>;
    fn set_brightness(&self, percent: u8) -> PlatformResult<u8>;

    // Session & power
    fn lock_screen(&self) -> PlatformResult<()>;
    fn power_action(&self, action: PowerAction, confirmed: bool) -> PlatformResult<()>;
    fn battery_info(&self) -> PlatformResult<BatteryInfo>;
    fn datetime_info(&self) -> DateTimeInfo;

    // Clipboard & typing
    fn get_clipboard(&self) -> PlatformResult<String>;
    fn set_clipboard(&self, text: &str) -> PlatformResult<()>;
    fn type_text(&self, text: &str) -> PlatformResult<()>;

    // Window & media control
    fn active_window_title(&self) -> PlatformResult<String>;
    fn control_window(&self, action: WindowAction) -> PlatformResult<()>;
    fn media_control(&self, action: MediaAction) -> PlatformResult<()>;

    // Applications
    fn list_apps(&self) -> PlatformResult<Vec<AppEntry>>;
    fn launch_app(&self, name_or_id: &str) -> PlatformResult<String>;
    fn close_app(&self, name_or_id: &str, confirmed: bool) -> PlatformResult<bool>;

    // Files, URLs, settings, recycle bin, screenshots
    fn find_files(
        &self,
        query: &str,
        extension: Option<&str>,
        max_results: usize,
    ) -> PlatformResult<Vec<FileHit>>;
    fn open_path(&self, path: &Path) -> PlatformResult<()>;
    fn open_folder(&self, folder: UserFolder) -> PlatformResult<PathBuf>;
    fn print_file(&self, path: &Path, copies: u32, confirmed: bool) -> PlatformResult<()>;
    fn open_url(&self, url: &str) -> PlatformResult<()>;
    fn open_settings(&self, page: Option<&str>) -> PlatformResult<()>;
    fn empty_recycle_bin(&self, confirmed: bool) -> PlatformResult<()>;
    fn take_screenshot(&self) -> PlatformResult<PathBuf>;

    // Screen perception & GUI automation
    /// Capture the primary screen as PNG bytes (base64-encoded) with pixel dimensions.
    fn capture_screen(&self) -> PlatformResult<ScreenCapture>;

    /// Inspect the active window's accessibility tree up to `max_depth` and `max_elements`.
    ///
    /// When OS accessibility services are unavailable, returns a graceful fallback [`UiTree`]
    /// with empty `elements` rather than panicking or hanging.
    fn inspect_ui_tree(&self, max_depth: usize, max_elements: usize) -> PlatformResult<UiTree>;

    /// Return the current cursor position in screen pixels.
    fn get_cursor_position(&self) -> PlatformResult<CursorPosition>;

    /// Click at screen coordinates `(x, y)`.
    ///
    /// Safety guard: rejects negative coordinates with [`PlatformError::InvalidInput`] and
    /// strictly requires `confirmed == true` (returning [`PlatformError::ConfirmationRequired`]
    /// otherwise) so callers cannot bypass user confirmation or dry-run approval.
    fn click_at(
        &self,
        x: i32,
        y: i32,
        button: MouseButton,
        kind: ClickKind,
        confirmed: bool,
    ) -> PlatformResult<()>;

    /// Scroll at screen coordinates `(x, y)`.
    ///
    /// Convention: positive `delta_y` scrolls **down**, negative `delta_y` scrolls **up**;
    /// positive `delta_x` scrolls **right**, negative `delta_x` scrolls **left**.
    fn scroll_at(&self, x: i32, y: i32, delta_x: i32, delta_y: i32) -> PlatformResult<()>;

    /// Press a keyboard shortcut combination (e.g. `["ctrl", "c"]`).
    ///
    /// Safety guard: validates non-empty bounded key names and strictly enforces
    /// `confirmed == true` for dangerous combinations (e.g. `Alt+F4`, `Ctrl+W`, `Ctrl+Q`,
    /// `Super+L`, `Ctrl+Alt+Delete`, `Ctrl+Alt+Backspace`, `Ctrl+Alt+F1..F12`).
    fn press_key_combo(&self, keys: &[String], confirmed: bool) -> PlatformResult<()>;
}

/// Construct the native [`SystemBackend`] for the current host OS.
pub fn default_backend() -> Box<dyn SystemBackend> {
    #[cfg(target_os = "windows")]
    {
        Box::new(windows::WindowsBackend::new())
    }
    #[cfg(target_os = "linux")]
    {
        Box::new(linux::LinuxBackend::new())
    }
    #[cfg(not(any(target_os = "windows", target_os = "linux")))]
    {
        Box::new(MockBackend::new())
    }
}

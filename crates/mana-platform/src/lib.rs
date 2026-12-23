//! Cross-platform OS abstraction for Mana v1.0.
//!
//! Provides a unified [`SystemBackend`] trait with native implementations for
//! Windows (`windows-rs`) and Linux (`zbus` D-Bus, PipeWire, sysfs, `.desktop`),
//! plus a fast native Rust file indexer (`indexer`) and deterministic [`MockBackend`].

pub mod error;
pub mod indexer;
pub mod jalali;
pub mod mock;
pub mod types;

#[cfg(target_os = "linux")]
pub mod linux;
#[cfg(target_os = "windows")]
pub mod windows;

pub use error::{PlatformError, PlatformResult};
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

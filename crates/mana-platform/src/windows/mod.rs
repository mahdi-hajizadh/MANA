//! Native Windows [`SystemBackend`] implementation powered by `windows-rs`.

pub mod apps;
pub mod audio;
pub mod clipboard;
pub mod display;
pub mod gui;
pub mod helpers;
pub mod system;

use crate::error::PlatformResult;
use crate::indexer::FileIndexer;
use crate::jalali::current_datetime_info;
use crate::types::{
    AppEntry, BatteryInfo, ClickKind, CursorPosition, DateTimeInfo, DisplaySession, FileHit,
    MediaAction, MouseButton, PlatformCapabilities, PowerAction, ScreenCapture, UiTree,
    UserFolder, WindowAction,
};
use crate::SystemBackend;
use std::path::{Path, PathBuf};

/// Production Windows backend implementing [`SystemBackend`].
#[derive(Debug)]
pub struct WindowsBackend {
    indexer: FileIndexer,
}

impl Default for WindowsBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl WindowsBackend {
    pub fn new() -> Self {
        Self {
            indexer: FileIndexer::default(),
        }
    }

    pub fn with_indexer(indexer: FileIndexer) -> Self {
        Self { indexer }
    }
}

impl SystemBackend for WindowsBackend {
    fn capabilities(&self) -> PlatformCapabilities {
        PlatformCapabilities {
            os: "windows".to_string(),
            session: DisplaySession::Windows,
            can_control_volume: true,
            can_control_brightness: true,
            can_control_windows: true,
            can_type_text: true,
            can_read_clipboard: true,
            has_native_indexer: true,
            screen_capture: true,
            ui_tree_inspection: true,
            gui_input: true,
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
        tracing::debug!("windows: locking workstation");
        system::lock_screen()
    }

    fn power_action(&self, action: PowerAction, confirmed: bool) -> PlatformResult<()> {
        tracing::debug!(?action, confirmed, "windows: power action requested");
        system::power_action(action, confirmed)
    }

    fn battery_info(&self) -> PlatformResult<BatteryInfo> {
        system::battery_info()
    }

    fn datetime_info(&self) -> DateTimeInfo {
        current_datetime_info()
    }

    fn get_clipboard(&self) -> PlatformResult<String> {
        clipboard::get_clipboard()
    }

    fn set_clipboard(&self, text: &str) -> PlatformResult<()> {
        clipboard::set_clipboard(text)
    }

    fn type_text(&self, text: &str) -> PlatformResult<()> {
        clipboard::type_text(text)
    }

    fn active_window_title(&self) -> PlatformResult<String> {
        clipboard::active_window_title()
    }

    fn control_window(&self, action: WindowAction) -> PlatformResult<()> {
        clipboard::control_window(action)
    }

    fn media_control(&self, action: MediaAction) -> PlatformResult<()> {
        clipboard::media_control(action)
    }

    fn list_apps(&self) -> PlatformResult<Vec<AppEntry>> {
        apps::list_apps()
    }

    fn launch_app(&self, name_or_id: &str) -> PlatformResult<String> {
        apps::launch_app(name_or_id)
    }

    fn close_app(&self, name_or_id: &str, confirmed: bool) -> PlatformResult<bool> {
        apps::close_app(name_or_id, confirmed)
    }

    fn find_files(
        &self,
        query: &str,
        extension: Option<&str>,
        max_results: usize,
    ) -> PlatformResult<Vec<FileHit>> {
        self.indexer.search(query, extension, max_results)
    }

    fn open_path(&self, path: &Path) -> PlatformResult<()> {
        system::open_path(path)
    }

    fn open_folder(&self, folder: UserFolder) -> PlatformResult<PathBuf> {
        system::open_folder(folder)
    }

    fn print_file(&self, path: &Path, copies: u32, confirmed: bool) -> PlatformResult<()> {
        system::print_file(path, copies, confirmed)
    }

    fn open_url(&self, url: &str) -> PlatformResult<()> {
        system::open_url(url)
    }

    fn open_settings(&self, page: Option<&str>) -> PlatformResult<()> {
        system::open_settings(page)
    }

    fn empty_recycle_bin(&self, confirmed: bool) -> PlatformResult<()> {
        system::empty_recycle_bin(confirmed)
    }

    fn take_screenshot(&self) -> PlatformResult<PathBuf> {
        system::take_screenshot()
    }

    fn capture_screen(&self) -> PlatformResult<ScreenCapture> {
        gui::capture_screen()
    }

    fn inspect_ui_tree(&self, max_depth: usize, max_elements: usize) -> PlatformResult<UiTree> {
        gui::inspect_ui_tree(max_depth, max_elements)
    }

    fn get_cursor_position(&self) -> PlatformResult<CursorPosition> {
        gui::get_cursor_position()
    }

    fn click_at(
        &self,
        x: i32,
        y: i32,
        button: MouseButton,
        kind: ClickKind,
        confirmed: bool,
    ) -> PlatformResult<()> {
        gui::click_at(x, y, button, kind, confirmed)
    }

    fn scroll_at(&self, x: i32, y: i32, delta_x: i32, delta_y: i32) -> PlatformResult<()> {
        gui::scroll_at(x, y, delta_x, delta_y)
    }

    fn press_key_combo(&self, keys: &[String], confirmed: bool) -> PlatformResult<()> {
        gui::press_key_combo(keys, confirmed)
    }
}

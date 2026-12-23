use serde::{Deserialize, Serialize};
use std::path::PathBuf;

/// Detected graphical session type (especially important on Linux).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DisplaySession {
    Windows,
    X11,
    Wayland,
    Headless,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BatteryInfo {
    pub percent: Option<u8>,
    pub plugged_in: bool,
    pub available: bool,
    pub summary_fa: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DateTimeInfo {
    pub iso_local: String,
    pub jalali_year: i32,
    pub jalali_month: u32,
    pub jalali_day: u32,
    pub speakable_time_fa: String,
    pub speakable_date_fa: String,
    pub speakable_now_fa: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AppEntry {
    pub name: String,
    pub id: String,
    pub exec: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FileHit {
    pub path: PathBuf,
    pub name: String,
    pub size_bytes: u64,
    pub modified_unix: Option<i64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MediaAction {
    PlayPause,
    Next,
    Previous,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WindowAction {
    Minimize,
    Maximize,
    Restore,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PowerAction {
    Sleep,
    Shutdown,
    Restart,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UserFolder {
    Desktop,
    Documents,
    Downloads,
    Pictures,
    Music,
    Videos,
}

/// Capabilities reported by the active OS backend.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PlatformCapabilities {
    pub os: String,
    pub session: DisplaySession,
    pub can_control_volume: bool,
    pub can_control_brightness: bool,
    pub can_control_windows: bool,
    pub can_type_text: bool,
    pub can_read_clipboard: bool,
    pub has_native_indexer: bool,
}

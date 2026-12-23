use crate::error::{PlatformError, PlatformResult};
use crate::jalali::current_datetime_info;
use crate::types::{
    AppEntry, BatteryInfo, DateTimeInfo, DisplaySession, FileHit, MediaAction,
    PlatformCapabilities, PowerAction, UserFolder, WindowAction,
};
use crate::SystemBackend;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

/// Deterministic in-memory [`SystemBackend`] for automated unit and E2E tests.
#[derive(Debug)]
pub struct MockBackend {
    pub state: Mutex<MockState>,
}

#[derive(Debug, Default)]
pub struct MockState {
    pub volume: u8,
    pub muted: bool,
    pub brightness: u8,
    pub clipboard: String,
    pub active_window: String,
    pub locked: bool,
    pub apps: Vec<AppEntry>,
    pub files: Vec<FileHit>,
    pub actions_log: Vec<String>,
}

impl Default for MockBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl MockBackend {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(MockState {
                volume: 50,
                muted: false,
                brightness: 70,
                clipboard: String::new(),
                active_window: "Mana Test Window".to_string(),
                locked: false,
                apps: vec![
                    AppEntry {
                        name: "Firefox".to_string(),
                        id: "firefox".to_string(),
                        exec: Some("firefox".to_string()),
                    },
                    AppEntry {
                        name: "Google Chrome".to_string(),
                        id: "google-chrome".to_string(),
                        exec: Some("google-chrome".to_string()),
                    },
                ],
                files: vec![],
                actions_log: vec![],
            }),
        }
    }

    pub fn recorded_actions(&self) -> Vec<String> {
        self.state.lock().unwrap().actions_log.clone()
    }
}

impl SystemBackend for MockBackend {
    fn capabilities(&self) -> PlatformCapabilities {
        PlatformCapabilities {
            os: "mock".to_string(),
            session: DisplaySession::Headless,
            can_control_volume: true,
            can_control_brightness: true,
            can_control_windows: true,
            can_type_text: true,
            can_read_clipboard: true,
            has_native_indexer: true,
        }
    }

    fn get_volume(&self) -> PlatformResult<u8> {
        Ok(self.state.lock().unwrap().volume)
    }

    fn set_volume(&self, percent: u8) -> PlatformResult<u8> {
        let clamped = percent.min(100);
        let mut st = self.state.lock().unwrap();
        st.volume = clamped;
        st.actions_log.push(format!("set_volume:{clamped}"));
        Ok(clamped)
    }

    fn toggle_mute(&self) -> PlatformResult<bool> {
        let mut st = self.state.lock().unwrap();
        st.muted = !st.muted;
        let m = st.muted;
        st.actions_log.push(format!("toggle_mute:{m}"));
        Ok(m)
    }

    fn get_brightness(&self) -> PlatformResult<u8> {
        Ok(self.state.lock().unwrap().brightness)
    }

    fn set_brightness(&self, percent: u8) -> PlatformResult<u8> {
        let clamped = percent.min(100);
        let mut st = self.state.lock().unwrap();
        st.brightness = clamped;
        st.actions_log.push(format!("set_brightness:{clamped}"));
        Ok(clamped)
    }

    fn lock_screen(&self) -> PlatformResult<()> {
        let mut st = self.state.lock().unwrap();
        st.locked = true;
        st.actions_log.push("lock_screen".to_string());
        Ok(())
    }

    fn power_action(&self, action: PowerAction, confirmed: bool) -> PlatformResult<()> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(format!("{action:?}")));
        }
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("power:{action:?}"));
        Ok(())
    }

    fn battery_info(&self) -> PlatformResult<BatteryInfo> {
        Ok(BatteryInfo {
            percent: Some(85),
            plugged_in: true,
            available: true,
            summary_fa: "شارژ باتری حدود ۸۵ درصد است و به برق وصل است.".to_string(),
        })
    }

    fn datetime_info(&self) -> DateTimeInfo {
        current_datetime_info()
    }

    fn get_clipboard(&self) -> PlatformResult<String> {
        Ok(self.state.lock().unwrap().clipboard.clone())
    }

    fn set_clipboard(&self, text: &str) -> PlatformResult<()> {
        let mut st = self.state.lock().unwrap();
        st.clipboard = text.to_string();
        st.actions_log.push("set_clipboard".to_string());
        Ok(())
    }

    fn type_text(&self, text: &str) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("type_text:{text}"));
        Ok(())
    }

    fn active_window_title(&self) -> PlatformResult<String> {
        Ok(self.state.lock().unwrap().active_window.clone())
    }

    fn control_window(&self, action: WindowAction) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("window:{action:?}"));
        Ok(())
    }

    fn media_control(&self, action: MediaAction) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("media:{action:?}"));
        Ok(())
    }

    fn list_apps(&self) -> PlatformResult<Vec<AppEntry>> {
        Ok(self.state.lock().unwrap().apps.clone())
    }

    fn launch_app(&self, name_or_id: &str) -> PlatformResult<String> {
        let mut st = self.state.lock().unwrap();
        let needle = name_or_id.to_lowercase();
        let found = st
            .apps
            .iter()
            .find(|a| a.id.to_lowercase() == needle || a.name.to_lowercase().contains(&needle))
            .map(|a| a.name.clone())
            .ok_or_else(|| PlatformError::NotFound(name_or_id.to_string()))?;
        st.actions_log.push(format!("launch_app:{found}"));
        Ok(found)
    }

    fn close_app(&self, name_or_id: &str, confirmed: bool) -> PlatformResult<bool> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(format!(
                "close_app:{name_or_id}"
            )));
        }
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("close_app:{name_or_id}"));
        Ok(true)
    }

    fn find_files(
        &self,
        query: &str,
        extension: Option<&str>,
        max_results: usize,
    ) -> PlatformResult<Vec<FileHit>> {
        let q = query.to_lowercase();
        let ext = extension.map(|e| e.trim_start_matches('.').to_lowercase());
        let st = self.state.lock().unwrap();
        let hits = st
            .files
            .iter()
            .filter(|f| {
                let name_ok = q.is_empty() || f.name.to_lowercase().contains(&q);
                let ext_ok = match &ext {
                    Some(e) => f
                        .path
                        .extension()
                        .and_then(|x| x.to_str())
                        .map(|x| x.eq_ignore_ascii_case(e))
                        .unwrap_or(false),
                    None => true,
                };
                name_ok && ext_ok
            })
            .take(max_results)
            .cloned()
            .collect();
        Ok(hits)
    }

    fn open_path(&self, path: &Path) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("open_path:{}", path.display()));
        Ok(())
    }

    fn open_folder(&self, folder: UserFolder) -> PlatformResult<PathBuf> {
        let p = PathBuf::from(format!("/mock/{folder:?}"));
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("open_folder:{folder:?}"));
        Ok(p)
    }

    fn print_file(&self, path: &Path, copies: u32, confirmed: bool) -> PlatformResult<()> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(format!(
                "print_file:{}",
                path.display()
            )));
        }
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("print_file:{}:{copies}", path.display()));
        Ok(())
    }

    fn open_url(&self, url: &str) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("open_url:{url}"));
        Ok(())
    }

    fn open_settings(&self, page: Option<&str>) -> PlatformResult<()> {
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push(format!("open_settings:{}", page.unwrap_or("")));
        Ok(())
    }

    fn empty_recycle_bin(&self, confirmed: bool) -> PlatformResult<()> {
        if !confirmed {
            return Err(PlatformError::ConfirmationRequired(
                "empty_recycle_bin".to_string(),
            ));
        }
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push("empty_recycle_bin".to_string());
        Ok(())
    }

    fn take_screenshot(&self) -> PlatformResult<PathBuf> {
        let p = PathBuf::from("/mock/Pictures/Mana/screenshot.png");
        self.state
            .lock()
            .unwrap()
            .actions_log
            .push("take_screenshot".to_string());
        Ok(p)
    }
}

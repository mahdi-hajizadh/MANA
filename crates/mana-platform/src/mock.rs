use crate::error::{PlatformError, PlatformResult};
use crate::jalali::current_datetime_info;
use crate::perception::{
    check_click_safety, check_key_combo_safety, encode_base64, truncate_ui_elements,
    validate_coordinates,
};
use crate::types::{
    AppEntry, BatteryInfo, ClickKind, CursorPosition, DateTimeInfo, DisplaySession, FileHit,
    MediaAction, MouseButton, PlatformCapabilities, PowerAction, ScreenCapture, UiBounds,
    UiElement, UiTree, UserFolder, WindowAction,
};
use crate::SystemBackend;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

/// Minimal valid 1×1 transparent RGBA PNG used by [`MockBackend::new`].
const MOCK_PNG_1X1: &[u8] = &[
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, // signature
    0x00, 0x00, 0x00, 0x0d, b'I', b'H', b'D', b'R', // IHDR
    0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, // 1x1
    0x08, 0x06, 0x00, 0x00, 0x00, 0x1f, 0x15, 0xc4, 0x89, // 8-bit RGBA + CRC
    0x00, 0x00, 0x00, 0x0a, b'I', b'D', b'A', b'T', // IDAT
    0x78, 0x9c, 0x63, 0x00, 0x01, 0x00, 0x00, 0x05, 0x00, 0x01, 0x0d, 0x0a, 0x2d, 0xb4,
    0x00, 0x00, 0x00, 0x00, b'I', b'E', b'N', b'D', 0xae, 0x42, 0x60, 0x82, // IEND
];

/// Deterministic in-memory [`SystemBackend`] for automated unit and E2E tests.
#[derive(Debug)]
pub struct MockBackend {
    pub state: Mutex<MockState>,
}

#[derive(Debug)]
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
    pub screen_capture: ScreenCapture,
    pub ui_tree: UiTree,
    pub cursor_position: CursorPosition,
    pub recorded_clicks: Vec<(i32, i32, MouseButton, ClickKind)>,
    pub recorded_scrolls: Vec<(i32, i32, i32, i32)>,
    pub recorded_key_combos: Vec<Vec<String>>,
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
                screen_capture: ScreenCapture {
                    width: 1,
                    height: 1,
                    mime_type: "image/png".to_string(),
                    png_base64: encode_base64(MOCK_PNG_1X1),
                    saved_path: Some(PathBuf::from("/mock/Pictures/Mana/screenshot.png")),
                },
                ui_tree: UiTree {
                    app_name: "MockApp".to_string(),
                    window_title: "Mana Test Window".to_string(),
                    screen_width: 1920,
                    screen_height: 1080,
                    elements: vec![
                        UiElement {
                            id: "el_0".to_string(),
                            role: "push button".to_string(),
                            name: "OK".to_string(),
                            value: None,
                            bounds: Some(UiBounds {
                                x: 100,
                                y: 200,
                                width: 80,
                                height: 32,
                            }),
                            enabled: true,
                            focused: false,
                            children_count: 0,
                        },
                        UiElement {
                            id: "el_1".to_string(),
                            role: "text".to_string(),
                            name: "Search".to_string(),
                            value: Some("mana".to_string()),
                            bounds: Some(UiBounds {
                                x: 200,
                                y: 200,
                                width: 240,
                                height: 32,
                            }),
                            enabled: true,
                            focused: true,
                            children_count: 0,
                        },
                    ],
                    truncated: false,
                },
                cursor_position: CursorPosition { x: 0, y: 0 },
                recorded_clicks: vec![],
                recorded_scrolls: vec![],
                recorded_key_combos: vec![],
            }),
        }
    }

    pub fn recorded_actions(&self) -> Vec<String> {
        self.state.lock().unwrap().actions_log.clone()
    }

    pub fn recorded_clicks(&self) -> Vec<(i32, i32, MouseButton, ClickKind)> {
        self.state.lock().unwrap().recorded_clicks.clone()
    }

    pub fn recorded_scrolls(&self) -> Vec<(i32, i32, i32, i32)> {
        self.state.lock().unwrap().recorded_scrolls.clone()
    }

    pub fn recorded_key_combos(&self) -> Vec<Vec<String>> {
        self.state.lock().unwrap().recorded_key_combos.clone()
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
            screen_capture: true,
            ui_tree_inspection: true,
            gui_input: true,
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

    fn capture_screen(&self) -> PlatformResult<ScreenCapture> {
        let mut st = self.state.lock().unwrap();
        st.actions_log.push("capture_screen".to_string());
        Ok(st.screen_capture.clone())
    }

    fn inspect_ui_tree(&self, max_depth: usize, max_elements: usize) -> PlatformResult<UiTree> {
        let mut st = self.state.lock().unwrap();
        st.actions_log
            .push(format!("inspect_ui_tree:{max_depth}:{max_elements}"));
        let (elements, hit_cap) = truncate_ui_elements(st.ui_tree.elements.clone(), max_elements);
        Ok(UiTree {
            app_name: st.ui_tree.app_name.clone(),
            window_title: st.ui_tree.window_title.clone(),
            screen_width: st.ui_tree.screen_width,
            screen_height: st.ui_tree.screen_height,
            elements,
            truncated: st.ui_tree.truncated || hit_cap,
        })
    }

    fn get_cursor_position(&self) -> PlatformResult<CursorPosition> {
        Ok(self.state.lock().unwrap().cursor_position)
    }

    fn click_at(
        &self,
        x: i32,
        y: i32,
        button: MouseButton,
        kind: ClickKind,
        confirmed: bool,
    ) -> PlatformResult<()> {
        check_click_safety(x, y, confirmed)?;
        let mut st = self.state.lock().unwrap();
        st.cursor_position = CursorPosition { x, y };
        st.recorded_clicks.push((x, y, button, kind));
        st.actions_log
            .push(format!("click_at:{x}:{y}:{button:?}:{kind:?}"));
        Ok(())
    }

    fn scroll_at(&self, x: i32, y: i32, delta_x: i32, delta_y: i32) -> PlatformResult<()> {
        validate_coordinates(x, y)?;
        let mut st = self.state.lock().unwrap();
        st.cursor_position = CursorPosition { x, y };
        st.recorded_scrolls.push((x, y, delta_x, delta_y));
        st.actions_log
            .push(format!("scroll_at:{x}:{y}:{delta_x}:{delta_y}"));
        Ok(())
    }

    fn press_key_combo(&self, keys: &[String], confirmed: bool) -> PlatformResult<()> {
        check_key_combo_safety(keys, confirmed)?;
        let mut st = self.state.lock().unwrap();
        st.recorded_key_combos.push(keys.to_vec());
        st.actions_log
            .push(format!("press_key_combo:{}", keys.join("+")));
        Ok(())
    }
}

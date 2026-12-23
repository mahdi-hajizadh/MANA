//! Windows application discovery (Start Menu `.lnk` scan), launching, and closing.

use crate::error::{PlatformError, PlatformResult};
use crate::types::AppEntry;
use crate::windows::helpers::{
    find_best_app_index, is_blocked_shortcut_name, match_app_alias, normalize_text,
    strip_app_filler,
};
use crate::windows::system::{known_folder_by_id, shell_execute};
use std::collections::HashSet;
use std::path::PathBuf;
use walkdir::WalkDir;
use windows::core::PWSTR;
use windows::Win32::Foundation::{CloseHandle, BOOL, HANDLE, HWND, LPARAM, TRUE};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, TerminateProcess, PROCESS_NAME_WIN32,
    PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE,
};
use windows::Win32::UI::Shell::{FOLDERID_CommonPrograms, FOLDERID_Programs};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, IsWindowVisible,
    SW_SHOWNORMAL,
};

fn start_menu_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    for guid in [&FOLDERID_CommonPrograms, &FOLDERID_Programs] {
        if let Ok(path) = known_folder_by_id(guid) {
            if path.is_dir() {
                roots.push(path);
            }
        }
    }
    if roots.is_empty() {
        if let Some(pd) = std::env::var_os("ProgramData") {
            let p = PathBuf::from(pd)
                .join("Microsoft")
                .join("Windows")
                .join("Start Menu")
                .join("Programs");
            if p.is_dir() {
                roots.push(p);
            }
        }
        if let Some(appdata) = std::env::var_os("APPDATA") {
            let p = PathBuf::from(appdata)
                .join("Microsoft")
                .join("Windows")
                .join("Start Menu")
                .join("Programs");
            if p.is_dir() {
                roots.push(p);
            }
        }
    }
    roots
}

pub fn list_apps() -> PlatformResult<Vec<AppEntry>> {
    let mut apps = Vec::new();
    let mut seen_names = HashSet::new();

    for root in start_menu_roots() {
        for entry_res in WalkDir::new(root).follow_links(false).max_depth(6) {
            let Ok(entry) = entry_res else {
                continue;
            };
            if !entry.file_type().is_file() {
                continue;
            }
            let path = entry.path();
            let is_lnk = path
                .extension()
                .and_then(|s| s.to_str())
                .map(|s| s.eq_ignore_ascii_case("lnk"))
                .unwrap_or(false);
            if !is_lnk {
                continue;
            }
            let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let name = stem.trim();
            if name.is_empty() || is_blocked_shortcut_name(name) {
                continue;
            }
            if !seen_names.insert(name.to_lowercase()) {
                continue;
            }
            let full_path = path.to_string_lossy().to_string();
            apps.push(AppEntry {
                name: name.to_string(),
                id: full_path.clone(),
                exec: Some(full_path),
            });
        }
    }

    apps.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
    Ok(apps)
}

pub fn launch_app(name_or_id: &str) -> PlatformResult<String> {
    let apps = list_apps()?;
    let pairs: Vec<(String, String)> = apps
        .iter()
        .map(|a| (a.name.clone(), a.id.clone()))
        .collect();

    if let Some(idx) = find_best_app_index(name_or_id, &pairs) {
        let app = &apps[idx];
        shell_execute(None, &app.id, None, SW_SHOWNORMAL)?;
        return Ok(app.name.clone());
    }

    Err(PlatformError::NotFound(format!(
        "برنامه «{name_or_id}» پیدا نشد."
    )))
}

struct CloseContext {
    needles: Vec<String>,
    self_pid: u32,
    closed_pids: HashSet<u32>,
}

struct ProcessHandleGuard(HANDLE);

impl Drop for ProcessHandleGuard {
    fn drop(&mut self) {
        if !self.0.is_invalid() {
            unsafe {
                let _ = CloseHandle(self.0);
            }
        }
    }
}

fn read_window_title(hwnd: HWND) -> String {
    let len = unsafe { GetWindowTextLengthW(hwnd) };
    if len <= 0 {
        return String::new();
    }
    let mut buf = vec![0u16; (len as usize) + 1];
    let copied = unsafe { GetWindowTextW(hwnd, &mut buf) };
    if copied <= 0 {
        return String::new();
    }
    String::from_utf16_lossy(&buf[..copied as usize])
}

fn read_process_image_stem(handle: HANDLE) -> String {
    let mut buf = vec![0u16; 1024];
    let mut size = buf.len() as u32;
    let ok = unsafe {
        QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut size)
    };
    if ok.is_err() || size == 0 {
        return String::new();
    }
    let path_str = String::from_utf16_lossy(&buf[..size as usize]);
    PathBuf::from(path_str)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or_default()
        .to_string()
}

unsafe extern "system" fn enum_close_callback(hwnd: HWND, lparam: LPARAM) -> BOOL {
    let ctx = &mut *(lparam.0 as *mut CloseContext);
    if !IsWindowVisible(hwnd).as_bool() {
        return TRUE;
    }

    let mut pid: u32 = 0;
    GetWindowThreadProcessId(hwnd, Some(&mut pid));
    if pid == 0 || pid == ctx.self_pid || ctx.closed_pids.contains(&pid) {
        return TRUE;
    }

    let Ok(proc_handle) = OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE,
        false,
        pid,
    ) else {
        return TRUE;
    };
    let guard = ProcessHandleGuard(proc_handle);

    let title_norm = normalize_text(&read_window_title(hwnd));
    let exe_norm = normalize_text(&read_process_image_stem(guard.0));

    let matched = ctx.needles.iter().any(|needle| {
        (!exe_norm.is_empty() && (exe_norm == *needle || exe_norm.contains(needle)))
            || (!title_norm.is_empty() && title_norm.contains(needle))
    });

    if matched && TerminateProcess(guard.0, 0).is_ok() {
        ctx.closed_pids.insert(pid);
    }
    TRUE
}

pub fn close_app(name_or_id: &str, confirmed: bool) -> PlatformResult<bool> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!(
            "close_app:{name_or_id}"
        )));
    }

    let raw_norm = normalize_text(name_or_id);
    if raw_norm.is_empty() {
        return Err(PlatformError::InvalidInput(
            "نام برنامه برای بستن خالی است.".to_string(),
        ));
    }

    let stripped = strip_app_filler(&raw_norm);
    let mut needles = Vec::new();
    if let Some(alias) = match_app_alias(&raw_norm)
        .or_else(|| (!stripped.is_empty()).then(|| match_app_alias(&stripped)).flatten())
    {
        needles.push(normalize_text(alias));
    }
    if !stripped.is_empty() {
        needles.push(stripped);
    }
    needles.push(raw_norm);

    let mut ctx = CloseContext {
        needles,
        self_pid: std::process::id(),
        closed_pids: HashSet::new(),
    };

    unsafe {
        let _ = EnumWindows(
            Some(enum_close_callback),
            LPARAM((&mut ctx as *mut CloseContext) as isize),
        );
    }

    Ok(!ctx.closed_pids.is_empty())
}

//! Windows session, power, battery, known folders, ShellExecute, recycle bin,
//! printing, and GDI screenshot capture.

use crate::error::{PlatformError, PlatformResult};
use crate::types::{BatteryInfo, PowerAction, UserFolder};
use crate::windows::helpers::{
    build_bmp_bytes, format_battery_summary_fa, map_settings_uri, validate_http_url,
};
use chrono::Local;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use windows::core::{GUID, HSTRING, PCWSTR};
use windows::Win32::Foundation::{BOOLEAN, HWND};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits,
    ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HBITMAP, HDC,
    HGDIOBJ, SRCCOPY,
};
use windows::Win32::System::Com::CoTaskMemFree;
use windows::Win32::System::Power::{GetSystemPowerStatus, SetSuspendState, SYSTEM_POWER_STATUS};
use windows::Win32::System::Shutdown::LockWorkStation;
use windows::Win32::UI::Shell::{
    SHEmptyRecycleBinW, SHGetKnownFolderPath, ShellExecuteW, FOLDERID_Desktop, FOLDERID_Documents,
    FOLDERID_Downloads, FOLDERID_Music, FOLDERID_Pictures, FOLDERID_Videos, KF_FLAG_DEFAULT,
    SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetSystemMetrics, SHOW_WINDOW_CMD, SM_CXSCREEN, SM_CYSCREEN, SW_SHOWNORMAL,
};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub fn lock_screen() -> PlatformResult<()> {
    unsafe { LockWorkStation() }
        .map_err(|e| PlatformError::OsError(format!("LockWorkStation failed: {e}")))
}

pub fn power_action(action: PowerAction, confirmed: bool) -> PlatformResult<()> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!("{action:?}")));
    }

    match action {
        PowerAction::Sleep => {
            let ok = unsafe { SetSuspendState(BOOLEAN(0), BOOLEAN(1), BOOLEAN(0)) };
            if ok.0 == 0 {
                return Err(PlatformError::OsError(
                    "SetSuspendState failed to suspend the system".to_string(),
                ));
            }
            Ok(())
        }
        PowerAction::Shutdown | PowerAction::Restart => {
            let flag = match action {
                PowerAction::Shutdown => "/s",
                PowerAction::Restart => "/r",
                PowerAction::Sleep => unreachable!(),
            };
            Command::new("shutdown")
                .args([flag, "/t", "3"])
                .creation_flags(CREATE_NO_WINDOW)
                .spawn()
                .map_err(|e| PlatformError::OsError(format!("shutdown.exe failed: {e}")))?;
            Ok(())
        }
    }
}

pub fn battery_info() -> PlatformResult<BatteryInfo> {
    let mut status = SYSTEM_POWER_STATUS::default();
    unsafe { GetSystemPowerStatus(&mut status) }
        .map_err(|e| PlatformError::OsError(format!("GetSystemPowerStatus failed: {e}")))?;

    let plugged_in = status.ACLineStatus == 1;
    let (available, percent) = if status.BatteryLifePercent == 255 {
        (false, None)
    } else {
        (true, Some(status.BatteryLifePercent.min(100)))
    };

    Ok(BatteryInfo {
        percent,
        plugged_in,
        available,
        summary_fa: format_battery_summary_fa(percent, plugged_in),
    })
}

pub fn known_folder_by_id(id: &GUID) -> PlatformResult<PathBuf> {
    let pwstr = unsafe { SHGetKnownFolderPath(id, KF_FLAG_DEFAULT, None) }
        .map_err(|e| PlatformError::OsError(format!("SHGetKnownFolderPath failed: {e}")))?;
    let path_res = unsafe { pwstr.to_string() };
    unsafe {
        CoTaskMemFree(Some(pwstr.0.cast()));
    }
    let path = path_res
        .map_err(|e| PlatformError::OsError(format!("Invalid UTF-16 known folder path: {e}")))?;
    Ok(PathBuf::from(path))
}

pub fn resolve_user_folder(folder: UserFolder) -> PlatformResult<PathBuf> {
    let (guid, fallback_sub) = match folder {
        UserFolder::Desktop => (&FOLDERID_Desktop, "Desktop"),
        UserFolder::Documents => (&FOLDERID_Documents, "Documents"),
        UserFolder::Downloads => (&FOLDERID_Downloads, "Downloads"),
        UserFolder::Pictures => (&FOLDERID_Pictures, "Pictures"),
        UserFolder::Music => (&FOLDERID_Music, "Music"),
        UserFolder::Videos => (&FOLDERID_Videos, "Videos"),
    };

    if let Ok(path) = known_folder_by_id(guid) {
        if path.exists() {
            return Ok(path);
        }
    }

    if let Some(profile) = std::env::var_os("USERPROFILE") {
        let fallback = PathBuf::from(profile).join(fallback_sub);
        if fallback.exists() {
            return Ok(fallback);
        }
    }

    Err(PlatformError::NotFound(format!(
        "پوشه {fallback_sub} پیدا نشد."
    )))
}

pub fn shell_execute(
    operation: Option<&str>,
    file: &str,
    parameters: Option<&str>,
    show_cmd: SHOW_WINDOW_CMD,
) -> PlatformResult<()> {
    let op_h = operation.map(HSTRING::from);
    let file_h = HSTRING::from(file);
    let params_h = parameters.map(HSTRING::from);

    let op_ptr = op_h
        .as_ref()
        .map(|s| PCWSTR(s.as_ptr()))
        .unwrap_or_else(PCWSTR::null);
    let params_ptr = params_h
        .as_ref()
        .map(|s| PCWSTR(s.as_ptr()))
        .unwrap_or_else(PCWSTR::null);

    let res = unsafe {
        ShellExecuteW(
            HWND::default(),
            op_ptr,
            PCWSTR(file_h.as_ptr()),
            params_ptr,
            PCWSTR::null(),
            show_cmd,
        )
    };

    let code = res.0 as isize;
    if code <= 32 {
        return Err(PlatformError::OsError(format!(
            "ShellExecuteW failed with code {code} for '{file}'"
        )));
    }
    Ok(())
}

pub fn open_path(path: &Path) -> PlatformResult<()> {
    if !path.exists() {
        return Err(PlatformError::NotFound(path.display().to_string()));
    }
    shell_execute(Some("open"), &path.to_string_lossy(), None, SW_SHOWNORMAL)
}

pub fn open_folder(folder: UserFolder) -> PlatformResult<PathBuf> {
    let path = resolve_user_folder(folder)?;
    shell_execute(Some("open"), &path.to_string_lossy(), None, SW_SHOWNORMAL)?;
    Ok(path)
}

pub fn print_file(path: &Path, copies: u32, confirmed: bool) -> PlatformResult<()> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!(
            "print_file:{}",
            path.display()
        )));
    }
    if !path.is_file() {
        return Err(PlatformError::NotFound(path.display().to_string()));
    }
    let count = copies.clamp(1, 20);
    let path_str = path.to_string_lossy();
    for _ in 0..count {
        shell_execute(Some("print"), &path_str, None, SW_SHOWNORMAL)?;
    }
    Ok(())
}

pub fn open_url(url: &str) -> PlatformResult<()> {
    let safe_url = validate_http_url(url).map_err(PlatformError::InvalidInput)?;
    shell_execute(Some("open"), &safe_url, None, SW_SHOWNORMAL)
}

pub fn open_settings(page: Option<&str>) -> PlatformResult<()> {
    let uri = map_settings_uri(page);
    shell_execute(Some("open"), uri, None, SW_SHOWNORMAL)
}

pub fn empty_recycle_bin(confirmed: bool) -> PlatformResult<()> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(
            "empty_recycle_bin".to_string(),
        ));
    }
    let flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND;
    unsafe { SHEmptyRecycleBinW(HWND::default(), PCWSTR::null(), flags) }
        .map_err(|e| PlatformError::OsError(format!("SHEmptyRecycleBinW failed: {e}")))
}

struct ScreenDcGuard(HDC);

impl Drop for ScreenDcGuard {
    fn drop(&mut self) {
        if !self.0.is_invalid() {
            unsafe {
                let _ = ReleaseDC(HWND::default(), self.0);
            }
        }
    }
}

struct MemDcGuard(HDC);

impl Drop for MemDcGuard {
    fn drop(&mut self) {
        if !self.0.is_invalid() {
            unsafe {
                let _ = DeleteDC(self.0);
            }
        }
    }
}

struct BitmapGuard(HBITMAP);

impl Drop for BitmapGuard {
    fn drop(&mut self) {
        if !self.0.is_invalid() {
            unsafe {
                let _ = DeleteObject(HGDIOBJ(self.0.0));
            }
        }
    }
}

struct SelectedObjectGuard {
    hdc: HDC,
    prev: HGDIOBJ,
}

impl Drop for SelectedObjectGuard {
    fn drop(&mut self) {
        if !self.prev.is_invalid() {
            unsafe {
                let _ = SelectObject(self.hdc, self.prev);
            }
        }
    }
}

pub fn take_screenshot() -> PlatformResult<PathBuf> {
    let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
    let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
    if width <= 0 || height <= 0 {
        return Err(PlatformError::OsError(
            "ابعاد صفحه‌نمایش برای اسکرین‌شات نامعتبر است.".to_string(),
        ));
    }

    let screen_dc = ScreenDcGuard(unsafe { GetDC(HWND::default()) });
    if screen_dc.0.is_invalid() {
        return Err(PlatformError::OsError("GetDC failed".to_string()));
    }
    let mem_dc = MemDcGuard(unsafe { CreateCompatibleDC(screen_dc.0) });
    if mem_dc.0.is_invalid() {
        return Err(PlatformError::OsError(
            "CreateCompatibleDC failed".to_string(),
        ));
    }
    let bitmap = BitmapGuard(unsafe { CreateCompatibleBitmap(screen_dc.0, width, height) });
    if bitmap.0.is_invalid() {
        return Err(PlatformError::OsError(
            "CreateCompatibleBitmap failed".to_string(),
        ));
    }
    let prev = unsafe { SelectObject(mem_dc.0, HGDIOBJ(bitmap.0.0)) };
    let _selected = SelectedObjectGuard {
        hdc: mem_dc.0,
        prev,
    };

    unsafe { BitBlt(mem_dc.0, 0, 0, width, height, screen_dc.0, 0, 0, SRCCOPY) }
        .map_err(|e| PlatformError::OsError(format!("BitBlt failed: {e}")))?;

    let mut bmi = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: width,
            biHeight: height, // positive = bottom-up DIB
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB.0,
            biSizeImage: 0,
            biXPelsPerMeter: 0,
            biYPelsPerMeter: 0,
            biClrUsed: 0,
            biClrImportant: 0,
        },
        bmiColors: [Default::default(); 1],
    };

    let byte_len = (width as usize)
        .checked_mul(height as usize)
        .and_then(|px| px.checked_mul(4))
        .ok_or_else(|| PlatformError::OsError("Screenshot buffer overflow".to_string()))?;
    let mut pixels = vec![0u8; byte_len];

    let rows = unsafe {
        GetDIBits(
            mem_dc.0,
            bitmap.0,
            0,
            height as u32,
            Some(pixels.as_mut_ptr().cast()),
            &mut bmi,
            DIB_RGB_COLORS,
        )
    };
    if rows == 0 {
        return Err(PlatformError::OsError("GetDIBits failed".to_string()));
    }

    let bmp_bytes = build_bmp_bytes(width as u32, height as u32, &pixels)
        .map_err(PlatformError::OsError)?;

    let pictures = resolve_user_folder(UserFolder::Pictures)?;
    let out_dir = pictures.join("Mana");
    std::fs::create_dir_all(&out_dir)?;
    let filename = format!("screenshot_{}.bmp", Local::now().format("%Y%m%d_%H%M%S"));
    let out_path = out_dir.join(filename);
    std::fs::write(&out_path, bmp_bytes)?;
    Ok(out_path)
}

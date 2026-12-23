//! 64-bit safe Win32 clipboard, Unicode `SendInput`, window control, and media keys.

use crate::error::{PlatformError, PlatformResult};
use crate::types::{MediaAction, WindowAction};
use windows::Win32::Foundation::{GlobalFree, HANDLE, HGLOBAL, HWND};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, GetClipboardData, OpenClipboard, SetClipboardData,
};
use windows::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock, GMEM_MOVEABLE};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE,
    VIRTUAL_KEY, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PLAY_PAUSE, VK_MEDIA_PREV_TRACK,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, GetWindowTextLengthW, GetWindowTextW, ShowWindow, SW_MAXIMIZE,
    SW_MINIMIZE, SW_RESTORE,
};

const CF_UNICODETEXT: u32 = 13;

struct ClipboardGuard;

impl ClipboardGuard {
    fn open() -> PlatformResult<Self> {
        unsafe { OpenClipboard(HWND::default()) }
            .map_err(|e| PlatformError::OsError(format!("OpenClipboard failed: {e}")))?;
        Ok(Self)
    }
}

impl Drop for ClipboardGuard {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseClipboard();
        }
    }
}

struct GlobalLockGuard {
    handle: HGLOBAL,
    ptr: *mut core::ffi::c_void,
}

impl GlobalLockGuard {
    fn lock(handle: HGLOBAL) -> PlatformResult<Self> {
        let ptr = unsafe { GlobalLock(handle) };
        if ptr.is_null() {
            return Err(PlatformError::OsError("GlobalLock failed".to_string()));
        }
        Ok(Self { handle, ptr })
    }
}

impl Drop for GlobalLockGuard {
    fn drop(&mut self) {
        unsafe {
            let _ = GlobalUnlock(self.handle);
        }
    }
}

struct OwnedGlobalMem {
    handle: Option<HGLOBAL>,
}

impl OwnedGlobalMem {
    fn alloc_moveable(bytes: usize) -> PlatformResult<Self> {
        let handle = unsafe { GlobalAlloc(GMEM_MOVEABLE, bytes) }
            .map_err(|e| PlatformError::OsError(format!("GlobalAlloc failed: {e}")))?;
        Ok(Self {
            handle: Some(handle),
        })
    }

    fn handle(&self) -> HGLOBAL {
        self.handle.unwrap_or(HGLOBAL(std::ptr::null_mut()))
    }

    fn leak(mut self) -> HGLOBAL {
        self.handle.take().unwrap_or(HGLOBAL(std::ptr::null_mut()))
    }
}

impl Drop for OwnedGlobalMem {
    fn drop(&mut self) {
        if let Some(handle) = self.handle.take() {
            if !handle.is_invalid() {
                unsafe {
                    // Win32 GlobalFree returns NULL on success, which windows-rs surfaces as Err.
                    let _ = GlobalFree(handle);
                }
            }
        }
    }
}

pub fn get_clipboard() -> PlatformResult<String> {
    let _clip = ClipboardGuard::open()?;
    let Ok(raw_handle) = (unsafe { GetClipboardData(CF_UNICODETEXT) }) else {
        return Ok(String::new());
    };
    let hglobal = HGLOBAL(raw_handle.0);
    if hglobal.is_invalid() {
        return Ok(String::new());
    }

    let size_bytes = unsafe { GlobalSize(hglobal) };
    let max_u16 = size_bytes / std::mem::size_of::<u16>();
    if max_u16 == 0 {
        return Ok(String::new());
    }

    let locked = GlobalLockGuard::lock(hglobal)?;
    let slice = unsafe { std::slice::from_raw_parts(locked.ptr.cast::<u16>(), max_u16) };
    let len = slice.iter().position(|&c| c == 0).unwrap_or(max_u16);
    Ok(String::from_utf16_lossy(&slice[..len]))
}

pub fn set_clipboard(text: &str) -> PlatformResult<()> {
    let _clip = ClipboardGuard::open()?;
    unsafe { EmptyClipboard() }
        .map_err(|e| PlatformError::OsError(format!("EmptyClipboard failed: {e}")))?;

    let utf16: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
    let byte_len = utf16.len() * std::mem::size_of::<u16>();
    let mem = OwnedGlobalMem::alloc_moveable(byte_len)?;

    {
        let locked = GlobalLockGuard::lock(mem.handle())?;
        unsafe {
            std::ptr::copy_nonoverlapping(utf16.as_ptr().cast::<u8>(), locked.ptr.cast::<u8>(), byte_len);
        }
    }

    let handle = mem.handle();
    unsafe { SetClipboardData(CF_UNICODETEXT, HANDLE(handle.0)) }
        .map_err(|e| PlatformError::OsError(format!("SetClipboardData failed: {e}")))?;

    // Ownership transferred to Windows clipboard on success.
    let _ = mem.leak();
    Ok(())
}

pub fn type_text(text: &str) -> PlatformResult<()> {
    if text.is_empty() {
        return Ok(());
    }

    let mut inputs = Vec::with_capacity(text.len() * 2);
    for unit in text.encode_utf16() {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(0),
                    wScan: unit,
                    dwFlags: KEYEVENTF_UNICODE,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(0),
                    wScan: unit,
                    dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
    }

    send_inputs(&inputs)
}

pub fn media_control(action: MediaAction) -> PlatformResult<()> {
    let vk = match action {
        MediaAction::PlayPause => VK_MEDIA_PLAY_PAUSE,
        MediaAction::Next => VK_MEDIA_NEXT_TRACK,
        MediaAction::Previous => VK_MEDIA_PREV_TRACK,
    };

    let inputs = [
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: Default::default(),
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        },
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: KEYEVENTF_KEYUP,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        },
    ];

    send_inputs(&inputs)
}

fn send_inputs(inputs: &[INPUT]) -> PlatformResult<()> {
    let sent = unsafe { SendInput(inputs, std::mem::size_of::<INPUT>() as i32) };
    if sent as usize != inputs.len() {
        return Err(PlatformError::OsError(format!(
            "SendInput only delivered {sent} of {} events",
            inputs.len()
        )));
    }
    Ok(())
}

pub fn active_window_title() -> PlatformResult<String> {
    let hwnd = unsafe { GetForegroundWindow() };
    if hwnd.is_invalid() {
        return Ok(String::new());
    }
    let len = unsafe { GetWindowTextLengthW(hwnd) };
    if len <= 0 {
        return Ok(String::new());
    }
    let mut buf = vec![0u16; (len as usize) + 1];
    let copied = unsafe { GetWindowTextW(hwnd, &mut buf) };
    if copied <= 0 {
        return Ok(String::new());
    }
    Ok(String::from_utf16_lossy(&buf[..copied as usize])
        .trim()
        .to_string())
}

pub fn control_window(action: WindowAction) -> PlatformResult<()> {
    let hwnd = unsafe { GetForegroundWindow() };
    if hwnd.is_invalid() {
        return Err(PlatformError::NotFound(
            "پنجره فعالی برای کنترل پیدا نشد.".to_string(),
        ));
    }
    let cmd = match action {
        WindowAction::Minimize => SW_MINIMIZE,
        WindowAction::Maximize => SW_MAXIMIZE,
        WindowAction::Restore => SW_RESTORE,
    };
    unsafe {
        let _ = ShowWindow(hwnd, cmd);
    }
    Ok(())
}

//! Core Audio volume control via `IAudioEndpointVolume` and `MMDeviceEnumerator`.

use crate::error::{PlatformError, PlatformResult};
use crate::windows::helpers::clamp_percent;
use windows::Win32::Foundation::{BOOL, RPC_E_CHANGED_MODE, S_FALSE, S_OK};
use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
use windows::Win32::Media::Audio::{eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_ALL, COINIT_MULTITHREADED,
};

struct ComGuard {
    should_uninit: bool,
}

impl ComGuard {
    fn init() -> PlatformResult<Self> {
        let hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        if hr == S_OK || hr == S_FALSE {
            Ok(Self {
                should_uninit: true,
            })
        } else if hr == RPC_E_CHANGED_MODE {
            // COM is already initialized on this thread in another apartment (e.g. STA).
            Ok(Self {
                should_uninit: false,
            })
        } else {
            Err(PlatformError::OsError(format!(
                "CoInitializeEx failed: {hr:?}"
            )))
        }
    }
}

impl Drop for ComGuard {
    fn drop(&mut self) {
        if self.should_uninit {
            unsafe {
                CoUninitialize();
            }
        }
    }
}

fn with_endpoint_volume<T>(f: impl FnOnce(&IAudioEndpointVolume) -> PlatformResult<T>) -> PlatformResult<T> {
    let _com = ComGuard::init()?;
    let enumerator: IMMDeviceEnumerator =
        unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL) }
            .map_err(|e| PlatformError::OsError(format!("MMDeviceEnumerator failed: {e}")))?;
    let device = unsafe { enumerator.GetDefaultAudioEndpoint(eRender, eConsole) }
        .map_err(|e| PlatformError::NotFound(format!("No default audio output device: {e}")))?;
    let endpoint: IAudioEndpointVolume = unsafe { device.Activate(CLSCTX_ALL, None) }
        .map_err(|e| PlatformError::OsError(format!("IAudioEndpointVolume failed: {e}")))?;
    f(&endpoint)
}

pub fn get_volume() -> PlatformResult<u8> {
    with_endpoint_volume(|ep| {
        let scalar = unsafe { ep.GetMasterVolumeLevelScalar() }
            .map_err(|e| PlatformError::OsError(format!("GetMasterVolumeLevelScalar failed: {e}")))?;
        Ok((scalar.clamp(0.0, 1.0) * 100.0).round() as u8)
    })
}

pub fn set_volume(percent: u8) -> PlatformResult<u8> {
    let clamped = clamp_percent(percent);
    let scalar = f32::from(clamped) / 100.0;
    with_endpoint_volume(|ep| {
        unsafe { ep.SetMasterVolumeLevelScalar(scalar, std::ptr::null()) }
            .map_err(|e| PlatformError::OsError(format!("SetMasterVolumeLevelScalar failed: {e}")))?;
        Ok(clamped)
    })
}

pub fn toggle_mute() -> PlatformResult<bool> {
    with_endpoint_volume(|ep| {
        let current = unsafe { ep.GetMute() }
            .map_err(|e| PlatformError::OsError(format!("GetMute failed: {e}")))?;
        let next = !current.as_bool();
        unsafe { ep.SetMute(BOOL::from(next), std::ptr::null()) }
            .map_err(|e| PlatformError::OsError(format!("SetMute failed: {e}")))?;
        Ok(next)
    })
}

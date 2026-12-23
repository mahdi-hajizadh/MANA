//! Physical monitor brightness control via DXVA2 DDC/CI.

use crate::error::{PlatformError, PlatformResult};
use crate::windows::helpers::clamp_percent;
use windows::Win32::Devices::Display::{
    DestroyPhysicalMonitors, GetMonitorBrightness, GetNumberOfPhysicalMonitorsFromHMONITOR,
    GetPhysicalMonitorsFromHMONITOR, SetMonitorBrightness, PHYSICAL_MONITOR,
};
use windows::Win32::Foundation::HWND;
use windows::Win32::Graphics::Gdi::{MonitorFromWindow, MONITOR_DEFAULTTOPRIMARY};

struct PhysicalMonitorsGuard {
    monitors: Vec<PHYSICAL_MONITOR>,
}

impl Drop for PhysicalMonitorsGuard {
    fn drop(&mut self) {
        if !self.monitors.is_empty() {
            unsafe {
                let _ = DestroyPhysicalMonitors(&self.monitors);
            }
        }
    }
}

fn with_primary_monitor<T>(
    f: impl FnOnce(&PHYSICAL_MONITOR) -> PlatformResult<T>,
) -> PlatformResult<T> {
    let hmonitor = unsafe { MonitorFromWindow(HWND::default(), MONITOR_DEFAULTTOPRIMARY) };
    if hmonitor.is_invalid() {
        return Err(PlatformError::Unsupported(
            "مانیتور فیزیکی اصلی شناسایی نشد.".to_string(),
        ));
    }

    let mut count: u32 = 0;
    unsafe { GetNumberOfPhysicalMonitorsFromHMONITOR(hmonitor, &mut count) }.map_err(|e| {
        PlatformError::Unsupported(format!("خواندن اطلاعات مانیتور پشتیبانی نمی‌شود: {e}"))
    })?;

    if count == 0 {
        return Err(PlatformError::Unsupported(
            "هیچ مانیتور فیزیکی برای کنترل روشنایی پیدا نشد.".to_string(),
        ));
    }

    let mut guard = PhysicalMonitorsGuard {
        monitors: vec![PHYSICAL_MONITOR::default(); count as usize],
    };

    unsafe { GetPhysicalMonitorsFromHMONITOR(hmonitor, &mut guard.monitors) }.map_err(|e| {
        PlatformError::Unsupported(format!("دسترسی به مانیتور فیزیکی ممکن نشد: {e}"))
    })?;

    f(&guard.monitors[0])
}

pub fn get_brightness() -> PlatformResult<u8> {
    with_primary_monitor(|mon| {
        let (mut min, mut current, mut max) = (0u32, 0u32, 0u32);
        let ok = unsafe { GetMonitorBrightness(mon.hPhysicalMonitor, &mut min, &mut current, &mut max) };
        if ok == 0 || max <= min {
            return Err(PlatformError::Unsupported(
                "این نمایشگر از کنترل روشنایی DDC/CI پشتیبانی نمی‌کند.".to_string(),
            ));
        }
        let ratio = (current.saturating_sub(min) as f64) / ((max - min) as f64);
        Ok((ratio.clamp(0.0, 1.0) * 100.0).round() as u8)
    })
}

pub fn set_brightness(percent: u8) -> PlatformResult<u8> {
    let clamped = clamp_percent(percent);
    with_primary_monitor(|mon| {
        let (mut min, mut _current, mut max) = (0u32, 0u32, 0u32);
        let ok = unsafe {
            GetMonitorBrightness(mon.hPhysicalMonitor, &mut min, &mut _current, &mut max)
        };
        if ok == 0 || max <= min {
            return Err(PlatformError::Unsupported(
                "این نمایشگر از کنترل روشنایی DDC/CI پشتیبانی نمی‌کند.".to_string(),
            ));
        }
        let target = min + (((max - min) as f64) * (f64::from(clamped) / 100.0)).round() as u32;
        let target = target.clamp(min, max);
        let set_ok = unsafe { SetMonitorBrightness(mon.hPhysicalMonitor, target) };
        if set_ok == 0 {
            return Err(PlatformError::Unsupported(
                "تغییر روشنایی روی این نمایشگر پشتیبانی نمی‌شود.".to_string(),
            ));
        }
        Ok(clamped)
    })
}

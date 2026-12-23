//! Display brightness control via `/sys/class/backlight/*` with `brightnessctl` fallback.

use crate::error::{PlatformError, PlatformResult};
use crate::linux::session::{command_exists, run_command};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

/// Default Linux backlight sysfs directory.
pub const BACKLIGHT_SYSFS_DIR: &str = "/sys/class/backlight";

/// Check whether a backlight sysfs entry or `brightnessctl` is available.
pub fn can_control_brightness() -> bool {
    first_backlight_device(Path::new(BACKLIGHT_SYSFS_DIR)).is_some()
        || command_exists("brightnessctl")
}

/// Read the first available backlight device percentage from `base_dir`.
pub fn read_backlight_from_dir(base_dir: &Path) -> PlatformResult<u8> {
    let device = first_backlight_device(base_dir).ok_or_else(|| {
        PlatformError::Unsupported(
            "هیچ کنترل‌کننده روشنایی (backlight) برای نمایشگر پیدا نشد.".to_string(),
        )
    })?;

    let current = read_u64_file(&device.join("brightness"))?;
    let max = read_u64_file(&device.join("max_brightness"))?;
    if max == 0 {
        return Err(PlatformError::OsError(
            "مقدار max_brightness نمایشگر صفر است.".to_string(),
        ));
    }

    let percent = ((current as f64 / max as f64) * 100.0)
        .round()
        .clamp(0.0, 100.0) as u8;
    Ok(percent)
}

/// Write brightness percentage (`0..=100`) to the first backlight device in `base_dir`.
pub fn write_backlight_to_dir(base_dir: &Path, percent: u8) -> PlatformResult<u8> {
    let clamped = percent.min(100);
    let device = first_backlight_device(base_dir).ok_or_else(|| {
        PlatformError::Unsupported(
            "هیچ کنترل‌کننده روشنایی (backlight) برای نمایشگر پیدا نشد.".to_string(),
        )
    })?;

    let max = read_u64_file(&device.join("max_brightness"))?;
    if max == 0 {
        return Err(PlatformError::OsError(
            "مقدار max_brightness نمایشگر صفر است.".to_string(),
        ));
    }

    let raw = ((f64::from(clamped) / 100.0) * max as f64)
        .round()
        .clamp(0.0, max as f64) as u64;

    let path = device.join("brightness");
    fs::write(&path, format!("{raw}\n")).map_err(|err| {
        if err.kind() == ErrorKind::PermissionDenied {
            PlatformError::PermissionDenied(
                "دسترسی نوشتن به /sys/class/backlight وجود ندارد. ابزار brightnessctl یا مجوز گروه video لازم است."
                    .to_string(),
            )
        } else {
            PlatformError::Io(err)
        }
    })?;

    Ok(clamped)
}

/// Parse current and max integer strings reported by `brightnessctl g` / `brightnessctl m`.
pub fn parse_brightnessctl_ratio(current: &str, max: &str) -> PlatformResult<u8> {
    let cur_val: u64 = current.trim().parse().map_err(|_| {
        PlatformError::OsError(format!(
            "مقدار روشنایی نامعتبر از brightnessctl: «{}»",
            current.trim()
        ))
    })?;
    let max_val: u64 = max.trim().parse().map_err(|_| {
        PlatformError::OsError(format!(
            "مقدار حداکثر روشنایی نامعتبر از brightnessctl: «{}»",
            max.trim()
        ))
    })?;
    if max_val == 0 {
        return Err(PlatformError::OsError(
            "مقدار حداکثر روشنایی brightnessctl صفر است.".to_string(),
        ));
    }
    Ok(((cur_val as f64 / max_val as f64) * 100.0)
        .round()
        .clamp(0.0, 100.0) as u8)
}

/// Read current display brightness percentage (`0..=100`).
pub fn get_brightness() -> PlatformResult<u8> {
    match read_backlight_from_dir(Path::new(BACKLIGHT_SYSFS_DIR)) {
        Ok(pct) => Ok(pct),
        Err(sysfs_err) => {
            if command_exists("brightnessctl") {
                let current = run_command("brightnessctl", &["get"])?;
                let max = run_command("brightnessctl", &["max"])?;
                parse_brightnessctl_ratio(&current, &max)
            } else {
                Err(sysfs_err)
            }
        }
    }
}

/// Set display brightness percentage (clamped to `0..=100`).
pub fn set_brightness(percent: u8) -> PlatformResult<u8> {
    let clamped = percent.min(100);
    match write_backlight_to_dir(Path::new(BACKLIGHT_SYSFS_DIR), clamped) {
        Ok(pct) => Ok(pct),
        Err(sysfs_err) => {
            if command_exists("brightnessctl") {
                let arg = format!("{clamped}%");
                run_command("brightnessctl", &["set", &arg])?;
                Ok(clamped)
            } else {
                Err(sysfs_err)
            }
        }
    }
}

fn first_backlight_device(base_dir: &Path) -> Option<PathBuf> {
    let mut entries: Vec<PathBuf> = fs::read_dir(base_dir)
        .ok()?
        .filter_map(|e| e.ok().map(|entry| entry.path()))
        .filter(|p| p.join("brightness").exists() && p.join("max_brightness").exists())
        .collect();
    entries.sort();
    entries.into_iter().next()
}

fn read_u64_file(path: &Path) -> PlatformResult<u64> {
    let raw = fs::read_to_string(path).map_err(|err| {
        if err.kind() == ErrorKind::PermissionDenied {
            PlatformError::PermissionDenied(format!("اجازه خواندن «{}» وجود ندارد.", path.display()))
        } else {
            PlatformError::Io(err)
        }
    })?;
    raw.trim().parse::<u64>().map_err(|_| {
        PlatformError::OsError(format!(
            "مقدار عددی نامعتبر در «{}»: «{}»",
            path.display(),
            raw.trim()
        ))
    })
}

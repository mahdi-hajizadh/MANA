//! Linux D-Bus integration via `zbus::blocking`: login1, UPower (with sysfs fallback), and MPRIS.

use crate::error::{PlatformError, PlatformResult};
use crate::jalali::to_persian_digits;
use crate::linux::session::{command_exists, run_command};
use crate::types::{BatteryInfo, MediaAction, PowerAction};
use std::fs;
use std::path::Path;
use zbus::blocking::{Connection, Proxy};

const POWER_SUPPLY_SYSFS_DIR: &str = "/sys/class/power_supply";

/// Format a natural Persian summary sentence for battery state.
pub fn format_battery_summary_fa(percent: Option<u8>, plugged_in: bool, available: bool) -> String {
    if !available {
        return "این دستگاه باتری ندارد و به برق متصل است.".to_string();
    }
    let power_state = if plugged_in {
        "به برق وصل است"
    } else {
        "روی باتری است"
    };
    match percent {
        Some(pct) => {
            let pct_fa = to_persian_digits(&pct.to_string());
            format!("شارژ باتری حدود {pct_fa} درصد است و {power_state}.")
        }
        None => format!("وضعیت دقیق درصد باتری در دسترس نیست و دستگاه {power_state}."),
    }
}

/// Lock the active user session(s) via `org.freedesktop.login1` with `loginctl` fallback.
pub fn lock_screen() -> PlatformResult<()> {
    if lock_via_login1().is_ok() {
        return Ok(());
    }
    if command_exists("loginctl") {
        run_command("loginctl", &["lock-session"])?;
        return Ok(());
    }
    Err(PlatformError::MissingDependency(
        "سرویس org.freedesktop.login1 یا ابزار loginctl برای قفل صفحه یافت نشد.".to_string(),
    ))
}

fn lock_via_login1() -> PlatformResult<()> {
    let conn = Connection::system().map_err(|e| PlatformError::OsError(e.to_string()))?;
    let proxy = Proxy::new(
        &conn,
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
    )
    .map_err(|e| PlatformError::OsError(e.to_string()))?;
    proxy
        .call::<_, _, ()>("LockSessions", &())
        .map_err(|e| PlatformError::OsError(e.to_string()))
}

/// Execute a power action via `org.freedesktop.login1`, strictly enforcing `confirmed`.
pub fn power_action(action: PowerAction, confirmed: bool) -> PlatformResult<()> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!("{action:?}")));
    }

    let (dbus_method, systemctl_arg) = match action {
        PowerAction::Sleep => ("Suspend", "suspend"),
        PowerAction::Shutdown => ("PowerOff", "poweroff"),
        PowerAction::Restart => ("Reboot", "reboot"),
    };

    if power_via_login1(dbus_method).is_ok() {
        return Ok(());
    }

    if command_exists("systemctl") {
        run_command("systemctl", &[systemctl_arg])?;
        return Ok(());
    }

    Err(PlatformError::MissingDependency(format!(
        "سرویس org.freedesktop.login1 یا systemctl برای {action:?} در دسترس نیست."
    )))
}

fn power_via_login1(method: &str) -> PlatformResult<()> {
    let conn = Connection::system().map_err(|e| PlatformError::OsError(e.to_string()))?;
    let proxy = Proxy::new(
        &conn,
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
    )
    .map_err(|e| PlatformError::OsError(e.to_string()))?;
    proxy
        .call::<_, _, ()>(method, &(true,))
        .map_err(|e| PlatformError::OsError(e.to_string()))
}

/// Read battery information from `org.freedesktop.UPower` with sysfs fallback.
pub fn battery_info() -> PlatformResult<BatteryInfo> {
    if let Ok(info) = battery_via_upower() {
        return Ok(info);
    }
    read_battery_from_sysfs(Path::new(POWER_SUPPLY_SYSFS_DIR))
}

fn battery_via_upower() -> PlatformResult<BatteryInfo> {
    let conn = Connection::system().map_err(|e| PlatformError::OsError(e.to_string()))?;
    let proxy = Proxy::new(
        &conn,
        "org.freedesktop.UPower",
        "/org/freedesktop/UPower/devices/DisplayDevice",
        "org.freedesktop.UPower.Device",
    )
    .map_err(|e| PlatformError::OsError(e.to_string()))?;

    let is_present = proxy.get_property::<bool>("IsPresent").unwrap_or(false);
    if !is_present {
        return Ok(BatteryInfo {
            percent: None,
            plugged_in: true,
            available: false,
            summary_fa: format_battery_summary_fa(None, true, false),
        });
    }

    let pct = proxy
        .get_property::<f64>("Percentage")
        .ok()
        .filter(|v| v.is_finite())
        .map(|v| v.round().clamp(0.0, 100.0) as u8);

    // UPower Device State: 1 = Charging, 4 = Fully charged, 5 = Pending charge
    let state = proxy.get_property::<u32>("State").unwrap_or(0);
    let plugged_in = matches!(state, 1 | 4 | 5);

    Ok(BatteryInfo {
        percent: pct,
        plugged_in,
        available: true,
        summary_fa: format_battery_summary_fa(pct, plugged_in, true),
    })
}

/// Read battery info directly from a sysfs-style `power_supply` directory.
pub fn read_battery_from_sysfs(base_dir: &Path) -> PlatformResult<BatteryInfo> {
    let entries = match fs::read_dir(base_dir) {
        Ok(rd) => rd,
        Err(_) => {
            return Ok(BatteryInfo {
                percent: None,
                plugged_in: true,
                available: false,
                summary_fa: format_battery_summary_fa(None, true, false),
            });
        }
    };

    let mut battery_dirs = Vec::new();
    let mut ac_online = false;

    for entry in entries.flatten() {
        let path = entry.path();
        let name = entry.file_name().to_string_lossy().to_string();
        let dev_type = fs::read_to_string(path.join("type"))
            .map(|s| s.trim().to_ascii_lowercase())
            .unwrap_or_default();

        if name.starts_with("BAT") || dev_type == "battery" {
            battery_dirs.push(path);
        } else if (dev_type == "mains" || name.starts_with("AC"))
            && fs::read_to_string(path.join("online"))
                .map(|s| s.trim() == "1")
                .unwrap_or(false)
        {
            ac_online = true;
        }
    }

    battery_dirs.sort();
    let Some(bat_dir) = battery_dirs.first() else {
        return Ok(BatteryInfo {
            percent: None,
            plugged_in: true,
            available: false,
            summary_fa: format_battery_summary_fa(None, true, false),
        });
    };

    let percent = fs::read_to_string(bat_dir.join("capacity"))
        .ok()
        .and_then(|s| s.trim().parse::<u8>().ok())
        .map(|v| v.min(100));

    let status = fs::read_to_string(bat_dir.join("status"))
        .map(|s| s.trim().to_ascii_lowercase())
        .unwrap_or_default();

    let plugged_in = ac_online || matches!(status.as_str(), "charging" | "full" | "not charging");

    Ok(BatteryInfo {
        percent,
        plugged_in,
        available: true,
        summary_fa: format_battery_summary_fa(percent, plugged_in, true),
    })
}

/// Control active media players via MPRIS D-Bus with `playerctl` fallback.
pub fn media_control(action: MediaAction) -> PlatformResult<()> {
    let (mpris_method, playerctl_cmd) = match action {
        MediaAction::PlayPause => ("PlayPause", "play-pause"),
        MediaAction::Next => ("Next", "next"),
        MediaAction::Previous => ("Previous", "previous"),
    };

    if media_via_mpris(mpris_method).is_ok() {
        return Ok(());
    }

    if command_exists("playerctl") {
        run_command("playerctl", &[playerctl_cmd])?;
        return Ok(());
    }

    Err(PlatformError::NotFound(
        "هیچ پخش‌کننده رسانه فعال (MPRIS) پیدا نشد و ابزار playerctl نیز نصب نیست.".to_string(),
    ))
}

fn media_via_mpris(method: &str) -> PlatformResult<()> {
    let conn = Connection::session().map_err(|e| PlatformError::OsError(e.to_string()))?;
    let dbus_proxy = Proxy::new(
        &conn,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
    )
    .map_err(|e| PlatformError::OsError(e.to_string()))?;

    let names: Vec<String> = dbus_proxy
        .call("ListNames", &())
        .map_err(|e| PlatformError::OsError(e.to_string()))?;

    let mut players: Vec<String> = names
        .into_iter()
        .filter(|n| n.starts_with("org.mpris.MediaPlayer2."))
        .collect();
    players.sort();

    let Some(bus_name) = players.first() else {
        return Err(PlatformError::NotFound(
            "هیچ پخش‌کننده MPRIS فعالی یافت نشد.".to_string(),
        ));
    };

    let player_proxy = Proxy::new(
        &conn,
        bus_name.as_str(),
        "/org/mpris/MediaPlayer2",
        "org.mpris.MediaPlayer2.Player",
    )
    .map_err(|e| PlatformError::OsError(e.to_string()))?;

    player_proxy
        .call::<_, _, ()>(method, &())
        .map_err(|e| PlatformError::OsError(e.to_string()))
}

//! Audio volume control via PipeWire (`wpctl`) with PulseAudio (`pactl`) fallback.

use crate::error::{PlatformError, PlatformResult};
use crate::linux::session::{command_exists, run_command};

/// Parsed volume state returned by `wpctl get-volume`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct VolumeState {
    pub percent: u8,
    pub muted: bool,
}

/// Check whether a supported audio control CLI (`wpctl` or `pactl`) is installed.
pub fn can_control_volume() -> bool {
    command_exists("wpctl") || command_exists("pactl")
}

/// Parse `wpctl get-volume @DEFAULT_AUDIO_SINK@` output.
///
/// Examples:
/// - `"Volume: 0.45"` -> `VolumeState { percent: 45, muted: false }`
/// - `"Volume: 1.00 [MUTED]"` -> `VolumeState { percent: 100, muted: true }`
pub fn parse_wpctl_volume(output: &str) -> PlatformResult<VolumeState> {
    let trimmed = output.trim();
    if trimmed.is_empty() {
        return Err(PlatformError::OsError(
            "خروجی wpctl خالی است.".to_string(),
        ));
    }

    let after_label = trimmed
        .lines()
        .find_map(|line| {
            let line = line.trim();
            let lower = line.to_ascii_lowercase();
            lower
                .strip_prefix("volume:")
                .map(|_| line[line.find(':').map_or(0, |i| i + 1)..].trim())
        })
        .ok_or_else(|| {
            PlatformError::OsError(format!("قالب خروجی wpctl نامعتبر است: «{trimmed}»"))
        })?;

    let mut tokens = after_label.split_whitespace();
    let ratio_token = tokens.next().ok_or_else(|| {
        PlatformError::OsError(format!("مقدار صدا در خروجی wpctl یافت نشد: «{trimmed}»"))
    })?;

    let ratio: f64 = ratio_token.parse().map_err(|_| {
        PlatformError::OsError(format!("عدد صدای نامعتبر در خروجی wpctl: «{ratio_token}»"))
    })?;
    if !ratio.is_finite() || ratio < 0.0 {
        return Err(PlatformError::OsError(format!(
            "مقدار صدای نامعتبر در خروجی wpctl: «{ratio_token}»"
        )));
    }

    let percent = (ratio * 100.0).round().clamp(0.0, 100.0) as u8;
    let muted = after_label.to_ascii_uppercase().contains("[MUTED]");

    Ok(VolumeState { percent, muted })
}

/// Parse `pactl get-sink-volume @DEFAULT_SINK@` output to extract the first channel percentage.
pub fn parse_pactl_volume(output: &str) -> PlatformResult<u8> {
    for token in output.split_whitespace() {
        if let Some(num) = token.strip_suffix('%') {
            if let Ok(val) = num.parse::<u32>() {
                return Ok(val.min(100) as u8);
            }
        }
    }
    Err(PlatformError::OsError(format!(
        "درصد صدا در خروجی pactl یافت نشد: «{}»",
        output.trim()
    )))
}

/// Parse `pactl get-sink-mute @DEFAULT_SINK@` output (`Mute: yes` / `Mute: no`).
pub fn parse_pactl_mute(output: &str) -> PlatformResult<bool> {
    let lower = output.trim().to_ascii_lowercase();
    if lower.contains("yes") {
        Ok(true)
    } else if lower.contains("no") {
        Ok(false)
    } else {
        Err(PlatformError::OsError(format!(
            "وضعیت بی‌صدا در خروجی pactl نامعتبر است: «{}»",
            output.trim()
        )))
    }
}

/// Query current default output volume and mute status.
pub fn get_volume_state() -> PlatformResult<VolumeState> {
    if command_exists("wpctl") {
        match run_command("wpctl", &["get-volume", "@DEFAULT_AUDIO_SINK@"]) {
            Ok(out) => return parse_wpctl_volume(&out),
            Err(err) if !command_exists("pactl") => return Err(err),
            Err(_) => {}
        }
    }

    if command_exists("pactl") {
        let vol_out = run_command("pactl", &["get-sink-volume", "@DEFAULT_SINK@"])?;
        let percent = parse_pactl_volume(&vol_out)?;
        let muted = run_command("pactl", &["get-sink-mute", "@DEFAULT_SINK@"])
            .ok()
            .and_then(|s| parse_pactl_mute(&s).ok())
            .unwrap_or(false);
        return Ok(VolumeState { percent, muted });
    }

    Err(PlatformError::MissingDependency(
        "wpctl یا pactl برای کنترل صدا نصب نیست.".to_string(),
    ))
}

/// Return current default output volume percentage (`0..=100`).
pub fn get_volume() -> PlatformResult<u8> {
    Ok(get_volume_state()?.percent)
}

/// Set default output volume percentage (clamped to `0..=100`).
pub fn set_volume(percent: u8) -> PlatformResult<u8> {
    let clamped = percent.min(100);
    if command_exists("wpctl") {
        let ratio = format!("{:.2}", f64::from(clamped) / 100.0);
        match run_command("wpctl", &["set-volume", "@DEFAULT_AUDIO_SINK@", &ratio]) {
            Ok(_) => return Ok(clamped),
            Err(err) if !command_exists("pactl") => return Err(err),
            Err(_) => {}
        }
    }

    if command_exists("pactl") {
        let arg = format!("{clamped}%");
        run_command("pactl", &["set-sink-volume", "@DEFAULT_SINK@", &arg])?;
        return Ok(clamped);
    }

    Err(PlatformError::MissingDependency(
        "wpctl یا pactl برای تغییر صدا نصب نیست.".to_string(),
    ))
}

/// Toggle mute on the default output sink and return the resulting muted flag.
pub fn toggle_mute() -> PlatformResult<bool> {
    if command_exists("wpctl") {
        match run_command("wpctl", &["set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"]) {
            Ok(_) => {
                let state = get_volume_state()?;
                return Ok(state.muted);
            }
            Err(err) if !command_exists("pactl") => return Err(err),
            Err(_) => {}
        }
    }

    if command_exists("pactl") {
        run_command("pactl", &["set-sink-mute", "@DEFAULT_SINK@", "toggle"])?;
        let mute_out = run_command("pactl", &["get-sink-mute", "@DEFAULT_SINK@"])?;
        return parse_pactl_mute(&mute_out);
    }

    Err(PlatformError::MissingDependency(
        "wpctl یا pactl برای قطع و وصل صدا نصب نیست.".to_string(),
    ))
}

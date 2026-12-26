//! Pure-Rust double-tap kill-switch detector (e.g. double-tap `Esc` to abort immediately).

use serde::{Deserialize, Serialize};
use std::time::Instant;

/// Configuration for [`KillSwitchDetector`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct KillSwitchConfig {
    /// Target key name matched case-insensitively (e.g. `"Escape"` or `"Esc"`).
    pub key: String,
    /// Maximum elapsed time (in milliseconds, inclusive) between two taps to trigger.
    pub window_ms: u64,
    /// Minimum elapsed time (in milliseconds) between two taps; shorter gaps are ignored
    /// as key repeat or contact bounce.
    pub min_interval_ms: u64,
    /// Whether the kill switch detector is enabled.
    pub enabled: bool,
}

impl Default for KillSwitchConfig {
    fn default() -> Self {
        Self {
            key: "Escape".to_string(),
            window_ms: 800,
            min_interval_ms: 0,
            enabled: true,
        }
    }
}

/// Tracks double-taps of a configured cancel key within a rolling time window.
///
/// Supports deterministic injected timestamps (`*_at_ms` / `*_at`) for reliable unit testing
/// as well as wall-clock convenience methods (`record_tap` / `record_key`).
#[derive(Debug, Clone)]
pub struct KillSwitchDetector {
    config: KillSwitchConfig,
    normalized_key: String,
    last_tap_ms: Option<u64>,
    origin: Option<Instant>,
}

impl KillSwitchDetector {
    /// Creates a detector with the provided configuration.
    pub fn new(config: KillSwitchConfig) -> Self {
        let normalized_key = normalize_key_name(&config.key);
        Self {
            config,
            normalized_key,
            last_tap_ms: None,
            origin: None,
        }
    }

    /// Creates a detector for double-tap `Escape` with a custom window in milliseconds.
    pub fn with_window_ms(window_ms: u64) -> Self {
        Self::new(KillSwitchConfig {
            window_ms,
            ..Default::default()
        })
    }

    /// Active detector configuration.
    pub fn config(&self) -> &KillSwitchConfig {
        &self.config
    }

    /// Replaces the active configuration and clears any pending first tap.
    pub fn set_config(&mut self, config: KillSwitchConfig) {
        self.normalized_key = normalize_key_name(&config.key);
        self.config = config;
        self.reset();
    }

    /// Clears any pending first tap state.
    pub fn reset(&mut self) {
        self.last_tap_ms = None;
    }

    /// Returns `true` if a first tap is currently buffered waiting for a second tap.
    pub fn has_pending_tap(&self) -> bool {
        self.last_tap_ms.is_some()
    }

    /// Returns `true` if a pending first tap has expired relative to `now_ms`.
    pub fn is_expired_at_ms(&self, now_ms: u64) -> bool {
        match self.last_tap_ms {
            Some(prev) => now_ms < prev || (now_ms - prev) > self.config.window_ms,
            None => false,
        }
    }

    /// Records a tap of the target cancel key at the given monotonic timestamp in milliseconds.
    ///
    /// Returns `true` if this tap completed a double-tap within `config.window_ms` (and resets
    /// internal state so a third quick tap does not re-trigger immediately).
    pub fn record_tap_at_ms(&mut self, timestamp_ms: u64) -> bool {
        if !self.config.enabled {
            self.last_tap_ms = None;
            return false;
        }

        let Some(prev_ms) = self.last_tap_ms else {
            self.last_tap_ms = Some(timestamp_ms);
            return false;
        };

        // Guard against non-monotonic timestamps by re-anchoring on the new tap.
        if timestamp_ms < prev_ms {
            self.last_tap_ms = Some(timestamp_ms);
            return false;
        }

        let elapsed = timestamp_ms - prev_ms;
        if elapsed < self.config.min_interval_ms {
            // Ignore bounce / OS auto-repeat; keep the original tap timestamp.
            return false;
        }

        if elapsed <= self.config.window_ms {
            self.last_tap_ms = None;
            return true;
        }

        // Previous tap expired; treat this tap as the start of a new double-tap window.
        self.last_tap_ms = Some(timestamp_ms);
        false
    }

    /// Records a press of `key` at the given monotonic timestamp in milliseconds.
    ///
    /// Any non-matching key clears a pending first tap so unrelated key sequences do not
    /// cause false positives.
    pub fn record_key_at_ms(&mut self, key: &str, timestamp_ms: u64) -> bool {
        if !self.config.enabled {
            self.last_tap_ms = None;
            return false;
        }

        if normalize_key_name(key) != self.normalized_key {
            self.last_tap_ms = None;
            return false;
        }

        self.record_tap_at_ms(timestamp_ms)
    }

    /// Records a tap of the target cancel key using an injected [`Instant`].
    pub fn record_tap_at(&mut self, now: Instant) -> bool {
        let now_ms = self.instant_to_ms(now);
        self.record_tap_at_ms(now_ms)
    }

    /// Records a press of `key` using an injected [`Instant`].
    pub fn record_key_at(&mut self, key: &str, now: Instant) -> bool {
        let now_ms = self.instant_to_ms(now);
        self.record_key_at_ms(key, now_ms)
    }

    /// Records a tap of the target cancel key using `Instant::now()`.
    pub fn record_tap(&mut self) -> bool {
        self.record_tap_at(Instant::now())
    }

    /// Records a press of `key` using `Instant::now()`.
    pub fn record_key(&mut self, key: &str) -> bool {
        self.record_key_at(key, Instant::now())
    }

    fn instant_to_ms(&mut self, now: Instant) -> u64 {
        let origin = *self.origin.get_or_insert(now);
        if now < origin {
            self.origin = Some(now);
            self.last_tap_ms = None;
            return 0;
        }
        now.duration_since(origin)
            .as_millis()
            .min(u128::from(u64::MAX)) as u64
    }
}

impl Default for KillSwitchDetector {
    fn default() -> Self {
        Self::new(KillSwitchConfig::default())
    }
}

/// Normalizes key names so `"Esc"`, `"esc"`, `"ESCAPE"`, and `"Escape"` compare identically.
fn normalize_key_name(key: &str) -> String {
    let trimmed = key.trim().to_ascii_lowercase();
    if trimmed == "esc" {
        "escape".to_string()
    } else {
        trimmed
    }
}

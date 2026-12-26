use mana_platform::{
    probe_global_escape_capability, CursorPosition, GlobalEscapeCapability, GlobalEscapeMonitor,
    InputGuardStatus, MouseOverrideConfig, MouseOverrideEvent, MouseOverrideGuard,
    RisingEdgeTracker, XinputXi2EscapeParser,
};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

fn assert_serde_bounds<T: serde::Serialize + serde::de::DeserializeOwned>() {}

#[test]
fn mouse_override_default_config_matches_spec() {
    let cfg = MouseOverrideConfig::default();
    assert!(cfg.enabled);
    assert_eq!(cfg.threshold_px, 45);
    assert_eq!(cfg.grace_after_agent_move_ms, 150);

    assert_serde_bounds::<MouseOverrideConfig>();
    assert_serde_bounds::<MouseOverrideEvent>();
}

#[test]
fn mouse_override_inactive_and_disabled_never_trigger() {
    let mut guard = MouseOverrideGuard::new(MouseOverrideConfig::default());
    assert!(!guard.is_active());
    assert_eq!(guard.check_cursor(CursorPosition { x: 500, y: 500 }, 0), None);
    guard.record_agent_move(CursorPosition { x: 100, y: 100 }, 10);
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 900, y: 900 }, 500),
        None
    );

    guard.begin_workflow(CursorPosition { x: 100, y: 100 });
    assert!(guard.is_active());
    guard.set_config(MouseOverrideConfig {
        enabled: false,
        threshold_px: 10,
        grace_after_agent_move_ms: 0,
    });
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 800, y: 800 }, 1000),
        None
    );
    assert!(guard.is_active());
}

#[test]
fn mouse_override_threshold_and_single_shot_disarm_and_rearm() {
    let mut guard = MouseOverrideGuard::new(MouseOverrideConfig {
        enabled: true,
        threshold_px: 45,
        grace_after_agent_move_ms: 150,
    });

    guard.begin_workflow(CursorPosition { x: 100, y: 100 });

    // Distance 45 (3-4-5 triangle scaled by 9: dx=27, dy=36 -> dist=45) must NOT trigger.
    assert_eq!(guard.check_cursor(CursorPosition { x: 127, y: 136 }, 50), None);
    assert!(guard.is_active());

    // Distance 46 must trigger once and disarm.
    let ev = guard
        .check_cursor(CursorPosition { x: 146, y: 100 }, 60)
        .expect("should trigger override");
    assert_eq!(
        ev,
        MouseOverrideEvent {
            expected: CursorPosition { x: 100, y: 100 },
            actual: CursorPosition { x: 146, y: 100 },
            distance_px: 46,
        }
    );
    assert!(!guard.is_active());

    // Subsequent moves stay disarmed until next workflow begins.
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 500, y: 500 }, 70),
        None
    );

    // Re-arm for a new workflow.
    guard.begin_workflow(CursorPosition { x: 500, y: 500 });
    assert!(guard.is_active());
    assert_eq!(guard.check_cursor(CursorPosition { x: 520, y: 510 }, 80), None);
    let ev2 = guard
        .check_cursor(CursorPosition { x: 500, y: 560 }, 90)
        .expect("should trigger again after re-arm");
    assert_eq!(ev2.distance_px, 60);
    assert!(!guard.is_active());
}

#[test]
fn mouse_override_grace_window_updates_expected_without_false_trigger() {
    let mut guard = MouseOverrideGuard::new(MouseOverrideConfig {
        enabled: true,
        threshold_px: 45,
        grace_after_agent_move_ms: 150,
    });

    guard.begin_workflow(CursorPosition { x: 100, y: 100 });
    guard.record_agent_move(CursorPosition { x: 600, y: 400 }, 1000);

    // Inside grace period (1000 + 100 <= 1150): large jump updates expected without triggering.
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 605, y: 402 }, 1100),
        None
    );
    // Right on grace boundary (1150 - 1000 == 150): still suppressed and expected updated.
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 610, y: 400 }, 1150),
        None
    );

    // After grace period (1151): deviation is measured against updated expected (610, 400).
    assert_eq!(
        guard.check_cursor(CursorPosition { x: 640, y: 400 }, 1151),
        None
    );
    let ev = guard
        .check_cursor(CursorPosition { x: 660, y: 400 }, 1200)
        .expect("should trigger relative to post-grace position");
    assert_eq!(ev.expected, CursorPosition { x: 610, y: 400 });
    assert_eq!(ev.actual, CursorPosition { x: 660, y: 400 });
    assert_eq!(ev.distance_px, 50);

    guard.end_workflow();
    assert!(!guard.is_active());
}

#[test]
fn mouse_override_accumulates_small_drifts_against_expected() {
    let mut guard = MouseOverrideGuard::new(MouseOverrideConfig::default());
    guard.begin_workflow(CursorPosition { x: 0, y: 0 });
    for step in 1..=4 {
        assert_eq!(
            guard.check_cursor(CursorPosition { x: step * 10, y: 0 }, step as u64 * 20),
            None
        );
    }
    let ev = guard
        .check_cursor(CursorPosition { x: 50, y: 0 }, 100)
        .expect("cumulative drift past 45px should trigger");
    assert_eq!(ev.distance_px, 50);
}

#[test]
fn rising_edge_tracker_fires_once_per_press_cycle() {
    let mut tracker = RisingEdgeTracker::new();
    assert!(!tracker.update(false));
    assert!(tracker.update(true));
    assert!(!tracker.update(true));
    assert!(!tracker.update(true));
    assert!(!tracker.update(false));
    assert!(!tracker.update(false));
    assert!(tracker.update(true));
    assert!(!tracker.update(true));

    tracker.reset();
    assert!(tracker.update(true));
}

#[test]
fn xinput_xi2_parser_extracts_escape_transitions_only() {
    let sample = "\
EVENT type 13 (RawKeyPress)
    device: 3 (11)
    time: 1000
    detail: 36
    valuators:
EVENT type 13 (RawKeyPress)
    device: 3 (11)
    time: 1010
    detail: 9
    valuators:
EVENT type 2 (KeyPress)
    device: 11
    detail: 9
EVENT type 13 (RawKeyPress)
    device: 3 (11)
    time: 1110
    detail: 9
EVENT type 14 (RawKeyRelease)
    device: 3 (11)
    time: 1200
    detail: 9
EVENT type 13 (RawKeyPress)
    device: 3 (11)
    time: 1500
    detail: 9
";

    let mut parser = XinputXi2EscapeParser::new();
    let mut edge = RisingEdgeTracker::new();
    let mut triggers = 0usize;
    let mut raw_events = Vec::new();

    for line in sample.lines() {
        if let Some(is_down) = parser.feed_line(line) {
            raw_events.push(is_down);
            if edge.update(is_down) {
                triggers += 1;
            }
        }
    }

    assert_eq!(raw_events, vec![true, true, false, true]);
    assert_eq!(triggers, 2);
}

#[cfg(target_os = "linux")]
#[test]
fn linux_capability_matrix_reports_expected_modes() {
    use mana_platform::linux_escape_capability_for;
    use mana_platform::DisplaySession;

    assert_eq!(
        linux_escape_capability_for(DisplaySession::X11, true),
        GlobalEscapeCapability::NativeOsHook {
            backend: "x11_xinput".to_string()
        }
    );
    assert!(matches!(
        linux_escape_capability_for(DisplaySession::X11, false),
        GlobalEscapeCapability::WindowFallbackOnly { .. }
    ));
    assert!(matches!(
        linux_escape_capability_for(DisplaySession::Wayland, true),
        GlobalEscapeCapability::WindowFallbackOnly { .. }
    ));
    assert!(matches!(
        linux_escape_capability_for(DisplaySession::Headless, false),
        GlobalEscapeCapability::WindowFallbackOnly { .. }
    ));
}

#[test]
fn input_guard_status_and_capability_construct_and_derive_serde() {
    assert_serde_bounds::<GlobalEscapeCapability>();
    assert_serde_bounds::<InputGuardStatus>();

    let cap = probe_global_escape_capability();
    let status = InputGuardStatus {
        escape_capability: cap.clone(),
        escape_monitor_running: false,
        mouse_override_enabled: true,
        mouse_override_active: false,
        mouse_override_threshold_px: 45,
    };
    assert_eq!(status.escape_capability, cap);
    assert!(status.mouse_override_enabled);
    assert!(!status.mouse_override_active);
    assert_eq!(status.mouse_override_threshold_px, 45);
}

#[test]
fn global_escape_monitor_start_stop_and_drop_are_clean_and_fast() {
    let hits = Arc::new(AtomicUsize::new(0));
    let hits_cb = Arc::clone(&hits);

    let start = Instant::now();
    let mut monitor = GlobalEscapeMonitor::start(20, move || {
        hits_cb.fetch_add(1, Ordering::Relaxed);
    });

    match monitor.capability() {
        GlobalEscapeCapability::NativeOsHook { backend } => {
            assert!(!backend.is_empty());
        }
        GlobalEscapeCapability::WindowFallbackOnly { reason } => {
            assert!(!reason.is_empty());
            assert!(!monitor.is_running());
        }
    }

    // Calling stop twice must be idempotent and complete quickly without hanging.
    monitor.stop();
    assert!(!monitor.is_running());
    monitor.stop();
    assert!(!monitor.is_running());
    assert!(
        start.elapsed() < Duration::from_secs(3),
        "monitor stop took too long: {:?}",
        start.elapsed()
    );

    // Dropping without explicit stop must also exit cleanly and quickly.
    let drop_start = Instant::now();
    let _monitor2 = GlobalEscapeMonitor::start(20, || {});
    drop(_monitor2);
    assert!(
        drop_start.elapsed() < Duration::from_secs(3),
        "monitor drop took too long: {:?}",
        drop_start.elapsed()
    );
}

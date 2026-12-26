use mana_platform::perception::{
    check_click_safety, check_key_combo_safety, encode_base64, is_dangerous_key_combo,
    parse_png_dimensions, parse_ui_tree_lines, truncate_ui_elements, validate_coordinates,
    validate_key_combo,
};
use mana_platform::{
    ClickKind, CursorPosition, MockBackend, MouseButton, PlatformError, SystemBackend, UiBounds,
    UiElement,
};

fn make_fake_png_header(width: u32, height: u32) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(33);
    bytes.extend_from_slice(b"\x89PNG\r\n\x1a\n");
    bytes.extend_from_slice(&13u32.to_be_bytes());
    bytes.extend_from_slice(b"IHDR");
    bytes.extend_from_slice(&width.to_be_bytes());
    bytes.extend_from_slice(&height.to_be_bytes());
    bytes.extend_from_slice(&[8, 6, 0, 0, 0, 0, 0, 0, 0]);
    bytes
}

#[test]
fn png_dimension_parser_valid_and_invalid_inputs() {
    assert_eq!(parse_png_dimensions(&make_fake_png_header(1, 1)), Some((1, 1)));
    assert_eq!(
        parse_png_dimensions(&make_fake_png_header(1920, 1080)),
        Some((1920, 1080))
    );
    assert_eq!(
        parse_png_dimensions(&make_fake_png_header(3840, 2160)),
        Some((3840, 2160))
    );

    assert_eq!(parse_png_dimensions(&[]), None);
    assert_eq!(parse_png_dimensions(&make_fake_png_header(100, 100)[..20]), None);
    assert_eq!(parse_png_dimensions(&make_fake_png_header(0, 100)), None);
    assert_eq!(parse_png_dimensions(&make_fake_png_header(100, 0)), None);

    let mut bad_sig = make_fake_png_header(10, 10);
    bad_sig[0] = 0x00;
    assert_eq!(parse_png_dimensions(&bad_sig), None);

    let mut bad_chunk = make_fake_png_header(10, 10);
    bad_chunk[12..16].copy_from_slice(b"IDAT");
    assert_eq!(parse_png_dimensions(&bad_chunk), None);

    let mut short_len = make_fake_png_header(10, 10);
    short_len[8..12].copy_from_slice(&8u32.to_be_bytes());
    assert_eq!(parse_png_dimensions(&short_len), None);
}

#[test]
fn base64_encoder_matches_rfc4648_vectors() {
    assert_eq!(encode_base64(b""), "");
    assert_eq!(encode_base64(b"f"), "Zg==");
    assert_eq!(encode_base64(b"fo"), "Zm8=");
    assert_eq!(encode_base64(b"foo"), "Zm9v");
    assert_eq!(encode_base64(b"foob"), "Zm9vYg==");
    assert_eq!(encode_base64(b"fooba"), "Zm9vYmE=");
    assert_eq!(encode_base64(b"foobar"), "Zm9vYmFy");
    assert_eq!(encode_base64(&[0xff, 0xee, 0xdd]), "/+7d");
}

#[test]
fn key_combo_validation_and_safety_checks() {
    let s = |vals: &[&str]| vals.iter().map(|v| (*v).to_string()).collect::<Vec<_>>();

    // Validation errors
    assert!(matches!(
        validate_key_combo(&[]),
        Err(PlatformError::InvalidInput(_))
    ));
    assert!(matches!(
        validate_key_combo(&s(&["ctrl", "   "])),
        Err(PlatformError::InvalidInput(_))
    ));
    assert!(matches!(
        validate_key_combo(&s(&["ctrl\n"])),
        Err(PlatformError::InvalidInput(_))
    ));
    assert!(matches!(
        validate_key_combo(&s(&["a", "b", "c", "d", "e", "f", "g", "h", "i"])),
        Err(PlatformError::InvalidInput(_))
    ));

    // Dangerous combos
    for combo in [
        &["Alt", "F4"][..],
        &["ctrl", "w"][..],
        &["Control", "Q"][..],
        &["super", "l"][..],
        &["Win", "L"][..],
        &["ctrl", "alt", "delete"][..],
        &["ctrl", "alt", "backspace"][..],
        &["ctrl", "alt", "f2"][..],
        &["ctrl", "shift", "del"][..],
        &["super", "shift", "e"][..],
    ] {
        let keys = s(combo);
        assert!(is_dangerous_key_combo(&keys), "expected dangerous: {combo:?}");
        assert!(matches!(
            check_key_combo_safety(&keys, false),
            Err(PlatformError::ConfirmationRequired(_))
        ));
        assert!(check_key_combo_safety(&keys, true).is_ok());
    }

    // Safe combos
    for combo in [
        &["ctrl", "c"][..],
        &["ctrl", "v"][..],
        &["ctrl", "a"][..],
        &["enter"][..],
        &["escape"][..],
        &["shift", "tab"][..],
    ] {
        let keys = s(combo);
        assert!(!is_dangerous_key_combo(&keys), "expected safe: {combo:?}");
        assert!(check_key_combo_safety(&keys, false).is_ok());
    }
}

#[test]
fn coordinate_and_click_safety_checks() {
    assert!(validate_coordinates(0, 0).is_ok());
    assert!(validate_coordinates(1920, 1080).is_ok());
    assert!(matches!(
        validate_coordinates(-1, 10),
        Err(PlatformError::InvalidInput(_))
    ));
    assert!(matches!(
        validate_coordinates(10, -5),
        Err(PlatformError::InvalidInput(_))
    ));
    assert!(matches!(
        check_click_safety(10, 20, false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(check_click_safety(10, 20, true).is_ok());
    assert!(matches!(
        check_click_safety(-1, 20, true),
        Err(PlatformError::InvalidInput(_))
    ));
}

#[test]
fn ui_tree_parser_and_truncation_work_cleanly() {
    let raw = "\
APP\tFirefox\tMana Docs\n\
EL\tel_0\tpush button\tSave\t\t10,20,100,40\t1\t0\t0\n\
EL\tel_1\ttext\tURL\thttps://example.com\t120,20,400,32\t1\t1\t0\n\
EL\tel_2\tlabel\tBadBounds\t\tnot,valid\t0\t0\t3\n\
";
    let full = parse_ui_tree_lines(raw, "Fallback".to_string(), 1920, 1080, 10);
    assert_eq!(full.app_name, "Firefox");
    assert_eq!(full.window_title, "Mana Docs");
    assert_eq!(full.screen_width, 1920);
    assert_eq!(full.screen_height, 1080);
    assert!(!full.truncated);
    assert_eq!(full.elements.len(), 3);
    assert_eq!(
        full.elements[0].bounds,
        Some(UiBounds {
            x: 10,
            y: 20,
            width: 100,
            height: 40
        })
    );
    assert_eq!(full.elements[0].value, None);
    assert_eq!(
        full.elements[1].value.as_deref(),
        Some("https://example.com")
    );
    assert!(full.elements[1].focused);
    assert!(!full.elements[2].enabled);
    assert_eq!(full.elements[2].bounds, None);
    assert_eq!(full.elements[2].children_count, 3);

    let capped = parse_ui_tree_lines(raw, "Fallback".to_string(), 1920, 1080, 2);
    assert_eq!(capped.elements.len(), 2);
    assert!(capped.truncated);

    let fallback = parse_ui_tree_lines("FALLBACK\tno_atspi\n", "ActiveWin".to_string(), 800, 600, 10);
    assert_eq!(fallback.window_title, "ActiveWin");
    assert!(fallback.elements.is_empty());
    assert!(!fallback.truncated);

    let explicit_trunc = parse_ui_tree_lines(
        "EL\tel_0\tbutton\tA\t\t\t1\t0\t0\nTRUNCATED\t1\n",
        "W".to_string(),
        0,
        0,
        10,
    );
    assert_eq!(explicit_trunc.elements.len(), 1);
    assert!(explicit_trunc.truncated);

    let sample_els: Vec<UiElement> = (0..5)
        .map(|i| UiElement {
            id: format!("el_{i}"),
            role: "button".to_string(),
            name: format!("B{i}"),
            value: None,
            bounds: None,
            enabled: true,
            focused: false,
            children_count: 0,
        })
        .collect();
    let (kept, truncated) = truncate_ui_elements(sample_els, 3);
    assert_eq!(kept.len(), 3);
    assert!(truncated);
}

#[test]
fn mock_backend_supports_and_records_gui_perception_ops() {
    let backend = MockBackend::new();
    let caps = backend.capabilities();
    assert!(caps.screen_capture);
    assert!(caps.ui_tree_inspection);
    assert!(caps.gui_input);

    let capture = backend.capture_screen().unwrap();
    assert_eq!(capture.width, 1);
    assert_eq!(capture.height, 1);
    assert_eq!(capture.mime_type, "image/png");
    assert!(!capture.png_base64.is_empty());
    assert!(capture.saved_path.is_some());

    let tree_full = backend.inspect_ui_tree(4, 10).unwrap();
    assert_eq!(tree_full.elements.len(), 2);
    assert!(!tree_full.truncated);

    let tree_capped = backend.inspect_ui_tree(4, 1).unwrap();
    assert_eq!(tree_capped.elements.len(), 1);
    assert!(tree_capped.truncated);

    assert_eq!(
        backend.get_cursor_position().unwrap(),
        CursorPosition { x: 0, y: 0 }
    );

    // Click requires confirmation
    assert!(matches!(
        backend.click_at(100, 200, MouseButton::Left, ClickKind::Single, false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    backend
        .click_at(100, 200, MouseButton::Right, ClickKind::Double, true)
        .unwrap();
    assert_eq!(
        backend.get_cursor_position().unwrap(),
        CursorPosition { x: 100, y: 200 }
    );
    assert_eq!(
        backend.recorded_clicks(),
        vec![(100, 200, MouseButton::Right, ClickKind::Double)]
    );

    // Scroll validates coords and records delta
    assert!(matches!(
        backend.scroll_at(-1, 5, 0, 3),
        Err(PlatformError::InvalidInput(_))
    ));
    backend.scroll_at(150, 250, -1, 5).unwrap();
    assert_eq!(backend.recorded_scrolls(), vec![(150, 250, -1, 5)]);

    // Key combo enforces confirmation only for dangerous combos
    let safe = vec!["ctrl".to_string(), "c".to_string()];
    backend.press_key_combo(&safe, false).unwrap();

    let dangerous = vec!["alt".to_string(), "f4".to_string()];
    assert!(matches!(
        backend.press_key_combo(&dangerous, false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    backend.press_key_combo(&dangerous, true).unwrap();

    assert_eq!(backend.recorded_key_combos(), vec![safe, dangerous]);
}

#[cfg(unix)]
#[test]
fn run_command_with_timeout_handles_success_and_timeout() {
    use mana_platform::perception::run_command_with_timeout;
    use std::process::Command;
    use std::time::Duration;

    let mut ok_cmd = Command::new("sh");
    ok_cmd.args(["-c", "printf 'hello\\n'"]);
    assert_eq!(
        run_command_with_timeout(ok_cmd, "echo-test", Duration::from_secs(2)).unwrap(),
        "hello"
    );

    let mut slow_cmd = Command::new("sh");
    slow_cmd.args(["-c", "sleep 5"]);
    let err = run_command_with_timeout(slow_cmd, "sleep-test", Duration::from_millis(120))
        .expect_err("slow command must time out");
    assert!(matches!(err, PlatformError::OsError(msg) if msg.contains("timeout")));
}

#[cfg(target_os = "linux")]
mod linux_gui_tests {
    use super::*;
    use mana_platform::linux::gui::{
        build_screen_capture_from_path, map_linux_evdev_code, map_x11_keysym,
        parse_screen_dimensions, parse_xdotool_mouse_location,
    };
    use mana_platform::linux::LinuxBackend;
    use mana_platform::DisplaySession;
    use std::fs;
    use tempfile::TempDir;

    #[test]
    fn linux_mouse_screen_and_key_helpers_parse_correctly() {
        let loc = parse_xdotool_mouse_location("X=640\nY=480\nSCREEN=0\nWINDOW=1234\n").unwrap();
        assert_eq!(loc, CursorPosition { x: 640, y: 480 });
        assert!(parse_xdotool_mouse_location("BAD OUTPUT").is_err());

        let xrandr = "Screen 0: minimum 320 x 200, current 2560 x 1440, maximum 16384 x 16384\n";
        assert_eq!(parse_screen_dimensions(xrandr), Some((2560, 1440)));
        let wlr = "eDP-1\n  Modes:\n    1920x1080 px, 60.000000 Hz (preferred, current)\n";
        assert_eq!(parse_screen_dimensions(wlr), Some((1920, 1080)));
        assert_eq!(parse_screen_dimensions("no dims here"), None);

        assert_eq!(map_x11_keysym("enter"), "Return");
        assert_eq!(map_x11_keysym("pageup"), "Prior");
        assert_eq!(map_x11_keysym("f4"), "F4");
        assert_eq!(map_linux_evdev_code("ctrl"), Some(29));
        assert_eq!(map_linux_evdev_code("f4"), Some(62));
        assert_eq!(map_linux_evdev_code("super"), Some(125));
        assert_eq!(map_linux_evdev_code("nope"), None);
    }

    #[test]
    fn linux_build_screen_capture_reads_valid_png_and_rejects_corrupt() {
        let tmp = TempDir::new().unwrap();
        let good = tmp.path().join("good.png");
        fs::write(&good, make_fake_png_header(1280, 720)).unwrap();

        let cap = build_screen_capture_from_path(good.clone()).unwrap();
        assert_eq!(cap.width, 1280);
        assert_eq!(cap.height, 720);
        assert_eq!(cap.mime_type, "image/png");
        assert!(!cap.png_base64.is_empty());
        assert_eq!(cap.saved_path.as_deref(), Some(good.as_path()));

        let bad = tmp.path().join("bad.png");
        fs::write(&bad, b"not a png file").unwrap();
        assert!(matches!(
            build_screen_capture_from_path(bad),
            Err(PlatformError::OsError(_))
        ));
    }

    #[test]
    fn wayland_and_headless_fail_gracefully_and_enforce_safety() {
        let wayland = LinuxBackend::with_session(DisplaySession::Wayland);
        assert!(matches!(
            wayland.get_cursor_position(),
            Err(PlatformError::Unsupported(_))
        ));

        // Safety checks trigger BEFORE tool lookup on Wayland too.
        assert!(matches!(
            wayland.click_at(10, 20, MouseButton::Left, ClickKind::Single, false),
            Err(PlatformError::ConfirmationRequired(_))
        ));
        assert!(matches!(
            wayland.press_key_combo(&["alt".to_string(), "f4".to_string()], false),
            Err(PlatformError::ConfirmationRequired(_))
        ));

        // With confirmation, either succeeds (if ydotool/wtype installed) or returns Unsupported.
        match wayland.click_at(10, 20, MouseButton::Left, ClickKind::Single, true) {
            Ok(()) | Err(PlatformError::Unsupported(_)) | Err(PlatformError::OsError(_)) => {}
            Err(other) => panic!("unexpected Wayland click_at error: {other:?}"),
        }
        match wayland.scroll_at(10, 20, 0, 3) {
            Ok(()) | Err(PlatformError::Unsupported(_)) | Err(PlatformError::OsError(_)) => {}
            Err(other) => panic!("unexpected Wayland scroll_at error: {other:?}"),
        }
        match wayland.press_key_combo(&["ctrl".to_string(), "c".to_string()], false) {
            Ok(()) | Err(PlatformError::Unsupported(_)) | Err(PlatformError::OsError(_)) => {}
            Err(other) => panic!("unexpected Wayland press_key_combo error: {other:?}"),
        }

        let headless = LinuxBackend::with_session(DisplaySession::Headless);
        let h_caps = headless.capabilities();
        assert!(!h_caps.screen_capture);
        assert!(!h_caps.ui_tree_inspection);
        assert!(!h_caps.gui_input);
        assert!(matches!(
            headless.capture_screen(),
            Err(PlatformError::Unsupported(_))
        ));
        assert!(matches!(
            headless.get_cursor_position(),
            Err(PlatformError::Unsupported(_))
        ));
        assert!(matches!(
            headless.click_at(10, 20, MouseButton::Left, ClickKind::Single, true),
            Err(PlatformError::Unsupported(_))
        ));
        assert!(matches!(
            headless.scroll_at(10, 20, 0, 2),
            Err(PlatformError::Unsupported(_))
        ));
        assert!(matches!(
            headless.press_key_combo(&["ctrl".to_string(), "c".to_string()], false),
            Err(PlatformError::Unsupported(_))
        ));
        let h_tree = headless.inspect_ui_tree(4, 20).unwrap();
        assert!(h_tree.elements.is_empty());
        assert!(!h_tree.truncated);

        // Live host smoke check: must not panic or hang.
        let host = LinuxBackend::new();
        let zero = host.inspect_ui_tree(4, 0).unwrap();
        assert!(zero.elements.is_empty());
        let limited = host.inspect_ui_tree(3, 10).unwrap();
        assert!(limited.elements.len() <= 10);
    }
}

#![cfg(target_os = "linux")]

use mana_platform::linux::audio::{parse_pactl_mute, parse_pactl_volume, parse_wpctl_volume};
use mana_platform::linux::dbus::read_battery_from_sysfs;
use mana_platform::linux::desktop_apps::{
    find_app_in_list, parse_desktop_content, sanitize_exec, scan_desktop_dirs,
};
use mana_platform::linux::display::{
    parse_brightnessctl_ratio, read_backlight_from_dir, write_backlight_to_dir,
};
use mana_platform::linux::session::detect_session_from_env;
use mana_platform::linux::{empty_trash_dir, validate_http_url, LinuxBackend};
use mana_platform::{
    DisplaySession, PlatformError, PowerAction, SystemBackend, WindowAction,
};
use std::fs;
use std::path::{Path, PathBuf};
use tempfile::TempDir;

#[test]
fn backend_new_and_capabilities_do_not_panic() {
    let backend = LinuxBackend::new();
    let caps = backend.capabilities();
    assert_eq!(caps.os, "linux");
    assert!(matches!(
        caps.session,
        DisplaySession::Wayland | DisplaySession::X11 | DisplaySession::Headless
    ));
    assert!(caps.has_native_indexer);
}

#[test]
fn session_detection_handles_wayland_x11_and_headless() {
    assert_eq!(
        detect_session_from_env(Some("wayland"), None, Some(":0")),
        DisplaySession::Wayland
    );
    assert_eq!(
        detect_session_from_env(Some("X11"), Some("wayland-0"), Some(":0")),
        DisplaySession::X11
    );
    assert_eq!(
        detect_session_from_env(Some("tty"), None, None),
        DisplaySession::Headless
    );
    assert_eq!(
        detect_session_from_env(Some("headless"), None, None),
        DisplaySession::Headless
    );
    assert_eq!(
        detect_session_from_env(None, Some("wayland-0"), Some(":0")),
        DisplaySession::Wayland
    );
    assert_eq!(
        detect_session_from_env(None, Some("   "), Some(":1")),
        DisplaySession::X11
    );
    assert_eq!(
        detect_session_from_env(None, None, None),
        DisplaySession::Headless
    );
    assert_eq!(
        detect_session_from_env(Some("unknown"), None, None),
        DisplaySession::Headless
    );
}

#[test]
fn wpctl_volume_parser_handles_valid_and_edge_cases() {
    let v1 = parse_wpctl_volume("Volume: 0.45").unwrap();
    assert_eq!(v1.percent, 45);
    assert!(!v1.muted);

    let v2 = parse_wpctl_volume("Volume: 1.00 [MUTED]").unwrap();
    assert_eq!(v2.percent, 100);
    assert!(v2.muted);

    let v3 = parse_wpctl_volume("  Volume:   0.00  [muted]\n").unwrap();
    assert_eq!(v3.percent, 0);
    assert!(v3.muted);

    let v4 = parse_wpctl_volume("Volume: 1.35").unwrap();
    assert_eq!(v4.percent, 100);
    assert!(!v4.muted);

    assert!(parse_wpctl_volume("").is_err());
    assert!(parse_wpctl_volume("Mute: yes").is_err());
    assert!(parse_wpctl_volume("Volume: abc").is_err());
    assert!(parse_wpctl_volume("Volume: -0.2").is_err());
    assert!(parse_wpctl_volume("Volume: NaN").is_err());
    assert!(parse_wpctl_volume("Volume:").is_err());
}

#[test]
fn pactl_parsers_handle_standard_outputs() {
    let sample = "Volume: front-left: 42598 /  65% / -11.22 dB,   front-right: 42598 /  65% / -11.22 dB";
    assert_eq!(parse_pactl_volume(sample).unwrap(), 65);
    assert!(parse_pactl_volume("Volume: no percent").is_err());

    assert!(parse_pactl_mute("Mute: yes").unwrap());
    assert!(!parse_pactl_mute("Mute: no").unwrap());
    assert!(parse_pactl_mute("Mute: maybe").is_err());
}

#[test]
fn desktop_parser_handles_synthetic_entries_and_persian_aliases() {
    let chrome = r#"
[Desktop Entry]
Type=Application
Name=Google Chrome
Name[fa]=گوگل کروم
GenericName=Web Browser
Keywords=browser;web;internet;
Exec=/usr/bin/google-chrome-stable %U
NoDisplay=false

[Desktop Action new-window]
Name=New Window
Exec=/usr/bin/google-chrome-stable --new-window
"#;
    let parsed = parse_desktop_content(
        "com.google.Chrome",
        PathBuf::from("/usr/share/applications/com.google.Chrome.desktop"),
        chrome,
    )
    .expect("visible app should parse");
    assert_eq!(parsed.name, "Google Chrome");
    assert_eq!(parsed.name_fa.as_deref(), Some("گوگل کروم"));
    assert_eq!(
        parsed.exec.as_deref(),
        Some("/usr/bin/google-chrome-stable %U")
    );

    let hidden = "[Desktop Entry]\nType=Application\nName=Hidden\nHidden=true\nExec=foo\n";
    assert!(parse_desktop_content("hidden", PathBuf::from("hidden.desktop"), hidden).is_none());

    let no_display =
        "[Desktop Entry]\nType=Application\nName=Helper\nNoDisplay=true\nExec=helper\n";
    assert!(parse_desktop_content("helper", PathBuf::from("helper.desktop"), no_display).is_none());

    let link = "[Desktop Entry]\nType=Link\nName=Docs\nURL=https://example.com\n";
    assert!(parse_desktop_content("docs", PathBuf::from("docs.desktop"), link).is_none());

    let apps = vec![parsed];
    assert!(find_app_in_list(&apps, "کروم").is_some());
    assert!(find_app_in_list(&apps, "chrome").is_some());
    assert!(find_app_in_list(&apps, "گوگل کروم").is_some());
    assert!(find_app_in_list(&apps, "nonexistent-app-xyz").is_none());

    assert_eq!(
        sanitize_exec("/usr/bin/code --new-window %F %%"),
        vec!["/usr/bin/code", "--new-window", "%"]
    );
    assert_eq!(
        sanitize_exec("\"/opt/My App/bin\" --url=%u"),
        vec!["/opt/My App/bin", "--url="]
    );
}

#[test]
fn desktop_scanner_reads_real_system_applications() {
    let dir = PathBuf::from("/usr/share/applications");
    if !dir.is_dir() {
        return;
    }
    let apps = scan_desktop_dirs(&[dir]);
    assert!(
        !apps.is_empty(),
        "expected at least one visible .desktop app in /usr/share/applications"
    );
    assert!(apps.iter().all(|a| !a.name.is_empty()));
}

#[test]
fn backlight_and_battery_sysfs_helpers_work_with_tempdirs() {
    let temp = TempDir::new().unwrap();
    let bl_dev = temp.path().join("mock_backlight");
    fs::create_dir_all(&bl_dev).unwrap();
    fs::write(bl_dev.join("max_brightness"), "200\n").unwrap();
    fs::write(bl_dev.join("brightness"), "100\n").unwrap();

    assert_eq!(read_backlight_from_dir(temp.path()).unwrap(), 50);
    assert_eq!(write_backlight_to_dir(temp.path(), 75).unwrap(), 75);
    assert_eq!(
        fs::read_to_string(bl_dev.join("brightness"))
            .unwrap()
            .trim(),
        "150"
    );
    assert_eq!(parse_brightnessctl_ratio("50", "200").unwrap(), 25);

    let empty = TempDir::new().unwrap();
    assert!(matches!(
        read_backlight_from_dir(empty.path()),
        Err(PlatformError::Unsupported(_))
    ));

    let bat_dir = TempDir::new().unwrap();
    let bat0 = bat_dir.path().join("BAT0");
    fs::create_dir_all(&bat0).unwrap();
    fs::write(bat0.join("type"), "Battery\n").unwrap();
    fs::write(bat0.join("capacity"), "72\n").unwrap();
    fs::write(bat0.join("status"), "Discharging\n").unwrap();

    let bat = read_battery_from_sysfs(bat_dir.path()).unwrap();
    assert!(bat.available);
    assert_eq!(bat.percent, Some(72));
    assert!(!bat.plugged_in);
    assert!(bat.summary_fa.contains("۷۲"));

    let desktop_bat = read_battery_from_sysfs(empty.path()).unwrap();
    assert!(!desktop_bat.available);
    assert!(desktop_bat.plugged_in);
    assert!(!desktop_bat.summary_fa.is_empty());
}

#[test]
fn datetime_info_returns_persian_shamsi_fields() {
    let backend = LinuxBackend::new();
    let dt = backend.datetime_info();
    assert!(dt.jalali_year >= 1400);
    assert!((1..=12).contains(&dt.jalali_month));
    assert!((1..=31).contains(&dt.jalali_day));
    assert!(dt.speakable_time_fa.contains("ساعت"));
    assert!(dt.speakable_date_fa.contains("امروز"));
    assert!(dt.speakable_now_fa.contains("الان"));
}

#[test]
fn host_battery_info_returns_ok_without_panicking() {
    let backend = LinuxBackend::new();
    let info = backend.battery_info().expect("battery_info must not fail");
    assert!(!info.summary_fa.is_empty());
    if let Some(pct) = info.percent {
        assert!(pct <= 100);
    }
}

#[test]
fn wayland_window_and_input_ops_fail_gracefully_without_panicking() {
    let backend = LinuxBackend::with_session(DisplaySession::Wayland);
    assert!(matches!(
        backend.active_window_title(),
        Err(PlatformError::Unsupported(_))
    ));
    assert!(matches!(
        backend.control_window(WindowAction::Minimize),
        Err(PlatformError::Unsupported(_))
    ));
    assert!(matches!(
        backend.control_window(WindowAction::Maximize),
        Err(PlatformError::Unsupported(_))
    ));
    assert!(matches!(
        backend.control_window(WindowAction::Restore),
        Err(PlatformError::Unsupported(_))
    ));

    // Clipboard and typing either succeed (if tools installed) or return clean typed errors.
    match backend.get_clipboard() {
        Ok(_)
        | Err(PlatformError::MissingDependency(_))
        | Err(PlatformError::Unsupported(_))
        | Err(PlatformError::OsError(_)) => {}
        Err(other) => panic!("unexpected error for Wayland get_clipboard: {other:?}"),
    }
    match backend.type_text("test") {
        Ok(()) | Err(PlatformError::Unsupported(_)) | Err(PlatformError::MissingDependency(_)) => {}
        Err(other) => panic!("unexpected error for Wayland type_text: {other:?}"),
    }
}

#[test]
fn sensitive_actions_enforce_confirmation_required() {
    let backend = LinuxBackend::new();

    for action in [
        PowerAction::Sleep,
        PowerAction::Shutdown,
        PowerAction::Restart,
    ] {
        assert!(matches!(
            backend.power_action(action, false),
            Err(PlatformError::ConfirmationRequired(_))
        ));
    }

    assert!(matches!(
        backend.close_app("firefox", false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(matches!(
        backend.print_file(Path::new("/tmp/nonexistent.pdf"), 1, false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(matches!(
        backend.empty_recycle_bin(false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
}

#[test]
fn trash_and_url_helpers_behave_safely() {
    assert_eq!(
        validate_http_url("https://example.com/path?a=1").unwrap(),
        "https://example.com/path?a=1"
    );
    assert_eq!(
        validate_http_url("  http://localhost:8080  ").unwrap(),
        "http://localhost:8080"
    );
    assert!(validate_http_url("javascript:alert(1)").is_err());
    assert!(validate_http_url("file:///etc/passwd").is_err());
    assert!(validate_http_url("https://bad url.com").is_err());

    let trash = TempDir::new().unwrap();
    let files = trash.path().join("files");
    let info = trash.path().join("info");
    fs::create_dir_all(files.join("nested")).unwrap();
    fs::create_dir_all(&info).unwrap();
    fs::write(files.join("a.txt"), "hello").unwrap();
    fs::write(files.join("nested/b.txt"), "world").unwrap();
    fs::write(info.join("a.txt.trashinfo"), "[Trash Info]").unwrap();

    empty_trash_dir(trash.path()).unwrap();
    assert!(files.is_dir());
    assert!(info.is_dir());
    assert_eq!(fs::read_dir(&files).unwrap().count(), 0);
    assert_eq!(fs::read_dir(&info).unwrap().count(), 0);
}

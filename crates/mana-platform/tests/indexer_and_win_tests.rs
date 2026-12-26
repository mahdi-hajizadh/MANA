use mana_platform::indexer::{
    default_user_roots, is_excluded_dir, normalize_extensions, normalize_search_text, FileIndexer,
};
use mana_platform::{MockBackend, PlatformError, PowerAction, SystemBackend};
use std::fs;
use std::path::Path;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, SystemTime};
use tempfile::TempDir;

#[path = "../src/windows/helpers.rs"]
mod win_helpers;

fn write_file(root: &Path, rel: &str, content: &str) -> std::path::PathBuf {
    let path = root.join(rel);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).unwrap();
    }
    fs::write(&path, content).unwrap();
    path
}

#[test]
fn indexer_normalizes_persian_and_arabic_text() {
    assert_eq!(normalize_search_text("گزارش مالي\u{200c}شركت"), "گزارش مالی شرکت");
    assert_eq!(normalize_search_text("  Hello   WORLD  "), "hello world");
    assert_eq!(normalize_search_text("مدرَسَة\u{0640}تست"), "مدرَسَهتست");
    assert_eq!(normalize_search_text("پي دي اف"), "پی دی اف");
}

#[test]
fn indexer_normalizes_persian_and_english_extensions() {
    assert_eq!(normalize_extensions(Some("ورد")), vec!["doc", "docx"]);
    assert_eq!(normalize_extensions(Some("Word")), vec!["doc", "docx"]);
    assert_eq!(normalize_extensions(Some("اکسل")), vec!["xls", "xlsx"]);
    assert_eq!(normalize_extensions(Some("excel")), vec!["xls", "xlsx"]);
    assert_eq!(normalize_extensions(Some("پی دی اف")), vec!["pdf"]);
    assert_eq!(normalize_extensions(Some("پی‌دی‌اف")), vec!["pdf"]);
    assert_eq!(normalize_extensions(Some("پي دي اف")), vec!["pdf"]);
    assert_eq!(normalize_extensions(Some("PDF")), vec!["pdf"]);
    assert_eq!(normalize_extensions(Some("پاورپوینت")), vec!["ppt", "pptx"]);
    assert_eq!(normalize_extensions(Some("pptx")), vec!["pptx"]);
    assert_eq!(normalize_extensions(Some("متن")), vec!["txt"]);
    assert_eq!(normalize_extensions(Some(".RS")), vec!["rs"]);
    assert!(normalize_extensions(None).is_empty());
    assert!(normalize_extensions(Some("   ")).is_empty());
}

#[test]
fn indexer_excludes_noisy_and_system_directories() {
    for dir in [
        "/tmp/x/.git",
        "/tmp/x/node_modules",
        "/tmp/x/target",
        "/tmp/x/.venv",
        "/tmp/x/__pycache__",
        "/tmp/x/Windows",
        "/tmp/x/Program Files",
        "/tmp/x/Program Files (x86)",
        "/tmp/x/ProgramData",
        "/tmp/x/AppData",
        "/tmp/x/$Recycle.Bin",
        "/proc",
        "/proc/123",
        "/sys",
        "/sys/class",
        "/dev",
        "/dev/shm",
    ] {
        assert!(is_excluded_dir(Path::new(dir)), "expected excluded: {dir}");
    }
    assert!(!is_excluded_dir(Path::new("/home/user/Documents")));
    assert!(!is_excluded_dir(Path::new("/home/user/dev/mana")));
}

#[test]
fn indexer_searches_nested_persian_and_filters_excluded_dirs() {
    let tmp = TempDir::new().unwrap();
    let root = tmp.path();

    write_file(root, "گزارش مالی.docx", "word doc");
    write_file(root, "docs/پروژه نهایی.pdf", "pdf");
    write_file(root, "docs/بودجه.xlsx", "excel");
    write_file(root, "docs/یادداشت.txt", "text");
    write_file(root, "docs/ارائه.pptx", "slides");
    // Inside excluded directories — must NOT appear in results
    write_file(root, ".git/گزارش مخفی.docx", "git noise");
    write_file(root, "node_modules/گزارش پکیج.docx", "nm noise");
    write_file(root, "target/گزارش بیلد.docx", "cargo noise");
    write_file(root, ".venv/گزارش پایتون.docx", "venv noise");
    write_file(root, "__pycache__/گزارش کش.docx", "pycache noise");
    write_file(root, "AppData/گزارش سیستم.docx", "appdata noise");

    let indexer = FileIndexer::new(vec![root.to_path_buf()]);
    assert!(!indexer.is_indexed());
    assert_eq!(indexer.len(), 0);
    assert!(indexer.is_empty());

    let count = indexer.refresh();
    assert!(indexer.is_indexed());
    assert_eq!(count, 5);
    assert_eq!(indexer.len(), 5);

    // Search using Arabic ي instead of Persian ی
    let hits = indexer.search("مالي", Some("ورد"), 10).unwrap();
    assert_eq!(hits.len(), 1);
    assert_eq!(hits[0].name, "گزارش مالی.docx");

    // Search by Persian PDF alias
    let pdfs = indexer.search("", Some("پی دی اف"), 10).unwrap();
    assert_eq!(pdfs.len(), 1);
    assert_eq!(pdfs[0].name, "پروژه نهایی.pdf");

    // Search by Excel alias
    let excels = indexer.search("", Some("اکسل"), 10).unwrap();
    assert_eq!(excels.len(), 1);
    assert_eq!(excels[0].name, "بودجه.xlsx");

    // Search by PowerPoint alias
    let ppts = indexer.search("", Some("پاورپوینت"), 10).unwrap();
    assert_eq!(ppts.len(), 1);
    assert_eq!(ppts[0].name, "ارائه.pptx");

    // Search by text alias
    let txts = indexer.search("", Some("متن"), 10).unwrap();
    assert_eq!(txts.len(), 1);
    assert_eq!(txts[0].name, "یادداشت.txt");
}

#[test]
fn indexer_ranks_exact_prefix_filename_path_and_mtime() {
    let tmp = TempDir::new().unwrap();
    let root = tmp.path();

    let p_path = write_file(root, "alpha/notes.txt", "only path matches alpha");
    let p_contains = write_file(root, "my_alpha_doc.txt", "filename contains alpha");
    let p_prefix = write_file(root, "alpha_report.txt", "filename starts with alpha");
    let p_exact = write_file(root, "alpha.txt", "exact stem match");

    let hits = FileIndexer::new(vec![root.to_path_buf()])
        .search("alpha", None, 10)
        .unwrap();
    let names: Vec<&str> = hits.iter().map(|h| h.name.as_str()).collect();
    assert_eq!(
        names,
        vec![
            "alpha.txt",
            "alpha_report.txt",
            "my_alpha_doc.txt",
            "notes.txt"
        ]
    );
    assert_eq!(hits[0].path, p_exact);
    assert_eq!(hits[1].path, p_prefix);
    assert_eq!(hits[2].path, p_contains);
    assert_eq!(hits[3].path, p_path);

    // Ensure max_results caps output
    let limited = FileIndexer::new(vec![root.to_path_buf()])
        .search("alpha", None, 2)
        .unwrap();
    assert_eq!(limited.len(), 2);

    // Verify tie-breaking by modified timestamp when scores match
    let tmp2 = TempDir::new().unwrap();
    let older = write_file(tmp2.path(), "report_old.txt", "old");
    let newer = write_file(tmp2.path(), "report_new.txt", "new");
    let now = SystemTime::now();
    let old_time = now - Duration::from_secs(3600);
    fs::OpenOptions::new()
        .write(true)
        .open(&older)
        .unwrap()
        .set_modified(old_time)
        .unwrap();
    fs::OpenOptions::new()
        .write(true)
        .open(&newer)
        .unwrap()
        .set_modified(now)
        .unwrap();

    let ordered = FileIndexer::new(vec![tmp2.path().to_path_buf()])
        .search("report", None, 10)
        .unwrap();
    assert_eq!(ordered.len(), 2);
    assert_eq!(ordered[0].name, "report_new.txt");
    assert_eq!(ordered[1].name, "report_old.txt");
}

#[test]
fn indexer_refresh_empty_queries_dedup_and_thread_safety() {
    let tmp = TempDir::new().unwrap();
    let root = tmp.path();
    let sub = root.join("sub");
    write_file(root, "sub/first.txt", "1");

    // Overlapping roots must not duplicate entries
    let indexer = Arc::new(FileIndexer::new(vec![
        sub.clone(),
        root.to_path_buf(),
        root.join("does_not_exist"),
    ]));

    // Empty query + no extension returns empty
    assert!(indexer.search("", None, 10).unwrap().is_empty());
    assert!(indexer.search("   ", None, 10).unwrap().is_empty());
    // max_results == 0 returns empty
    assert!(indexer.search("first", None, 0).unwrap().is_empty());

    // Lazy indexing works automatically on first real search
    let initial = indexer.search("first", None, 10).unwrap();
    assert_eq!(initial.len(), 1);
    assert_eq!(indexer.len(), 1);

    // Add a new file and remove the old one, then refresh
    let second = write_file(root, "sub/second.txt", "2");
    fs::remove_file(root.join("sub/first.txt")).unwrap();
    assert_eq!(indexer.refresh(), 1);
    assert!(indexer.search("first", None, 10).unwrap().is_empty());
    let updated = indexer.search("second", None, 10).unwrap();
    assert_eq!(updated.len(), 1);
    assert_eq!(updated[0].path, second);

    // Concurrent searches across threads must be safe
    let mut handles = Vec::new();
    for _ in 0..4 {
        let idx = Arc::clone(&indexer);
        handles.push(thread::spawn(move || {
            let res = idx.search("second", Some("متن"), 5).unwrap();
            assert_eq!(res.len(), 1);
        }));
    }
    for h in handles {
        h.join().unwrap();
    }

    // Smoke-check default_user_roots never panics
    let _roots = default_user_roots();
}

#[cfg(unix)]
#[test]
fn indexer_handles_unreadable_directory_without_panic() {
    use std::os::unix::fs::PermissionsExt;

    let tmp = TempDir::new().unwrap();
    let root = tmp.path();
    write_file(root, "visible.txt", "ok");
    let locked = root.join("locked");
    fs::create_dir(&locked).unwrap();
    write_file(&locked, "secret.txt", "nope");
    let _ = fs::set_permissions(&locked, fs::Permissions::from_mode(0o000));

    let indexer = FileIndexer::new(vec![root.to_path_buf()]);
    let hits = indexer.search("visible", None, 10).unwrap();
    assert_eq!(hits.len(), 1);

    // Restore permissions so TempDir cleans up cleanly
    let _ = fs::set_permissions(&locked, fs::Permissions::from_mode(0o755));
}

#[test]
fn windows_helpers_aliases_settings_urls_battery_and_bmp() {
    // Persian / Arabic / English normalization and battery formatting
    assert_eq!(win_helpers::normalize_text("كرم\u{200c}تست"), "کرم تست");
    assert_eq!(win_helpers::to_persian_digits("85%"), "۸۵%");
    assert_eq!(
        win_helpers::format_battery_summary_fa(None, false),
        "این دستگاه باتری گزارش نمی‌دهد."
    );
    let b_ac = win_helpers::format_battery_summary_fa(Some(120), true);
    assert!(b_ac.contains("۱۰۰") && b_ac.contains("به برق وصل"));
    let b_dc = win_helpers::format_battery_summary_fa(Some(42), false);
    assert!(b_dc.contains("۴۲") && b_dc.contains("روی باتری"));

    // Settings URI mapping
    assert_eq!(win_helpers::map_settings_uri(None), "ms-settings:");
    assert_eq!(win_helpers::map_settings_uri(Some("wifi")), "ms-settings:network-wifi");
    assert_eq!(win_helpers::map_settings_uri(Some("وای فای")), "ms-settings:network-wifi");
    assert_eq!(win_helpers::map_settings_uri(Some("بلوتوث")), "ms-settings:bluetooth");
    assert_eq!(win_helpers::map_settings_uri(Some("صدا")), "ms-settings:sound");
    assert_eq!(win_helpers::map_settings_uri(Some("unknown-page")), "ms-settings:");

    // URL validation (strict http/https only, zero injection)
    assert_eq!(
        win_helpers::validate_http_url("https://example.com/path?q=1").unwrap(),
        "https://example.com/path?q=1"
    );
    assert!(win_helpers::validate_http_url("http://localhost:8080").is_ok());
    for bad in [
        "",
        "   ",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "cmd.exe /c calc",
        "https://example.com\nfoo",
        "https://example.com with spaces",
        "https:///nohost",
        "https://..evil.com",
    ] {
        assert!(win_helpers::validate_http_url(bad).is_err(), "should reject: {bad}");
    }

    // App aliases and matching
    assert_eq!(win_helpers::match_app_alias("گوگل کروم"), Some("Google Chrome"));
    assert_eq!(win_helpers::match_app_alias("ويژوال استوديو كد"), Some("Visual Studio Code"));
    assert_eq!(win_helpers::match_app_alias("ماشین حساب"), Some("Calculator"));
    assert_eq!(win_helpers::strip_app_filler("لطفا کروم رو باز کن"), "کروم");

    let apps = vec![
        ("Google Chrome".to_string(), "C:\\chrome.lnk".to_string()),
        ("Visual Studio Code".to_string(), "C:\\code.lnk".to_string()),
        ("Calculator".to_string(), "C:\\calc.lnk".to_string()),
    ];
    assert_eq!(win_helpers::find_best_app_index("لطفا کروم رو باز کن", &apps), Some(0));
    assert_eq!(win_helpers::find_best_app_index("وی اس کد", &apps), Some(1));
    assert_eq!(win_helpers::find_best_app_index("calc", &apps), Some(2));
    assert_eq!(win_helpers::find_best_app_index("", &apps), None);
    assert!(win_helpers::is_blocked_shortcut_name("Uninstall Foo"));
    assert!(!win_helpers::is_blocked_shortcut_name("Visual Studio Code"));

    // BMP encoder
    let pixels = vec![0u8; 2 * 3 * 4];
    let bmp = win_helpers::build_bmp_bytes(2, 3, &pixels).unwrap();
    assert_eq!(&bmp[0..2], b"BM");
    assert_eq!(bmp.len(), 54 + 24);
    assert_eq!(i32::from_le_bytes(bmp[18..22].try_into().unwrap()), 2);
    assert_eq!(i32::from_le_bytes(bmp[22..26].try_into().unwrap()), 3);
    assert!(win_helpers::build_bmp_bytes(2, 3, &[0u8; 4]).is_err());

    // Windows Virtual-Key mapping
    assert_eq!(win_helpers::map_windows_vk("ctrl"), Some(0x11));
    assert_eq!(win_helpers::map_windows_vk("alt"), Some(0x12));
    assert_eq!(win_helpers::map_windows_vk("shift"), Some(0x10));
    assert_eq!(win_helpers::map_windows_vk("super"), Some(0x5B));
    assert_eq!(win_helpers::map_windows_vk("enter"), Some(0x0D));
    assert_eq!(win_helpers::map_windows_vk("esc"), Some(0x1B));
    assert_eq!(win_helpers::map_windows_vk("f4"), Some(0x73));
    assert_eq!(win_helpers::map_windows_vk("a"), Some(u16::from(b'A')));
    assert_eq!(win_helpers::map_windows_vk("9"), Some(u16::from(b'9')));
    assert_eq!(win_helpers::map_windows_vk("unknown_key"), None);
}

#[test]
fn mock_backend_enforces_confirmations_on_sensitive_actions() {
    let backend = MockBackend::new();

    for action in [PowerAction::Sleep, PowerAction::Shutdown, PowerAction::Restart] {
        assert!(matches!(
            backend.power_action(action, false),
            Err(PlatformError::ConfirmationRequired(_))
        ));
        assert!(backend.power_action(action, true).is_ok());
    }

    assert!(matches!(
        backend.close_app("firefox", false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(backend.close_app("firefox", true).unwrap());

    assert!(matches!(
        backend.print_file(Path::new("report.pdf"), 1, false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(backend.print_file(Path::new("report.pdf"), 1, true).is_ok());

    assert!(matches!(
        backend.empty_recycle_bin(false),
        Err(PlatformError::ConfirmationRequired(_))
    ));
    assert!(backend.empty_recycle_bin(true).is_ok());

    assert_eq!(backend.set_volume(150).unwrap(), 100);
    assert_eq!(backend.get_volume().unwrap(), 100);
    assert_eq!(backend.set_brightness(200).unwrap(), 100);
    assert!(backend.recorded_actions().contains(&"empty_recycle_bin".to_string()));
}

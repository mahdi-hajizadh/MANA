//! Pure-Rust `.desktop` application discovery, Persian/English alias matching, launch, and close.

use crate::error::{PlatformError, PlatformResult};
use crate::linux::session::{command_exists, home_dir, run_command, spawn_detached};
use crate::types::AppEntry;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use walkdir::WalkDir;

/// Parsed freedesktop `.desktop` entry with metadata for matching and launching.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedDesktopApp {
    pub id: String,
    pub name: String,
    pub name_fa: Option<String>,
    pub generic_name: Option<String>,
    pub keywords: Vec<String>,
    pub exec: Option<String>,
    pub path: PathBuf,
}

impl ParsedDesktopApp {
    pub fn to_app_entry(&self) -> AppEntry {
        AppEntry {
            name: self.name.clone(),
            id: self.id.clone(),
            exec: self.exec.clone(),
        }
    }
}

/// Default `.desktop` search directories ordered by priority (user overrides system).
pub fn default_desktop_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(home) = home_dir() {
        dirs.push(home.join(".local/share/applications"));
        dirs.push(home.join(".local/share/flatpak/exports/share/applications"));
    }
    dirs.push(PathBuf::from("/usr/local/share/applications"));
    dirs.push(PathBuf::from("/usr/share/applications"));
    dirs.push(PathBuf::from("/var/lib/flatpak/exports/share/applications"));
    dirs
}

/// Parse a `.desktop` file from disk, skipping hidden or `NoDisplay=true` entries.
pub fn parse_desktop_file(path: &Path) -> Option<ParsedDesktopApp> {
    let id = path.file_stem()?.to_str()?.to_string();
    let content = fs::read_to_string(path).ok()?;
    parse_desktop_content(&id, path.to_path_buf(), &content)
}

/// Parse raw `.desktop` file content, inspecting only the `[Desktop Entry]` group.
pub fn parse_desktop_content(id: &str, path: PathBuf, content: &str) -> Option<ParsedDesktopApp> {
    let mut in_desktop_entry = false;
    let mut entry_type: Option<String> = None;
    let mut name: Option<String> = None;
    let mut name_fa: Option<String> = None;
    let mut generic_name: Option<String> = None;
    let mut keywords: Vec<String> = Vec::new();
    let mut exec: Option<String> = None;
    let mut no_display = false;
    let mut hidden = false;

    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            in_desktop_entry = line == "[Desktop Entry]";
            continue;
        }
        if !in_desktop_entry {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim();
        let value = value.trim();
        match key {
            "Type" => entry_type = Some(value.to_string()),
            "Name" => name = Some(value.to_string()),
            "Name[fa]" | "Name[fa_IR]" => {
                if name_fa.is_none() && !value.is_empty() {
                    name_fa = Some(value.to_string());
                }
            }
            "GenericName" => {
                if !value.is_empty() {
                    generic_name = Some(value.to_string());
                }
            }
            "Keywords" => {
                keywords = value
                    .split(';')
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
                    .collect();
            }
            "Exec" => {
                if !value.is_empty() {
                    exec = Some(value.to_string());
                }
            }
            "NoDisplay" => no_display = value.eq_ignore_ascii_case("true"),
            "Hidden" => hidden = value.eq_ignore_ascii_case("true"),
            _ => {}
        }
    }

    if no_display || hidden {
        return None;
    }
    if entry_type
        .as_deref()
        .is_some_and(|t| !t.eq_ignore_ascii_case("Application"))
    {
        return None;
    }

    let name = name?;
    if name.is_empty() {
        return None;
    }

    Some(ParsedDesktopApp {
        id: id.to_string(),
        name,
        name_fa,
        generic_name,
        keywords,
        exec,
        path,
    })
}

/// Scan multiple application directories and deduplicate by desktop ID (earlier dirs win).
pub fn scan_desktop_dirs(dirs: &[PathBuf]) -> Vec<ParsedDesktopApp> {
    let mut seen = HashSet::new();
    let mut apps = Vec::new();

    for dir in dirs {
        if !dir.is_dir() {
            continue;
        }
        for entry in WalkDir::new(dir)
            .max_depth(3)
            .follow_links(false)
            .into_iter()
            .filter_map(|e| e.ok())
        {
            let path = entry.path();
            if !path.is_file() || path.extension().and_then(|s| s.to_str()) != Some("desktop") {
                continue;
            }
            if let Some(app) = parse_desktop_file(path) {
                if seen.insert(app.id.to_lowercase()) {
                    apps.push(app);
                }
            }
        }
    }

    apps.sort_by_key(|a| a.name.to_lowercase());
    apps
}

/// Tokenize a `.desktop` `Exec=` command and strip freedesktop field codes (`%u`, `%f`, etc.).
pub fn sanitize_exec(exec: &str) -> Vec<String> {
    let raw_tokens = split_desktop_command(exec);
    let mut result = Vec::with_capacity(raw_tokens.len());

    for token in raw_tokens {
        let cleaned = strip_field_codes(&token);
        if !cleaned.is_empty() {
            result.push(cleaned);
        }
    }

    result
}

fn split_desktop_command(input: &str) -> Vec<String> {
    let mut tokens = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut escaped = false;

    for ch in input.chars() {
        if escaped {
            current.push(ch);
            escaped = false;
            continue;
        }
        match quote {
            Some(q) if ch == q => quote = None,
            Some('"') if ch == '\\' => escaped = true,
            Some(_) => current.push(ch),
            None => match ch {
                '\\' => escaped = true,
                '"' | '\'' => quote = Some(ch),
                c if c.is_whitespace() => {
                    if !current.is_empty() {
                        tokens.push(std::mem::take(&mut current));
                    }
                }
                _ => current.push(ch),
            },
        }
    }
    if !current.is_empty() {
        tokens.push(current);
    }
    tokens
}

fn strip_field_codes(token: &str) -> String {
    let mut out = String::with_capacity(token.len());
    let mut chars = token.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '%' {
            match chars.peek().copied() {
                Some('%') => {
                    chars.next();
                    out.push('%');
                }
                Some('f' | 'F' | 'u' | 'U' | 'd' | 'D' | 'n' | 'N' | 'i' | 'c' | 'k' | 'v' | 'm') => {
                    chars.next();
                }
                Some(_) | None => {}
            }
        } else {
            out.push(ch);
        }
    }
    out
}

/// Expand Persian and common English app aliases to candidate desktop IDs / names.
pub fn expand_app_aliases(query: &str) -> Vec<String> {
    let normalized = query.trim().to_lowercase();
    let mut candidates = vec![normalized.clone()];

    let extra: &[&str] = match normalized.as_str() {
        "کروم" | "گوگل کروم" | "chrome" | "google chrome" => {
            &["google-chrome", "com.google.chrome", "chromium"]
        }
        "فایرفاکس" | "مرورگر" | "firefox" => &["firefox", "org.mozilla.firefox"],
        "تلگرام" | "telegram" => &["telegram", "org.telegram.desktop"],
        "ترمینال" | "کنسول" | "terminal" | "shell" => &[
            "com.mitchellh.ghostty",
            "ghostty",
            "org.gnome.terminal",
            "gnome-terminal",
            "ptyxis",
            "konsole",
            "kitty",
            "alacritty",
            "xfce4-terminal",
        ],
        "فایل" | "فایل‌ها" | "فایلها" | "فایل منیجر" | "files" | "file manager" => &[
            "org.gnome.nautilus",
            "nautilus",
            "dolphin",
            "thunar",
            "nemo",
        ],
        "تنظیمات" | "settings" => &[
            "org.gnome.settings",
            "gnome-control-center",
            "systemsettings",
            "xfce4-settings-manager",
        ],
        "کد" | "وی‌اس‌کد" | "وی اس کد" | "vscode" | "vs code" | "code" => {
            &["code", "cursor", "com.visualstudio.code"]
        }
        "ماشین حساب" | "calculator" | "calc" => {
            &["org.gnome.calculator", "gnome-calculator", "kcalc"]
        }
        "یادداشت" | "ویرایشگر" | "ویرایشگر متن" | "text editor" | "notepad" => {
            &["org.gnome.texteditor", "gedit", "kate"]
        }
        _ => &[],
    };

    for item in extra {
        candidates.push((*item).to_string());
    }
    candidates
}

/// Find the best matching parsed desktop app for a user query.
pub fn find_app_in_list<'a>(
    apps: &'a [ParsedDesktopApp],
    query: &str,
) -> Option<&'a ParsedDesktopApp> {
    let trimmed = query.trim();
    if trimmed.is_empty() {
        return None;
    }
    let candidates = expand_app_aliases(trimmed);

    // 1. Exact ID or exact name match
    for cand in &candidates {
        if let Some(app) = apps.iter().find(|a| {
            a.id.eq_ignore_ascii_case(cand)
                || a.name.eq_ignore_ascii_case(cand)
                || a.name_fa
                    .as_deref()
                    .is_some_and(|fa| fa.trim().to_lowercase() == *cand)
        }) {
            return Some(app);
        }
    }

    // 2. Substring match on ID, name, Persian name, generic name, or keywords
    for cand in &candidates {
        if let Some(app) = apps.iter().find(|a| {
            a.id.to_lowercase().contains(cand)
                || a.name.to_lowercase().contains(cand)
                || a.name_fa
                    .as_deref()
                    .is_some_and(|fa| fa.to_lowercase().contains(cand))
                || a.generic_name
                    .as_deref()
                    .is_some_and(|g| g.to_lowercase().contains(cand))
                || a.keywords.iter().any(|k| k.to_lowercase().contains(cand))
        }) {
            return Some(app);
        }
    }

    None
}

/// List visible desktop applications installed on the system.
pub fn list_apps() -> PlatformResult<Vec<AppEntry>> {
    let apps = scan_desktop_dirs(&default_desktop_dirs());
    Ok(apps.iter().map(ParsedDesktopApp::to_app_entry).collect())
}

/// Launch a desktop application by name, Persian alias, or desktop ID.
pub fn launch_app(name_or_id: &str) -> PlatformResult<String> {
    let trimmed = name_or_id.trim();
    if trimmed.is_empty() {
        return Err(PlatformError::InvalidInput(
            "نام برنامه نمی‌تواند خالی باشد.".to_string(),
        ));
    }

    let apps = scan_desktop_dirs(&default_desktop_dirs());
    let app = find_app_in_list(&apps, trimmed)
        .ok_or_else(|| PlatformError::NotFound(format!("برنامه «{trimmed}» پیدا نشد.")))?;

    if command_exists("gio") {
        if let Some(path_str) = app.path.to_str() {
            if spawn_detached("gio", &["launch", path_str]).is_ok() {
                return Ok(app.name.clone());
            }
        }
    }

    if command_exists("gtk-launch") && spawn_detached("gtk-launch", &[&app.id]).is_ok() {
        return Ok(app.name.clone());
    }

    if let Some(exec) = app.exec.as_deref() {
        let argv = sanitize_exec(exec);
        if let Some((program, args)) = argv.split_first() {
            let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
            spawn_detached(program, &arg_refs)?;
            return Ok(app.name.clone());
        }
    }

    Err(PlatformError::OsError(format!(
        "امکان اجرای برنامه «{}» وجود ندارد.",
        app.name
    )))
}

/// Close a running application by name/alias/ID. Strictly requires `confirmed == true`.
pub fn close_app(name_or_id: &str, confirmed: bool) -> PlatformResult<bool> {
    if !confirmed {
        return Err(PlatformError::ConfirmationRequired(format!(
            "close_app:{name_or_id}"
        )));
    }

    let trimmed = name_or_id.trim();
    if trimmed.is_empty() {
        return Err(PlatformError::InvalidInput(
            "نام برنامه برای بستن نمی‌تواند خالی باشد.".to_string(),
        ));
    }

    if !command_exists("pkill") {
        return Err(PlatformError::MissingDependency("pkill".to_string()));
    }

    let mut targets = Vec::new();
    let apps = scan_desktop_dirs(&default_desktop_dirs());
    if let Some(first) = find_app_in_list(&apps, trimmed)
        .and_then(|app| app.exec.as_deref())
        .and_then(|exec| sanitize_exec(exec).into_iter().next())
    {
        if let Some(base) = Path::new(&first).file_name().and_then(|s| s.to_str()) {
            targets.push(base.to_string());
        }
    }

    for cand in expand_app_aliases(trimmed) {
        if !cand.is_empty() && !cand.starts_with('-') && !targets.contains(&cand) {
            targets.push(cand);
        }
    }

    for target in targets {
        if target.starts_with('-') || target.len() > 128 {
            continue;
        }
        // `pkill -x` exits 0 if at least one process was signaled, 1 if none matched.
        match run_command("pkill", &["-x", "--", &target]) {
            Ok(_) => return Ok(true),
            Err(PlatformError::OsError(msg)) if msg.contains("کد خروج Some(1)") => continue,
            Err(err) => return Err(err),
        }
    }

    Ok(false)
}

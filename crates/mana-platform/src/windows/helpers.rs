//! Pure cross-platform logic helpers used by the Windows backend.
//!
//! Kept free of Win32 imports so these helpers can be compiled and thoroughly
//! unit-tested on Linux as well as Windows.

const BLOCKED_SHORTCUT_TERMS: &[&str] = &[
    "uninstall ",
    "install additional",
    "help",
    "manual",
    "documentation",
    "website",
    "homepage",
    "release notes",
    "license",
    "faq",
    "on the web",
    "guide",
    "what is new",
    "reset preferences",
];

const FILLER_WORDS: &[&str] = &[
    "رو",
    "را",
    "باز",
    "کن",
    "کنید",
    "برو",
    "تو",
    "توی",
    "به",
    "بیار",
    "بالا",
    "یه",
    "یک",
    "لطفا",
    "لطفاً",
    "برنامه",
    "اپ",
    "اجرا",
    "بزن",
    "ببند",
    "open",
    "launch",
    "start",
    "close",
    "app",
];

const APP_ALIASES: &[(&str, &str)] = &[
    ("گوگل کروم", "Google Chrome"),
    ("کروم", "Google Chrome"),
    ("chrome", "Google Chrome"),
    ("فایرفاکس", "Firefox"),
    ("firefox", "Firefox"),
    ("مایکروسافت ادج", "Microsoft Edge"),
    ("ادج", "Microsoft Edge"),
    ("edge", "Microsoft Edge"),
    ("تلگرام", "Telegram"),
    ("telegram", "Telegram"),
    ("واتساپ", "WhatsApp"),
    ("واتس اپ", "WhatsApp"),
    ("whatsapp", "WhatsApp"),
    ("ایتا", "Eitaa"),
    ("آی گپ", "iGap Messenger"),
    ("ایگپ", "iGap Messenger"),
    ("بله", "Bale"),
    ("اینستاگرام", "Instagram"),
    ("یوتیوب", "YouTube"),
    ("ورد", "Word"),
    ("word", "Word"),
    ("اکسل", "Excel"),
    ("excel", "Excel"),
    ("پاورپوینت", "PowerPoint"),
    ("powerpoint", "PowerPoint"),
    ("اوتلوک", "Outlook"),
    ("اوت لوک", "Outlook"),
    ("تیمز", "Microsoft Teams"),
    ("ویژوال استودیو کد", "Visual Studio Code"),
    ("ویژوال استدیو کد", "Visual Studio Code"),
    ("ویژوال استودیو کود", "Visual Studio Code"),
    ("وی اس کد", "Visual Studio Code"),
    ("ویس کد", "Visual Studio Code"),
    ("ویسکد", "Visual Studio Code"),
    ("vs code", "Visual Studio Code"),
    ("vscode", "Visual Studio Code"),
    ("ماشین حساب", "Calculator"),
    ("calculator", "Calculator"),
    ("دفترچه یادداشت", "Notepad"),
    ("نوت پد", "Notepad"),
    ("نوتپد", "Notepad"),
    ("notepad", "Notepad"),
    ("پینت", "Paint"),
    ("paint", "Paint"),
    ("تنظیمات", "Settings"),
    ("settings", "Settings"),
    ("تسک منیجر", "Task Manager"),
    ("مدیریت وظایف", "Task Manager"),
    ("کنترل پنل", "Control Panel"),
    ("ترمینال", "Terminal"),
    ("پاورشل", "Windows PowerShell"),
    ("کامند پرامپت", "Command Prompt"),
    ("فایل اکسپلورر", "File Explorer"),
    ("اکسپلورر", "File Explorer"),
    ("کلود", "Claude"),
    ("چت جی پی تی", "ChatGPT"),
    ("دیپ سیک", "DeepSeek"),
    ("جمینای", "Google Gemini"),
    ("کوپایلت", "Copilot"),
    ("وی ال سی", "VLC media player"),
    ("مدیا پلیر", "Media Player"),
    ("وین رار", "WinRAR"),
    ("گیت هاب", "GitHub"),
    ("ویرچوال باکس", "VirtualBox"),
    ("اسنیپینگ تول", "Snipping Tool"),
];

/// Normalize Persian/Arabic characters, ZWNJ, whitespace, and case.
pub fn normalize_text(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut prev_space = true;

    for ch in input.chars() {
        let mapped = match ch {
            'ي' | 'ى' => Some('ی'),
            'ك' => Some('ک'),
            'ة' | 'ۀ' => Some('ه'),
            '\u{0640}' => None,
            '\u{200c}' | '\u{200d}' | '\u{200e}' | '\u{200f}' => Some(' '),
            c if c.is_whitespace() => Some(' '),
            c => Some(c),
        };
        if let Some(c) = mapped {
            if c == ' ' {
                if !prev_space {
                    out.push(' ');
                    prev_space = true;
                }
            } else {
                for lc in c.to_lowercase() {
                    out.push(lc);
                }
                prev_space = false;
            }
        }
    }

    if out.ends_with(' ') {
        out.pop();
    }
    out
}

/// Convert ASCII digits to Persian digits.
pub fn to_persian_digits(input: &str) -> String {
    input
        .chars()
        .map(|c| match c {
            '0' => '۰',
            '1' => '۱',
            '2' => '۲',
            '3' => '۳',
            '4' => '۴',
            '5' => '۵',
            '6' => '۶',
            '7' => '۷',
            '8' => '۸',
            '9' => '۹',
            other => other,
        })
        .collect()
}

/// Clamp a percentage value into `0..=100`.
pub fn clamp_percent(value: u8) -> u8 {
    value.min(100)
}

/// Format a battery status into a speakable Persian summary.
pub fn format_battery_summary_fa(percent: Option<u8>, plugged_in: bool) -> String {
    match percent {
        None => "این دستگاه باتری گزارش نمی‌دهد.".to_string(),
        Some(pct) => {
            let clamped = clamp_percent(pct);
            let plug = if plugged_in {
                "و به برق وصل است"
            } else {
                "و روی باتری کار می‌کند"
            };
            format!(
                "شارژ باتری حدود {} درصد است {plug}.",
                to_persian_digits(&clamped.to_string())
            )
        }
    }
}

/// Map a Persian or English Windows Settings page name to an `ms-settings:` URI.
pub fn map_settings_uri(page: Option<&str>) -> &'static str {
    let key = normalize_text(page.unwrap_or(""));
    match key.as_str() {
        "" | "home" | "تنظیمات" => "ms-settings:",
        "system" | "سیستم" => "ms-settings:system",
        "display" | "نمایش" | "صفحه نمایش" | "صفحه" => "ms-settings:display",
        "bluetooth" | "بلوتوث" => "ms-settings:bluetooth",
        "network" | "شبکه" | "اینترنت" => "ms-settings:network",
        "wifi" | "wi-fi" | "وای فای" => "ms-settings:network-wifi",
        "sound" | "audio" | "صدا" | "صوت" => "ms-settings:sound",
        "apps" | "app" | "برنامه ها" | "برنامه" => "ms-settings:appsfeatures",
        "update" | "updates" | "آپدیت" | "بروزرسانی" | "به روزرسانی" => {
            "ms-settings:windowsupdate"
        }
        "personalization" | "شخصی سازی" | "تم" => "ms-settings:personalization",
        "power" | "battery" | "باتری" | "برق" => "ms-settings:batterysaver",
        "privacy" | "حریم خصوصی" => "ms-settings:privacy",
        "time" | "date" | "ساعت" | "تاریخ" => "ms-settings:dateandtime",
        _ => "ms-settings:",
    }
}

/// Strictly validate that a URL is an `http://` or `https://` URL with a host
/// and no control characters or embedded whitespace.
pub fn validate_http_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err("آدرس اینترنتی خالی است.".to_string());
    }
    if trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err("آدرس اینترنتی شامل کاراکتر نامعتبر است.".to_string());
    }

    let lower = trimmed.to_ascii_lowercase();
    let rest = if let Some(r) = lower.strip_prefix("https://") {
        r
    } else if let Some(r) = lower.strip_prefix("http://") {
        r
    } else {
        return Err("فقط آدرس‌های http:// و https:// مجاز هستند.".to_string());
    };

    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let host = authority.split(':').next().unwrap_or("");
    if host.is_empty() || host.starts_with('.') || host.contains("..") {
        return Err("نام دامنه در آدرس اینترنتی نامعتبر است.".to_string());
    }

    Ok(trimmed.to_string())
}

/// Resolve a spoken Persian or English app alias to its canonical English name.
pub fn match_app_alias(input: &str) -> Option<&'static str> {
    let norm = normalize_text(input);
    if norm.is_empty() {
        return None;
    }

    let padded = format!(" {norm} ");
    let mut best: Option<(&str, &str)> = None;
    for &(alias, target) in APP_ALIASES {
        let alias_norm = normalize_text(alias);
        let alias_padded = format!(" {alias_norm} ");
        if (norm == alias_norm || padded.contains(&alias_padded))
            && best.map(|(b, _)| alias.len() > b.len()).unwrap_or(true)
        {
            best = Some((alias, target));
        }
    }
    best.map(|(_, target)| target)
}

/// Return `true` if a Start Menu shortcut label looks like uninstall/docs noise.
pub fn is_blocked_shortcut_name(name: &str) -> bool {
    let low = name.to_lowercase();
    BLOCKED_SHORTCUT_TERMS.iter().any(|term| low.contains(term))
}

/// Strip common Persian/English spoken filler words from an app query.
pub fn strip_app_filler(input: &str) -> String {
    let norm = normalize_text(input);
    norm.split(' ')
        .filter(|w| !w.is_empty() && !FILLER_WORDS.contains(w))
        .collect::<Vec<_>>()
        .join(" ")
}

/// Find the best matching index inside a slice of `(display_name, id)` pairs.
pub fn find_best_app_index(query: &str, apps: &[(String, String)]) -> Option<usize> {
    let raw_norm = normalize_text(query);
    if raw_norm.is_empty() || apps.is_empty() {
        return None;
    }

    let stripped = strip_app_filler(&raw_norm);
    let alias_target = match_app_alias(&raw_norm)
        .or_else(|| (!stripped.is_empty()).then(|| match_app_alias(&stripped)).flatten());

    let mut needles = Vec::new();
    if let Some(target) = alias_target {
        needles.push(normalize_text(target));
    }
    if !stripped.is_empty() {
        needles.push(stripped);
    }
    needles.push(raw_norm);

    for needle in &needles {
        // 1. Exact id or exact display name match
        if let Some(idx) = apps.iter().position(|(name, id)| {
            normalize_text(name) == *needle || normalize_text(id) == *needle
        }) {
            return Some(idx);
        }
        // 2. Prefix match
        if let Some(idx) = apps
            .iter()
            .position(|(name, _)| normalize_text(name).starts_with(needle))
        {
            return Some(idx);
        }
        // 3. Substring match
        if let Some(idx) = apps
            .iter()
            .position(|(name, _)| normalize_text(name).contains(needle))
        {
            return Some(idx);
        }
    }

    None
}

/// Encode uncompressed 32-bit BGRA bottom-up pixels into a valid BMP file.
pub fn build_bmp_bytes(width: u32, height: u32, bgra_bottom_up: &[u8]) -> Result<Vec<u8>, String> {
    let expected = (width as usize)
        .checked_mul(height as usize)
        .and_then(|px| px.checked_mul(4))
        .ok_or_else(|| "ابعاد تصویر بیش از حد بزرگ است.".to_string())?;
    if bgra_bottom_up.len() != expected {
        return Err("اندازه بافر پیکسل تصویر با ابعاد همخوان نیست.".to_string());
    }

    const HEADER_SIZE: u32 = 14 + 40;
    let file_size = HEADER_SIZE
        .checked_add(expected as u32)
        .ok_or_else(|| "حجم فایل BMP بیش از حد بزرگ است.".to_string())?;

    let mut buf = Vec::with_capacity(file_size as usize);
    // BITMAPFILEHEADER (14 bytes)
    buf.extend_from_slice(b"BM");
    buf.extend_from_slice(&file_size.to_le_bytes());
    buf.extend_from_slice(&0u16.to_le_bytes());
    buf.extend_from_slice(&0u16.to_le_bytes());
    buf.extend_from_slice(&HEADER_SIZE.to_le_bytes());
    // BITMAPINFOHEADER (40 bytes)
    buf.extend_from_slice(&40u32.to_le_bytes());
    buf.extend_from_slice(&(width as i32).to_le_bytes());
    buf.extend_from_slice(&(height as i32).to_le_bytes());
    buf.extend_from_slice(&1u16.to_le_bytes()); // planes
    buf.extend_from_slice(&32u16.to_le_bytes()); // bpp
    buf.extend_from_slice(&0u32.to_le_bytes()); // BI_RGB
    buf.extend_from_slice(&(expected as u32).to_le_bytes());
    buf.extend_from_slice(&0i32.to_le_bytes()); // x ppm
    buf.extend_from_slice(&0i32.to_le_bytes()); // y ppm
    buf.extend_from_slice(&0u32.to_le_bytes()); // colors used
    buf.extend_from_slice(&0u32.to_le_bytes()); // important colors
    buf.extend_from_slice(bgra_bottom_up);
    Ok(buf)
}

/// Map a normalized key name to a Win32 Virtual-Key code (`VK_*`).
///
/// Kept free of `windows-rs` imports so this mapping is unit-testable on Linux.
pub fn map_windows_vk(key: &str) -> Option<u16> {
    let code = match key.trim().to_ascii_lowercase().as_str() {
        "ctrl" | "control" | "lctrl" | "rctrl" => 0x11, // VK_CONTROL
        "alt" | "lalt" | "ralt" | "menu" => 0x12,       // VK_MENU
        "shift" | "lshift" | "rshift" => 0x10,          // VK_SHIFT
        "super" | "win" | "lwin" | "meta" | "cmd" => 0x5B, // VK_LWIN
        "enter" | "return" => 0x0D,                     // VK_RETURN
        "escape" | "esc" => 0x1B,                       // VK_ESCAPE
        "tab" => 0x09,                                  // VK_TAB
        "space" | "spacebar" => 0x20,                   // VK_SPACE
        "backspace" | "bs" => 0x08,                     // VK_BACK
        "delete" | "del" => 0x2E,                       // VK_DELETE
        "insert" => 0x2D,                               // VK_INSERT
        "home" => 0x24,                                 // VK_HOME
        "end" => 0x23,                                  // VK_END
        "pageup" | "pgup" => 0x21,                      // VK_PRIOR
        "pagedown" | "pgdn" => 0x22,                    // VK_NEXT
        "left" => 0x25,                                 // VK_LEFT
        "up" => 0x26,                                   // VK_UP
        "right" => 0x27,                                // VK_RIGHT
        "down" => 0x28,                                 // VK_DOWN
        "f1" => 0x70,
        "f2" => 0x71,
        "f3" => 0x72,
        "f4" => 0x73,
        "f5" => 0x74,
        "f6" => 0x75,
        "f7" => 0x76,
        "f8" => 0x77,
        "f9" => 0x78,
        "f10" => 0x79,
        "f11" => 0x7A,
        "f12" => 0x7B,
        s if s.len() == 1 => {
            let b = s.as_bytes()[0].to_ascii_uppercase();
            if b.is_ascii_alphanumeric() {
                u16::from(b)
            } else {
                return None;
            }
        }
        _ => return None,
    };
    Some(code)
}

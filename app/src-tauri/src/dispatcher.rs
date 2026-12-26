use mana_platform::{
    ClickKind, CursorPosition, MediaAction, MouseButton, MouseOverrideGuard, PlatformError,
    PowerAction, SystemBackend, UserFolder, WindowAction,
};
use mana_protocol::{error_codes, is_sensitive_tool, ToolCallParams, ToolResultPayload};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Instant;

/// Monotonic millisecond timestamp shared by host cursor recording and override polling.
pub fn input_guard_now_ms() -> u64 {
    static START: OnceLock<Instant> = OnceLock::new();
    let start = START.get_or_init(Instant::now);
    start.elapsed().as_millis() as u64
}

fn record_agent_move(
    mouse_override: Option<&Arc<Mutex<MouseOverrideGuard>>>,
    x: i32,
    y: i32,
) {
    if let Some(guard) = mouse_override {
        if let Ok(mut g) = guard.lock() {
            g.record_agent_move(CursorPosition { x, y }, input_guard_now_ms());
        }
    }
}

/// Routes JSON-RPC `tool_call` requests to [`SystemBackend`] while strictly
/// enforcing confirmation guards on all sensitive actions.
pub fn dispatch_tool(backend: &dyn SystemBackend, call: &ToolCallParams) -> ToolResultPayload {
    dispatch_tool_with_guard(backend, call, None)
}

/// Same as [`dispatch_tool`], notifying `mouse_override` right before agent-initiated
/// pointer moves (`click_at` / `scroll_at`) so self-moves never trigger a false override.
pub fn dispatch_tool_with_guard(
    backend: &dyn SystemBackend,
    call: &ToolCallParams,
    mouse_override: Option<&Arc<Mutex<MouseOverrideGuard>>>,
) -> ToolResultPayload {
    let tool = call.tool.trim();

    if is_sensitive_tool(tool) && !call.confirmed {
        return ToolResultPayload {
            call_id: call.call_id.clone(),
            ok: false,
            message_fa: format!("تایید کاربر برای انجام عملیات حساس «{tool}» الزامی است."),
            data: Some(json!({ "tool": tool, "requires_confirmation": true })),
            error_code: Some(error_codes::CONFIRMATION_REQUIRED),
        };
    }

    match execute_inner(backend, tool, &call.args, call.confirmed, mouse_override) {
        Ok((message_fa, data)) => ToolResultPayload {
            call_id: call.call_id.clone(),
            ok: true,
            message_fa,
            data,
            error_code: None,
        },
        Err(err) => ToolResultPayload {
            call_id: call.call_id.clone(),
            ok: false,
            message_fa: err.to_string(),
            data: None,
            error_code: Some(map_platform_error(&err)),
        },
    }
}

fn map_platform_error(err: &PlatformError) -> i32 {
    match err {
        PlatformError::ConfirmationRequired(_) => error_codes::CONFIRMATION_REQUIRED,
        PlatformError::Unsupported(_) => error_codes::UNSUPPORTED_PLATFORM,
        PlatformError::InvalidInput(_) => error_codes::INVALID_PARAMS,
        _ => error_codes::TOOL_EXECUTION_ERROR,
    }
}

fn arg_u8(args: &Value, keys: &[&str]) -> Option<u8> {
    for k in keys {
        if let Some(v) = args.get(*k) {
            if let Some(n) = v.as_i64() {
                return Some(n.clamp(0, 100) as u8);
            }
            if let Some(f) = v.as_f64() {
                return Some(f.round().clamp(0.0, 100.0) as u8);
            }
        }
    }
    None
}

fn arg_i64(args: &Value, keys: &[&str]) -> Option<i64> {
    for k in keys {
        if let Some(v) = args.get(*k) {
            if let Some(n) = v.as_i64() {
                return Some(n);
            }
            if let Some(f) = v.as_f64() {
                return Some(f.round() as i64);
            }
        }
    }
    None
}

fn arg_i32(args: &Value, keys: &[&str]) -> Result<Option<i32>, PlatformError> {
    for k in keys {
        if let Some(v) = args.get(*k) {
            let n = if let Some(n) = v.as_i64() {
                n
            } else if let Some(f) = v.as_f64() {
                if !f.is_finite() {
                    return Err(PlatformError::InvalidInput(format!(
                        "مقدار عددی نامعتبر برای {k}"
                    )));
                }
                f.round() as i64
            } else {
                return Err(PlatformError::InvalidInput(format!(
                    "فیلد {k} باید عدد باشد"
                )));
            };
            let narrowed = i32::try_from(n).map_err(|_| {
                PlatformError::InvalidInput(format!("مقدار {k} خارج از محدوده مجاز است"))
            })?;
            return Ok(Some(narrowed));
        }
    }
    Ok(None)
}

fn arg_usize(args: &Value, keys: &[&str]) -> Option<usize> {
    for k in keys {
        if let Some(v) = args.get(*k) {
            if let Some(n) = v.as_u64() {
                return usize::try_from(n).ok();
            }
            if let Some(n) = v.as_i64() {
                if n >= 0 {
                    return usize::try_from(n).ok();
                }
            }
        }
    }
    None
}

fn arg_string_vec(args: &Value, key: &str) -> Result<Vec<String>, PlatformError> {
    let arr = args
        .get(key)
        .and_then(Value::as_array)
        .ok_or_else(|| PlatformError::InvalidInput(format!("آرایه {key} لازم است")))?;
    let mut out = Vec::with_capacity(arr.len());
    for item in arr {
        let s = item
            .as_str()
            .ok_or_else(|| PlatformError::InvalidInput(format!("همه عناصر {key} باید رشته باشند")))?;
        out.push(s.to_string());
    }
    Ok(out)
}

fn parse_mouse_button(name: &str) -> Option<MouseButton> {
    match name.trim().to_lowercase().as_str() {
        "left" | "چپ" => Some(MouseButton::Left),
        "right" | "راست" => Some(MouseButton::Right),
        "middle" | "وسط" => Some(MouseButton::Middle),
        _ => None,
    }
}

fn parse_click_kind(name: &str) -> Option<ClickKind> {
    match name.trim().to_lowercase().as_str() {
        "single" | "تک" | "تکی" => Some(ClickKind::Single),
        "double" | "دبل" | "دوبار" => Some(ClickKind::Double),
        _ => None,
    }
}

fn arg_str<'a>(args: &'a Value, keys: &[&str]) -> Option<&'a str> {
    for k in keys {
        if let Some(s) = args.get(*k).and_then(Value::as_str) {
            let trimmed = s.trim();
            if !trimmed.is_empty() {
                return Some(trimmed);
            }
        }
    }
    None
}

fn parse_folder(name: &str) -> Option<UserFolder> {
    match name.trim().to_lowercase().as_str() {
        "desktop" | "دسکتاپ" => Some(UserFolder::Desktop),
        "documents" | "docs" | "اسناد" => Some(UserFolder::Documents),
        "downloads" | "دانلود" | "دانلودها" => Some(UserFolder::Downloads),
        "pictures" | "photos" | "تصاویر" | "عکس" | "عکس‌ها" => Some(UserFolder::Pictures),
        "music" | "موسیقی" | "آهنگ" => Some(UserFolder::Music),
        "videos" | "ویدیو" | "ویدیوها" => Some(UserFolder::Videos),
        _ => None,
    }
}

fn parse_window_action(name: &str) -> Option<WindowAction> {
    match name.trim().to_lowercase().as_str() {
        "minimize" | "min" | "کوچک" => Some(WindowAction::Minimize),
        "maximize" | "max" | "بزرگ" => Some(WindowAction::Maximize),
        "restore" | "normal" | "برگردان" => Some(WindowAction::Restore),
        _ => None,
    }
}

fn parse_media_action(name: &str) -> Option<MediaAction> {
    match name.trim().to_lowercase().as_str() {
        "play" | "pause" | "play_pause" | "toggle" | "پخش" | "توقف" => {
            Some(MediaAction::PlayPause)
        }
        "next" | "بعدی" => Some(MediaAction::Next),
        "previous" | "prev" | "قبلی" => Some(MediaAction::Previous),
        _ => None,
    }
}

fn execute_inner(
    backend: &dyn SystemBackend,
    tool: &str,
    args: &Value,
    confirmed: bool,
    mouse_override: Option<&Arc<Mutex<MouseOverrideGuard>>>,
) -> Result<(String, Option<Value>), PlatformError> {
    match tool {
        // Audio volume
        "get_volume" => {
            let percent = backend.get_volume()?;
            Ok((
                format!("صدا الان روی {percent} درصد است."),
                Some(json!({ "percent": percent })),
            ))
        }
        "set_volume" => {
            let percent = arg_u8(args, &["percent", "level", "value"])
                .ok_or_else(|| PlatformError::InvalidInput("مقدار percent لازم است".into()))?;
            let applied = backend.set_volume(percent)?;
            Ok((
                format!("صدا روی {applied} درصد تنظیم شد."),
                Some(json!({ "percent": applied })),
            ))
        }
        "change_volume" => {
            let delta = arg_i64(args, &["delta", "step", "amount"])
                .ok_or_else(|| PlatformError::InvalidInput("مقدار delta لازم است".into()))?;
            let current = i64::from(backend.get_volume()?);
            let target = (current + delta).clamp(0, 100) as u8;
            let applied = backend.set_volume(target)?;
            Ok((
                format!("صدا روی {applied} درصد تنظیم شد."),
                Some(json!({ "percent": applied })),
            ))
        }
        "toggle_mute" => {
            let muted = backend.toggle_mute()?;
            let msg = if muted {
                "صدا قطع شد."
            } else {
                "صدا وصل شد."
            };
            Ok((msg.to_string(), Some(json!({ "muted": muted }))))
        }

        // Display brightness
        "get_brightness" => {
            let percent = backend.get_brightness()?;
            Ok((
                format!("روشنایی صفحه روی {percent} درصد است."),
                Some(json!({ "percent": percent })),
            ))
        }
        "set_brightness" => {
            let percent = arg_u8(args, &["percent", "level", "value"])
                .ok_or_else(|| PlatformError::InvalidInput("مقدار percent لازم است".into()))?;
            let applied = backend.set_brightness(percent)?;
            Ok((
                format!("روشنایی صفحه روی {applied} درصد تنظیم شد."),
                Some(json!({ "percent": applied })),
            ))
        }

        // Session & power
        "lock_screen" => {
            backend.lock_screen()?;
            Ok(("صفحه قفل شد.".to_string(), Some(json!({ "locked": true }))))
        }
        "sleep_pc" | "sleep" => {
            backend.power_action(PowerAction::Sleep, confirmed)?;
            Ok(("سیستم به حالت خواب رفت.".to_string(), None))
        }
        "shutdown_pc" | "shutdown" => {
            backend.power_action(PowerAction::Shutdown, confirmed)?;
            Ok(("در حال خاموش کردن سیستم…".to_string(), None))
        }
        "restart_pc" | "restart" => {
            backend.power_action(PowerAction::Restart, confirmed)?;
            Ok(("در حال راه‌اندازی مجدد سیستم…".to_string(), None))
        }
        "empty_recycle_bin" => {
            backend.empty_recycle_bin(confirmed)?;
            Ok(("سطل زباله خالی شد.".to_string(), None))
        }
        "get_battery" => {
            let info = backend.battery_info()?;
            Ok((info.summary_fa.clone(), serde_json::to_value(info).ok()))
        }
        "get_datetime" => {
            let info = backend.datetime_info();
            Ok((
                info.speakable_now_fa.clone(),
                serde_json::to_value(info).ok(),
            ))
        }

        // Clipboard & typing
        "get_clipboard" => {
            let text = backend.get_clipboard()?;
            let msg = if text.is_empty() {
                "کلیپ‌بورد خالی است.".to_string()
            } else {
                format!("متن کلیپ‌بورد: {text}")
            };
            Ok((msg, Some(json!({ "text": text }))))
        }
        "set_clipboard" => {
            let text = args
                .get("text")
                .and_then(Value::as_str)
                .ok_or_else(|| PlatformError::InvalidInput("فیلد text لازم است".into()))?;
            backend.set_clipboard(text)?;
            Ok(("متن در کلیپ‌بورد کپی شد.".to_string(), None))
        }
        "type_text" => {
            let text = arg_str(args, &["text"])
                .ok_or_else(|| PlatformError::InvalidInput("فیلد text لازم است".into()))?;
            backend.type_text(text)?;
            Ok(("متن تایپ شد.".to_string(), None))
        }

        // Window & media control
        "get_active_window" => {
            let title = backend.active_window_title()?;
            Ok((
                format!("پنجره فعال: {title}"),
                Some(json!({ "title": title })),
            ))
        }
        "window_control" => {
            let raw = arg_str(args, &["action", "command"])
                .ok_or_else(|| PlatformError::InvalidInput("فیلد action لازم است".into()))?;
            let action = parse_window_action(raw)
                .ok_or_else(|| PlatformError::InvalidInput(format!("عملیات پنجره نامعتبر: {raw}")))?;
            backend.control_window(action)?;
            Ok(("وضعیت پنجره تغییر کرد.".to_string(), Some(json!({ "action": raw }))))
        }
        "media_control" => {
            let raw = arg_str(args, &["action", "command"])
                .ok_or_else(|| PlatformError::InvalidInput("فیلد action لازم است".into()))?;
            let action = parse_media_action(raw)
                .ok_or_else(|| PlatformError::InvalidInput(format!("عملیات مدیا نامعتبر: {raw}")))?;
            backend.media_control(action)?;
            Ok(("فرمان مدیا ارسال شد.".to_string(), Some(json!({ "action": raw }))))
        }

        // Applications
        "list_apps" => {
            let apps = backend.list_apps()?;
            let count = apps.len();
            Ok((
                format!("{count} برنامه پیدا شد."),
                serde_json::to_value(apps).ok(),
            ))
        }
        "open_app" => {
            let name = arg_str(args, &["name", "app", "id"])
                .ok_or_else(|| PlatformError::InvalidInput("نام برنامه لازم است".into()))?;
            let launched = backend.launch_app(name)?;
            Ok((
                format!("{launched} باز شد."),
                Some(json!({ "app": launched })),
            ))
        }
        "close_app" => {
            let name = arg_str(args, &["name", "app", "id"])
                .ok_or_else(|| PlatformError::InvalidInput("نام برنامه لازم است".into()))?;
            let closed = backend.close_app(name, confirmed)?;
            let msg = if closed {
                format!("{name} بسته شد.")
            } else {
                format!("برنامه {name} در حال اجرا نبود.")
            };
            Ok((msg, Some(json!({ "closed": closed }))))
        }

        // Files, URLs, settings, screenshots
        "find_files" => {
            let query = arg_str(args, &["query", "name"]).unwrap_or("");
            let ext = arg_str(args, &["extension", "ext"]);
            let max_results = args
                .get("max_results")
                .and_then(Value::as_u64)
                .map(|n| n.clamp(1, 50) as usize)
                .unwrap_or(10);
            let hits = backend.find_files(query, ext, max_results)?;
            let count = hits.len();
            Ok((
                format!("{count} فایل پیدا شد."),
                Some(json!({ "hits": hits })),
            ))
        }
        "open_path" => {
            let path = arg_str(args, &["path"])
                .ok_or_else(|| PlatformError::InvalidInput("مسیر path لازم است".into()))?;
            backend.open_path(Path::new(path))?;
            Ok((format!("فایل باز شد: {path}"), Some(json!({ "path": path }))))
        }
        "open_folder" => {
            let raw = arg_str(args, &["folder", "name"])
                .ok_or_else(|| PlatformError::InvalidInput("نام پوشه لازم است".into()))?;
            let folder = parse_folder(raw)
                .ok_or_else(|| PlatformError::InvalidInput(format!("پوشه نامعتبر: {raw}")))?;
            let opened = backend.open_folder(folder)?;
            Ok((
                format!("پوشه {raw} باز شد."),
                Some(json!({ "path": opened })),
            ))
        }
        "print_file" => {
            let path = arg_str(args, &["path", "name"])
                .ok_or_else(|| PlatformError::InvalidInput("مسیر فایل برای چاپ لازم است".into()))?;
            let copies = args
                .get("copies")
                .and_then(Value::as_u64)
                .map(|n| n.clamp(1, 20) as u32)
                .unwrap_or(1);
            backend.print_file(Path::new(path), copies, confirmed)?;
            Ok((
                format!("فایل به چاپگر ارسال شد ({copies} نسخه)."),
                Some(json!({ "path": path, "copies": copies })),
            ))
        }
        "open_url" => {
            let url = arg_str(args, &["url"])
                .ok_or_else(|| PlatformError::InvalidInput("آدرس url لازم است".into()))?;
            backend.open_url(url)?;
            Ok(("صفحه وب باز شد.".to_string(), Some(json!({ "url": url }))))
        }
        "open_settings" => {
            let page = arg_str(args, &["page", "section"]);
            backend.open_settings(page)?;
            Ok(("تنظیمات سیستم باز شد.".to_string(), None))
        }
        "take_screenshot" => {
            let path = backend.take_screenshot()?;
            Ok((
                "اسکرین‌شات گرفته شد.".to_string(),
                Some(json!({ "path": path })),
            ))
        }
        "delete_file" => {
            let path = arg_str(args, &["path"])
                .ok_or_else(|| PlatformError::InvalidInput("مسیر path لازم است".into()))?;
            std::fs::remove_file(path).map_err(PlatformError::Io)?;
            Ok((format!("فایل حذف شد: {path}"), Some(json!({ "path": path }))))
        }

        // v1.1 Screen perception & GUI automation
        "capture_screen" => {
            let capture = backend.capture_screen()?;
            let msg = format!(
                "تصویر صفحه گرفته شد ({}×{}).",
                capture.width, capture.height
            );
            Ok((msg, serde_json::to_value(capture).ok()))
        }
        "inspect_ui_tree" => {
            let max_depth = arg_usize(args, &["max_depth"]).unwrap_or(6).clamp(1, 20);
            let max_elements = arg_usize(args, &["max_elements"])
                .unwrap_or(150)
                .clamp(1, 500);
            let tree = backend.inspect_ui_tree(max_depth, max_elements)?;
            let msg = format!("{} عنصر رابط کاربری بررسی شد.", tree.elements.len());
            Ok((msg, serde_json::to_value(tree).ok()))
        }
        "get_cursor_position" => {
            let pos = backend.get_cursor_position()?;
            Ok((
                format!("موقعیت نشانگر: ({}, {})", pos.x, pos.y),
                serde_json::to_value(pos).ok(),
            ))
        }
        "click_at" => {
            if !confirmed {
                return Err(PlatformError::ConfirmationRequired(
                    "تایید کاربر برای کلیک روی صفحه (click_at) الزامی است.".to_string(),
                ));
            }
            let x = arg_i32(args, &["x"])?
                .ok_or_else(|| PlatformError::InvalidInput("مقدار x لازم است".into()))?;
            let y = arg_i32(args, &["y"])?
                .ok_or_else(|| PlatformError::InvalidInput("مقدار y لازم است".into()))?;
            let button = match arg_str(args, &["button"]) {
                Some(raw) => parse_mouse_button(raw).ok_or_else(|| {
                    PlatformError::InvalidInput(format!("دکمه ماوس نامعتبر: {raw}"))
                })?,
                None => MouseButton::Left,
            };
            let kind = match arg_str(args, &["kind"]) {
                Some(raw) => parse_click_kind(raw).ok_or_else(|| {
                    PlatformError::InvalidInput(format!("نوع کلیک نامعتبر: {raw}"))
                })?,
                None => ClickKind::Single,
            };
            record_agent_move(mouse_override, x, y);
            backend.click_at(x, y, button, kind, confirmed)?;
            record_agent_move(mouse_override, x, y);
            Ok((
                format!("کلیک در مختصات ({x}, {y}) انجام شد."),
                Some(json!({
                    "x": x,
                    "y": y,
                    "button": button,
                    "kind": kind,
                    "confirmed": confirmed
                })),
            ))
        }
        "scroll_at" => {
            let x = arg_i32(args, &["x"])?
                .ok_or_else(|| PlatformError::InvalidInput("مقدار x لازم است".into()))?;
            let y = arg_i32(args, &["y"])?
                .ok_or_else(|| PlatformError::InvalidInput("مقدار y لازم است".into()))?;
            let delta_x = arg_i32(args, &["delta_x"])?.unwrap_or(0);
            let delta_y = arg_i32(args, &["delta_y"])?.unwrap_or(0);
            record_agent_move(mouse_override, x, y);
            backend.scroll_at(x, y, delta_x, delta_y)?;
            record_agent_move(mouse_override, x, y);
            Ok((
                format!("اسکرول در ({x}, {y}) انجام شد."),
                Some(json!({
                    "x": x,
                    "y": y,
                    "delta_x": delta_x,
                    "delta_y": delta_y
                })),
            ))
        }
        "press_key_combo" => {
            let requires_confirmation = args
                .get("requires_confirmation")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if requires_confirmation && !confirmed {
                return Err(PlatformError::ConfirmationRequired(
                    "تایید کاربر برای ارسال این ترکیب کلید الزامی است.".to_string(),
                ));
            }
            let keys = arg_string_vec(args, "keys")?;
            backend.press_key_combo(&keys, confirmed)?;
            Ok((
                format!("ترکیب کلید {} ارسال شد.", keys.join("+")),
                Some(json!({ "keys": keys, "confirmed": confirmed })),
            ))
        }

        unknown => Err(PlatformError::Unsupported(format!(
            "ابزار ناشناخته: {unknown}"
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use mana_platform::MockBackend;

    fn call(tool: &str, args: Value, confirmed: bool) -> ToolCallParams {
        ToolCallParams {
            call_id: "tc-test".to_string(),
            tool: tool.to_string(),
            args,
            confirmed,
        }
    }

    #[test]
    fn volume_brightness_and_mute_dispatch() {
        let backend = MockBackend::new();

        let res = dispatch_tool(&backend, &call("set_volume", json!({ "percent": 65 }), false));
        assert!(res.ok);
        assert_eq!(res.data.unwrap()["percent"], 65);

        let res = dispatch_tool(&backend, &call("change_volume", json!({ "delta": -15 }), false));
        assert!(res.ok);
        assert_eq!(res.data.unwrap()["percent"], 50);

        let res = dispatch_tool(&backend, &call("get_volume", json!({}), false));
        assert!(res.ok);
        assert_eq!(res.data.unwrap()["percent"], 50);

        let res = dispatch_tool(&backend, &call("toggle_mute", json!({}), false));
        assert!(res.ok);
        assert_eq!(res.data.unwrap()["muted"], true);

        let res = dispatch_tool(&backend, &call("set_brightness", json!({ "percent": 80 }), false));
        assert!(res.ok);
        assert_eq!(res.data.unwrap()["percent"], 80);
    }

    #[test]
    fn sensitive_tools_blocked_without_confirmation() {
        let backend = MockBackend::new();
        for tool in [
            "close_app",
            "print_file",
            "delete_file",
            "sleep_pc",
            "shutdown_pc",
            "restart_pc",
            "empty_recycle_bin",
        ] {
            let res = dispatch_tool(&backend, &call(tool, json!({ "name": "firefox", "path": "/tmp/x" }), false));
            assert!(!res.ok, "{tool} must be blocked without confirmation");
            assert_eq!(
                res.error_code,
                Some(error_codes::CONFIRMATION_REQUIRED),
                "{tool} must return CONFIRMATION_REQUIRED"
            );
        }
        assert!(backend.recorded_actions().is_empty());
    }

    #[test]
    fn sensitive_tools_allowed_with_confirmation() {
        let backend = MockBackend::new();
        let res = dispatch_tool(&backend, &call("close_app", json!({ "name": "firefox" }), true));
        assert!(res.ok);

        let res = dispatch_tool(&backend, &call("shutdown_pc", json!({}), true));
        assert!(res.ok);

        let res = dispatch_tool(&backend, &call("empty_recycle_bin", json!({}), true));
        assert!(res.ok);
    }

    #[test]
    fn datetime_clipboard_apps_and_unknown_tool() {
        let backend = MockBackend::new();

        let dt = dispatch_tool(&backend, &call("get_datetime", json!({}), false));
        assert!(dt.ok);
        assert!(!dt.message_fa.is_empty());

        let set_cb = dispatch_tool(&backend, &call("set_clipboard", json!({ "text": "سلام مانا" }), false));
        assert!(set_cb.ok);
        let get_cb = dispatch_tool(&backend, &call("get_clipboard", json!({}), false));
        assert!(get_cb.ok);
        assert_eq!(get_cb.data.unwrap()["text"], "سلام مانا");

        let open_app = dispatch_tool(&backend, &call("open_app", json!({ "name": "firefox" }), false));
        assert!(open_app.ok);

        let files = dispatch_tool(&backend, &call("find_files", json!({ "query": "test" }), false));
        assert!(files.ok);
        assert!(files.data.unwrap()["hits"].is_array());

        let unknown = dispatch_tool(&backend, &call("nonexistent_tool", json!({}), false));
        assert!(!unknown.ok);
        assert_eq!(unknown.error_code, Some(error_codes::UNSUPPORTED_PLATFORM));
    }

    #[test]
    fn gui_perception_tools_capture_tree_cursor_and_scroll() {
        let backend = MockBackend::new();

        let cap = dispatch_tool(&backend, &call("capture_screen", json!({}), false));
        assert!(cap.ok, "capture_screen failed: {}", cap.message_fa);
        let cap_data = cap.data.unwrap();
        assert!(cap_data["width"].as_u64().unwrap() > 0);
        assert!(cap_data["height"].as_u64().unwrap() > 0);
        assert_eq!(cap_data["mime_type"], "image/png");
        assert!(!cap_data["png_base64"].as_str().unwrap().is_empty());

        let tree = dispatch_tool(
            &backend,
            &call("inspect_ui_tree", json!({ "max_depth": 4, "max_elements": 1 }), false),
        );
        assert!(tree.ok, "inspect_ui_tree failed: {}", tree.message_fa);
        let tree_data = tree.data.unwrap();
        assert_eq!(tree_data["elements"].as_array().unwrap().len(), 1);
        assert_eq!(tree_data["truncated"], true);
        assert!(tree_data["screen_width"].as_u64().unwrap() > 0);

        let pos = dispatch_tool(&backend, &call("get_cursor_position", json!({}), false));
        assert!(pos.ok, "get_cursor_position failed: {}", pos.message_fa);
        let pos_data = pos.data.unwrap();
        assert!(pos_data["x"].is_i64());
        assert!(pos_data["y"].is_i64());

        let scroll = dispatch_tool(
            &backend,
            &call(
                "scroll_at",
                json!({ "x": 120, "y": 240, "delta_x": 0, "delta_y": -3 }),
                false,
            ),
        );
        assert!(scroll.ok, "scroll_at failed: {}", scroll.message_fa);
        assert_eq!(backend.recorded_scrolls(), vec![(120, 240, 0, -3)]);

        let bad_scroll = dispatch_tool(
            &backend,
            &call("scroll_at", json!({ "x": -1, "y": 10 }), false),
        );
        assert!(!bad_scroll.ok);
        assert_eq!(bad_scroll.error_code, Some(error_codes::INVALID_PARAMS));
    }

    #[test]
    fn click_at_enforces_confirmation_and_validates_args() {
        let backend = MockBackend::new();

        // Unconfirmed click MUST be blocked even on valid coordinates.
        let blocked = dispatch_tool(
            &backend,
            &call("click_at", json!({ "x": 300, "y": 400 }), false),
        );
        assert!(!blocked.ok);
        assert_eq!(
            blocked.error_code,
            Some(error_codes::CONFIRMATION_REQUIRED)
        );
        assert!(backend.recorded_clicks().is_empty());

        // Confirmed click executes with mapped button & kind.
        let ok = dispatch_tool(
            &backend,
            &call(
                "click_at",
                json!({ "x": 300, "y": 400, "button": "right", "kind": "double" }),
                true,
            ),
        );
        assert!(ok.ok, "confirmed click_at failed: {}", ok.message_fa);
        assert_eq!(
            backend.recorded_clicks(),
            vec![(300, 400, MouseButton::Right, ClickKind::Double)]
        );

        // Invalid button / negative coordinates return INVALID_PARAMS.
        let bad_btn = dispatch_tool(
            &backend,
            &call(
                "click_at",
                json!({ "x": 10, "y": 10, "button": "invalid" }),
                true,
            ),
        );
        assert!(!bad_btn.ok);
        assert_eq!(bad_btn.error_code, Some(error_codes::INVALID_PARAMS));

        let neg = dispatch_tool(
            &backend,
            &call("click_at", json!({ "x": -5, "y": 10 }), true),
        );
        assert!(!neg.ok);
        assert_eq!(neg.error_code, Some(error_codes::INVALID_PARAMS));
    }

    #[test]
    fn press_key_combo_safety_guards() {
        let backend = MockBackend::new();

        // Safe combo without confirmation works.
        let safe = dispatch_tool(
            &backend,
            &call("press_key_combo", json!({ "keys": ["Ctrl", "C"] }), false),
        );
        assert!(safe.ok, "safe key combo failed: {}", safe.message_fa);

        // Explicit requires_confirmation blocks even a safe combo.
        let gated = dispatch_tool(
            &backend,
            &call(
                "press_key_combo",
                json!({ "keys": ["Ctrl", "C"], "requires_confirmation": true }),
                false,
            ),
        );
        assert!(!gated.ok);
        assert_eq!(gated.error_code, Some(error_codes::CONFIRMATION_REQUIRED));

        // Dangerous combo blocked without confirmation.
        let danger = dispatch_tool(
            &backend,
            &call("press_key_combo", json!({ "keys": ["Alt", "F4"] }), false),
        );
        assert!(!danger.ok);
        assert_eq!(
            danger.error_code,
            Some(error_codes::CONFIRMATION_REQUIRED)
        );

        // Dangerous combo allowed when confirmed.
        let danger_ok = dispatch_tool(
            &backend,
            &call("press_key_combo", json!({ "keys": ["Alt", "F4"] }), true),
        );
        assert!(
            danger_ok.ok,
            "confirmed dangerous combo failed: {}",
            danger_ok.message_fa
        );

        // Missing or invalid keys array rejected cleanly.
        let bad_keys = dispatch_tool(&backend, &call("press_key_combo", json!({}), true));
        assert!(!bad_keys.ok);
        assert_eq!(bad_keys.error_code, Some(error_codes::INVALID_PARAMS));

        assert_eq!(backend.recorded_key_combos().len(), 2);
    }

    #[test]
    fn platform_error_mapping_preserves_wayland_unsupported_code() {
        assert_eq!(
            map_platform_error(&PlatformError::Unsupported("Wayland".into())),
            error_codes::UNSUPPORTED_PLATFORM
        );
        assert_eq!(
            map_platform_error(&PlatformError::ConfirmationRequired("confirm".into())),
            error_codes::CONFIRMATION_REQUIRED
        );
        assert_eq!(
            map_platform_error(&PlatformError::InvalidInput("bad".into())),
            error_codes::INVALID_PARAMS
        );
    }

    #[test]
    fn click_at_records_agent_move_only_when_allowed() {
        use mana_platform::MouseOverrideConfig;

        let backend = MockBackend::new();
        let guard = Arc::new(Mutex::new(MouseOverrideGuard::new(
            MouseOverrideConfig::default(),
        )));
        guard
            .lock()
            .unwrap()
            .begin_workflow(CursorPosition { x: 10, y: 10 });

        // Unconfirmed click must NOT update expected cursor position.
        let blocked = dispatch_tool_with_guard(
            &backend,
            &call("click_at", json!({ "x": 600, "y": 400 }), false),
            Some(&guard),
        );
        assert!(!blocked.ok);
        // Polling far from initial (10, 10) still triggers because blocked click did not move agent.
        let ev = guard
            .lock()
            .unwrap()
            .check_cursor(CursorPosition { x: 600, y: 400 }, input_guard_now_ms() + 1_000);
        assert!(ev.is_some());

        // Re-arm and execute confirmed click_at; guard must NOT fire at the agent's target.
        guard
            .lock()
            .unwrap()
            .begin_workflow(CursorPosition { x: 10, y: 10 });
        let ok = dispatch_tool_with_guard(
            &backend,
            &call("click_at", json!({ "x": 600, "y": 400 }), true),
            Some(&guard),
        );
        assert!(ok.ok, "confirmed click_at failed: {}", ok.message_fa);
        let ev_after = guard
            .lock()
            .unwrap()
            .check_cursor(CursorPosition { x: 600, y: 400 }, input_guard_now_ms());
        assert!(
            ev_after.is_none(),
            "agent click_at must never self-trigger mouse override"
        );
    }

    #[test]
    fn scroll_at_records_agent_move_on_active_guard() {
        use mana_platform::MouseOverrideConfig;

        let backend = MockBackend::new();
        let guard = Arc::new(Mutex::new(MouseOverrideGuard::new(
            MouseOverrideConfig::default(),
        )));
        guard
            .lock()
            .unwrap()
            .begin_workflow(CursorPosition { x: 20, y: 20 });

        let ok = dispatch_tool_with_guard(
            &backend,
            &call(
                "scroll_at",
                json!({ "x": 500, "y": 350, "delta_x": 0, "delta_y": -3 }),
                false,
            ),
            Some(&guard),
        );
        assert!(ok.ok, "scroll_at failed: {}", ok.message_fa);

        let ev_after = guard
            .lock()
            .unwrap()
            .check_cursor(CursorPosition { x: 500, y: 350 }, input_guard_now_ms());
        assert!(
            ev_after.is_none(),
            "agent scroll_at must never self-trigger mouse override"
        );
    }
}

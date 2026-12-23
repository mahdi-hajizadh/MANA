use mana_platform::{
    MediaAction, PlatformError, PowerAction, SystemBackend, UserFolder, WindowAction,
};
use mana_protocol::{error_codes, is_sensitive_tool, ToolCallParams, ToolResultPayload};
use serde_json::{json, Value};
use std::path::Path;

/// Routes JSON-RPC `tool_call` requests to [`SystemBackend`] while strictly
/// enforcing confirmation guards on all sensitive actions.
pub fn dispatch_tool(backend: &dyn SystemBackend, call: &ToolCallParams) -> ToolResultPayload {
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

    match execute_inner(backend, tool, &call.args, call.confirmed) {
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
}

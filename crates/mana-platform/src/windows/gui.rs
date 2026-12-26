//! Windows screen capture (PNG), UI Automation tree inspection, and Win32 pointer/key automation.

use crate::error::{PlatformError, PlatformResult};
use crate::perception::{
    check_click_safety, check_key_combo_safety, encode_base64, parse_png_dimensions,
    parse_ui_tree_lines, run_command_with_timeout, validate_coordinates,
};
use crate::types::{ClickKind, CursorPosition, MouseButton, ScreenCapture, UiTree, UserFolder};
use crate::windows::clipboard::active_window_title;
use crate::windows::helpers::map_windows_vk;
use crate::windows::system::resolve_user_folder;
use chrono::Local;
use std::os::windows::process::CommandExt;
use std::process::Command;
use std::time::Duration;
use windows::Win32::Foundation::POINT;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_KEYUP,
    MOUSEEVENTF_HWHEEL, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL,
    MOUSEINPUT, MOUSE_EVENT_FLAGS, VIRTUAL_KEY,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetCursorPos, GetSystemMetrics, SetCursorPos, SM_CXSCREEN, SM_CYSCREEN,
};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const WHEEL_DELTA: i32 = 120;

const CAPTURE_PNG_PS: &str = r#"
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
$g = [System.Drawing.Graphics]::FromImage($bmp)
try {
    $g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
    $bmp.Save($env:MANA_SCREENSHOT_PATH, [System.Drawing.Imaging.ImageFormat]::Png)
} finally {
    $g.Dispose()
    $bmp.Dispose()
}
"#;

const UI_TREE_PS: &str = r#"
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
function Clean([string]$s) {
    if ([string]::IsNullOrEmpty($s)) { return '' }
    return ($s -replace "[\t\r\n]+", ' ').Trim()
}
$maxDepth = [int]$env:MANA_UI_MAX_DEPTH
$maxElements = [int]$env:MANA_UI_MAX_ELEMENTS
$win = [System.Windows.Automation.AutomationElement]::FocusedElement
if ($null -eq $win) { exit 0 }
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
while ($null -ne $win) {
    $parent = $walker.GetParent($win)
    if ($null -eq $parent -or $parent -eq [System.Windows.Automation.AutomationElement]::RootElement) {
        break
    }
    $win = $parent
}
$appName = ''
try {
    $winPid = $win.Current.ProcessId
    $proc = Get-Process -Id $winPid -ErrorAction SilentlyContinue
    if ($null -ne $proc) { $appName = Clean $proc.ProcessName }
} catch {}
$title = Clean $win.Current.Name
Write-Output ("APP`t$appName`t$title")

$stack = New-Object System.Collections.Stack
$stack.Push(@($win, 0))
$count = 0
$truncated = $false
while ($stack.Count -gt 0) {
    $item = $stack.Pop()
    $node = $item[0]
    $depth = $item[1]
    if ($count -ge $maxElements) {
        $truncated = $true
        break
    }
    try {
        $role = Clean $node.Current.ControlType.ProgrammaticName
        $name = Clean $node.Current.Name
        $enabled = if ($node.Current.IsEnabled) { 1 } else { 0 }
        $focused = if ($node.Current.HasKeyboardFocus) { 1 } else { 0 }
        $rect = $node.Current.BoundingRectangle
        $bounds = ''
        if (-not $rect.IsEmpty -and $rect.Width -ge 0 -and $rect.Height -ge 0 -and
            -not [double]::IsInfinity($rect.Left) -and -not [double]::IsInfinity($rect.Top)) {
            $bounds = "$([int]$rect.Left),$([int]$rect.Top),$([int]$rect.Width),$([int]$rect.Height)"
        }
        $val = ''
        try {
            $vp = $null
            if ($node.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                $val = Clean $vp.Current.Value
            }
        } catch {}
        $children = @()
        if ($depth -lt $maxDepth) {
            $child = $walker.GetFirstChild($node)
            while ($null -ne $child -and $children.Count -lt 200) {
                $children += $child
                $child = $walker.GetNextSibling($child)
            }
            if ($null -ne $child) { $truncated = $true }
        }
        $cc = $children.Count
        Write-Output ("EL`tel_$count`t$role`t$name`t$val`t$bounds`t$enabled`t$focused`t$cc")
        $count++
        for ($i = $children.Count - 1; $i -ge 0; $i--) {
            $stack.Push(@($children[$i], ($depth + 1)))
        }
    } catch {
        continue
    }
}
if ($truncated) { Write-Output "TRUNCATED`t1" }
"#;

pub fn capture_screen() -> PlatformResult<ScreenCapture> {
    let pictures = resolve_user_folder(UserFolder::Pictures)?;
    let out_dir = pictures.join("Mana");
    std::fs::create_dir_all(&out_dir)?;
    let filename = format!("screenshot_{}.png", Local::now().format("%Y%m%d_%H%M%S"));
    let out_path = out_dir.join(filename);
    let out_str = out_path.to_str().ok_or_else(|| {
        PlatformError::InvalidInput("مسیر اسکرین‌شات شامل کاراکتر غیر UTF-8 است.".to_string())
    })?;

    let mut cmd = Command::new("powershell");
    cmd.args(["-NoProfile", "-NonInteractive", "-Command", CAPTURE_PNG_PS])
        .env("MANA_SCREENSHOT_PATH", out_str)
        .creation_flags(CREATE_NO_WINDOW);

    run_command_with_timeout(cmd, "powershell-capture", Duration::from_secs(10))?;

    let bytes = std::fs::read(&out_path)?;
    let (width, height) = parse_png_dimensions(&bytes).ok_or_else(|| {
        PlatformError::OsError(format!(
            "فایل اسکرین‌شات PNG معتبر نیست: {}",
            out_path.display()
        ))
    })?;

    Ok(ScreenCapture {
        width,
        height,
        mime_type: "image/png".to_string(),
        png_base64: encode_base64(&bytes),
        saved_path: Some(out_path),
    })
}

pub fn inspect_ui_tree(max_depth: usize, max_elements: usize) -> PlatformResult<UiTree> {
    let screen_width = unsafe { GetSystemMetrics(SM_CXSCREEN) }.max(0) as u32;
    let screen_height = unsafe { GetSystemMetrics(SM_CYSCREEN) }.max(0) as u32;
    let fallback_title = active_window_title().unwrap_or_default();

    if max_elements == 0 {
        return Ok(UiTree {
            app_name: String::new(),
            window_title: fallback_title,
            screen_width,
            screen_height,
            elements: Vec::new(),
            truncated: false,
        });
    }

    let effective_depth = max_depth.min(20);
    let effective_max = max_elements.min(500);

    let mut cmd = Command::new("powershell");
    cmd.args(["-NoProfile", "-NonInteractive", "-Command", UI_TREE_PS])
        .env("MANA_UI_MAX_DEPTH", effective_depth.to_string())
        .env("MANA_UI_MAX_ELEMENTS", effective_max.to_string())
        .creation_flags(CREATE_NO_WINDOW);

    match run_command_with_timeout(cmd, "powershell-uia", Duration::from_secs(6)) {
        Ok(stdout) => Ok(parse_ui_tree_lines(
            &stdout,
            fallback_title,
            screen_width,
            screen_height,
            effective_max,
        )),
        Err(err) => {
            tracing::warn!(%err, "UIAutomation inspection unavailable; returning empty fallback tree");
            Ok(UiTree {
                app_name: String::new(),
                window_title: fallback_title,
                screen_width,
                screen_height,
                elements: Vec::new(),
                truncated: false,
            })
        }
    }
}

pub fn get_cursor_position() -> PlatformResult<CursorPosition> {
    let mut pt = POINT::default();
    unsafe { GetCursorPos(&mut pt) }
        .map_err(|e| PlatformError::OsError(format!("GetCursorPos failed: {e}")))?;
    Ok(CursorPosition { x: pt.x, y: pt.y })
}

pub fn click_at(
    x: i32,
    y: i32,
    button: MouseButton,
    kind: ClickKind,
    confirmed: bool,
) -> PlatformResult<()> {
    check_click_safety(x, y, confirmed)?;
    unsafe { SetCursorPos(x, y) }
        .map_err(|e| PlatformError::OsError(format!("SetCursorPos failed: {e}")))?;

    let (down, up) = match button {
        MouseButton::Left => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        MouseButton::Right => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        MouseButton::Middle => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    };
    let repeats = match kind {
        ClickKind::Single => 1,
        ClickKind::Double => 2,
    };

    let mut inputs = Vec::with_capacity(repeats * 2);
    for _ in 0..repeats {
        inputs.push(mouse_input(0, down));
        inputs.push(mouse_input(0, up));
    }
    send_inputs(&inputs)
}

pub fn scroll_at(x: i32, y: i32, delta_x: i32, delta_y: i32) -> PlatformResult<()> {
    validate_coordinates(x, y)?;
    if delta_x == 0 && delta_y == 0 {
        return Ok(());
    }
    unsafe { SetCursorPos(x, y) }
        .map_err(|e| PlatformError::OsError(format!("SetCursorPos failed: {e}")))?;

    let mut inputs = Vec::with_capacity(2);
    if delta_y != 0 {
        // Win32 MOUSEEVENTF_WHEEL: positive scrolls up, so negate our positive-down delta_y.
        let wheel = (-delta_y.clamp(-20, 20) * WHEEL_DELTA) as u32;
        inputs.push(mouse_input(wheel, MOUSEEVENTF_WHEEL));
    }
    if delta_x != 0 {
        let hwheel = (delta_x.clamp(-20, 20) * WHEEL_DELTA) as u32;
        inputs.push(mouse_input(hwheel, MOUSEEVENTF_HWHEEL));
    }
    send_inputs(&inputs)
}

pub fn press_key_combo(keys: &[String], confirmed: bool) -> PlatformResult<()> {
    let normalized = check_key_combo_safety(keys, confirmed)?;
    let mut vks = Vec::with_capacity(normalized.len());
    for key in &normalized {
        let code = map_windows_vk(key).ok_or_else(|| {
            PlatformError::Unsupported(format!("کلید پشتیبانی نمی‌شود در Windows: {key}"))
        })?;
        vks.push(VIRTUAL_KEY(code));
    }

    let mut inputs = Vec::with_capacity(vks.len() * 2);
    for &vk in &vks {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: Default::default(),
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
    }
    for &vk in vks.iter().rev() {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: KEYEVENTF_KEYUP,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
    }
    send_inputs(&inputs)
}

fn mouse_input(mouse_data: u32, flags: MOUSE_EVENT_FLAGS) -> INPUT {
    INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dx: 0,
                dy: 0,
                mouseData: mouse_data,
                dwFlags: flags,
                time: 0,
                dwExtraInfo: 0,
            },
        },
    }
}

fn send_inputs(inputs: &[INPUT]) -> PlatformResult<()> {
    let sent = unsafe { SendInput(inputs, std::mem::size_of::<INPUT>() as i32) };
    if sent as usize != inputs.len() {
        return Err(PlatformError::OsError(format!(
            "SendInput only delivered {sent} of {} events",
            inputs.len()
        )));
    }
    Ok(())
}

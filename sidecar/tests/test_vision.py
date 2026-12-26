"""Tests for the Hybrid Screen Awareness & Visual Grounding Engine."""

from __future__ import annotations

import base64
import io
import json
import sys
import threading
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.vision import (  # noqa: E402
    GuiActionPlan,
    ScreenAnalysis,
    VisionCancelledError,
    VisionConfig,
    VisionEngine,
    VisualAnnotationSpec,
    classify_risk,
    compute_screen_fingerprint,
    downscale_screenshot_b64,
    extract_json_object,
    format_ui_tree,
    format_workflow_history,
    is_visual_guide_question,
)

# Tiny 1x1 valid PNG in base64
TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _sample_ui_tree() -> dict:
    return {
        "app_name": "Thunderbird",
        "window_title": "Compose Email",
        "screen_width": 1920,
        "screen_height": 1080,
        "elements": [
            {
                "id": "e1",
                "role": "button",
                "name": "Send",
                "value": None,
                "bounds": {"x": 100, "y": 200, "width": 80, "height": 40},
                "enabled": True,
                "focused": False,
            },
            {
                "id": "e2",
                "role": "button",
                "name": "Settings",
                "value": None,
                "bounds": {"x": 1700, "y": 20, "width": 100, "height": 36},
                "enabled": True,
                "focused": True,
            },
            {
                "id": "e3",
                "role": "textbox",
                "name": "Subject",
                "value": "Hello world",
                "bounds": {"x": 300, "y": 150, "width": 400, "height": 30},
                "enabled": False,
                "focused": False,
            },
        ],
    }


def test_format_ui_tree_compacts_and_computes_centers() -> None:
    text = format_ui_tree(_sample_ui_tree())
    assert 'app="Thunderbird"' in text
    assert 'title="Compose Email"' in text
    assert "screen=1920x1080" in text
    # Center of x=100, w=80 -> 140; y=200, h=40 -> 220
    assert '[e1] button "Send" @(140,220) [100,200,80x40]' in text
    assert '[e2] button "Settings" @(1750,38) [1700,20,100x36] *focused*' in text
    assert 'val="Hello world"' in text
    assert "[disabled]" in text

    # Truncation works when max_elements is small
    truncated = format_ui_tree(_sample_ui_tree(), max_elements=1)
    assert "[e1]" in truncated
    assert "[e2]" not in truncated
    assert "+2 more elements truncated" in truncated


def test_ollama_analyze_screen_multimodal_payload_and_visual_guide() -> None:
    captured: list[tuple[str, dict]] = []

    def _fake_opener(req, timeout=0):
        captured.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        reply = {
            "spoken_reply_fa": "دکمه تنظیمات گوشهٔ بالا سمت راست هست.",
            "summary": "Settings button is located at (1750, 38).",
            "annotations": [
                {
                    "id": "guide-1",
                    "kind": "box",
                    "x": 1700,
                    "y": 20,
                    "width": 2000,  # intentionally exceeds 1920 to test clamping
                    "height": 36,
                    "label": "تنظیمات",
                    "color": "#22c55e",
                }
            ],
        }
        return _FakeResponse(json.dumps({"message": {"content": json.dumps(reply, ensure_ascii=False)}}).encode())

    engine = VisionEngine(
        VisionConfig(
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model="qwen2.5vl:7b",
            timeout_s=15.0,
        ),
        opener=_fake_opener,
    )

    assert is_visual_guide_question("دکمه تنظیمات کجاست؟")
    result = engine.analyze_screen(
        "دکمه تنظیمات کجاست؟",
        screenshot_b64=f"data:image/png;base64,{TINY_PNG_B64}",
        ui_tree=_sample_ui_tree(),
    )

    assert isinstance(result, ScreenAnalysis)
    assert len(captured) == 1
    url, body = captured[0]
    assert url == "http://127.0.0.1:11434/api/chat"
    assert body["model"] == "qwen2.5vl:7b"
    assert body["stream"] is False
    assert body["messages"][1]["images"] == [TINY_PNG_B64]
    assert "@(1750,38)" in body["messages"][1]["content"]

    assert result.used_fallback is None
    assert "تنظیمات" in result.spoken_reply_fa
    assert len(result.annotations) == 1
    ann = result.annotations[0]
    assert isinstance(ann, VisualAnnotationSpec)
    assert ann.kind == "box"
    assert ann.x == 1700
    assert ann.width == 220  # clamped to 1920 - 1700
    assert ann.screen_width == 1920
    assert ann.screen_height == 1080


def test_openai_compat_analyze_screen_image_url_payload() -> None:
    captured: list[tuple[str, dict, dict]] = []

    def _fake_opener(req, timeout=0):
        captured.append((req.full_url, dict(req.headers), json.loads(req.data.decode("utf-8"))))
        content = (
            "البته! نتیجه:\n"
            "```json\n"
            '{"spoken_reply_fa": "پنجره ایمیل باز است.", "summary": "Compose window open", "annotations": []}\n'
            "```"
        )
        return _FakeResponse(
            json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
        )

    engine = VisionEngine(
        VisionConfig(
            provider="openai_compat",
            base_url="http://127.0.0.1:8080/v1",
            model="gpt-4o-mini",
            api_key="sk-test-dummy",
        ),
        opener=_fake_opener,
    )
    result = engine.analyze_screen("الان چه صفحه‌ای بازه؟", screenshot_b64=TINY_PNG_B64, ui_tree=None)

    assert len(captured) == 1
    url, headers, body = captured[0]
    assert url == "http://127.0.0.1:8080/v1/chat/completions"
    assert headers.get("Authorization") == "Bearer sk-test-dummy"
    assert body["model"] == "gpt-4o-mini"
    user_content = body["messages"][1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0]["type"] == "text"
    assert user_content[1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,{TINY_PNG_B64}"},
    }
    assert result.spoken_reply_fa == "پنجره ایمیل باز است."
    assert result.used_fallback is None


def test_fast_deterministic_ui_tree_match_skips_vlm() -> None:
    def _should_not_call(_req, timeout=0):
        raise AssertionError("VLM should not be called on unambiguous UI tree match")

    engine = VisionEngine(VisionConfig(dry_run_gui_actions=True), opener=_should_not_call)
    plan = engine.plan_gui_action("روی دکمه Settings کلیک کن", screenshot_b64=TINY_PNG_B64, ui_tree=_sample_ui_tree())

    assert isinstance(plan, GuiActionPlan)
    assert plan.source == "ui_tree_fast"
    assert plan.action == "click"
    assert plan.x == 1750
    assert plan.y == 38
    assert plan.bounds == {"x": 1700, "y": 20, "width": 100, "height": 36}
    assert plan.risk_level == "low"
    assert plan.confidence >= 0.85
    assert len(plan.annotations) == 1
    assert plan.annotations[0].kind == "dry_run_click"


def test_fast_ui_tree_match_marks_send_as_high_risk() -> None:
    engine = VisionEngine(VisionConfig(dry_run_gui_actions=True))
    plan = engine.plan_gui_action("click the Send button", ui_tree=_sample_ui_tree())
    assert plan.source == "ui_tree_fast"
    assert plan.action == "click"
    assert plan.x == 140
    assert plan.y == 220
    assert plan.risk_level == "high"
    assert plan.annotations[0].color == "#ef4444"


def test_vlm_plan_gui_action_fallback_and_coordinate_clamping() -> None:
    def _fake_opener(_req, timeout=0):
        prose_wrapped = (
            'Here is the action: {"action": "double_click", "x": 9999, "y": -50, '
            '"bounds": {"x": 1900, "y": 1060, "width": 100, "height": 50}, '
            '"label_fa": "دوبار کلیک روی فایل", "risk_level": "low", "confidence": 1.4}'
        )
        return _FakeResponse(json.dumps({"message": {"content": prose_wrapped}}).encode("utf-8"))

    engine = VisionEngine(VisionConfig(provider="ollama", dry_run_gui_actions=True), opener=_fake_opener)
    plan = engine.plan_gui_action(
        "فایل گزارش رو باز کن",
        screenshot_b64=TINY_PNG_B64,
        ui_tree=_sample_ui_tree(),
    )
    assert plan.source == "vlm"
    assert plan.action == "double_click"
    assert plan.x == 1919  # clamped to screen_width - 1
    assert plan.y == 0  # clamped to 0
    assert plan.bounds == {"x": 1900, "y": 1060, "width": 20, "height": 20}
    assert plan.confidence == 1.0  # clamped to 1.0
    assert plan.annotations[0].kind == "dry_run_click"


def test_high_risk_detection_english_and_persian() -> None:
    assert classify_risk(action="click", label_fa="کلیک روی دکمه ارسال") == "high"
    assert classify_risk(action="click", label_fa="حذف فایل") == "high"
    assert classify_risk(action="click", label_fa="پرداخت نهایی") == "high"
    assert classify_risk(action="click", label_fa="بستن پنجره") == "high"
    assert classify_risk(action="click", goal="delete account") == "high"
    assert classify_risk(action="click", goal="pay invoice") == "high"
    assert classify_risk(action="click", goal="submit form") == "high"
    assert classify_risk(action="key_combo", keys=["Alt", "F4"]) == "high"
    assert classify_risk(action="key_combo", keys=["Ctrl", "W"]) == "high"
    assert classify_risk(action="key_combo", keys=["Control", "Shift", "Q"]) == "high"
    assert classify_risk(action="key_combo", keys=["Ctrl", "Alt", "Backspace"]) == "high"
    assert classify_risk(action="key_combo", keys=["Ctrl", "Shift", "Delete"]) == "high"
    assert classify_risk(action="key_combo", keys=["Super", "Q"]) == "high"
    assert classify_risk(action="key_combo", keys=["Super", "Shift", "E"]) == "high"
    assert classify_risk(action="key_combo", keys=["Win", "L"]) == "high"
    assert classify_risk(action="key_combo", keys=["LCTRL", "LALT", "F2"]) == "high"
    assert classify_risk(action="key_combo", keys=["Ctrl", "Alt", "F12"]) == "high"
    assert classify_risk(action="key_combo", keys=["Shift", "Del"]) == "high"
    assert classify_risk(action="key_combo", keys=["Ctrl", "C"]) == "low"
    assert classify_risk(action="key_combo", keys=["Ctrl", "Alt", "F13"]) == "low"
    assert classify_risk(action="click", label_fa="کلیک روی دکمه تنظیمات") == "low"
    assert classify_risk(action="scroll", label_fa="اسکرول پایین") == "low"
    assert classify_risk(action="done", label_fa="ارسال انجام شد") == "low"


def test_ocr_and_ui_tree_fallback_when_vlm_unavailable() -> None:
    def _failing_opener(_req, timeout=0):
        raise urllib.error.URLError("connection refused")

    engine = VisionEngine(
        VisionConfig(provider="ollama", ocr_fallback=True),
        opener=_failing_opener,
    )

    with patch("mana_sidecar.vision.run_tesseract_ocr", return_value="Welcome to Mana Dashboard"):
        res = engine.analyze_screen(
            "روی صفحه چی هست؟",
            screenshot_b64=TINY_PNG_B64,
            ui_tree=_sample_ui_tree(),
        )
    assert res.used_fallback == "ui_tree+ocr"
    assert "Compose Email" in res.spoken_reply_fa
    assert "Welcome to Mana Dashboard" in res.spoken_reply_fa
    assert "UI Tree:" in res.summary
    assert "OCR:" in res.summary

    # Also test UI-tree-only fallback when tesseract isn't available
    with patch("mana_sidecar.vision.run_tesseract_ocr", return_value=None):
        res_tree = engine.analyze_screen(
            "روی صفحه چی هست؟",
            screenshot_b64=TINY_PNG_B64,
            ui_tree=_sample_ui_tree(),
        )
    assert res_tree.used_fallback == "ui_tree"
    assert "Send" in res_tree.spoken_reply_fa

    # Also test disabled VLM uses fallback
    disabled = VisionEngine(VisionConfig(enabled=False, ocr_fallback=True))
    with patch("mana_sidecar.vision.run_tesseract_ocr", return_value="Sample OCR"):
        res_dis = disabled.analyze_screen("بخوان", screenshot_b64=TINY_PNG_B64, ui_tree=None)
    assert res_dis.used_fallback == "ocr"
    assert "Sample OCR" in res_dis.spoken_reply_fa


def test_cancellation_before_and_during_network_call() -> None:
    # Pre-cancelled event aborts immediately before hitting opener
    cancelled = threading.Event()
    cancelled.set()

    def _never_called(_req, timeout=0):
        raise AssertionError("opener should not be called when already cancelled")

    engine = VisionEngine(opener=_never_called)
    with pytest.raises(VisionCancelledError):
        engine.analyze_screen("این چیه؟", screenshot_b64=TINY_PNG_B64, cancel_event=cancelled)
    with pytest.raises(VisionCancelledError):
        engine.plan_gui_action("کلیک کن روی Send", ui_tree=_sample_ui_tree(), cancel_event=cancelled)

    # Cancelled mid-flight raises VisionCancelledError instead of returning stale response
    mid_cancel = threading.Event()

    def _cancelling_opener(_req, timeout=0):
        mid_cancel.set()
        return _FakeResponse(
            json.dumps({"message": {"content": '{"spoken_reply_fa": "stale", "summary": "stale"}'}}).encode()
        )

    engine2 = VisionEngine(opener=_cancelling_opener)
    with pytest.raises(VisionCancelledError):
        engine2.analyze_screen("این چیه؟", screenshot_b64=TINY_PNG_B64, cancel_event=mid_cancel)


def test_extract_json_object_and_config_normalization() -> None:
    assert extract_json_object('{"a": 1}') == {"a": 1}
    assert extract_json_object('prefix ```json\n{"b": "x}y"}\n``` suffix') == {"b": "x}y"}
    assert extract_json_object('Model says: {"c": 3} done.') == {"c": 3}
    assert extract_json_object("no json here") is None

    cfg = VisionConfig.from_dict({"provider": "openai-compatible", "timeout_s": 0.1, "max_image_width": 99999})
    assert cfg.provider == "openai_compat"
    assert cfg.timeout_s == 1.0
    assert cfg.max_image_width == 4096


def test_downscale_screenshot_b64_passthrough_and_resize() -> None:
    # Invalid bytes pass through safely
    out_bad, orig_bad, new_bad = downscale_screenshot_b64("not-valid-base64!!!", max_width=640)
    assert out_bad == "not-valid-base64!!!"
    assert orig_bad is None
    assert new_bad is None

    # Test real resize when Pillow is installed
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("Pillow not installed")

    img = Image.new("RGB", (2000, 1000), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    big_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    resized_b64, orig_size, new_size = downscale_screenshot_b64(big_b64, max_width=1000)
    assert orig_size == (2000, 1000)
    assert new_size == (1000, 500)
    assert resized_b64 != big_b64


def test_v1_2_vision_config_roundtrip_and_clamping() -> None:
    defaults = VisionConfig.from_dict({})
    assert defaults.max_gui_steps == 8
    assert defaults.step_delay_ms == 450
    assert defaults.mouse_override_enabled is True
    assert defaults.mouse_override_threshold_px == 45

    d = defaults.to_dict()
    assert d["max_gui_steps"] == 8
    assert d["step_delay_ms"] == 450
    assert d["mouse_override_enabled"] is True
    assert d["mouse_override_threshold_px"] == 45

    # Clamping checks
    low = VisionConfig.from_dict(
        {
            "max_gui_steps": 0,
            "step_delay_ms": -100,
            "mouse_override_enabled": False,
            "mouse_override_threshold_px": 2,
        }
    )
    assert low.max_gui_steps == 1
    assert low.step_delay_ms == 0
    assert low.mouse_override_enabled is False
    assert low.mouse_override_threshold_px == 10

    high = VisionConfig.from_dict(
        {
            "max_gui_steps": 99,
            "step_delay_ms": 99999,
            "mouse_override_threshold_px": 9999,
        }
    )
    assert high.max_gui_steps == 20
    assert high.step_delay_ms == 5000
    assert high.mouse_override_threshold_px == 500


def test_v1_2_compute_screen_fingerprint_determinism_and_sensitivity() -> None:
    tree1 = _sample_ui_tree()
    fp1 = compute_screen_fingerprint(tree1, TINY_PNG_B64)
    fp1_again = compute_screen_fingerprint(tree1, TINY_PNG_B64)
    assert fp1 == fp1_again
    assert isinstance(fp1, str) and len(fp1) == 16

    # Changing element value or name alters fingerprint
    tree2 = json.loads(json.dumps(tree1))
    tree2["elements"][0]["name"] = "Submitted"
    assert compute_screen_fingerprint(tree2, TINY_PNG_B64) != fp1

    # Changing screenshot alters fingerprint
    assert compute_screen_fingerprint(tree1, TINY_PNG_B64 + "AAAA") != fp1

    # Empty / None inputs work cleanly
    assert compute_screen_fingerprint(None, None) == compute_screen_fingerprint({}, "")


def test_v1_2_plan_gui_action_formats_history_and_done_signal() -> None:
    captured_prompts: list[str] = []

    def _fake_opener(req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        captured_prompts.append(body["messages"][1]["content"])
        reply = {
            "action": "done",
            "label_fa": "وای‌فای خاموش شد.",
            "risk_level": "low",
            "confidence": 0.98,
        }
        return _FakeResponse(json.dumps({"message": {"content": json.dumps(reply, ensure_ascii=False)}}).encode())

    history = [
        {
            "step_index": 1,
            "action": "click",
            "label_fa": "کلیک روی تب شبکه",
            "coords": (120, 240),
            "result": "ok",
        },
        {
            "step_index": 2,
            "action": "click",
            "label_fa": "خاموش کردن کلید وای‌فای",
            "coords": (600, 180),
            "result": "ok",
        },
    ]
    formatted = format_workflow_history(history)
    assert "1. [click] کلیک روی تب شبکه @(120,240) -> ok" in formatted
    assert "2. [click] خاموش کردن کلید وای‌فای @(600,180) -> ok" in formatted

    engine = VisionEngine(VisionConfig(provider="ollama", dry_run_gui_actions=False), opener=_fake_opener)
    plan = engine.plan_gui_action(
        "برو تو تنظیمات و وای‌فای رو خاموش کن",
        screenshot_b64=TINY_PNG_B64,
        ui_tree=_sample_ui_tree(),
        history=history,
    )
    assert plan.action == "done"
    assert plan.label_fa == "وای‌فای خاموش شد."
    assert len(captured_prompts) == 1
    assert "تاریخچهٔ مراحل قبلی:" in captured_prompts[0]
    assert "1. [click] کلیک روی تب شبکه @(120,240) -> ok" in captured_prompts[0]
    assert "2. [click] خاموش کردن کلید وای‌فای @(600,180) -> ok" in captured_prompts[0]

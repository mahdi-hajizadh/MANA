import { useCallback, useEffect, useState } from "react";
import {
  getSettings,
  getSystemStatus,
  listMicrophones,
  restartSidecar,
  saveSettings,
  sendTextCommand,
  toggleListening,
} from "../tauri";
import type { AppSettings, AudioDevice, SystemStatus } from "../types";
import { ModelManager } from "./ModelManager";
import { Orb } from "./Orb";

type SettingsTab = "general" | "audio" | "ai" | "models" | "status";

interface SettingsViewProps {
  onOpenOnboarding: () => void;
}

const TABS: Array<{ id: SettingsTab; label: string }> = [
  { id: "general", label: "عمومی" },
  { id: "audio", label: "صوت و میکروفون" },
  { id: "ai", label: "هوش مصنوعی" },
  { id: "models", label: "مدل‌ها" },
  { id: "status", label: "وضعیت سیستم" },
];

export function SettingsView({ onOpenOnboarding }: SettingsViewProps) {
  const [tab, setTab] = useState<SettingsTab>("general");
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [mics, setMics] = useState<AudioDevice[]>([]);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [cmdText, setCmdText] = useState("");
  const [cmdReply, setCmdReply] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);

  const refreshStatus = useCallback(async () => {
    const st = await getSystemStatus();
    setStatus(st);
  }, []);

  useEffect(() => {
    void Promise.all([getSettings(), getSystemStatus(), listMicrophones()]).then(
      ([cfg, st, devices]) => {
        setSettings(cfg);
        setStatus(st);
        setMics(devices);
      },
    );
  }, []);

  async function handleSave() {
    if (!settings) return;
    setSaving(true);
    setNotice(null);
    try {
      const saved = await saveSettings(settings);
      setSettings(saved);
      setNotice("تنظیمات با موفقیت ذخیره شد.");
    } catch (err) {
      setNotice(`خطا در ذخیره تنظیمات: ${String(err)}`);
    } finally {
      setSaving(false);
    }
  }

  async function handleRestartSidecar() {
    setRestarting(true);
    setNotice(null);
    try {
      const st = await restartSidecar();
      setStatus(st);
      setNotice("هسته هوش مصنوعی با موفقیت راه‌اندازی مجدد شد.");
    } catch (err) {
      setNotice(`خطا در راه‌اندازی مجدد: ${String(err)}`);
    } finally {
      setRestarting(false);
    }
  }

  async function handleToggleListening() {
    const next = await toggleListening();
    setStatus((prev) => (prev ? { ...prev, listening: next } : prev));
  }

  async function handleQuickCommand(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = cmdText.trim();
    if (!trimmed) return;
    try {
      const reply = await sendTextCommand(trimmed);
      setCmdReply(reply);
      setCmdText("");
    } catch (err) {
      setCmdReply(`خطا: ${String(err)}`);
    }
  }

  if (!settings || !status) {
    return (
      <div className="shell shell--center" dir="rtl">
        <div className="muted">در حال بارگذاری تنظیمات مانا…</div>
      </div>
    );
  }

  return (
    <div className="shell" dir="rtl">
      <header className="shell__header">
        <div className="brand">
          <Orb state={status.listening ? "listening" : "idle"} size={38} />
          <div>
            <h1>مانا</h1>
            <p className="muted small">نسخه {status.app_version} — تنظیمات و وضعیت</p>
          </div>
        </div>
        <div className="header-actions">
          <button
            className={`btn btn--sm ${status.listening ? "btn--primary" : "btn--ghost"}`}
            onClick={() => void handleToggleListening()}
          >
            {status.listening ? "توقف شنیدن" : "شروع شنیدن"}
          </button>
          <button className="btn btn--ghost btn--sm" onClick={onOpenOnboarding}>
            راه‌اندازی اولیه
          </button>
        </div>
      </header>

      <nav className="tabs" aria-label="بخش‌های تنظیمات">
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`tab ${tab === t.id ? "is-active" : ""}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main className="shell__body glass-card">
        {notice && <div className="alert alert--ok">{notice}</div>}

        {tab === "general" && (
          <section className="form-section">
            <h2>تنظیمات عمومی</h2>
            <label className="toggle-row">
              <div>
                <strong>اجرای خودکار همراه با سیستم (Autostart)</strong>
                <div className="muted small">مانا هنگام ورود به سیستم در نوار کنار ساعت اجرا شود.</div>
              </div>
              <input
                type="checkbox"
                checked={settings.autostart}
                onChange={(e) =>
                  setSettings({ ...settings, autostart: e.target.checked })
                }
              />
            </label>

            <div className="field-grid">
              <label className="field">
                <span>زبان</span>
                <select
                  value={settings.language}
                  onChange={(e) =>
                    setSettings({ ...settings, language: e.target.value })
                  }
                >
                  <option value="fa">فارسی (fa)</option>
                  <option value="en">English (en)</option>
                </select>
              </label>

              <label className="field">
                <span>حالت شنیدن</span>
                <select
                  value={settings.listen_mode}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      listen_mode: e.target.value as AppSettings["listen_mode"],
                    })
                  }
                >
                  <option value="wake_word">کلمه بیداری («هی مانا»)</option>
                  <option value="push_to_talk">فشردن کلید برای صحبت</option>
                  <option value="manual">دستی (فقط از منو)</option>
                </select>
              </label>
            </div>

            <form className="quick-cmd" onSubmit={(e) => void handleQuickCommand(e)}>
              <input
                type="text"
                placeholder="ارسال دستور متنی تستی به مانا (مثلاً: ساعت چنده؟)"
                value={cmdText}
                onChange={(e) => setCmdText(e.target.value)}
              />
              <button className="btn btn--primary btn--sm" type="submit">
                ارسال
              </button>
            </form>
            {cmdReply && <div className="muted small">{cmdReply}</div>}
          </section>
        )}

        {tab === "audio" && (
          <section className="form-section">
            <h2>صوت و میکروفون</h2>
            <label className="field">
              <span>میکروفون ورودی</span>
              <select
                value={settings.microphone}
                onChange={(e) =>
                  setSettings({ ...settings, microphone: e.target.value })
                }
              >
                {mics.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name} {m.is_default ? "(پیش‌فرض)" : ""}
                  </option>
                ))}
              </select>
            </label>

            <label className="toggle-row">
              <div>
                <strong>فعال‌سازی کلمه بیداری (Wake Word)</strong>
                <div className="muted small">شنیدن کم‌مصرف عبارت بیداری با ONNX در پس‌زمینه.</div>
              </div>
              <input
                type="checkbox"
                checked={settings.wake_word_enabled}
                onChange={(e) =>
                  setSettings({ ...settings, wake_word_enabled: e.target.checked })
                }
              />
            </label>

            <div className="field-grid">
              <label className="field">
                <span>عبارت بیداری</span>
                <input
                  type="text"
                  dir="ltr"
                  value={settings.wake_word}
                  onChange={(e) =>
                    setSettings({ ...settings, wake_word: e.target.value })
                  }
                />
              </label>

              <label className="field">
                <span>موتور تولید صدا (TTS)</span>
                <select
                  value={settings.tts_provider}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      tts_provider: e.target.value as AppSettings["tts_provider"],
                    })
                  }
                >
                  <option value="piper">Piper (آفلاین پیش‌فرض)</option>
                  <option value="espeak">eSpeak NG (لینوکس)</option>
                  <option value="sapi">Windows SAPI</option>
                  <option value="edge">Edge TTS (آنلاین اختیاری)</option>
                </select>
              </label>
            </div>
          </section>
        )}

        {tab === "ai" && (
          <section className="form-section">
            <h2>هوش مصنوعی و مدل زبان</h2>
            <div className="field-grid">
              <label className="field">
                <span>سرویس‌دهنده LLM</span>
                <select
                  value={settings.llm_provider}
                  onChange={(e) => {
                    const provider = e.target.value as AppSettings["llm_provider"];
                    setSettings({
                      ...settings,
                      llm_provider: provider,
                      cloud_mode: provider === "openai_compatible",
                    });
                  }}
                >
                  <option value="ollama">Ollama محلی</option>
                  <option value="openai_compatible">OpenAI-compatible API</option>
                </select>
              </label>

              <label className="field">
                <span>مدل تشخیص گفتار (Whisper)</span>
                <select
                  value={settings.stt_model}
                  onChange={(e) =>
                    setSettings({ ...settings, stt_model: e.target.value })
                  }
                >
                  <option value="tiny">tiny</option>
                  <option value="base">base</option>
                  <option value="small">small</option>
                  <option value="medium">medium</option>
                  <option value="large-v3">large-v3</option>
                </select>
              </label>
            </div>

            <div className="field-grid">
              <label className="field">
                <span>آدرس سرور (Base URL)</span>
                <input
                  type="url"
                  dir="ltr"
                  value={settings.llm_base_url}
                  onChange={(e) =>
                    setSettings({ ...settings, llm_base_url: e.target.value })
                  }
                />
              </label>

              <label className="field">
                <span>کلید API (اختیاری)</span>
                <input
                  type="password"
                  dir="ltr"
                  placeholder="اختیاری برای Ollama"
                  value={settings.openai_api_key ?? ""}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      openai_api_key: e.target.value || null,
                    })
                  }
                />
              </label>
            </div>

            <div className="field-grid">
              <label className="field">
                <span>مدل دستورات و ابزارها</span>
                <input
                  type="text"
                  dir="ltr"
                  value={settings.llm_model}
                  onChange={(e) =>
                    setSettings({ ...settings, llm_model: e.target.value })
                  }
                />
              </label>

              <label className="field">
                <span>مدل گفتگوی فارسی</span>
                <input
                  type="text"
                  dir="ltr"
                  value={settings.chat_model}
                  onChange={(e) =>
                    setSettings({ ...settings, chat_model: e.target.value })
                  }
                />
              </label>
            </div>
          </section>
        )}

        {tab === "models" && (
          <section className="form-section">
            <h2>مدل‌های نصب‌شده و قابل دانلود</h2>
            <p className="muted small" dir="ltr">
              {status.models_dir}
            </p>
            <ModelManager />
          </section>
        )}

        {tab === "status" && (
          <section className="form-section">
            <div className="section-head">
              <h2>وضعیت سیستم و هسته هوش مصنوعی</h2>
              <div className="header-actions">
                <button
                  className="btn btn--ghost btn--sm"
                  onClick={() => void refreshStatus()}
                >
                  بروزرسانی
                </button>
                <button
                  className="btn btn--primary btn--sm"
                  disabled={restarting}
                  onClick={() => void handleRestartSidecar()}
                >
                  {restarting ? "در حال راه‌اندازی…" : "راه‌اندازی مجدد Sidecar"}
                </button>
              </div>
            </div>

            <div className="status-grid">
              <div className="mini-card">
                <span className="muted small">وضعیت Sidecar</span>
                <strong>{status.sidecar.running ? "فعال" : "متوقف"}</strong>
                <span className="muted small">
                  پروتکل: {status.sidecar.protocol_version ?? "—"} | شروع مجدد:{" "}
                  {status.sidecar.restart_count}
                </span>
              </div>
              <div className="mini-card">
                <span className="muted small">سیستم‌عامل و نشست</span>
                <strong>
                  {status.capabilities.os} / {status.capabilities.session}
                </strong>
                <span className="muted small">
                  ایندکسر فایل بومی: {status.capabilities.has_native_indexer ? "فعال" : "غیرفعال"}
                </span>
              </div>
              <div className="mini-card">
                <span className="muted small">سخت‌افزار</span>
                <strong>{status.hardware.device.toUpperCase()}</strong>
                <span className="muted small">
                  {status.hardware.gpu_name ?? `${status.hardware.cpu_cores} هسته CPU`}
                </span>
              </div>
            </div>

            {status.sidecar.last_error && (
              <div className="alert alert--error">{status.sidecar.last_error}</div>
            )}

            <h3>قابلیت‌های پلتفرم</h3>
            <div className="cap-grid">
              <span className={`badge ${status.capabilities.can_control_volume ? "badge--downloaded" : "badge--paused"}`}>
                کنترل صدا
              </span>
              <span className={`badge ${status.capabilities.can_control_brightness ? "badge--downloaded" : "badge--paused"}`}>
                روشنایی صفحه
              </span>
              <span className={`badge ${status.capabilities.can_control_windows ? "badge--downloaded" : "badge--paused"}`}>
                کنترل پنجره‌ها
              </span>
              <span className={`badge ${status.capabilities.can_type_text ? "badge--downloaded" : "badge--paused"}`}>
                تایپ خودکار
              </span>
              <span className={`badge ${status.capabilities.can_read_clipboard ? "badge--downloaded" : "badge--paused"}`}>
                کلیپ‌بورد
              </span>
              <span className={`badge ${status.capabilities.has_native_indexer ? "badge--downloaded" : "badge--paused"}`}>
                جستجوی سریع فایل
              </span>
            </div>
          </section>
        )}
      </main>

      {tab !== "models" && tab !== "status" && (
        <footer className="shell__footer">
          <span className="muted small">تغییرات بلافاصله به هسته هوش مصنوعی ارسال می‌شوند.</span>
          <button
            className="btn btn--primary"
            disabled={saving}
            onClick={() => void handleSave()}
          >
            {saving ? "در حال ذخیره…" : "ذخیره تنظیمات"}
          </button>
        </footer>
      )}
    </div>
  );
}

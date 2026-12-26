import { useEffect, useState } from "react";
import {
  getSettings,
  getSystemStatus,
  listMicrophones,
  saveSettings,
  testWakeWord,
} from "../tauri";
import type { AppSettings, AudioDevice, SystemStatus, WakeTestResult } from "../types";
import { ModelManager } from "./ModelManager";
import { Orb } from "./Orb";

interface OnboardingWizardProps {
  onComplete: () => void;
}

const STEPS = [
  "خوش‌آمدگویی",
  "سخت‌افزار و میکروفون",
  "دانلود مدل‌ها",
  "تست «هی مانا»",
];

export function OnboardingWizard({ onComplete }: OnboardingWizardProps) {
  const [step, setStep] = useState(0);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [mics, setMics] = useState<AudioDevice[]>([]);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [wakeResult, setWakeResult] = useState<WakeTestResult | null>(null);
  const [testingWake, setTestingWake] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void Promise.all([getSystemStatus(), listMicrophones(), getSettings()]).then(
      ([st, devices, cfg]) => {
        setStatus(st);
        setMics(devices);
        setSettings({
          ...cfg,
          stt_model: cfg.stt_model || st.hardware.recommended_whisper_model,
        });
      },
    );
  }, []);

  async function handleWakeTest() {
    setTestingWake(true);
    setWakeResult(null);
    try {
      const res = await testWakeWord();
      setWakeResult(res);
    } catch (err) {
      setWakeResult({
        ok: false,
        wake_word: settings?.wake_word ?? "hey_mana",
        confidence: 0,
        message_fa: `خطا در تست: ${String(err)}`,
      });
    } finally {
      setTestingWake(false);
    }
  }

  async function handleFinish() {
    if (!settings) {
      onComplete();
      return;
    }
    setSaving(true);
    try {
      await saveSettings({ ...settings, onboarding_completed: true });
      onComplete();
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="shell" dir="rtl">
      <header className="shell__header">
        <div className="brand">
          <Orb state={testingWake ? "listening" : "idle"} size={36} />
          <div>
            <h1>راه‌اندازی اولیه مانا</h1>
            <p className="muted">نسخه ۱.۲ — دستیار صوتی فارسی</p>
          </div>
        </div>
        <div className="stepper">
          {STEPS.map((label, idx) => (
            <button
              key={label}
              className={`stepper__item ${idx === step ? "is-active" : ""} ${idx < step ? "is-done" : ""}`}
              onClick={() => setStep(idx)}
            >
              <span className="stepper__num">{idx + 1}</span>
              <span>{label}</span>
            </button>
          ))}
        </div>
      </header>

      <main className="shell__body glass-card">
        {step === 0 && (
          <section className="welcome-step">
            <Orb state="speaking" size={96} />
            <h2>به مانا خوش آمدید</h2>
            <p className="lead">
              مانا یک دستیار صوتی فارسی آفلاین و سریع است که بدون نیاز به نصب
              پایتون یا ابزارهای جانبی، کنترل صوتی سیستم، جستجوی فایل‌ها و
              پاسخ‌گویی هوشمند را روی ویندوز و لینوکس فراهم می‌کند.
            </p>
            <div className="feature-grid">
              <div className="mini-card">
                <strong>حریم خصوصی بالا</strong>
                <span className="muted">پردازش صدا و گفتار به‌صورت محلی روی دستگاه</span>
              </div>
              <div className="mini-card">
                <strong>پشتیبانی کامل فارسی</strong>
                <span className="muted">رابط RTL، تاریخ شمسی و صدای طبیعی Piper</span>
              </div>
              <div className="mini-card">
                <strong>ایمن و قابل کنترل</strong>
                <span className="muted">درخواست تایید قبل از عملیات حساس سیستم</span>
              </div>
            </div>
          </section>
        )}

        {step === 1 && status && settings && (
          <section className="form-section">
            <h2>تشخیص سخت‌افزار و میکروفون</h2>
            <div className="hardware-grid">
              <div className="mini-card">
                <span className="muted">حالت پردازش پیشنهادی</span>
                <strong>
                  {status.hardware.has_cuda ? "CUDA GPU" : "CPU محلی"}
                </strong>
                <span className="small muted">
                  {status.hardware.gpu_name ?? `${status.hardware.cpu_cores} هسته پردازنده`}
                </span>
              </div>
              <div className="mini-card">
                <span className="muted">مدل Whisper پیشنهادی</span>
                <strong>{status.hardware.recommended_whisper_model}</strong>
                <span className="small muted">بر اساس توان سخت‌افزار شما</span>
              </div>
              <div className="mini-card">
                <span className="muted">نشست گرافیکی</span>
                <strong>
                  {status.capabilities.os} ({status.capabilities.session})
                </strong>
                <span className="small muted">تشخیص خودکار سیستم‌عامل</span>
              </div>
            </div>

            <label className="toggle-row">
              <div>
                <strong>استفاده از Cloud OpenAI-Compatible API</strong>
                <div className="muted small">
                  برای سیستم‌های ضعیف‌تر، پردازش مدل زبان را به سرور ابری یا محلی متصل کنید.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.cloud_mode}
                onChange={(e) => {
                  const cloud = e.target.checked;
                  setSettings({
                    ...settings,
                    cloud_mode: cloud,
                    llm_provider: cloud ? "openai_compatible" : "ollama",
                  });
                }}
              />
            </label>

            {settings.cloud_mode && (
              <div className="field-grid">
                <label className="field">
                  <span>آدرس API (OpenAI-compatible)</span>
                  <input
                    type="url"
                    dir="ltr"
                    value={settings.llm_base_url}
                    placeholder="https://api.openai.com/v1"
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
                    value={settings.openai_api_key ?? ""}
                    placeholder="sk-..."
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        openai_api_key: e.target.value || null,
                      })
                    }
                  />
                </label>
              </div>
            )}

            <label className="field">
              <span>انتخاب میکروفون</span>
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
          </section>
        )}

        {step === 2 && (
          <section className="form-section">
            <h2>مدیریت و دانلود مدل‌ها</h2>
            <p className="muted">
              مدل‌ها خارج از نصاب ذخیره می‌شوند تا حجم دانلود اولیه کوچک بماند. هر
              دانلودی را می‌توانید متوقف و دوباره ادامه دهید.
            </p>
            <ModelManager compact />
          </section>
        )}

        {step === 3 && (
          <section className="welcome-step">
            <Orb state={testingWake ? "listening" : wakeResult?.ok ? "speaking" : "idle"} size={84} />
            <h2>تست زنده کلمه بیداری «هی مانا»</h2>
            <p className="lead">
              برای اطمینان از آماده بودن موتور صوتی و میکروفون، دکمه زیر را بزنید
              و عبارت «هی مانا» (Hey Mana) را بگویید.
            </p>
            <button
              className="btn btn--primary"
              disabled={testingWake}
              onClick={() => void handleWakeTest()}
            >
              {testingWake ? "در حال بررسی میکروفون…" : "شروع تست «هی مانا»"}
            </button>
            {wakeResult && (
              <div
                className={`alert ${wakeResult.ok ? "alert--ok" : "alert--error"}`}
              >
                <strong>{wakeResult.message_fa}</strong>
                {wakeResult.confidence > 0 && (
                  <span className="small">
                    {" "}
                    (اطمینان: {Math.round(wakeResult.confidence * 100)}٪)
                  </span>
                )}
              </div>
            )}
          </section>
        )}
      </main>

      <footer className="shell__footer">
        <button
          className="btn btn--ghost"
          disabled={step === 0}
          onClick={() => setStep((s) => Math.max(0, s - 1))}
        >
          قبلی
        </button>

        {step < STEPS.length - 1 ? (
          <button
            className="btn btn--primary"
            onClick={() => setStep((s) => Math.min(STEPS.length - 1, s + 1))}
          >
            ادامه
          </button>
        ) : (
          <button
            className="btn btn--primary"
            disabled={saving}
            onClick={() => void handleFinish()}
          >
            {saving ? "در حال ذخیره…" : "پایان و ورود به تنظیمات"}
          </button>
        )}
      </footer>
    </div>
  );
}

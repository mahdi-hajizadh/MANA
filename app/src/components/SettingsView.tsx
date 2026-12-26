import { useCallback, useEffect, useState } from "react";
import {
  getAudioRuntimeStatus,
  getInputGuardStatus,
  getMcpStatus,
  getSettings,
  getSystemStatus,
  listMcpTools,
  listMicrophones,
  restartSidecar,
  safeListen,
  saveSettings,
  sendTextCommand,
  toggleListening,
} from "../tauri";
import type {
  AppSettings,
  AssistantActivity,
  AudioDevice,
  AudioRuntimeStatus,
  InputGuardStatus,
  McpServerConfig,
  McpServerStatus,
  McpToolDescriptor,
  McpTransport,
  SystemStatus,
} from "../types";
import { ModelManager } from "./ModelManager";
import { Orb } from "./Orb";

const ACTIVITY_LABELS: Record<AssistantActivity, string> = {
  Idle: "آماده (Idle)",
  Listening: "در حال شنیدن (Listening)",
  Speaking: "در حال صحبت (Speaking)",
  Acting: "در حال اجرا (Acting)",
};

type SettingsTab =
  | "general"
  | "audio"
  | "ai"
  | "vision"
  | "mcp"
  | "models"
  | "status";

interface SettingsViewProps {
  onOpenOnboarding: () => void;
}

const TABS: Array<{ id: SettingsTab; label: string }> = [
  { id: "general", label: "عمومی" },
  { id: "audio", label: "صوت و توقف فوری" },
  { id: "ai", label: "هوش مصنوعی" },
  { id: "vision", label: "بینایی صفحه" },
  { id: "mcp", label: "سرورهای ابزار (MCP)" },
  { id: "models", label: "مدل‌ها" },
  { id: "status", label: "وضعیت سیستم" },
];

function slugifyServerId(raw: string): string {
  const cleaned = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/_{2,}/g, "_")
    .replace(/^[_-]+|[_-]+$/g, "");
  return cleaned || `server_${Date.now().toString(36)}`;
}

function parseArgsInput(raw: string): string[] {
  return raw
    .split(/\s+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

export function SettingsView({ onOpenOnboarding }: SettingsViewProps) {
  const [tab, setTab] = useState<SettingsTab>("general");
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [audioStatus, setAudioStatus] = useState<AudioRuntimeStatus | null>(
    null,
  );
  const [inputGuardStatus, setInputGuardStatus] =
    useState<InputGuardStatus | null>(null);
  const [mics, setMics] = useState<AudioDevice[]>([]);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeKind, setNoticeKind] = useState<"ok" | "error">("ok");
  const [cmdText, setCmdText] = useState("");
  const [cmdReply, setCmdReply] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);

  // MCP live state
  const [mcpStatuses, setMcpStatuses] = useState<Record<string, McpServerStatus>>({});
  const [mcpTotalTools, setMcpTotalTools] = useState(0);
  const [mcpTools, setMcpTools] = useState<McpToolDescriptor[]>([]);
  const [mcpLoading, setMcpLoading] = useState(false);
  const [mcpError, setMcpError] = useState<string | null>(null);
  const [expandedServerId, setExpandedServerId] = useState<string | null>(null);

  // Add MCP server form state
  const [newMcpName, setNewMcpName] = useState("");
  const [newMcpId, setNewMcpId] = useState("");
  const [newMcpTransport, setNewMcpTransport] = useState<McpTransport>("stdio");
  const [newMcpCommand, setNewMcpCommand] = useState("npx");
  const [newMcpArgs, setNewMcpArgs] = useState("");
  const [newMcpUrl, setNewMcpUrl] = useState("");
  const [newMcpRequireConfirm, setNewMcpRequireConfirm] = useState(true);
  const [newMcpTrusted, setNewMcpTrusted] = useState("");

  const showNotice = useCallback((msg: string, kind: "ok" | "error" = "ok") => {
    setNoticeKind(kind);
    setNotice(msg);
  }, []);

  const refreshStatus = useCallback(async () => {
    const [st, audioSt, guardSt] = await Promise.all([
      getSystemStatus(),
      getAudioRuntimeStatus(),
      getInputGuardStatus(),
    ]);
    setStatus(st);
    setAudioStatus(audioSt);
    setInputGuardStatus(guardSt);
  }, []);

  const refreshMcp = useCallback(async () => {
    setMcpLoading(true);
    setMcpError(null);
    try {
      const [st, tl] = await Promise.all([getMcpStatus(), listMcpTools()]);
      const map: Record<string, McpServerStatus> = {};
      st.servers.forEach((srv) => {
        map[srv.id] = srv;
      });
      setMcpStatuses(map);
      setMcpTotalTools(st.total_tools);
      setMcpTools(tl.tools);
    } catch (err) {
      setMcpError(String(err));
    } finally {
      setMcpLoading(false);
    }
  }, []);

  useEffect(() => {
    void Promise.all([
      getSettings(),
      getSystemStatus(),
      listMicrophones(),
      getAudioRuntimeStatus(),
      getInputGuardStatus(),
    ]).then(([cfg, st, devices, audioSt, guardSt]) => {
      setSettings(cfg);
      setStatus(st);
      setMics(devices);
      setAudioStatus(audioSt);
      setInputGuardStatus(guardSt);
    });

    let unlisten: (() => void) | null = null;
    void safeListen<AudioRuntimeStatus>("audio-status", (next) => {
      setAudioStatus(next);
    }).then((fn) => {
      unlisten = fn;
    });

    return () => {
      if (unlisten) unlisten();
    };
  }, []);

  useEffect(() => {
    if (tab === "mcp") {
      void refreshMcp();
    }
  }, [tab, refreshMcp]);

  async function persistSettings(next: AppSettings, successMessage: string) {
    setSaving(true);
    setNotice(null);
    try {
      const saved = await saveSettings(next);
      setSettings(saved);
      void Promise.all([getAudioRuntimeStatus(), getInputGuardStatus()])
        .then(([audioSt, guardSt]) => {
          setAudioStatus(audioSt);
          setInputGuardStatus(guardSt);
        })
        .catch(() => {});
      showNotice(successMessage, "ok");
      return saved;
    } catch (err) {
      showNotice(`خطا در ذخیره تنظیمات: ${String(err)}`, "error");
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function handleSave() {
    if (!settings) return;
    const saved = await persistSettings(settings, "تنظیمات با موفقیت ذخیره شد.");
    if (saved && tab === "mcp") {
      void refreshMcp();
    }
  }

  async function handleRestartSidecar() {
    setRestarting(true);
    setNotice(null);
    try {
      const st = await restartSidecar();
      setStatus(st);
      showNotice("هسته هوش مصنوعی با موفقیت راه‌اندازی مجدد شد.", "ok");
    } catch (err) {
      showNotice(`خطا در راه‌اندازی مجدد: ${String(err)}`, "error");
    } finally {
      setRestarting(false);
    }
  }

  async function handleToggleListening() {
    const next = await toggleListening();
    setStatus((prev) => (prev ? { ...prev, listening: next } : prev));
    void getAudioRuntimeStatus()
      .then((audioSt) => setAudioStatus(audioSt))
      .catch(() => {});
  }

  function renderRuntimeCards() {
    const rmsPct = audioStatus
      ? Math.min(100, Math.max(0, Math.round(audioStatus.last_rms * 100)))
      : 0;
    const escCap = inputGuardStatus?.escape_capability;

    return (
      <div className="runtime-cards-grid">
        <div className="runtime-card">
          <div className="runtime-card__head">
            <div>
              <strong>وضعیت زنده صوت (Audio Runtime)</strong>
              <div className="muted small">
                بکند: <span dir="ltr">{audioStatus?.backend ?? "نامشخص"}</span>
              </div>
            </div>
            <div className="runtime-card__badges">
              <span
                className={`badge ${audioStatus?.listening ? "badge--downloaded" : audioStatus?.running ? "badge--downloading" : "badge--paused"}`}
              >
                {audioStatus?.listening
                  ? "در حال شنود"
                  : audioStatus?.running
                    ? "آماده"
                    : "متوقف"}
              </span>
            </div>
          </div>

          <div className="runtime-card__rows">
            <div className="runtime-kv">
              <span className="muted small">دستگاه ورودی</span>
              <span className="small">
                {audioStatus?.device_name || "پیش‌فرض سیستم"}
              </span>
            </div>
            <div className="runtime-kv">
              <span className="muted small">وضعیت دستیار</span>
              <span className="small">
                {audioStatus
                  ? ACTIVITY_LABELS[audioStatus.activity]
                  : "—"}
              </span>
            </div>
            <div className="runtime-kv">
              <span className="muted small">تشخیص قطع مکالمه (Barge-in)</span>
              <span
                className={`badge ${audioStatus?.barge_in_enabled ? "badge--downloaded" : "badge--not_downloaded"}`}
              >
                {audioStatus?.barge_in_enabled ? "فعال" : "غیرفعال"}
              </span>
            </div>
          </div>

          <div className="rms-meter">
            <div className="range-row">
              <span className="muted small">سطح لحظه‌ای صدا (RMS)</span>
              <span className="small accent" dir="ltr">
                {audioStatus ? audioStatus.last_rms.toFixed(3) : "0.000"}
              </span>
            </div>
            <div className="rms-meter__track" aria-hidden="true">
              <div
                className="rms-meter__fill"
                style={{ width: `${rmsPct}%` }}
              />
            </div>
          </div>

          {audioStatus?.last_error && (
            <div className="model-card__error">{audioStatus.last_error}</div>
          )}

          <div className="runtime-card__actions">
            <button
              type="button"
              className={`btn btn--sm ${audioStatus?.listening || status?.listening ? "btn--danger" : "btn--primary"}`}
              onClick={() => void handleToggleListening()}
            >
              {audioStatus?.listening || status?.listening
                ? "توقف شنود"
                : "شروع شنود"}
            </button>
          </div>
        </div>

        <div className="runtime-card">
          <div className="runtime-card__head">
            <div>
              <strong>نگهبان ورودی سیستم‌عامل (OS Input Guard)</strong>
              <div className="muted small">
                پایش کلید Esc × 2 و کنترل دستی ماوس
              </div>
            </div>
            <span
              className={`badge ${escCap?.kind === "native_os_hook" ? "badge--downloaded" : "badge--paused"}`}
            >
              {escCap?.kind === "native_os_hook"
                ? "قلاب سراسری (Native)"
                : "حالت پشتیبان پنجره"}
            </span>
          </div>

          {escCap?.kind === "native_os_hook" ? (
            <div className="runtime-card__rows">
              <div className="runtime-kv">
                <span className="muted small">بکند قلاب Esc × 2</span>
                <code className="small" dir="ltr">
                  {escCap.backend}
                </code>
              </div>
              <div className="runtime-kv">
                <span className="muted small">وضعیت پایش سراسری</span>
                <span
                  className={`badge ${inputGuardStatus?.escape_monitor_running ? "badge--downloaded" : "badge--paused"}`}
                >
                  {inputGuardStatus?.escape_monitor_running ? "در حال اجرا" : "متوقف"}
                </span>
              </div>
            </div>
          ) : (
            <div className="muted small runtime-card__reason">
              {escCap?.reason ??
                "در حال بررسی قابلیت شنود سراسری کلید Esc…"}
            </div>
          )}

          <div className="divider" />

          <div className="runtime-card__rows">
            <div className="runtime-kv">
              <span className="muted small">توقف با حرکت دستی ماوس</span>
              <div className="runtime-card__badges">
                <span
                  className={`badge ${inputGuardStatus?.mouse_override_enabled ? "badge--downloaded" : "badge--not_downloaded"}`}
                >
                  {inputGuardStatus?.mouse_override_enabled ? "فعال" : "غیرفعال"}
                </span>
                {inputGuardStatus?.mouse_override_active && (
                  <span className="badge badge--downloading">در حال محافظت</span>
                )}
              </div>
            </div>
            <div className="runtime-kv">
              <span className="muted small">آستانه حساسیت حرکت ماوس</span>
              <span className="small" dir="ltr">
                {inputGuardStatus?.mouse_override_threshold_px ??
                  settings?.vision.mouse_override_threshold_px ??
                  45}
                px
              </span>
            </div>
          </div>
        </div>
      </div>
    );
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

  async function handleAddMcpServer(e: React.FormEvent) {
    e.preventDefault();
    if (!settings) return;
    const displayName = newMcpName.trim();
    if (!displayName) {
      showNotice("نام سرور MCP را وارد کنید.", "error");
      return;
    }

    const id = slugifyServerId(newMcpId || displayName);
    if (settings.mcp_servers.some((srv) => srv.id === id)) {
      showNotice(`سروری با شناسه «${id}» از قبل وجود دارد.`, "error");
      return;
    }

    if (newMcpTransport === "stdio" && !newMcpCommand.trim()) {
      showNotice("برای اتصال stdio وارد کردن دستور (Command) الزامی است.", "error");
      return;
    }
    if (newMcpTransport === "http" && !newMcpUrl.trim()) {
      showNotice("برای اتصال HTTP وارد کردن آدرس URL الزامی است.", "error");
      return;
    }

    const trustedTools = newMcpTrusted
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const newServer: McpServerConfig = {
      id,
      name: displayName,
      transport: newMcpTransport,
      command: newMcpTransport === "stdio" ? newMcpCommand.trim() : null,
      args: newMcpTransport === "stdio" ? parseArgsInput(newMcpArgs) : [],
      env: {},
      url: newMcpTransport === "http" ? newMcpUrl.trim() : null,
      headers: {},
      enabled: true,
      require_confirmation: newMcpRequireConfirm,
      trusted_tools: trustedTools,
      timeout_s: 20,
    };

    const nextSettings: AppSettings = {
      ...settings,
      mcp_servers: [...settings.mcp_servers, newServer],
    };

    setSettings(nextSettings);
    const saved = await persistSettings(
      nextSettings,
      `سرور MCP «${displayName}» اضافه و اعمال شد.`,
    );
    if (saved) {
      setNewMcpName("");
      setNewMcpId("");
      setNewMcpArgs("");
      setNewMcpUrl("");
      setNewMcpTrusted("");
      setNewMcpRequireConfirm(true);
      void refreshMcp();
    }
  }

  async function handleUpdateMcpServer(
    serverId: string,
    patch: Partial<McpServerConfig>,
  ) {
    if (!settings) return;
    const nextSettings: AppSettings = {
      ...settings,
      mcp_servers: settings.mcp_servers.map((srv) =>
        srv.id === serverId ? { ...srv, ...patch } : srv,
      ),
    };
    setSettings(nextSettings);
    const saved = await persistSettings(nextSettings, "وضعیت سرور MCP بروزرسانی شد.");
    if (saved) {
      void refreshMcp();
    }
  }

  async function handleDeleteMcpServer(serverId: string, serverName: string) {
    if (!settings) return;
    const nextSettings: AppSettings = {
      ...settings,
      mcp_servers: settings.mcp_servers.filter((srv) => srv.id !== serverId),
    };
    setSettings(nextSettings);
    if (expandedServerId === serverId) {
      setExpandedServerId(null);
    }
    const saved = await persistSettings(
      nextSettings,
      `سرور MCP «${serverName}» حذف شد.`,
    );
    if (saved) {
      void refreshMcp();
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
        {notice && (
          <div className={`alert ${noticeKind === "error" ? "alert--error" : "alert--ok"}`}>
            {notice}
          </div>
        )}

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

            <div className="divider" />
            <h3>قطع سریع مکالمه و توقف اضطراری (Barge-in &amp; Kill Switch)</h3>

            <label className="toggle-row">
              <div>
                <strong>فعال‌سازی قطع مکالمه صوتی (VAD Barge-in)</strong>
                <div className="muted small">
                  اگر هنگام صحبت کردن مانا شروع به صحبت کنید، پاسخ بلافاصله قطع می‌شود و مانا گوش می‌دهد.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.barge_in.enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    barge_in: { ...settings.barge_in, enabled: e.target.checked },
                  })
                }
              />
            </label>

            <label className="field">
              <div className="range-row">
                <span>ضریب آستانه انرژی برای جلوگیری از اکو (Energy Multiplier)</span>
                <span className="accent small" dir="ltr">
                  {settings.barge_in.energy_multiplier.toFixed(1)}×
                </span>
              </div>
              <input
                type="range"
                min={1.0}
                max={5.0}
                step={0.1}
                value={settings.barge_in.energy_multiplier}
                disabled={!settings.barge_in.enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    barge_in: {
                      ...settings.barge_in,
                      energy_multiplier: Number(e.target.value),
                    },
                  })
                }
              />
              <span className="muted small">
                مقدار کمتر = حساسیت بیشتر به صدای شما؛ مقدار بیشتر = مقاومت بیشتر در برابر صدای بلندگو.
              </span>
            </label>

            <div className="field-grid">
              <label className="field">
                <div className="range-row">
                  <span>حداقل احتمال گفتار VAD</span>
                  <span className="accent small" dir="ltr">
                    {Math.round(settings.barge_in.min_speech_prob * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0.1}
                  max={0.95}
                  step={0.05}
                  value={settings.barge_in.min_speech_prob}
                  disabled={!settings.barge_in.enabled}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      barge_in: {
                        ...settings.barge_in,
                        min_speech_prob: Number(e.target.value),
                      },
                    })
                  }
                />
              </label>

              <label className="field">
                <span>تعداد فریم متوالی گفتار برای قطع پاسخ</span>
                <input
                  type="number"
                  dir="ltr"
                  min={1}
                  max={10}
                  step={1}
                  value={settings.barge_in.min_speech_frames}
                  disabled={!settings.barge_in.enabled}
                  onChange={(e) => {
                    const val = Math.min(10, Math.max(1, Number(e.target.value) || 3));
                    setSettings({
                      ...settings,
                      barge_in: {
                        ...settings.barge_in,
                        min_speech_frames: val,
                      },
                    });
                  }}
                />
              </label>
            </div>

            <label className="toggle-row">
              <div>
                <strong>ضبط خودکار دستور جدید پس از قطع پاسخ</strong>
                <div className="muted small">
                  بلافاصله بعد از Barge-in، ادامه صحبت شما به‌عنوان دستور جدید دریافت شود.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.barge_in.auto_capture_utterance}
                disabled={!settings.barge_in.enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    barge_in: {
                      ...settings.barge_in,
                      auto_capture_utterance: e.target.checked,
                    },
                  })
                }
              />
            </label>

            <label className="toggle-row">
              <div>
                <strong>فعال‌سازی کلید توقف اضطراری (Esc × 2)</strong>
                <div className="muted small">
                  دوبار فشردن سریع کلید Escape همه عملیات، صدا و راهنماهای صفحه را متوقف می‌کند.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.kill_switch.enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    kill_switch: {
                      ...settings.kill_switch,
                      enabled: e.target.checked,
                    },
                  })
                }
              />
            </label>

            <div className="field-grid">
              <label className="field">
                <span>بازه زمانی تشخیص دو بار Esc (میلی‌ثانیه)</span>
                <input
                  type="number"
                  dir="ltr"
                  min={300}
                  max={2000}
                  step={50}
                  value={settings.kill_switch.window_ms}
                  disabled={!settings.kill_switch.enabled}
                  onChange={(e) => {
                    const val = Math.min(2000, Math.max(300, Number(e.target.value) || 800));
                    setSettings({
                      ...settings,
                      kill_switch: {
                        ...settings.kill_switch,
                        window_ms: val,
                      },
                    });
                  }}
                />
              </label>

              <label className="field">
                <span>کلید توقف اضطراری</span>
                <input
                  type="text"
                  dir="ltr"
                  value={settings.kill_switch.key}
                  disabled={!settings.kill_switch.enabled}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      kill_switch: {
                        ...settings.kill_switch,
                        key: e.target.value || "Escape",
                      },
                    })
                  }
                />
              </label>
            </div>

            <div className="divider" />
            <h3>وضعیت زنده صوت و نگهبان ورودی سیستم</h3>
            {renderRuntimeCards()}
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

        {tab === "vision" && (
          <section className="form-section">
            <h2>بینایی صفحه (Screen Awareness &amp; Vision)</h2>
            <p className="muted small">
              مانا فقط در صورت درخواست شما صفحه را بررسی می‌کند و برای اقدامات گرافیکی
              به‌طور پیش‌فرض پیش‌نمایش امن (Dry-Run) نمایش می‌دهد.
            </p>

            <label className="toggle-row">
              <div>
                <strong>فعال‌سازی بینایی صفحه و راهنمای تصویری</strong>
                <div className="muted small">
                  اجازه خواندن ساختار UI و اسکرین‌شات فقط در زمان درخواست کاربر.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.vision.enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    vision: { ...settings.vision, enabled: e.target.checked },
                  })
                }
              />
            </label>

            <div className="field-grid">
              <label className="field">
                <span>سرویس‌دهنده مدل بینایی (VLM)</span>
                <select
                  value={settings.vision.provider}
                  onChange={(e) => {
                    const provider = e.target.value as AppSettings["vision"]["provider"];
                    setSettings({
                      ...settings,
                      vision: {
                        ...settings.vision,
                        provider,
                        base_url:
                          provider === "ollama"
                            ? "http://127.0.0.1:11434"
                            : settings.vision.base_url,
                      },
                    });
                  }}
                >
                  <option value="ollama">Ollama محلی</option>
                  <option value="openai_compatible">OpenAI-compatible API</option>
                </select>
              </label>

              <label className="field">
                <span>نام مدل VLM</span>
                <input
                  type="text"
                  dir="ltr"
                  placeholder="qwen2.5vl:7b"
                  value={settings.vision.model}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      vision: { ...settings.vision, model: e.target.value },
                    })
                  }
                />
              </label>
            </div>

            <div className="field-grid">
              <label className="field">
                <span>آدرس سرور بینایی (Base URL)</span>
                <input
                  type="url"
                  dir="ltr"
                  placeholder="http://127.0.0.1:11434"
                  value={settings.vision.base_url}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      vision: { ...settings.vision, base_url: e.target.value },
                    })
                  }
                />
              </label>

              <label className="field">
                <span>کلید API (اختیاری)</span>
                <input
                  type="password"
                  dir="ltr"
                  placeholder="اختیاری برای Ollama"
                  value={settings.vision.api_key ?? ""}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      vision: {
                        ...settings.vision,
                        api_key: e.target.value || null,
                      },
                    })
                  }
                />
              </label>
            </div>

            <div className="field-grid">
              <label className="field">
                <span>حداکثر عرض تصویر ارسالی (px)</span>
                <input
                  type="number"
                  dir="ltr"
                  min={640}
                  max={2560}
                  step={64}
                  value={settings.vision.max_image_width}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      vision: {
                        ...settings.vision,
                        max_image_width: Math.max(640, Number(e.target.value) || 1280),
                      },
                    })
                  }
                />
              </label>

              <label className="field">
                <span>مهلت پاسخ VLM (ثانیه)</span>
                <input
                  type="number"
                  dir="ltr"
                  min={5}
                  max={120}
                  step={1}
                  value={settings.vision.timeout_s}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      vision: {
                        ...settings.vision,
                        timeout_s: Math.max(5, Number(e.target.value) || 30),
                      },
                    })
                  }
                />
              </label>
            </div>

            <label className="toggle-row">
              <div>
                <strong>پیش‌نمایش امن قبل از کلیک (Dry-Run)</strong>
                <div className="muted small">
                  نمایش حلقه هدف و کارت تایید/لغو قبل از اجرای کلیک روی صفحه. اقدامات پرخطر همیشه نیاز به تایید دارند.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.vision.dry_run_gui_actions}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    vision: {
                      ...settings.vision,
                      dry_run_gui_actions: e.target.checked,
                    },
                  })
                }
              />
            </label>

            <label className="toggle-row">
              <div>
                <strong>پشتیبان OCR محلی (OCR Fallback)</strong>
                <div className="muted small">
                  در صورت آفلاین بودن یا غیرفعال بودن VLM، از درخت UI و OCR برای خواندن متن صفحه استفاده شود.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.vision.ocr_fallback}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    vision: {
                      ...settings.vision,
                      ocr_fallback: e.target.checked,
                    },
                  })
                }
              />
            </label>

            <div className="divider" />
            <h3>گردش‌کار خودکار چندمرحله‌ای و کنترل دستی ماوس</h3>

            <div className="field-grid">
              <label className="field">
                <span>حداکثر گام‌های خودکار (max_gui_steps)</span>
                <input
                  type="number"
                  dir="ltr"
                  min={1}
                  max={20}
                  step={1}
                  value={settings.vision.max_gui_steps}
                  onChange={(e) => {
                    const val = Math.min(
                      20,
                      Math.max(1, Math.round(Number(e.target.value) || 8)),
                    );
                    setSettings({
                      ...settings,
                      vision: { ...settings.vision, max_gui_steps: val },
                    });
                  }}
                />
                <span className="muted small">محدوده مجاز: ۱ تا ۲۰ گام</span>
              </label>

              <label className="field">
                <span>تاخیر بین گام‌ها برای مشاهده مجدد (ms)</span>
                <input
                  type="number"
                  dir="ltr"
                  min={0}
                  max={3000}
                  step={50}
                  value={settings.vision.step_delay_ms}
                  onChange={(e) => {
                    const val = Math.min(
                      3000,
                      Math.max(0, Math.round(Number(e.target.value) || 0)),
                    );
                    setSettings({
                      ...settings,
                      vision: { ...settings.vision, step_delay_ms: val },
                    });
                  }}
                />
                <span className="muted small">محدوده مجاز: ۰ تا ۳۰۰۰ میلی‌ثانیه</span>
              </label>
            </div>

            <label className="toggle-row">
              <div>
                <strong>توقف خودکار با حرکت دستی ماوس (Mouse Override)</strong>
                <div className="muted small">
                  اگر حین اجرای گردش‌کار گرافیکی ماوس را حرکت دهید، مانا فوراً متوقف می‌شود و کنترل را به شما برمی‌گرداند.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.vision.mouse_override_enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    vision: {
                      ...settings.vision,
                      mouse_override_enabled: e.target.checked,
                    },
                  })
                }
              />
            </label>

            <label className="field">
              <div className="range-row">
                <span>آستانه جابه‌جایی دستی ماوس (px)</span>
                <span className="accent small" dir="ltr">
                  {settings.vision.mouse_override_threshold_px}px
                </span>
              </div>
              <input
                type="range"
                min={15}
                max={200}
                step={5}
                value={settings.vision.mouse_override_threshold_px}
                disabled={!settings.vision.mouse_override_enabled}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    vision: {
                      ...settings.vision,
                      mouse_override_threshold_px: Math.min(
                        200,
                        Math.max(15, Math.round(Number(e.target.value) || 45)),
                      ),
                    },
                  })
                }
              />
              <span className="muted small">
                محدوده مجاز: ۱۵ تا ۲۰۰ پیکسل (پیش‌فرض: ۴۵ پیکسل).
              </span>
            </label>
          </section>
        )}

        {tab === "mcp" && (
          <section className="form-section">
            <div className="section-head">
              <div>
                <h2>سرورهای ابزار (MCP Servers)</h2>
                <p className="muted small">
                  اتصال ابزارهای خارجی با پروتکل MCP (مجموع ابزارهای فعال: {mcpTotalTools})
                </p>
              </div>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                disabled={mcpLoading}
                onClick={() => void refreshMcp()}
              >
                {mcpLoading ? "در حال بررسی…" : "بروزرسانی وضعیت"}
              </button>
            </div>

            {mcpError && <div className="alert alert--error">{mcpError}</div>}

            {settings.mcp_servers.length === 0 ? (
              <div className="mini-card">
                <strong>هنوز سرور MCP اضافه نشده است</strong>
                <span className="muted small">
                  از فرم پایین برای افزودن سرور با اتصال stdio یا HTTP استفاده کنید.
                </span>
              </div>
            ) : (
              <div className="mcp-server-list">
                {settings.mcp_servers.map((srv) => {
                  const live = mcpStatuses[srv.id];
                  const isConnected = Boolean(live?.connected);
                  const serverTools = mcpTools.filter((t) => t.server_id === srv.id);
                  const isExpanded = expandedServerId === srv.id;

                  return (
                    <div key={srv.id} className="mcp-server-card">
                      <div className="mcp-server-card__head">
                        <div>
                          <div className="mcp-server-card__title">
                            <strong>{srv.name}</strong>
                            <span className="model-card__cat" dir="ltr">
                              {srv.transport}
                            </span>
                            <span className="muted small" dir="ltr">
                              #{srv.id}
                            </span>
                          </div>
                          <div className="muted small" dir="ltr">
                            {srv.transport === "stdio"
                              ? `${srv.command ?? ""} ${srv.args.join(" ")}`.trim()
                              : srv.url ?? ""}
                          </div>
                        </div>

                        <div className="mcp-server-card__badges">
                          {!srv.enabled ? (
                            <span className="badge badge--not_downloaded">غیرفعال</span>
                          ) : live?.error ? (
                            <span className="badge badge--error">خطا</span>
                          ) : isConnected ? (
                            <span className="badge badge--downloaded">
                              متصل ({live?.tool_count ?? serverTools.length} ابزار)
                            </span>
                          ) : (
                            <span className="badge badge--paused">قطع</span>
                          )}
                        </div>
                      </div>

                      {live?.error && (
                        <div className="model-card__error" dir="ltr">
                          {live.error}
                        </div>
                      )}

                      <div className="mcp-server-card__controls">
                        <label className="mcp-inline-toggle">
                          <input
                            type="checkbox"
                            checked={srv.enabled}
                            onChange={(e) =>
                              void handleUpdateMcpServer(srv.id, {
                                enabled: e.target.checked,
                              })
                            }
                          />
                          <span>فعال</span>
                        </label>

                        <label className="mcp-inline-toggle">
                          <input
                            type="checkbox"
                            checked={srv.require_confirmation}
                            onChange={(e) =>
                              void handleUpdateMcpServer(srv.id, {
                                require_confirmation: e.target.checked,
                              })
                            }
                          />
                          <span>نیاز به تایید قبل از اجرا</span>
                        </label>

                        <div className="mcp-server-card__actions">
                          <button
                            type="button"
                            className="btn btn--ghost btn--xs"
                            onClick={() =>
                              setExpandedServerId(isExpanded ? null : srv.id)
                            }
                          >
                            {isExpanded
                              ? "بستن ابزارها"
                              : `مشاهده ابزارها (${serverTools.length})`}
                          </button>
                          <button
                            type="button"
                            className="btn btn--danger btn--xs"
                            onClick={() =>
                              void handleDeleteMcpServer(srv.id, srv.name)
                            }
                          >
                            حذف
                          </button>
                        </div>
                      </div>

                      {srv.trusted_tools.length > 0 && (
                        <div className="muted small">
                          ابزارهای مجاز بدون تایید:{" "}
                          <span dir="ltr">{srv.trusted_tools.join(", ")}</span>
                        </div>
                      )}

                      {isExpanded && (
                        <div className="mcp-tool-list">
                          {serverTools.length === 0 ? (
                            <div className="muted small">
                              ابزاری از این سرور گزارش نشده است.
                            </div>
                          ) : (
                            serverTools.map((tool) => (
                              <div key={tool.namespaced_name} className="mcp-tool-item">
                                <div className="mcp-tool-item__head">
                                  <strong dir="ltr">{tool.name}</strong>
                                  <span
                                    className={`badge ${tool.requires_confirmation ? "badge--paused" : "badge--downloaded"}`}
                                  >
                                    {tool.requires_confirmation ? "نیاز به تایید" : "مجاز"}
                                  </span>
                                </div>
                                {tool.description && (
                                  <div className="muted small">{tool.description}</div>
                                )}
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="divider" />

            <form
              className="mcp-add-form"
              onSubmit={(e) => void handleAddMcpServer(e)}
            >
              <h3>افزودن سرور MCP</h3>

              <div className="field-grid">
                <label className="field">
                  <span>نام نمایشی</span>
                  <input
                    type="text"
                    placeholder="مثلاً: GitHub"
                    value={newMcpName}
                    onChange={(e) => setNewMcpName(e.target.value)}
                  />
                </label>

                <label className="field">
                  <span>شناسه (اختیاری، انگلیسی)</span>
                  <input
                    type="text"
                    dir="ltr"
                    placeholder="github"
                    value={newMcpId}
                    onChange={(e) => setNewMcpId(e.target.value)}
                  />
                </label>

                <label className="field">
                  <span>نوع اتصال (Transport)</span>
                  <select
                    value={newMcpTransport}
                    onChange={(e) =>
                      setNewMcpTransport(e.target.value as McpTransport)
                    }
                  >
                    <option value="stdio">stdio (اجرای برنامه محلی)</option>
                    <option value="http">http (سرور HTTP / SSE)</option>
                  </select>
                </label>
              </div>

              {newMcpTransport === "stdio" ? (
                <div className="field-grid">
                  <label className="field">
                    <span>دستور اجرا (Command)</span>
                    <input
                      type="text"
                      dir="ltr"
                      placeholder="npx"
                      value={newMcpCommand}
                      onChange={(e) => setNewMcpCommand(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>آرگومان‌ها (با فاصله)</span>
                    <input
                      type="text"
                      dir="ltr"
                      placeholder="-y @modelcontextprotocol/server-github"
                      value={newMcpArgs}
                      onChange={(e) => setNewMcpArgs(e.target.value)}
                    />
                  </label>
                </div>
              ) : (
                <label className="field">
                  <span>آدرس سرور MCP (URL)</span>
                  <input
                    type="url"
                    dir="ltr"
                    placeholder="http://127.0.0.1:8080/mcp"
                    value={newMcpUrl}
                    onChange={(e) => setNewMcpUrl(e.target.value)}
                  />
                </label>
              )}

              <div className="field-grid">
                <label className="toggle-row">
                  <div>
                    <strong>نیاز به تایید قبل از اجرای ابزارها</strong>
                    <div className="muted small">پیش‌فرض امن برای سرورهای جدید</div>
                  </div>
                  <input
                    type="checkbox"
                    checked={newMcpRequireConfirm}
                    onChange={(e) => setNewMcpRequireConfirm(e.target.checked)}
                  />
                </label>

                <label className="field">
                  <span>ابزارهای مجاز بدون تایید (جداشده با کاما)</span>
                  <input
                    type="text"
                    dir="ltr"
                    placeholder="list_issues, get_status"
                    value={newMcpTrusted}
                    onChange={(e) => setNewMcpTrusted(e.target.value)}
                  />
                </label>
              </div>

              <div>
                <button
                  type="submit"
                  className="btn btn--primary btn--sm"
                  disabled={saving}
                >
                  افزودن سرور MCP
                </button>
              </div>
            </form>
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

            <h3>وضعیت زنده صوت و نگهبان ورودی سیستم</h3>
            {renderRuntimeCards()}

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
              {status.capabilities.screen_capture !== undefined && (
                <span className={`badge ${status.capabilities.screen_capture ? "badge--downloaded" : "badge--paused"}`}>
                  تصویربرداری از صفحه
                </span>
              )}
              {status.capabilities.ui_tree_inspection !== undefined && (
                <span className={`badge ${status.capabilities.ui_tree_inspection ? "badge--downloaded" : "badge--paused"}`}>
                  خواندن درخت UI
                </span>
              )}
              {status.capabilities.gui_input !== undefined && (
                <span className={`badge ${status.capabilities.gui_input ? "badge--downloaded" : "badge--paused"}`}>
                  ورودی گرافیکی (کلیک/کلید)
                </span>
              )}
            </div>
          </section>
        )}
      </main>

      {tab !== "models" && tab !== "status" && tab !== "mcp" && (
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

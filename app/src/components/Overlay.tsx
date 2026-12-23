import { useEffect, useState } from "react";
import { isTauriRuntime, respondConfirmation, safeListen } from "../tauri";
import type {
  ConfirmRequestPayload,
  OverlayPayload,
  OverlayState,
  TranscriptPayload,
} from "../types";
import { Orb } from "./Orb";

const STATE_LABELS: Record<OverlayState, string> = {
  idle: "آماده هستم",
  listening: "گوش می‌دهم…",
  thinking: "در حال فکر کردن…",
  speaking: "در حال پاسخ…",
  confirm: "نیاز به تایید شما",
  error: "خطا رخ داد",
};

const ALL_STATES: OverlayState[] = [
  "idle",
  "listening",
  "thinking",
  "speaking",
  "confirm",
  "error",
];

export function Overlay() {
  const [payload, setPayload] = useState<OverlayPayload>({
    state: "idle",
    title: "مانا آماده است",
    body: "بگو «هی مانا» تا شروع کنیم",
  });
  const [confirmBusy, setConfirmBusy] = useState(false);
  const preview = !isTauriRuntime();

  useEffect(() => {
    document.body.classList.add("overlay-mode");
    return () => {
      document.body.classList.remove("overlay-mode");
    };
  }, []);

  useEffect(() => {
    const cleanups: Array<() => void> = [];

    void safeListen<OverlayPayload>("overlay-state", (next) => {
      setConfirmBusy(false);
      setPayload((prev) => ({
        ...prev,
        ...next,
        title: next.title || STATE_LABELS[next.state],
      }));
    }).then((fn) => cleanups.push(fn));

    void safeListen<TranscriptPayload>("transcript", (tr) => {
      setPayload((prev) => ({
        ...prev,
        body: tr.text,
      }));
    }).then((fn) => cleanups.push(fn));

    void safeListen<ConfirmRequestPayload>("confirm-request", (req) => {
      setConfirmBusy(false);
      setPayload({
        state: "confirm",
        title: "تایید عملیات حساس",
        body: req.prompt_fa,
        confirm_id: req.confirm_id,
        confirm_summary: req.summary_fa,
      });
    }).then((fn) => cleanups.push(fn));

    return () => {
      cleanups.forEach((fn) => fn());
    };
  }, []);

  async function handleConfirm(approved: boolean) {
    if (confirmBusy) return;
    setConfirmBusy(true);
    try {
      await respondConfirmation(payload.confirm_id ?? "active", approved);
      setPayload({
        state: approved ? "thinking" : "idle",
        title: approved ? "تایید شد، در حال اجرا…" : "عملیات لغو شد",
        body: payload.confirm_summary ?? undefined,
      });
    } catch (err) {
      setPayload({
        state: "error",
        title: "خطا در ارسال تایید",
        body: String(err),
      });
    } finally {
      setConfirmBusy(false);
    }
  }

  function applyPreviewState(nextState: OverlayState) {
    if (nextState === "confirm") {
      setPayload({
        state: "confirm",
        title: "تایید عملیات حساس",
        body: "مطمئنی؟ خاموش کردن سیستم.",
        confirm_id: "preview-cfm",
        confirm_summary: "خاموش کردن سیستم",
      });
      return;
    }
    const sampleBody: Record<OverlayState, string> = {
      idle: "بگو «هی مانا» تا شروع کنیم",
      listening: "در حال دریافت صدای شما…",
      thinking: "صدا رو بذار روی ۵۰ درصد",
      speaking: "صدا روی ۵۰ درصد تنظیم شد.",
      confirm: "",
      error: "ارتباط با سرویس هوش مصنوعی برقرار نشد.",
    };
    setPayload({
      state: nextState,
      title: STATE_LABELS[nextState],
      body: sampleBody[nextState],
    });
  }

  return (
    <div className="overlay-root" dir="rtl">
      <div className={`overlay-pill overlay-pill--${payload.state}`}>
        <Orb state={payload.state} size={52} />

        <div className="overlay-content">
          <div className="overlay-title">{payload.title}</div>
          {(payload.confirm_summary || payload.body) && (
            <div className="overlay-body">
              {payload.state === "confirm" && payload.confirm_summary
                ? payload.confirm_summary
                : payload.body}
            </div>
          )}
          {payload.state === "confirm" && (
            <div className="overlay-confirm-actions">
              <button
                className="btn btn--primary btn--sm"
                disabled={confirmBusy}
                onClick={() => void handleConfirm(true)}
              >
                تایید
              </button>
              <button
                className="btn btn--ghost btn--sm"
                disabled={confirmBusy}
                onClick={() => void handleConfirm(false)}
              >
                لغو
              </button>
            </div>
          )}
        </div>
      </div>

      {preview && (
        <div className="preview-bar">
          {ALL_STATES.map((st) => (
            <button
              key={st}
              className={`chip ${payload.state === st ? "chip--active" : ""}`}
              onClick={() => applyPreviewState(st)}
            >
              {st}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

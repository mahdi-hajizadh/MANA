import { useCallback, useEffect, useRef, useState } from "react";
import {
  getAudioRuntimeStatus,
  isTauriRuntime,
  respondConfirmation,
  safeListen,
  triggerInterrupt,
} from "../tauri";
import type {
  AudioRuntimeStatus,
  ConfirmRequestPayload,
  GuiWorkflowPhase,
  GuiWorkflowProgressParams,
  InterruptEventPayload,
  InterruptReason,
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

const ACTIVE_CANCELABLE_STATES = new Set<OverlayState>([
  "thinking",
  "speaking",
  "confirm",
]);

const ACTIVE_WORKFLOW_PHASES = new Set<GuiWorkflowPhase>([
  "observing",
  "planning",
  "waiting_confirm",
  "executing",
]);

const WORKFLOW_PHASE_LABELS: Record<GuiWorkflowPhase, string> = {
  observing: "در حال مشاهده",
  planning: "در حال برنامه‌ریزی",
  waiting_confirm: "منتظر تایید",
  executing: "در حال اجرا",
  done: "انجام شد",
  cancelled: "لغو شد",
  stuck: "توقف حلقه",
  error: "خطا",
};

function toFaDigits(value: number | string): string {
  const digits = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
  return String(value).replace(/\d/g, (d) => digits[Number(d)] ?? d);
}

const DOUBLE_ESC_WINDOW_MS = 800;

interface InterruptBadgeState {
  label: string;
  tone: "barge" | "kill" | "cancel" | "override";
}

export function Overlay() {
  const [payload, setPayload] = useState<OverlayPayload>({
    state: "idle",
    title: "مانا آماده است",
    body: "بگو «هی مانا» تا شروع کنیم",
  });
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [interruptBusy, setInterruptBusy] = useState(false);
  const [interruptBadge, setInterruptBadge] =
    useState<InterruptBadgeState | null>(null);
  const [workflow, setWorkflow] = useState<GuiWorkflowProgressParams | null>(
    null,
  );
  const [audioStatus, setAudioStatus] = useState<AudioRuntimeStatus | null>(
    null,
  );
  const badgeTimerRef = useRef<number | null>(null);
  const workflowTimerRef = useRef<number | null>(null);
  const lastEscTimeRef = useRef<number>(0);
  const preview = !isTauriRuntime();

  const clearWorkflowTimer = useCallback(() => {
    if (workflowTimerRef.current !== null) {
      window.clearTimeout(workflowTimerRef.current);
      workflowTimerRef.current = null;
    }
  }, []);

  const flashInterruptBadge = useCallback(
    (reason: InterruptReason, customLabel?: string | null) => {
      if (badgeTimerRef.current !== null) {
        window.clearTimeout(badgeTimerRef.current);
      }
      if (reason === "barge_in") {
        setInterruptBadge({
          label: customLabel || "قطع مکالمه (Barge-in)",
          tone: "barge",
        });
      } else if (reason === "mouse_override") {
        setInterruptBadge({
          label: customLabel || "کنترل دستی ماوس — متوقف شد",
          tone: "override",
        });
      } else if (reason === "kill_switch" || reason === "esc_double_tap") {
        setInterruptBadge({
          label: customLabel || "توقف اضطراری (Esc×2)",
          tone: "kill",
        });
      } else {
        setInterruptBadge({
          label: customLabel || "متوقف شد",
          tone: "cancel",
        });
      }
      badgeTimerRef.current = window.setTimeout(() => {
        setInterruptBadge(null);
        badgeTimerRef.current = null;
      }, 2600);
    },
    [],
  );

  const handleInterrupt = useCallback(
    async (reason: InterruptReason) => {
      if (interruptBusy) return;
      setInterruptBusy(true);
      try {
        const res = await triggerInterrupt(reason);
        setConfirmBusy(false);
        clearWorkflowTimer();
        setWorkflow(null);
        flashInterruptBadge(reason);
        const nextState =
          res.overlay_state || (reason === "barge_in" ? "listening" : "idle");
        setPayload({
          state: nextState,
          title:
            reason === "barge_in"
              ? "گوش می‌دهم…"
              : reason === "mouse_override"
                ? "کنترل دستی ماوس — متوقف شد"
                : reason === "esc_double_tap" || reason === "kill_switch"
                  ? "توقف اضطراری انجام شد"
                  : "عملیات متوقف شد",
          body:
            reason === "barge_in"
              ? "صحبت قبلی قطع شد، در حال شنیدن دستور جدید"
              : reason === "mouse_override"
                ? "کنترل ماوس به شما بازگردانده شد."
                : "برای شروع دوباره بگویید «هی مانا»",
        });
      } catch (err) {
        setPayload({
          state: "error",
          title: "خطا در توقف عملیات",
          body: String(err),
        });
      } finally {
        setInterruptBusy(false);
      }
    },
    [clearWorkflowTimer, flashInterruptBadge, interruptBusy],
  );

  useEffect(() => {
    document.body.classList.add("overlay-mode");
    return () => {
      document.body.classList.remove("overlay-mode");
      if (badgeTimerRef.current !== null) {
        window.clearTimeout(badgeTimerRef.current);
      }
      clearWorkflowTimer();
    };
  }, [clearWorkflowTimer]);

  useEffect(() => {
    const cleanups: Array<() => void> = [];

    void getAudioRuntimeStatus()
      .then((st) => setAudioStatus(st))
      .catch(() => {});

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

    void safeListen<GuiWorkflowProgressParams>(
      "gui-workflow-progress",
      (wf) => {
        clearWorkflowTimer();
        setWorkflow(wf);
        if (!ACTIVE_WORKFLOW_PHASES.has(wf.phase)) {
          workflowTimerRef.current = window.setTimeout(() => {
            setWorkflow(null);
            workflowTimerRef.current = null;
          }, 2600);
        }
      },
    ).then((fn) => cleanups.push(fn));

    void safeListen<AudioRuntimeStatus>("audio-status", (st) => {
      setAudioStatus(st);
    }).then((fn) => cleanups.push(fn));

    void safeListen<InterruptEventPayload>("interrupt", (evt) => {
      setConfirmBusy(false);
      clearWorkflowTimer();
      setWorkflow(null);
      const reason = evt.reason ?? "user_cancel";
      flashInterruptBadge(reason, evt.message_fa);
      if (evt.overlay_state) {
        setPayload((prev) => ({
          ...prev,
          state: evt.overlay_state as OverlayState,
          title:
            reason === "mouse_override"
              ? "کنترل دستی ماوس — متوقف شد"
              : STATE_LABELS[evt.overlay_state as OverlayState],
          body: evt.message_fa ?? prev.body,
        }));
      }
    }).then((fn) => cleanups.push(fn));

    void safeListen<Partial<InterruptEventPayload>>("barge-in", (evt) => {
      setConfirmBusy(false);
      clearWorkflowTimer();
      setWorkflow(null);
      flashInterruptBadge("barge_in", evt?.message_fa);
      setPayload({
        state: "listening",
        title: STATE_LABELS.listening,
        body: evt?.message_fa || "صحبت شما شناسایی شد — گوش می‌دهم…",
      });
    }).then((fn) => cleanups.push(fn));

    void safeListen<Partial<InterruptEventPayload>>("kill-switch", (evt) => {
      setConfirmBusy(false);
      clearWorkflowTimer();
      setWorkflow(null);
      flashInterruptBadge(evt?.reason ?? "kill_switch", evt?.message_fa);
      setPayload({
        state: "idle",
        title: "توقف اضطراری انجام شد",
        body: evt?.message_fa || "تمام فعالیت‌ها متوقف شدند.",
      });
    }).then((fn) => cleanups.push(fn));

    return () => {
      cleanups.forEach((fn) => fn());
    };
  }, [clearWorkflowTimer, flashInterruptBadge]);

  useEffect(() => {
    const onKeyDown = (evt: KeyboardEvent) => {
      if (evt.key !== "Escape") return;
      const now = Date.now();
      if (now - lastEscTimeRef.current <= DOUBLE_ESC_WINDOW_MS) {
        lastEscTimeRef.current = 0;
        void handleInterrupt("esc_double_tap");
      } else {
        lastEscTimeRef.current = now;
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleInterrupt]);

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

  const canCancel = ACTIVE_CANCELABLE_STATES.has(payload.state);
  const workflowIsActive = Boolean(
    workflow && ACTIVE_WORKFLOW_PHASES.has(workflow.phase),
  );
  const workflowPercent = workflow
    ? Math.min(
        100,
        Math.max(
          0,
          Math.round((workflow.step_index / Math.max(1, workflow.max_steps)) * 100),
        ),
      )
    : 0;
  const workflowDetail =
    workflow?.action_label_fa || workflow?.message_fa || workflow?.goal || "";
  const isMicListening = Boolean(audioStatus?.listening);

  return (
    <div className="overlay-root" dir="rtl">
      {interruptBadge && (
        <div
          className={`overlay-interrupt-badge overlay-interrupt-badge--${interruptBadge.tone}`}
          role="status"
        >
          <span className="overlay-interrupt-badge__dot" aria-hidden="true" />
          <span>{interruptBadge.label}</span>
        </div>
      )}

      {workflow && (
        <div
          className={`overlay-workflow-pill overlay-workflow-pill--${workflow.phase}`}
          role="status"
          aria-live="polite"
        >
          <div className="overlay-workflow-pill__head">
            <div className="overlay-workflow-pill__meta">
              <span className="overlay-workflow-pill__step">
                گام {toFaDigits(workflow.step_index)} از{" "}
                {toFaDigits(workflow.max_steps)}
              </span>
              {workflowDetail && (
                <span className="overlay-workflow-pill__detail">
                  · {workflowDetail}
                </span>
              )}
            </div>
            <div className="overlay-workflow-pill__actions">
              <span className="overlay-workflow-pill__phase">
                {WORKFLOW_PHASE_LABELS[workflow.phase]}
              </span>
              {workflowIsActive && (
                <button
                  type="button"
                  className="overlay-workflow-stop-btn"
                  disabled={interruptBusy}
                  onClick={() => void handleInterrupt("user_cancel")}
                >
                  توقف
                </button>
              )}
            </div>
          </div>
          <div className="overlay-workflow-pill__progress" aria-hidden="true">
            <div
              className="overlay-workflow-pill__fill"
              style={{ width: `${workflowPercent}%` }}
            />
          </div>
        </div>
      )}

      <div
        className={`overlay-pill overlay-pill--${payload.state} ${interruptBadge ? "overlay-pill--interrupted" : ""}`}
      >
        <Orb state={payload.state} size={52} />

        <div className="overlay-content">
          <div className="overlay-title-row">
            <div className="overlay-title">{payload.title}</div>
            {isMicListening && (
              <span
                className={`overlay-mic-dot ${audioStatus?.barge_in_enabled ? "overlay-mic-dot--barge" : ""}`}
                title={
                  audioStatus?.barge_in_enabled
                    ? `شنود و Barge-in فعال (${audioStatus.backend})`
                    : `شنود فعال (${audioStatus?.backend ?? ""})`
                }
                aria-label="میکروفون فعال"
              />
            )}
          </div>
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

        {canCancel && (
          <button
            type="button"
            className="overlay-interrupt-btn"
            disabled={interruptBusy}
            title="توقف فوری (دوبار Esc)"
            onClick={() => void handleInterrupt("user_cancel")}
          >
            توقف (Esc×2)
          </button>
        )}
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
          <button
            className="chip"
            onClick={() => flashInterruptBadge("barge_in")}
          >
            test barge-in
          </button>
          <button
            className="chip"
            onClick={() => flashInterruptBadge("kill_switch")}
          >
            test kill
          </button>
          <button
            className="chip"
            onClick={() => flashInterruptBadge("mouse_override")}
          >
            test mouse
          </button>
          <button
            className="chip"
            onClick={() => {
              clearWorkflowTimer();
              setWorkflow((prev) =>
                prev
                  ? null
                  : {
                      workflow_id: "wf-preview",
                      goal: "باز کردن تنظیمات شبکه",
                      step_index: 2,
                      max_steps: 8,
                      phase: "executing",
                      action_label_fa: "کلیک روی دکمه ارسال",
                      completed_steps: ["مشاهده صفحه"],
                    },
              );
            }}
          >
            test workflow
          </button>
        </div>
      )}
    </div>
  );
}

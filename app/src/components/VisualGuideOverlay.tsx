import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  clearVisualAnnotations,
  isTauriRuntime,
  respondConfirmation,
  safeListen,
  triggerInterrupt,
} from "../tauri";
import type {
  GuiWorkflowPhase,
  GuiWorkflowProgressParams,
  InterruptEventPayload,
  VisualAnnotationItem,
  VisualAnnotationParams,
} from "../types";

const ACTIVE_WORKFLOW_PHASES = new Set<GuiWorkflowPhase>([
  "observing",
  "planning",
  "waiting_confirm",
  "executing",
]);

function toFaDigits(value: number | string): string {
  const digits = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
  return String(value).replace(/\d/g, (d) => digits[Number(d)] ?? d);
}

interface ViewportSize {
  width: number;
  height: number;
}

interface ScaledGeometry {
  x: number;
  y: number;
  width: number;
  height: number;
  centerX: number;
  centerY: number;
}

const EDGE_PADDING = 14;
const DEFAULT_ARROW_OFFSET = 110;
const DOUBLE_ESC_WINDOW_MS = 800;

function clamp(value: number, min: number, max: number): number {
  if (max < min) return min;
  return Math.min(Math.max(value, min), max);
}

function getViewportSize(): ViewportSize {
  if (typeof window === "undefined") {
    return { width: 1280, height: 720 };
  }
  return {
    width: Math.max(window.innerWidth || 1280, 320),
    height: Math.max(window.innerHeight || 720, 240),
  };
}

function scaleAnnotation(
  item: VisualAnnotationItem,
  viewport: ViewportSize,
  fallbackScreen?: { width?: number | null; height?: number | null },
): ScaledGeometry {
  if (item.normalized) {
    const x = clamp(item.x, 0, 1) * viewport.width;
    const y = clamp(item.y, 0, 1) * viewport.height;
    const width = item.width != null ? Math.max(0, item.width) * viewport.width : 0;
    const height = item.height != null ? Math.max(0, item.height) * viewport.height : 0;
    const isCentered =
      item.kind === "dry_run_click" || item.kind === "cursor_target";
    return {
      x: isCentered ? x - width / 2 : x,
      y: isCentered ? y - height / 2 : y,
      width,
      height,
      centerX: isCentered ? x : x + width / 2,
      centerY: isCentered ? y : y + height / 2,
    };
  }

  const sourceW =
    item.screen_width > 0
      ? item.screen_width
      : fallbackScreen?.width && fallbackScreen.width > 0
        ? fallbackScreen.width
        : viewport.width;
  const sourceH =
    item.screen_height > 0
      ? item.screen_height
      : fallbackScreen?.height && fallbackScreen.height > 0
        ? fallbackScreen.height
        : viewport.height;

  const scaleX = viewport.width / sourceW;
  const scaleY = viewport.height / sourceH;

  const rawX = item.x * scaleX;
  const rawY = item.y * scaleY;
  const width = item.width != null ? Math.max(0, item.width) * scaleX : 0;
  const height = item.height != null ? Math.max(0, item.height) * scaleY : 0;

  const isCentered =
    item.kind === "dry_run_click" || item.kind === "cursor_target";

  return {
    x: isCentered ? rawX - width / 2 : rawX,
    y: isCentered ? rawY - height / 2 : rawY,
    width,
    height,
    centerX: isCentered ? rawX : rawX + width / 2,
    centerY: isCentered ? rawY : rawY + height / 2,
  };
}

function computeClampedCardStyle(
  anchorX: number,
  anchorY: number,
  cardWidth: number,
  cardHeight: number,
  viewport: ViewportSize,
): { left: number; top: number } {
  const idealLeft = anchorX - cardWidth / 2;
  const left = clamp(
    idealLeft,
    EDGE_PADDING,
    Math.max(EDGE_PADDING, viewport.width - cardWidth - EDGE_PADDING),
  );

  const belowTop = anchorY + 26;
  const aboveTop = anchorY - cardHeight - 26;
  const fitsBelow = belowTop + cardHeight + EDGE_PADDING <= viewport.height;
  const top = clamp(
    fitsBelow ? belowTop : aboveTop,
    EDGE_PADDING,
    Math.max(EDGE_PADDING, viewport.height - cardHeight - EDGE_PADDING),
  );

  return { left, top };
}

function computeArrowOrigin(
  targetX: number,
  targetY: number,
  viewport: ViewportSize,
): { x1: number; y1: number } {
  const dx = viewport.width / 2 - targetX;
  const dy = viewport.height / 2 - targetY;
  const dist = Math.hypot(dx, dy);
  if (dist < 1) {
    return {
      x1: clamp(targetX + DEFAULT_ARROW_OFFSET, EDGE_PADDING, viewport.width - EDGE_PADDING),
      y1: clamp(targetY - DEFAULT_ARROW_OFFSET * 0.7, EDGE_PADDING, viewport.height - EDGE_PADDING),
    };
  }
  const ux = dx / dist;
  const uy = dy / dist;
  return {
    x1: clamp(targetX + ux * DEFAULT_ARROW_OFFSET, EDGE_PADDING, viewport.width - EDGE_PADDING),
    y1: clamp(targetY + uy * DEFAULT_ARROW_OFFSET, EDGE_PADDING, viewport.height - EDGE_PADDING),
  };
}

function makePreviewAnnotations(mode: string, viewport: ViewportSize): VisualAnnotationItem[] {
  const w = viewport.width;
  const h = viewport.height;
  if (mode === "guide") {
    return [
      {
        id: "prev-box",
        kind: "box",
        x: 0.14,
        y: 0.22,
        width: 0.22,
        height: 0.11,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "بخش تنظیمات صدا",
        color: "#4fc3f7",
      },
      {
        id: "prev-arrow",
        kind: "arrow",
        x: 0.72,
        y: 0.34,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "این دکمه را بزنید",
        color: "#4ade80",
      },
      {
        id: "prev-label",
        kind: "label",
        x: 0.5,
        y: 0.16,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "راهنمای تصویری مانا فعال است",
        color: "#4fc3f7",
      },
      {
        id: "prev-cursor",
        kind: "cursor_target",
        x: 0.25,
        y: 0.62,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "نقطه هدف",
        color: "#38bdf8",
      },
    ];
  }
  if (mode === "dry-high") {
    return [
      {
        id: "prev-dry-high",
        kind: "dry_run_click",
        x: 0.5,
        y: 0.48,
        width: 0.14,
        height: 0.08,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "حذف فایل",
        color: "#fbbf24",
        request_id: "preview-dry-high",
        action_summary: "کلیک روی دکمه «حذف نهایی»",
        risk_level: "high",
      },
    ];
  }
  if (mode === "dry-low") {
    return [
      {
        id: "prev-dry-low",
        kind: "dry_run_click",
        x: 0.64,
        y: 0.52,
        width: 0.12,
        height: 0.07,
        screen_width: w,
        screen_height: h,
        normalized: true,
        label: "باز کردن منو",
        color: "#4fc3f7",
        request_id: "preview-dry-low",
        action_summary: "کلیک روی دکمه «باز کردن منو»",
        risk_level: "low",
      },
    ];
  }
  return [];
}

export function VisualGuideOverlay() {
  const [items, setItems] = useState<VisualAnnotationItem[]>([]);
  const [screenFallback, setScreenFallback] = useState<{
    width?: number | null;
    height?: number | null;
  }>({});
  const [viewport, setViewport] = useState<ViewportSize>(() => getViewportSize());
  const [busyId, setBusyId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [workflow, setWorkflow] = useState<GuiWorkflowProgressParams | null>(
    null,
  );
  const timersRef = useRef<Map<string, number>>(new Map());
  const feedbackTimerRef = useRef<number | null>(null);
  const lastEscTimeRef = useRef<number>(0);
  const preview = !isTauriRuntime();

  const clearItemTimer = useCallback((id: string) => {
    const existing = timersRef.current.get(id);
    if (existing !== undefined) {
      window.clearTimeout(existing);
      timersRef.current.delete(id);
    }
  }, []);

  const clearAllTimers = useCallback(() => {
    timersRef.current.forEach((timerId) => window.clearTimeout(timerId));
    timersRef.current.clear();
  }, []);

  const flashFeedback = useCallback((msg: string) => {
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current);
    }
    setFeedback(msg);
    feedbackTimerRef.current = window.setTimeout(() => {
      setFeedback(null);
      feedbackTimerRef.current = null;
    }, 2200);
  }, []);

  const scheduleExpiry = useCallback(
    (incoming: VisualAnnotationItem[]) => {
      incoming.forEach((item) => {
        clearItemTimer(item.id);
        if (item.duration_ms && item.duration_ms > 0) {
          const id = item.id;
          const timerId = window.setTimeout(() => {
            timersRef.current.delete(id);
            setItems((prev) => prev.filter((it) => it.id !== id));
          }, item.duration_ms);
          timersRef.current.set(id, timerId);
        }
      });
    },
    [clearItemTimer],
  );

  const applyPayload = useCallback(
    (payload: VisualAnnotationParams) => {
      if (payload.screen_width || payload.screen_height) {
        setScreenFallback({
          width: payload.screen_width ?? null,
          height: payload.screen_height ?? null,
        });
      }

      if (payload.op === "clear") {
        if (payload.clear_ids && payload.clear_ids.length > 0) {
          const removeSet = new Set(payload.clear_ids);
          payload.clear_ids.forEach(clearItemTimer);
          setItems((prev) => prev.filter((it) => !removeSet.has(it.id)));
        } else {
          clearAllTimers();
          setItems([]);
        }
        return;
      }

      const incoming = Array.isArray(payload.annotations)
        ? payload.annotations
        : [];

      if (payload.op === "show") {
        clearAllTimers();
        setItems(incoming);
        scheduleExpiry(incoming);
        return;
      }

      // op === "append"
      setItems((prev) => {
        const byId = new Map(prev.map((it) => [it.id, it]));
        incoming.forEach((it) => byId.set(it.id, it));
        return Array.from(byId.values());
      });
      scheduleExpiry(incoming);
    },
    [clearAllTimers, clearItemTimer, scheduleExpiry],
  );

  useEffect(() => {
    document.body.classList.add("overlay-mode");
    const onResize = () => setViewport(getViewportSize());
    window.addEventListener("resize", onResize);
    return () => {
      document.body.classList.remove("overlay-mode");
      window.removeEventListener("resize", onResize);
      clearAllTimers();
      if (feedbackTimerRef.current !== null) {
        window.clearTimeout(feedbackTimerRef.current);
      }
    };
  }, [clearAllTimers]);

  useEffect(() => {
    const cleanups: Array<() => void> = [];

    void safeListen<VisualAnnotationParams>("visual-annotation", (payload) => {
      applyPayload(payload);
    }).then((fn) => cleanups.push(fn));

    void safeListen<GuiWorkflowProgressParams>(
      "gui-workflow-progress",
      (wf) => {
        if (ACTIVE_WORKFLOW_PHASES.has(wf.phase)) {
          setWorkflow(wf);
        } else {
          setWorkflow(null);
        }
      },
    ).then((fn) => cleanups.push(fn));

    void safeListen<InterruptEventPayload>("interrupt", (evt) => {
      setWorkflow(null);
      if (evt.cleared_annotations !== false) {
        clearAllTimers();
        setItems([]);
      }
      if (evt.reason === "mouse_override") {
        flashFeedback(evt.message_fa || "کنترل دستی ماوس — متوقف شد");
      }
    }).then((fn) => cleanups.push(fn));

    void safeListen<Partial<InterruptEventPayload>>("kill-switch", () => {
      setWorkflow(null);
      clearAllTimers();
      setItems([]);
    }).then((fn) => cleanups.push(fn));

    return () => {
      cleanups.forEach((fn) => fn());
    };
  }, [applyPayload, clearAllTimers, flashFeedback]);

  useEffect(() => {
    const onKeyDown = (evt: KeyboardEvent) => {
      if (evt.key !== "Escape") return;
      const now = Date.now();
      if (now - lastEscTimeRef.current <= DOUBLE_ESC_WINDOW_MS) {
        lastEscTimeRef.current = 0;
        setWorkflow(null);
        clearAllTimers();
        setItems([]);
        void triggerInterrupt("esc_double_tap");
        flashFeedback("توقف اضطراری انجام شد");
      } else {
        lastEscTimeRef.current = now;
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [clearAllTimers, flashFeedback]);

  async function handleDryRunDecision(
    item: VisualAnnotationItem,
    approved: boolean,
  ) {
    const confirmId = item.request_id || item.id;
    setBusyId(item.id);
    try {
      await respondConfirmation(confirmId, approved);
      clearItemTimer(item.id);
      setItems((prev) => prev.filter((it) => it.id !== item.id));
      flashFeedback(approved ? "کلیک تایید شد" : "کلیک لغو شد");
    } catch (err) {
      flashFeedback(`خطا در ارسال پاسخ: ${String(err)}`);
    } finally {
      setBusyId(null);
    }
  }

  async function handleClearAll() {
    clearAllTimers();
    setItems([]);
    setWorkflow(null);
    await clearVisualAnnotations();
  }

  async function handleAbortWorkflow() {
    setWorkflow(null);
    clearAllTimers();
    setItems([]);
    try {
      await triggerInterrupt("user_cancel");
      flashFeedback("گردش‌کار متوقف شد");
    } catch (err) {
      flashFeedback(`خطا در توقف: ${String(err)}`);
    }
  }

  const workflowPercent = workflow
    ? Math.min(
        100,
        Math.max(
          0,
          Math.round((workflow.step_index / Math.max(1, workflow.max_steps)) * 100),
        ),
      )
    : 0;
  const workflowText =
    workflow?.action_label_fa || workflow?.message_fa || workflow?.goal || "";

  const scaledItems = useMemo(
    () =>
      items.map((item) => ({
        item,
        geom: scaleAnnotation(item, viewport, screenFallback),
      })),
    [items, screenFallback, viewport],
  );

  return (
    <div className="visual-guide-root" dir="rtl">
      <svg
        className="visual-guide-svg"
        width={viewport.width}
        height={viewport.height}
        viewBox={`0 0 ${viewport.width} ${viewport.height}`}
        aria-hidden="true"
      >
        <defs>
          <filter id="vg-glow" x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          <marker
            id="vg-arrowhead"
            markerWidth="10"
            markerHeight="10"
            refX="7"
            refY="5"
            orient="auto"
          >
            <path d="M0,1 L9,5 L0,9 z" fill="context-stroke" />
          </marker>
        </defs>

        {scaledItems.map(({ item, geom }) => {
          const isHighRisk = item.risk_level === "high";
          const accent =
            item.color ||
            (item.kind === "dry_run_click"
              ? isHighRisk
                ? "#fbbf24"
                : "#4fc3f7"
              : "#4fc3f7");

          if (item.kind === "box") {
            const w = Math.max(geom.width, 32);
            const h = Math.max(geom.height, 28);
            return (
              <g key={item.id} className="vg-box" filter="url(#vg-glow)">
                <rect
                  x={geom.x}
                  y={geom.y}
                  width={w}
                  height={h}
                  rx={12}
                  fill={`${accent}1c`}
                  stroke={accent}
                  strokeWidth={2.5}
                />
                <rect
                  x={geom.x - 4}
                  y={geom.y - 4}
                  width={w + 8}
                  height={h + 8}
                  rx={15}
                  fill="none"
                  stroke={accent}
                  strokeOpacity={0.45}
                  strokeWidth={1.5}
                  strokeDasharray="8 6"
                  className="vg-dash-flow"
                />
              </g>
            );
          }

          if (item.kind === "arrow") {
            const origin = computeArrowOrigin(geom.centerX, geom.centerY, viewport);
            return (
              <g key={item.id} className="vg-arrow" filter="url(#vg-glow)">
                <line
                  x1={origin.x1}
                  y1={origin.y1}
                  x2={geom.centerX}
                  y2={geom.centerY}
                  stroke={accent}
                  strokeWidth={3.5}
                  strokeLinecap="round"
                  strokeDasharray="10 6"
                  markerEnd="url(#vg-arrowhead)"
                  className="vg-dash-flow"
                />
                <circle
                  cx={geom.centerX}
                  cy={geom.centerY}
                  r={7}
                  fill={accent}
                  fillOpacity={0.9}
                />
              </g>
            );
          }

          if (item.kind === "cursor_target" || item.kind === "dry_run_click") {
            const isDry = item.kind === "dry_run_click";
            const boxW = Math.max(geom.width, isDry ? 76 : 0);
            const boxH = Math.max(geom.height, isDry ? 40 : 0);
            const ringColor =
              isDry && isHighRisk ? "#fb7185" : accent;

            return (
              <g key={item.id} className="vg-cursor">
                {isDry && boxW > 0 && boxH > 0 && (
                  <rect
                    x={geom.centerX - boxW / 2}
                    y={geom.centerY - boxH / 2}
                    width={boxW}
                    height={boxH}
                    rx={12}
                    fill={`${ringColor}22`}
                    stroke={ringColor}
                    strokeWidth={2.5}
                    filter="url(#vg-glow)"
                  />
                )}
                <circle
                  cx={geom.centerX}
                  cy={geom.centerY}
                  r={isDry ? 22 : 18}
                  fill="none"
                  stroke={ringColor}
                  strokeWidth={2.5}
                  className="vg-pulse-ring"
                  style={{ transformOrigin: `${geom.centerX}px ${geom.centerY}px` }}
                />
                <circle
                  cx={geom.centerX}
                  cy={geom.centerY}
                  r={10}
                  fill={`${ringColor}33`}
                  stroke={ringColor}
                  strokeWidth={2}
                />
                <circle cx={geom.centerX} cy={geom.centerY} r={3.5} fill={ringColor} />
                <line
                  x1={geom.centerX - 24}
                  y1={geom.centerY}
                  x2={geom.centerX - 11}
                  y2={geom.centerY}
                  stroke={ringColor}
                  strokeWidth={2}
                  strokeLinecap="round"
                />
                <line
                  x1={geom.centerX + 11}
                  y1={geom.centerY}
                  x2={geom.centerX + 24}
                  y2={geom.centerY}
                  stroke={ringColor}
                  strokeWidth={2}
                  strokeLinecap="round"
                />
                <line
                  x1={geom.centerX}
                  y1={geom.centerY - 24}
                  x2={geom.centerX}
                  y2={geom.centerY - 11}
                  stroke={ringColor}
                  strokeWidth={2}
                  strokeLinecap="round"
                />
                <line
                  x1={geom.centerX}
                  y1={geom.centerY + 11}
                  x2={geom.centerX}
                  y2={geom.centerY + 24}
                  stroke={ringColor}
                  strokeWidth={2}
                  strokeLinecap="round"
                />
              </g>
            );
          }

          return null;
        })}
      </svg>

      {/* HTML RTL floating labels & interactive dry-run cards */}
      {scaledItems.map(({ item, geom }) => {
        if (item.kind === "dry_run_click") {
          const isHighRisk = item.risk_level === "high";
          const pos = computeClampedCardStyle(
            geom.centerX,
            geom.centerY,
            304,
            138,
            viewport,
          );
          const isBusy = busyId === item.id;

          return (
            <div
              key={`card-${item.id}`}
              className={`vg-dry-run-card ${isHighRisk ? "is-high-risk" : "is-low-risk"}`}
              style={{ left: pos.left, top: pos.top }}
              role="dialog"
              aria-label="پیش‌نمایش کلیک مانا"
            >
              <div className="vg-dry-run-card__head">
                <span className="vg-dry-run-card__title">پیش‌نمایش امن کلیک</span>
                <span
                  className={`badge ${isHighRisk ? "badge--error" : "badge--downloading"}`}
                >
                  {isHighRisk ? "پرخطر" : "عادی"}
                </span>
              </div>
              <div className="vg-dry-run-card__summary">
                {item.action_summary || item.label || "اجرای کلیک روی نقطه مشخص‌شده"}
              </div>
              <div className="vg-dry-run-card__actions">
                <button
                  type="button"
                  className={`btn btn--sm ${isHighRisk ? "btn--danger" : "btn--primary"}`}
                  disabled={isBusy}
                  onClick={() => void handleDryRunDecision(item, true)}
                >
                  تایید کلیک
                </button>
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  disabled={isBusy}
                  onClick={() => void handleDryRunDecision(item, false)}
                >
                  لغو
                </button>
              </div>
            </div>
          );
        }

        if (!item.label) return null;

        const labelAnchorY =
          item.kind === "box" ? geom.y - 12 : geom.centerY;
        const pos = computeClampedCardStyle(
          geom.centerX,
          labelAnchorY,
          220,
          40,
          viewport,
        );

        return (
          <div
            key={`lbl-${item.id}`}
            className="vg-label-pill"
            style={{
              left: pos.left,
              top: item.kind === "label" ? clamp(geom.centerY - 18, EDGE_PADDING, Math.max(EDGE_PADDING, viewport.height - 48)) : pos.top,
              borderColor: item.color ? `${item.color}99` : undefined,
            }}
          >
            {item.label}
          </div>
        );
      })}

      {workflow && (
        <div className="vg-workflow-pill" role="status" aria-live="polite">
          <div className="vg-workflow-pill__row">
            <span className="vg-workflow-pill__dot" aria-hidden="true" />
            <span className="vg-workflow-pill__text">
              گام {toFaDigits(workflow.step_index)} از{" "}
              {toFaDigits(workflow.max_steps)}
              {workflowText ? `: ${workflowText}` : ""}
            </span>
            <button
              type="button"
              className="vg-workflow-pill__stop"
              onClick={() => void handleAbortWorkflow()}
            >
              توقف فوری
            </button>
          </div>
          <div className="vg-workflow-pill__bar" aria-hidden="true">
            <div
              className="vg-workflow-pill__fill"
              style={{ width: `${workflowPercent}%` }}
            />
          </div>
        </div>
      )}

      {feedback && (
        <div
          className={`vg-feedback-toast ${workflow ? "vg-feedback-toast--below-workflow" : ""}`}
          role="status"
        >
          {feedback}
        </div>
      )}

      {preview && (
        <div className="vg-preview-bar">
          <span className="muted small">پیش‌نمایش Visual Guide:</span>
          <button
            type="button"
            className="chip"
            onClick={() =>
              applyPayload({
                op: "show",
                annotations: makePreviewAnnotations("guide", viewport),
              })
            }
          >
            راهنمای تصویری
          </button>
          <button
            type="button"
            className="chip"
            onClick={() =>
              applyPayload({
                op: "show",
                annotations: makePreviewAnnotations("dry-low", viewport),
              })
            }
          >
            Dry-Run عادی
          </button>
          <button
            type="button"
            className="chip"
            onClick={() =>
              applyPayload({
                op: "show",
                annotations: makePreviewAnnotations("dry-high", viewport),
              })
            }
          >
            Dry-Run پرخطر
          </button>
          <button
            type="button"
            className="chip"
            onClick={() =>
              setWorkflow((prev) =>
                prev
                  ? null
                  : {
                      workflow_id: "wf-vg-preview",
                      goal: "تغییر تنظیمات شبکه",
                      step_index: 2,
                      max_steps: 8,
                      phase: "executing",
                      action_label_fa: "کلیک روی دکمه Wi-Fi",
                      completed_steps: ["باز کردن تنظیمات"],
                    },
              )
            }
          >
            نوار گام‌ها
          </button>
          <button
            type="button"
            className="chip"
            onClick={() => void handleClearAll()}
          >
            پاک کردن
          </button>
        </div>
      )}
    </div>
  );
}

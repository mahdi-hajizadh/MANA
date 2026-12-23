import { useCallback, useEffect, useState } from "react";
import {
  downloadModel,
  isTauriRuntime,
  listModels,
  pauseDownload,
  safeListen,
} from "../tauri";
import type {
  DownloadProgressEvent,
  ModelCategory,
  ModelInfo,
  ModelStatus,
} from "../types";

const STATUS_LABELS: Record<ModelStatus, string> = {
  not_downloaded: "دانلود نشده",
  downloading: "در حال دانلود",
  paused: "متوقف شده",
  downloaded: "دانلود شده",
  error: "خطا",
};

const CATEGORY_LABELS: Record<ModelCategory, string> = {
  stt: "تبدیل گفتار به متن",
  tts: "تولید صدا (آفلاین)",
  wake: "کلمه بیداری",
};

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 MB";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb.toFixed(1)} MB`;
}

function formatSpeed(bps: number): string {
  if (!Number.isFinite(bps) || bps <= 0) return "";
  return `${(bps / (1024 * 1024)).toFixed(2)} MB/s`;
}

interface ModelManagerProps {
  compact?: boolean;
  onModelsUpdated?: (models: ModelInfo[]) => void;
}

export function ModelManager({ compact = false, onModelsUpdated }: ModelManagerProps) {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadModels = useCallback(async () => {
    try {
      const items = await listModels();
      setModels(items);
      onModelsUpdated?.(items);
      setError(null);
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  }, [onModelsUpdated]);

  useEffect(() => {
    void loadModels();
  }, [loadModels]);

  useEffect(() => {
    let cleanup: (() => void) | undefined;
    void safeListen<DownloadProgressEvent>("model-download-progress", (evt) => {
      setModels((prev) => {
        const next = prev.map((m) =>
          m.id === evt.model_id
            ? {
                ...m,
                downloaded_bytes: evt.downloaded_bytes,
                size_bytes: evt.total_bytes > 0 ? evt.total_bytes : m.size_bytes,
                speed_bps: evt.speed_bps,
                status: evt.status,
                error: evt.error,
              }
            : m,
        );
        onModelsUpdated?.(next);
        return next;
      });
    }).then((fn) => {
      cleanup = fn;
    });
    return () => cleanup?.();
  }, [onModelsUpdated]);

  async function handleDownload(model: ModelInfo) {
    if (!isTauriRuntime()) {
      // Friendly preview simulation in standalone browser
      setModels((prev) =>
        prev.map((m) =>
          m.id === model.id
            ? {
                ...m,
                status: "downloading",
                downloaded_bytes: Math.max(m.downloaded_bytes, Math.round(m.size_bytes * 0.42)),
                speed_bps: 4_800_000,
                error: null,
              }
            : m,
        ),
      );
      return;
    }

    setModels((prev) =>
      prev.map((m) => (m.id === model.id ? { ...m, status: "downloading", error: null } : m)),
    );
    try {
      await downloadModel(model.id);
    } catch (err) {
      setModels((prev) =>
        prev.map((m) =>
          m.id === model.id ? { ...m, status: "error", error: String(err), speed_bps: 0 } : m,
        ),
      );
    }
  }

  async function handlePause(model: ModelInfo) {
    if (!isTauriRuntime()) {
      setModels((prev) =>
        prev.map((m) => (m.id === model.id ? { ...m, status: "paused", speed_bps: 0 } : m)),
      );
      return;
    }
    try {
      await pauseDownload(model.id);
    } catch (err) {
      setError(String(err));
    }
  }

  if (loading) {
    return <div className="muted">در حال بارگذاری فهرست مدل‌ها…</div>;
  }

  return (
    <div className={`model-list ${compact ? "model-list--compact" : ""}`}>
      {error && <div className="alert alert--error">{error}</div>}
      {models.map((model) => {
        const pct =
          model.size_bytes > 0
            ? Math.min(100, Math.round((model.downloaded_bytes / model.size_bytes) * 100))
            : model.status === "downloaded"
              ? 100
              : 0;
        const speedText =
          model.status === "downloading" ? formatSpeed(model.speed_bps) : "";

        return (
          <div key={model.id} className="model-card">
            <div className="model-card__header">
              <div>
                <div className="model-card__title">
                  <span>{model.name}</span>
                  <span className="model-card__cat">{CATEGORY_LABELS[model.category]}</span>
                </div>
                <div className="model-card__desc">{model.description}</div>
              </div>
              <span className={`badge badge--${model.status}`}>
                {STATUS_LABELS[model.status]}
              </span>
            </div>

            <div className="progress-track" aria-label={`پیشرفت ${model.name}`}>
              <div
                className={`progress-fill progress-fill--${model.status}`}
                style={{ width: `${pct}%` }}
              />
            </div>

            <div className="model-card__footer">
              <div className="model-card__meta">
                <span>
                  {formatBytes(model.downloaded_bytes)} / {formatBytes(model.size_bytes)}
                </span>
                <span>({pct}%)</span>
                {speedText && <span className="accent">{speedText}</span>}
              </div>

              <div className="model-card__actions">
                {model.status === "downloading" && (
                  <button
                    className="btn btn--ghost btn--sm"
                    onClick={() => void handlePause(model)}
                  >
                    توقف
                  </button>
                )}
                {model.status === "paused" && (
                  <button
                    className="btn btn--primary btn--sm"
                    onClick={() => void handleDownload(model)}
                  >
                    ادامه
                  </button>
                )}
                {(model.status === "not_downloaded" || model.status === "error") && (
                  <button
                    className="btn btn--primary btn--sm"
                    onClick={() => void handleDownload(model)}
                  >
                    {model.status === "error" ? "تلاش مجدد" : "دانلود"}
                  </button>
                )}
                {model.status === "downloaded" && (
                  <span className="ok-label">آماده استفاده</span>
                )}
              </div>
            </div>

            {model.error && <div className="model-card__error">{model.error}</div>}
          </div>
        );
      })}
    </div>
  );
}

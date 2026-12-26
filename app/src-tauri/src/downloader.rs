use futures_util::StreamExt;
use reqwest::header::{CONTENT_RANGE, RANGE};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::fs::{self, OpenOptions};
use tokio::io::AsyncWriteExt;
use tokio::sync::{watch, Mutex};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ModelCategory {
    Stt,
    Tts,
    Wake,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ModelStatus {
    NotDownloaded,
    Downloading,
    Paused,
    Downloaded,
    Error,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModelSpec {
    pub id: String,
    pub name: String,
    pub description: String,
    pub category: ModelCategory,
    pub filename: String,
    pub url: String,
    pub sha256: Option<String>,
    pub size_bytes: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModelInfo {
    pub id: String,
    pub name: String,
    pub description: String,
    pub category: ModelCategory,
    pub filename: String,
    pub url: String,
    pub sha256: Option<String>,
    pub size_bytes: u64,
    pub downloaded_bytes: u64,
    pub speed_bps: u64,
    pub status: ModelStatus,
    pub error: Option<String>,
    pub local_path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DownloadProgressEvent {
    pub model_id: String,
    pub downloaded_bytes: u64,
    pub total_bytes: u64,
    pub speed_bps: u64,
    pub status: ModelStatus,
    pub error: Option<String>,
}

/// Default curated model catalog (faster-whisper CTranslate2, Piper Persian Voice, Hey Mana ONNX).
pub fn default_catalog() -> Vec<ModelSpec> {
    vec![
        ModelSpec {
            id: "whisper-small".to_string(),
            name: "faster-whisper Small".to_string(),
            description: "تشخیص گفتار فارسی (CTranslate2) با تعادل عالی بین سرعت و دقت"
                .to_string(),
            category: ModelCategory::Stt,
            filename: "faster-whisper-small-model.bin".to_string(),
            url: "https://huggingface.co/Systran/faster-whisper-small/resolve/main/model.bin"
                .to_string(),
            sha256: None,
            size_bytes: 484_000_000,
        },
        ModelSpec {
            id: "whisper-medium".to_string(),
            name: "faster-whisper Medium".to_string(),
            description: "دقت بالاتر فارسی برای کارت گرافیک میان‌رده یا CPU قوی".to_string(),
            category: ModelCategory::Stt,
            filename: "faster-whisper-medium-model.bin".to_string(),
            url: "https://huggingface.co/Systran/faster-whisper-medium/resolve/main/model.bin"
                .to_string(),
            sha256: None,
            size_bytes: 1_530_000_000,
        },
        ModelSpec {
            id: "whisper-large-v3".to_string(),
            name: "faster-whisper Large v3".to_string(),
            description: "بالاترین دقت تشخیص گفتار فارسی برای GPU با حافظه ۶ گیگابایت یا بیشتر"
                .to_string(),
            category: ModelCategory::Stt,
            filename: "faster-whisper-large-v3-model.bin".to_string(),
            url: "https://huggingface.co/Systran/faster-whisper-large-v3/resolve/main/model.bin"
                .to_string(),
            sha256: None,
            size_bytes: 3_090_000_000,
        },
        ModelSpec {
            id: "piper-fa-amir".to_string(),
            name: "Piper Persian Voice (Amir)".to_string(),
            description: "صدای آفلاین فارسی با کیفیت بالا و لایسنس تجاری امن".to_string(),
            category: ModelCategory::Tts,
            filename: "fa_IR-amir-medium.onnx".to_string(),
            url: "https://huggingface.co/rhasspy/piper-voices/resolve/main/fa/fa_IR/amir/medium/fa_IR-amir-medium.onnx"
                .to_string(),
            sha256: None,
            size_bytes: 63_200_000,
        },
        ModelSpec {
            id: "hey-mana-onnx".to_string(),
            name: "Wake Word ONNX (openWakeWord)".to_string(),
            description: "تشخیص سبک و کم‌مصرف کلمه بیداری در پس‌زمینه (openWakeWord ONNX)".to_string(),
            category: ModelCategory::Wake,
            filename: "hey_mana.onnx".to_string(),
            url: "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/hey_jarvis_v0.1.onnx"
                .to_string(),
            sha256: None,
            size_bytes: 1_330_000,
        },
    ]
}

struct ActiveDownload {
    cancel_tx: watch::Sender<bool>,
}

#[derive(Clone)]
pub struct ModelDownloader {
    models_dir: PathBuf,
    catalog: Vec<ModelSpec>,
    client: reqwest::Client,
    active: Arc<Mutex<HashMap<String, ActiveDownload>>>,
    errors: Arc<Mutex<HashMap<String, String>>>,
}

impl ModelDownloader {
    pub fn new(models_dir: PathBuf, catalog: Vec<ModelSpec>) -> Self {
        let client = reqwest::Client::builder()
            .user_agent("ManaDesktop/1.0")
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            models_dir,
            catalog,
            client,
            active: Arc::new(Mutex::new(HashMap::new())),
            errors: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    pub fn models_dir(&self) -> &Path {
        &self.models_dir
    }

    pub async fn list_models(&self) -> Vec<ModelInfo> {
        let active = self.active.lock().await;
        let errors = self.errors.lock().await;

        let mut out = Vec::with_capacity(self.catalog.len());
        for spec in &self.catalog {
            let final_path = self.models_dir.join(&spec.filename);
            let part_path = part_path_for(&final_path);

            let (status, downloaded_bytes) = if active.contains_key(&spec.id) {
                let bytes = std::fs::metadata(&part_path).map(|m| m.len()).unwrap_or(0);
                (ModelStatus::Downloading, bytes)
            } else if let Ok(meta) = std::fs::metadata(&final_path) {
                (ModelStatus::Downloaded, meta.len())
            } else if let Some(err) = errors.get(&spec.id) {
                let _ = err;
                let bytes = std::fs::metadata(&part_path).map(|m| m.len()).unwrap_or(0);
                (ModelStatus::Error, bytes)
            } else if let Ok(meta) = std::fs::metadata(&part_path) {
                if meta.len() > 0 {
                    (ModelStatus::Paused, meta.len())
                } else {
                    (ModelStatus::NotDownloaded, 0)
                }
            } else {
                (ModelStatus::NotDownloaded, 0)
            };

            let error = errors.get(&spec.id).cloned();
            let size_bytes = if status == ModelStatus::Downloaded && downloaded_bytes > 0 {
                downloaded_bytes
            } else {
                spec.size_bytes
            };

            out.push(ModelInfo {
                id: spec.id.clone(),
                name: spec.name.clone(),
                description: spec.description.clone(),
                category: spec.category.clone(),
                filename: spec.filename.clone(),
                url: spec.url.clone(),
                sha256: spec.sha256.clone(),
                size_bytes,
                downloaded_bytes,
                speed_bps: 0,
                status,
                error,
                local_path: final_path.to_string_lossy().into_owned(),
            });
        }
        out
    }

    pub async fn pause(&self, model_id: &str) -> Result<(), String> {
        let active = self.active.lock().await;
        if let Some(dl) = active.get(model_id) {
            let _ = dl.cancel_tx.send(true);
            Ok(())
        } else {
            Ok(())
        }
    }

    /// Downloads (or resumes from `.part`) a catalog model by ID, invoking
    /// `on_progress` with real byte counts and throughput.
    pub async fn download<F>(&self, model_id: &str, mut on_progress: F) -> Result<PathBuf, String>
    where
        F: FnMut(DownloadProgressEvent) + Send + 'static,
    {
        let spec = self
            .catalog
            .iter()
            .find(|m| m.id == model_id)
            .cloned()
            .ok_or_else(|| format!("مدل ناشناخته: {model_id}"))?;

        let (cancel_tx, mut cancel_rx) = watch::channel(false);
        {
            let mut active = self.active.lock().await;
            if active.contains_key(model_id) {
                return Err(format!("دانلود مدل {model_id} هم‌اکنون در حال اجرا است."));
            }
            active.insert(model_id.to_string(), ActiveDownload { cancel_tx });
        }
        self.errors.lock().await.remove(model_id);

        let result = self
            .run_download(&spec, &mut cancel_rx, &mut on_progress)
            .await;

        self.active.lock().await.remove(model_id);

        if let Err(ref err) = result {
            self.errors
                .lock()
                .await
                .insert(model_id.to_string(), err.clone());
            on_progress(DownloadProgressEvent {
                model_id: spec.id.clone(),
                downloaded_bytes: std::fs::metadata(part_path_for(
                    &self.models_dir.join(&spec.filename),
                ))
                .map(|m| m.len())
                .unwrap_or(0),
                total_bytes: spec.size_bytes,
                speed_bps: 0,
                status: ModelStatus::Error,
                error: Some(err.clone()),
            });
        }

        result
    }

    async fn run_download<F>(
        &self,
        spec: &ModelSpec,
        cancel_rx: &mut watch::Receiver<bool>,
        on_progress: &mut F,
    ) -> Result<PathBuf, String>
    where
        F: FnMut(DownloadProgressEvent) + Send,
    {
        fs::create_dir_all(&self.models_dir)
            .await
            .map_err(|e| format!("ایجاد پوشه مدل‌ها ناموفق بود: {e}"))?;

        let final_path = self.models_dir.join(&spec.filename);
        let part_path = part_path_for(&final_path);

        let mut existing_bytes = fs::metadata(&part_path)
            .await
            .map(|m| m.len())
            .unwrap_or(0);

        let mut req = self.client.get(&spec.url);
        if existing_bytes > 0 {
            req = req.header(RANGE, format!("bytes={existing_bytes}-"));
        }

        let resp = req
            .send()
            .await
            .map_err(|e| format!("خطا در اتصال به سرور دانلود: {e}"))?;

        let status_code = resp.status();
        if status_code == reqwest::StatusCode::RANGE_NOT_SATISFIABLE && existing_bytes > 0 {
            // File already fully downloaded into `.part`.
            if let Some(expected) = spec.sha256.as_deref() {
                verify_sha256(&part_path, expected).await?;
            }
            fs::rename(&part_path, &final_path)
                .await
                .map_err(|e| format!("خطا در نهایی‌سازی فایل مدل: {e}"))?;
            on_progress(DownloadProgressEvent {
                model_id: spec.id.clone(),
                downloaded_bytes: existing_bytes,
                total_bytes: existing_bytes,
                speed_bps: 0,
                status: ModelStatus::Downloaded,
                error: None,
            });
            return Ok(final_path);
        }

        if !status_code.is_success() {
            return Err(format!("سرور کد وضعیت نامعتبر برگرداند: {status_code}"));
        }

        let resuming = status_code == reqwest::StatusCode::PARTIAL_CONTENT;
        if existing_bytes > 0 && !resuming {
            // Server ignored Range header; restart cleanly.
            existing_bytes = 0;
        }

        let total_bytes = if resuming {
            parse_content_range_total(resp.headers().get(CONTENT_RANGE).and_then(|v| v.to_str().ok()))
                .or_else(|| resp.content_length().map(|rem| existing_bytes + rem))
                .unwrap_or(spec.size_bytes)
        } else {
            resp.content_length().unwrap_or(spec.size_bytes)
        };

        let mut file = if resuming {
            OpenOptions::new()
                .create(true)
                .append(true)
                .open(&part_path)
                .await
        } else {
            OpenOptions::new()
                .create(true)
                .write(true)
                .truncate(true)
                .open(&part_path)
                .await
        }
        .map_err(|e| format!("خطا در باز کردن فایل موقت دانلود: {e}"))?;

        let mut downloaded = existing_bytes;
        let started = Instant::now();
        let mut last_emit = Instant::now();
        let mut bytes_since_start: u64 = 0;

        on_progress(DownloadProgressEvent {
            model_id: spec.id.clone(),
            downloaded_bytes: downloaded,
            total_bytes,
            speed_bps: 0,
            status: ModelStatus::Downloading,
            error: None,
        });

        let mut stream = resp.bytes_stream();
        loop {
            tokio::select! {
                _ = cancel_rx.changed() => {
                    if *cancel_rx.borrow() {
                        let _ = file.flush().await;
                        on_progress(DownloadProgressEvent {
                            model_id: spec.id.clone(),
                            downloaded_bytes: downloaded,
                            total_bytes,
                            speed_bps: 0,
                            status: ModelStatus::Paused,
                            error: None,
                        });
                        return Ok(part_path);
                    }
                }
                maybe_chunk = stream.next() => {
                    match maybe_chunk {
                        Some(Ok(chunk)) => {
                            file.write_all(&chunk)
                                .await
                                .map_err(|e| format!("خطا در نوشتن فایل دانلود: {e}"))?;
                            downloaded += chunk.len() as u64;
                            bytes_since_start += chunk.len() as u64;

                            if last_emit.elapsed() >= Duration::from_millis(150) {
                                let elapsed = started.elapsed().as_secs_f64().max(0.001);
                                let speed_bps = (bytes_since_start as f64 / elapsed) as u64;
                                on_progress(DownloadProgressEvent {
                                    model_id: spec.id.clone(),
                                    downloaded_bytes: downloaded,
                                    total_bytes,
                                    speed_bps,
                                    status: ModelStatus::Downloading,
                                    error: None,
                                });
                                last_emit = Instant::now();
                            }
                        }
                        Some(Err(e)) => {
                            let _ = file.flush().await;
                            return Err(format!("خطا در دریافت داده دانلود: {e}"));
                        }
                        None => break,
                    }
                }
            }
        }

        file.flush()
            .await
            .map_err(|e| format!("خطا در ذخیره نهایی فایل دانلود: {e}"))?;
        drop(file);

        if let Some(expected) = spec.sha256.as_deref() {
            verify_sha256(&part_path, expected).await?;
        }

        fs::rename(&part_path, &final_path)
            .await
            .map_err(|e| format!("خطا در انتقال فایل نهایی مدل: {e}"))?;

        on_progress(DownloadProgressEvent {
            model_id: spec.id.clone(),
            downloaded_bytes: downloaded,
            total_bytes: downloaded.max(total_bytes),
            speed_bps: 0,
            status: ModelStatus::Downloaded,
            error: None,
        });

        Ok(final_path)
    }
}

pub fn part_path_for(final_path: &Path) -> PathBuf {
    let mut name = final_path.file_name().unwrap_or_default().to_os_string();
    name.push(".part");
    final_path.with_file_name(name)
}

fn parse_content_range_total(header: Option<&str>) -> Option<u64> {
    let raw = header?;
    let (_, total_str) = raw.split_once('/')?;
    total_str.trim().parse::<u64>().ok()
}

pub async fn verify_sha256(path: &Path, expected_hex: &str) -> Result<(), String> {
    let bytes = fs::read(path)
        .await
        .map_err(|e| format!("خطا در خواندن فایل برای بررسی SHA-256: {e}"))?;
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    let actual_hex = format!("{:x}", hasher.finalize());
    if actual_hex.eq_ignore_ascii_case(expected_hex.trim()) {
        Ok(())
    } else {
        Err(format!(
            "عدم تطابق SHA-256 (مورد انتظار: {}, واقعی: {})",
            expected_hex.trim(),
            actual_hex
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;

    fn sha256_hex(data: &[u8]) -> String {
        let mut h = Sha256::new();
        h.update(data);
        format!("{:x}", h.finalize())
    }

    async fn spawn_range_server(payload: Vec<u8>) -> String {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move {
            loop {
                let Ok((mut sock, _)) = listener.accept().await else {
                    break;
                };
                let data = payload.clone();
                tokio::spawn(async move {
                    let mut buf = vec![0u8; 4096];
                    let n = sock.read(&mut buf).await.unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    let req = String::from_utf8_lossy(&buf[..n]);
                    let range_start = req
                        .lines()
                        .find_map(|l| {
                            let lower = l.to_ascii_lowercase();
                            lower
                                .strip_prefix("range: bytes=")
                                .and_then(|rest| rest.trim().strip_suffix('-'))
                                .and_then(|num| num.parse::<usize>().ok())
                        });

                    if let Some(start) = range_start {
                        if start >= data.len() {
                            let resp = format!(
                                "HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */{}\r\nContent-Length: 0\r\n\r\n",
                                data.len()
                            );
                            let _ = sock.write_all(resp.as_bytes()).await;
                            return;
                        }
                        let slice = &data[start..];
                        let header = format!(
                            "HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {}-{}/{}\r\nContent-Length: {}\r\n\r\n",
                            start,
                            data.len() - 1,
                            data.len(),
                            slice.len()
                        );
                        let _ = sock.write_all(header.as_bytes()).await;
                        let _ = sock.write_all(slice).await;
                    } else {
                        let header = format!(
                            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n",
                            data.len()
                        );
                        let _ = sock.write_all(header.as_bytes()).await;
                        let _ = sock.write_all(&data).await;
                    }
                });
            }
        });
        format!("http://{addr}/model.bin")
    }

    #[test]
    fn parses_content_range_header() {
        assert_eq!(parse_content_range_total(Some("bytes 10-99/100")), Some(100));
        assert_eq!(parse_content_range_total(Some("bytes 10-99/*")), None);
        assert_eq!(parse_content_range_total(None), None);
    }

    #[test]
    fn default_catalog_uses_faster_whisper_ctranslate2_models() {
        let catalog = default_catalog();
        let stt: Vec<_> = catalog
            .iter()
            .filter(|m| m.category == ModelCategory::Stt)
            .collect();
        assert_eq!(stt.len(), 3);
        for m in stt {
            assert!(
                m.url.contains("Systran/faster-whisper-") && m.url.ends_with("/model.bin"),
                "expected faster-whisper CTranslate2 URL, got {}",
                m.url
            );
            assert!(!m.filename.contains("ggml-"));
        }
    }

    #[tokio::test]
    async fn downloads_resumes_from_part_and_verifies_sha256() {
        let dir = tempdir().unwrap();
        let payload = b"MANA_V1_RESUMABLE_MODEL_DATA_0123456789ABCDEF".to_vec();
        let digest = sha256_hex(&payload);
        let url = spawn_range_server(payload.clone()).await;

        let spec = ModelSpec {
            id: "test-model".to_string(),
            name: "Test Model".to_string(),
            description: "unit test".to_string(),
            category: ModelCategory::Wake,
            filename: "test.onnx".to_string(),
            url,
            sha256: Some(digest),
            size_bytes: payload.len() as u64,
        };

        // Seed a partial `.part` file so download must resume using HTTP Range.
        let final_path = dir.path().join("test.onnx");
        let part_path = part_path_for(&final_path);
        fs::write(&part_path, &payload[..12]).await.unwrap();

        let dl = ModelDownloader::new(dir.path().to_path_buf(), vec![spec]);
        let listed = dl.list_models().await;
        assert_eq!(listed[0].status, ModelStatus::Paused);
        assert_eq!(listed[0].downloaded_bytes, 12);

        let events = Arc::new(std::sync::Mutex::new(Vec::new()));
        let events_cb = events.clone();
        let saved = dl
            .download("test-model", move |evt| {
                events_cb.lock().unwrap().push(evt);
            })
            .await
            .unwrap();

        assert_eq!(saved, final_path);
        assert_eq!(fs::read(&final_path).await.unwrap(), payload);
        assert!(!part_path.exists());

        let listed_after = dl.list_models().await;
        assert_eq!(listed_after[0].status, ModelStatus::Downloaded);
    }

    #[tokio::test]
    async fn rejects_sha256_mismatch() {
        let dir = tempdir().unwrap();
        let payload = b"corrupted-payload".to_vec();
        let url = spawn_range_server(payload.clone()).await;
        let spec = ModelSpec {
            id: "bad-sha".to_string(),
            name: "Bad SHA".to_string(),
            description: "unit test".to_string(),
            category: ModelCategory::Wake,
            filename: "bad.onnx".to_string(),
            url,
            sha256: Some("0000000000000000000000000000000000000000000000000000000000000000".into()),
            size_bytes: payload.len() as u64,
        };
        let dl = ModelDownloader::new(dir.path().to_path_buf(), vec![spec]);
        let res = dl.download("bad-sha", |_| {}).await;
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("SHA-256"));
    }
}

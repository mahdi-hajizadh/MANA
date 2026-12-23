//! Native Rust fast file indexer for Windows and Linux.
//!
//! Replaces the non-commercial Everything SDK with a thread-safe, in-memory
//! `walkdir`-based index supporting Persian/Arabic text normalization,
//! spoken Persian/English extension aliases, noisy-directory pruning, and
//! relevance ranking.

use crate::error::PlatformResult;
use crate::types::FileHit;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::RwLock;
use std::time::UNIX_EPOCH;
use walkdir::{DirEntry, WalkDir};

const MAX_WALK_DEPTH: usize = 32;

const EXCLUDED_DIR_NAMES: &[&str] = &[
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "appdata",
    "$recycle.bin",
    "system volume information",
    ".git",
    "node_modules",
    "target",
    ".venv",
    "venv",
    "__pycache__",
    ".cache",
];

const EXCLUDED_UNIX_PREFIXES: &[&str] = &["/proc", "/sys", "/dev"];

const EXTENSION_ALIASES: &[(&str, &[&str])] = &[
    ("ورد", &["doc", "docx"]),
    ("word", &["doc", "docx"]),
    ("doc", &["doc", "docx"]),
    ("docx", &["docx"]),
    ("اکسل", &["xls", "xlsx"]),
    ("excel", &["xls", "xlsx"]),
    ("xls", &["xls", "xlsx"]),
    ("xlsx", &["xlsx"]),
    ("پی دی اف", &["pdf"]),
    ("pdf", &["pdf"]),
    ("پاورپوینت", &["ppt", "pptx"]),
    ("powerpoint", &["ppt", "pptx"]),
    ("ppt", &["ppt", "pptx"]),
    ("pptx", &["pptx"]),
    ("متن", &["txt"]),
    ("txt", &["txt"]),
    ("text", &["txt"]),
    ("عکس", &["png", "jpg", "jpeg", "webp", "bmp", "gif"]),
    ("تصویر", &["png", "jpg", "jpeg", "webp", "bmp", "gif"]),
    ("image", &["png", "jpg", "jpeg", "webp", "bmp", "gif"]),
    ("صوت", &["mp3", "wav", "flac", "ogg", "m4a"]),
    ("موسیقی", &["mp3", "wav", "flac", "ogg", "m4a"]),
    ("آهنگ", &["mp3", "wav", "flac", "ogg", "m4a"]),
    ("audio", &["mp3", "wav", "flac", "ogg", "m4a"]),
    ("ویدیو", &["mp4", "mkv", "avi", "mov", "webm"]),
    ("فیلم", &["mp4", "mkv", "avi", "mov", "webm"]),
    ("video", &["mp4", "mkv", "avi", "mov", "webm"]),
];

/// Metadata cached in memory for each indexed file.
#[derive(Debug, Clone)]
pub struct IndexedFile {
    pub path: PathBuf,
    pub name: String,
    pub name_norm: String,
    pub stem_norm: String,
    pub path_norm: String,
    pub extension: Option<String>,
    pub size_bytes: u64,
    pub modified_unix: Option<i64>,
}

impl IndexedFile {
    fn from_entry(entry: &DirEntry, metadata: &std::fs::Metadata) -> Self {
        let path = entry.path().to_path_buf();
        let name = path
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or_default()
            .to_string();
        let stem = path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or(&name);
        let extension = path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase());
        let modified_unix = metadata
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs() as i64);

        Self {
            name_norm: normalize_search_text(&name),
            stem_norm: normalize_search_text(stem),
            path_norm: normalize_search_text(&path.to_string_lossy()),
            path,
            name,
            extension,
            size_bytes: metadata.len(),
            modified_unix,
        }
    }

    fn to_hit(&self) -> FileHit {
        FileHit {
            path: self.path.clone(),
            name: self.name.clone(),
            size_bytes: self.size_bytes,
            modified_unix: self.modified_unix,
        }
    }
}

/// Normalize text for case-insensitive Persian/Arabic-tolerant matching.
///
/// Maps Arabic `ي`/`ك`/`ة`/`ى` to Persian equivalents, converts ZWNJ to space,
/// strips tatweel, collapses whitespace, and lowercases.
pub fn normalize_search_text(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut prev_space = true;

    for ch in input.chars() {
        let mapped = match ch {
            'ي' | 'ى' => Some('ی'),
            'ك' => Some('ک'),
            'ة' | 'ۀ' => Some('ه'),
            '\u{0640}' => None, // tatweel
            '\u{200c}' | '\u{200d}' | '\u{200e}' | '\u{200f}' => Some(' '),
            c if c.is_whitespace() => Some(' '),
            c => Some(c),
        };

        if let Some(c) = mapped {
            if c == ' ' {
                if !prev_space {
                    out.push(' ');
                    prev_space = true;
                }
            } else {
                for lc in c.to_lowercase() {
                    out.push(lc);
                }
                prev_space = false;
            }
        }
    }

    if out.ends_with(' ') {
        out.pop();
    }
    out
}

/// Normalize a Persian or English file type/extension filter to lowercase
/// extensions without leading dots (e.g. `"ورد"` -> `["doc", "docx"]`).
pub fn normalize_extensions(extension: Option<&str>) -> Vec<String> {
    let Some(raw) = extension else {
        return Vec::new();
    };
    let trimmed = raw.trim().replace('٫', ".");
    if trimmed.is_empty() {
        return Vec::new();
    }
    let norm = normalize_search_text(&trimmed);
    let compact: String = norm.chars().filter(|c| *c != ' ').collect();

    for (key, exts) in EXTENSION_ALIASES {
        let key_norm = normalize_search_text(key);
        let key_compact: String = key_norm.chars().filter(|c| *c != ' ').collect();
        if norm == key_norm || compact == key_compact {
            return exts.iter().map(|e| (*e).to_string()).collect();
        }
    }

    let cleaned = norm.trim_start_matches('.').trim();
    if cleaned.is_empty() {
        Vec::new()
    } else {
        vec![cleaned.to_string()]
    }
}

/// Return whether a directory should be skipped during indexing.
pub fn is_excluded_dir(path: &Path) -> bool {
    let raw = path.to_string_lossy();
    for prefix in EXCLUDED_UNIX_PREFIXES {
        if raw == *prefix || raw.starts_with(&format!("{prefix}/")) {
            return true;
        }
    }

    let Some(name) = path.file_name().and_then(|s| s.to_str()) else {
        return false;
    };
    let low = name.to_ascii_lowercase();
    EXCLUDED_DIR_NAMES.iter().any(|ex| low == *ex)
}

/// Resolve the default user directories (Desktop, Documents, Downloads,
/// Pictures, Music, Videos, and Home) for the current OS without panicking.
pub fn default_user_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from);

    if let Some(home_dir) = home {
        for sub in [
            "Desktop",
            "Documents",
            "Downloads",
            "Pictures",
            "Music",
            "Videos",
        ] {
            let candidate = home_dir.join(sub);
            if candidate.is_dir() {
                roots.push(candidate);
            }
        }
        if home_dir.is_dir() {
            roots.push(home_dir);
        }
    }

    let mut seen = HashSet::new();
    roots.retain(|p| seen.insert(p.clone()));
    roots
}

/// Thread-safe, cached in-memory file indexer backed by `walkdir`.
#[derive(Debug)]
pub struct FileIndexer {
    pub roots: Vec<PathBuf>,
    cache: RwLock<Option<Vec<IndexedFile>>>,
}

impl Default for FileIndexer {
    fn default() -> Self {
        Self::new(default_user_roots())
    }
}

impl FileIndexer {
    /// Create a new lazy indexer scanning the given root directories.
    pub fn new(roots: Vec<PathBuf>) -> Self {
        Self {
            roots,
            cache: RwLock::new(None),
        }
    }

    /// Rebuild the in-memory index from all configured roots.
    ///
    /// Permission-denied directories and unreadable entries are skipped safely.
    /// Returns the total number of indexed files.
    pub fn refresh(&self) -> usize {
        let mut items = Vec::new();
        let mut seen_paths = HashSet::new();

        for root in &self.roots {
            if !root.is_dir() {
                continue;
            }
            let walker = WalkDir::new(root)
                .follow_links(false)
                .max_depth(MAX_WALK_DEPTH)
                .into_iter()
                .filter_entry(|entry| {
                    if entry.depth() == 0 {
                        return true;
                    }
                    if entry.file_type().is_dir() {
                        return !is_excluded_dir(entry.path());
                    }
                    true
                });

            for entry_res in walker {
                let Ok(entry) = entry_res else {
                    continue;
                };
                if !entry.file_type().is_file() {
                    continue;
                }
                let path = entry.path().to_path_buf();
                if !seen_paths.insert(path) {
                    continue;
                }
                let Ok(meta) = entry.metadata() else {
                    continue;
                };
                items.push(IndexedFile::from_entry(&entry, &meta));
            }
        }

        let count = items.len();
        let mut guard = self.cache.write().unwrap_or_else(|e| e.into_inner());
        *guard = Some(items);
        count
    }

    /// Return whether the index has been built at least once.
    pub fn is_indexed(&self) -> bool {
        self.cache
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .is_some()
    }

    /// Return the number of currently cached files (`0` if not yet indexed).
    pub fn len(&self) -> usize {
        self.cache
            .read()
            .unwrap_or_else(|e| e.into_inner())
            .as_ref()
            .map(Vec::len)
            .unwrap_or(0)
    }

    /// Return `true` when the cache is empty or not yet built.
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    fn ensure_indexed(&self) {
        if !self.is_indexed() {
            let _ = self.refresh();
        }
    }

    /// Search the cached index using normalized substring/token matching and
    /// relevance ranking (`exact stem > prefix > filename > path`, then mtime desc).
    pub fn search(
        &self,
        query: &str,
        extension: Option<&str>,
        max_results: usize,
    ) -> PlatformResult<Vec<FileHit>> {
        if max_results == 0 {
            return Ok(Vec::new());
        }

        let q_norm = normalize_search_text(query);
        let exts = normalize_extensions(extension);

        if q_norm.is_empty() && exts.is_empty() {
            return Ok(Vec::new());
        }

        self.ensure_indexed();

        let tokens: Vec<&str> = if q_norm.is_empty() {
            Vec::new()
        } else {
            q_norm.split(' ').filter(|t| !t.is_empty()).collect()
        };

        let guard = self.cache.read().unwrap_or_else(|e| e.into_inner());
        let Some(entries) = guard.as_ref() else {
            return Ok(Vec::new());
        };

        let mut scored: Vec<(u8, i64, &IndexedFile)> = Vec::new();
        for item in entries {
            if !exts.is_empty() {
                let ext_match = item
                    .extension
                    .as_deref()
                    .map(|e| exts.iter().any(|allowed| allowed == e))
                    .unwrap_or(false);
                if !ext_match {
                    continue;
                }
            }

            let rank = if q_norm.is_empty() {
                1
            } else {
                match score_match(item, &q_norm, &tokens) {
                    Some(r) => r,
                    None => continue,
                }
            };

            let mtime = item.modified_unix.unwrap_or(i64::MIN);
            scored.push((rank, mtime, item));
        }

        scored.sort_by(|a, b| {
            b.0.cmp(&a.0)
                .then_with(|| b.1.cmp(&a.1))
                .then_with(|| a.2.name.cmp(&b.2.name))
        });

        Ok(scored
            .into_iter()
            .take(max_results)
            .map(|(_, _, item)| item.to_hit())
            .collect())
    }
}

fn score_match(item: &IndexedFile, query: &str, tokens: &[&str]) -> Option<u8> {
    if item.stem_norm == query {
        return Some(50);
    }
    if item.stem_norm.starts_with(query) || item.name_norm.starts_with(query) {
        return Some(40);
    }
    if item.name_norm.contains(query) {
        return Some(30);
    }
    if !tokens.is_empty() && tokens.iter().all(|tok| item.name_norm.contains(tok)) {
        return Some(25);
    }
    if item.path_norm.contains(query) {
        return Some(15);
    }
    if !tokens.is_empty() && tokens.iter().all(|tok| item.path_norm.contains(tok)) {
        return Some(10);
    }
    None
}

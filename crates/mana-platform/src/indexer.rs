//! Native Rust fast file indexer — implemented by helium-platform-win.
use crate::error::PlatformResult;
use crate::types::FileHit;
use std::path::PathBuf;

#[derive(Debug, Default)]
pub struct FileIndexer {
    pub roots: Vec<PathBuf>,
}

impl FileIndexer {
    pub fn new(roots: Vec<PathBuf>) -> Self {
        Self { roots }
    }

    pub fn search(
        &self,
        _query: &str,
        _extension: Option<&str>,
        _max_results: usize,
    ) -> PlatformResult<Vec<FileHit>> {
        Ok(Vec::new())
    }
}

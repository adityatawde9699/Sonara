//! Pictures of the original PDF pages, for the reader's page view.
//!
//! Extracted text is not the PDF: columns, figures, tables and equations
//! are lost or flattened. The page view shows the page itself, rendered by
//! the `pdftoppm` that ships with Sonara for OCR, with the spoken passage
//! outlined from the boxes the extractor recorded.
//!
//! Only the open session's own document is rendered; the webview names a
//! page, never a file. The file must not have changed since it was
//! extracted, or the boxes would point at the wrong text.

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::runtime::{configure_runtime_command, RuntimePaths};

/// Rendering a page takes 0.1 to 1 s; a page that takes longer than this is
/// treated as a failure rather than holding a thread.
const RENDER_TIMEOUT: Duration = Duration::from_secs(20);
const CACHED_PAGES: usize = 8;
pub(crate) const MIN_WIDTH: u32 = 320;
pub(crate) const MAX_WIDTH: u32 = 2400;

#[derive(Clone, PartialEq, Eq)]
struct Key {
    sha256: String,
    page: u32,
    width: u32,
}

/// The last few pages rendered, so turning back is instant.
#[derive(Default)]
pub(crate) struct PageCache {
    pages: Mutex<VecDeque<(Key, Arc<Vec<u8>>)>>,
}

impl PageCache {
    fn get(&self, key: &Key) -> Option<Arc<Vec<u8>>> {
        let mut pages = self.pages.lock().ok()?;
        let index = pages.iter().position(|(cached, _)| cached == key)?;
        let entry = pages.remove(index)?;
        let png = Arc::clone(&entry.1);
        pages.push_front(entry);
        Some(png)
    }

    fn put(&self, key: Key, png: Arc<Vec<u8>>) {
        if let Ok(mut pages) = self.pages.lock() {
            pages.retain(|(cached, _)| cached != &key);
            pages.push_front((key, png));
            pages.truncate(CACHED_PAGES);
        }
    }
}

pub(crate) fn pdftoppm_path(runtime: &RuntimePaths) -> PathBuf {
    let executable = if cfg!(windows) {
        "pdftoppm.exe"
    } else {
        "pdftoppm"
    };
    [
        runtime.tools_dir.join("bin").join(executable),
        runtime.tools_dir.join(executable),
    ]
    .into_iter()
    .find(|path| path.is_file())
    // A development build uses the system's Poppler from PATH.
    .unwrap_or_else(|| PathBuf::from(executable))
}

/// The source file is unchanged since `extracted` (the run's extraction)
/// was written. Edited files get a new hash, which only re-extraction finds.
pub(crate) fn unchanged_since_extraction(source: &Path, extracted: &Path) -> Result<(), String> {
    let source_time = std::fs::metadata(source)
        .and_then(|metadata| metadata.modified())
        .map_err(|_| format!("The original PDF is no longer at {}.", source.display()))?;
    let extracted_time = std::fs::metadata(extracted)
        .and_then(|metadata| metadata.modified())
        .map_err(|_| "This document's extracted text is not available.".to_owned())?;
    if source_time > extracted_time {
        return Err(
            "The original PDF has changed since it was prepared. Prepare speech again to show its pages."
                .to_owned(),
        );
    }
    Ok(())
}

pub(crate) struct PageRequest<'a> {
    pub runtime: &'a RuntimePaths,
    pub source: &'a Path,
    pub sha256: &'a str,
    pub page: u32,
    pub width: u32,
    /// A private directory for the one file pdftoppm writes.
    pub scratch: &'a Path,
}

/// PNG bytes of one page, `width` pixels wide.
pub(crate) fn render(cache: &PageCache, request: &PageRequest<'_>) -> Result<Arc<Vec<u8>>, String> {
    let key = Key {
        sha256: request.sha256.to_owned(),
        page: request.page,
        width: request.width.clamp(MIN_WIDTH, MAX_WIDTH),
    };
    if let Some(png) = cache.get(&key) {
        return Ok(png);
    }
    std::fs::create_dir_all(request.scratch)
        .map_err(|error| format!("Could not prepare to show the page: {error}"))?;
    let prefix = request
        .scratch
        .join(format!("page-{}-{}", crate::make_job_id(), key.page));
    let page = key.page.to_string();
    // Like the other workers: a cleared environment, not Sonara's own.
    let mut command = crate::process_tree::worker_command(&pdftoppm_path(request.runtime), false);
    command
        .args([
            "-png",
            "-singlefile",
            "-f",
            &page,
            "-l",
            &page,
            "-scale-to-x",
        ])
        .arg(key.width.to_string())
        .args(["-scale-to-y", "-1"])
        .arg(request.source)
        .arg(&prefix)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    configure_runtime_command(&mut command, request.runtime);
    let mut child = command
        .spawn()
        .map_err(|error| format!("Could not start pdftoppm to show the page: {error}"))?;
    let deadline = Instant::now() + RENDER_TIMEOUT;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(20)),
            Ok(None) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("The page took too long to draw.".to_owned());
            }
            Err(error) => return Err(format!("Could not draw the page: {error}")),
        }
    };
    let output = prefix.with_extension("png");
    let result = if status.success() {
        std::fs::read(&output).map_err(|error| format!("Could not read the drawn page: {error}"))
    } else {
        let mut message = String::new();
        if let Some(mut stderr) = child.stderr.take() {
            use std::io::Read;
            let _ = stderr.read_to_string(&mut message);
        }
        Err(format!(
            "pdftoppm could not draw page {}{}",
            key.page,
            message
                .lines()
                .next()
                .map(|line| format!(": {line}"))
                .unwrap_or_default()
        ))
    };
    let _ = std::fs::remove_file(&output);
    let png = Arc::new(result?);
    cache.put(key, Arc::clone(&png));
    Ok(png)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_cache_keeps_the_most_recent_pages() {
        let cache = PageCache::default();
        let key = |page| Key {
            sha256: "a".repeat(64),
            page,
            width: 800,
        };
        for page in 1..=10 {
            cache.put(key(page), Arc::new(vec![u8::try_from(page).unwrap()]));
        }
        assert!(cache.get(&key(1)).is_none());
        assert!(cache.get(&key(2)).is_none());
        assert_eq!(cache.get(&key(3)).unwrap().as_slice(), &[3]);
        // Reading page 3 keeps it; page 4 is now the oldest.
        cache.put(key(11), Arc::new(vec![11]));
        assert!(cache.get(&key(3)).is_some());
        assert!(cache.get(&key(4)).is_none());
    }

    #[test]
    fn an_edited_source_is_refused() {
        let dir = std::env::temp_dir().join(format!("sonara-pages-{}", crate::make_job_id()));
        std::fs::create_dir_all(&dir).unwrap();
        let source = dir.join("a.pdf");
        let extracted = dir.join("extracted_document.json");
        std::fs::write(&source, b"%PDF").unwrap();
        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(&extracted, b"{}").unwrap();
        assert!(unchanged_since_extraction(&source, &extracted).is_ok());
        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(&source, b"%PDF edited").unwrap();
        assert!(unchanged_since_extraction(&source, &extracted)
            .unwrap_err()
            .contains("changed"));
        assert!(
            unchanged_since_extraction(&dir.join("gone.pdf"), &extracted)
                .unwrap_err()
                .contains("no longer")
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    #[ignore = "needs Poppler's pdftoppm on PATH"]
    fn renders_a_page_with_the_system_pdftoppm() {
        let dir = std::env::temp_dir().join(format!("sonara-render-{}", crate::make_job_id()));
        std::fs::create_dir_all(&dir).unwrap();
        // A one-page PDF with no fonts.
        let pdf = dir.join("blank.pdf");
        std::fs::write(&pdf, b"%PDF-1.1\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\ntrailer<</Root 1 0 R>>\n").unwrap();
        let runtime = crate::runtime::resolve_runtime(None).unwrap();
        let png = render(
            &PageCache::default(),
            &PageRequest {
                runtime: &runtime,
                source: &pdf,
                sha256: "x",
                page: 1,
                width: 400,
                scratch: &dir,
            },
        )
        .unwrap();
        assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
        std::fs::remove_dir_all(dir).unwrap();
    }
}

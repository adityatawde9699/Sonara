//! Reader sessions (the synthesized manifest) and saved reading progress.

use crate::audio_server::AudioLookup;
use crate::voices::LEGACY_MANIFEST_VOICE;
use crate::{make_job_id, AppState};
use serde::{Deserialize, Serialize};
use std::fs::{self, File};
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use tauri::{AppHandle, Manager};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ReaderChunk {
    pub(crate) audio_file: String,
    pub(crate) duration_seconds: f64,
    pub(crate) pause_after_ms: u64,
    /// Where the passage comes from, for read-along highlighting. Sessions
    /// saved before this existed have none.
    #[serde(default)]
    pub(crate) source: Option<SourceSpan>,
    /// The narration unit this passage speaks. Saved progress names it, so a
    /// position survives a re-synthesis that renumbers passages.
    #[serde(default)]
    pub(crate) unit_id: Option<String>,
    /// Word timings for read-along: `[start, end, t0, t1]`, offsets in the
    /// source block and seconds into this passage. Empty for sessions made
    /// before 2.1.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) words: Vec<WordTiming>,
    /// "engine" when the voice reported the word times, else "estimate".
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) word_timing: Option<String>,
}

/// One word's span in its source block and its time in the passage.
pub(crate) type WordTiming = (u64, u64, f64, f64);

/// More words than any passage holds; the rest are dropped.
const MAX_WORDS_PER_PASSAGE: usize = 4096;

/// The valid word timings of a manifest passage: inside its source span,
/// in order, and inside its audio. Invalid entries are dropped, so a bad
/// timing never breaks playback.
fn words_from_manifest(
    value: &serde_json::Value,
    source: Option<&SourceSpan>,
    duration: f64,
) -> Vec<WordTiming> {
    let (Some(source), Some(items)) = (source, value.get("words").and_then(|w| w.as_array()))
    else {
        return Vec::new();
    };
    let mut words = Vec::new();
    let mut previous = 0.0;
    for item in items.iter().take(MAX_WORDS_PER_PASSAGE) {
        let Some([start, end, t0, t1]) = item.as_array().map(Vec::as_slice) else {
            continue;
        };
        let (Some(start), Some(end), Some(t0), Some(t1)) =
            (start.as_u64(), end.as_u64(), t0.as_f64(), t1.as_f64())
        else {
            continue;
        };
        let inside = source.start <= start && start < end && end <= source.end;
        let timed =
            t0.is_finite() && t1.is_finite() && previous <= t0 && t0 <= t1 && t1 <= duration + 0.05;
        if inside && timed {
            words.push((start, end, t0, t1));
            previous = t0;
        }
    }
    words
}

/// Narration unit ids are short hash-like tokens; anything else is dropped.
pub(crate) fn valid_unit_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"-_:.".contains(&byte))
}

/// Character offsets of a passage within one extracted document block.
#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct SourceSpan {
    pub(crate) block_id: String,
    pub(crate) start: u64,
    pub(crate) end: u64,
}

impl SourceSpan {
    fn from_manifest(value: &serde_json::Value) -> Option<Self> {
        let block_id = value.get("source_block_id")?.as_str()?;
        let start = value.get("source_start")?.as_u64()?;
        let end = value.get("source_end")?.as_u64()?;
        let valid_id = !block_id.is_empty()
            && block_id.len() <= 128
            && block_id
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || b"-_:.".contains(&byte));
        (valid_id && start < end).then(|| Self {
            block_id: block_id.to_owned(),
            start,
            end,
        })
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ReaderSession {
    pub(crate) source_name: String,
    pub(crate) source_sha256: String,
    pub(crate) narration_ruleset_version: String,
    pub(crate) voice: String,
    #[serde(default = "default_engine_name")]
    pub(crate) engine: String,
    #[serde(default)]
    pub(crate) language: Option<String>,
    #[serde(default)]
    pub(crate) page_count: Option<u32>,
    pub(crate) sample_rate: u32,
    pub(crate) channels: u16,
    pub(crate) sample_width_bytes: u16,
    pub(crate) chunks: Vec<ReaderChunk>,
    /// The canonical run directory that holds this session's files. Not
    /// stored: it is wherever `session.json` was read from.
    #[serde(skip)]
    pub(crate) dir: PathBuf,
}

/// `session.json` inside a run directory.
pub(crate) const SESSION_FILE: &str = "session.json";
pub(crate) const SESSION_VERSION: u8 = 2;

#[derive(Deserialize, Serialize)]
struct SessionFile {
    version: u8,
    #[serde(flatten)]
    session: ReaderSession,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct FrontendSession {
    pub(crate) source_name: String,
    pub(crate) source_sha256: String,
    pub(crate) narration_ruleset_version: String,
    pub(crate) voice: String,
    pub(crate) engine: String,
    pub(crate) sample_rate: u32,
    pub(crate) channels: u16,
    pub(crate) sample_width_bytes: u16,
    pub(crate) audio_base_url: String,
    pub(crate) chunks: Vec<FrontendChunk>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct FrontendChunk {
    pub(crate) duration_seconds: f64,
    pub(crate) pause_after_ms: u64,
    pub(crate) source: Option<SourceSpan>,
    pub(crate) unit_id: Option<String>,
    pub(crate) words: Vec<WordTiming>,
    pub(crate) word_timing: Option<String>,
}

impl FrontendSession {
    pub(crate) fn from_session(session: &ReaderSession, audio_base_url: &str) -> Self {
        Self {
            source_name: session.source_name.clone(),
            source_sha256: session.source_sha256.clone(),
            narration_ruleset_version: session.narration_ruleset_version.clone(),
            voice: session.voice.clone(),
            engine: session.engine.clone(),
            sample_rate: session.sample_rate,
            channels: session.channels,
            sample_width_bytes: session.sample_width_bytes,
            audio_base_url: audio_base_url.to_owned(),
            chunks: session
                .chunks
                .iter()
                .map(FrontendChunk::from_chunk)
                .collect(),
        }
    }
}

impl FrontendChunk {
    pub(crate) fn from_chunk(chunk: &ReaderChunk) -> Self {
        Self {
            duration_seconds: chunk.duration_seconds,
            pause_after_ms: chunk.pause_after_ms,
            source: chunk.source.clone(),
            unit_id: chunk.unit_id.clone(),
            words: chunk.words.clone(),
            word_timing: chunk.word_timing.clone(),
        }
    }
}

pub(crate) fn default_engine_name() -> String {
    "Piper".to_owned()
}

/// Saved reading position. Version 2 adds `unitId`; version 1 files (from
/// Sonara 1.x) are still read, as version 2 without a unit id.
#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct Progress {
    pub(crate) version: u8,
    pub(crate) source_sha256: String,
    pub(crate) segment: usize,
    pub(crate) offset_seconds: f64,
    pub(crate) playback_rate: f64,
    #[serde(default)]
    pub(crate) unit_id: Option<String>,
}

pub(crate) const PROGRESS_VERSION: u8 = 2;

/// Parse a saved progress file, upgrading version 1 in memory. A newer
/// version is an error, so this build never rewrites what it cannot read.
pub(crate) fn parse_progress(bytes: &[u8]) -> Result<Progress, String> {
    let mut progress: Progress = serde_json::from_slice(bytes)
        .map_err(|_| "Saved reading progress is invalid and was not restored.".to_owned())?;
    match progress.version {
        1 => {
            progress.version = PROGRESS_VERSION;
            progress.unit_id = None;
        }
        PROGRESS_VERSION => {}
        _ => {
            return Err(
                "Saved reading progress is from a newer version of Sonara and was not restored."
                    .to_owned(),
            )
        }
    }
    if progress
        .unit_id
        .as_deref()
        .is_some_and(|unit| !valid_unit_id(unit))
    {
        progress.unit_id = None;
    }
    Ok(progress)
}

fn read_manifest(output_dir: &Path) -> Result<serde_json::Value, String> {
    let manifest_path = output_dir.join("audio_chunks.json");
    serde_json::from_slice(
        &fs::read(&manifest_path)
            .map_err(|error| format!("Could not read the audio manifest: {error}"))?,
    )
    .map_err(|error| format!("The generated audio manifest is invalid: {error}"))
}

/// How far synthesis has got, as the manifest reports it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct ManifestProgress {
    pub(crate) completed: usize,
    /// Passages planned; equal to `completed` for a finished manifest.
    pub(crate) total: usize,
    pub(crate) complete: bool,
}

fn manifest_progress(manifest: &serde_json::Value) -> ManifestProgress {
    let chunk_count = manifest
        .get("chunks")
        .and_then(serde_json::Value::as_array)
        .map_or(0, Vec::len);
    let number = |key: &str| {
        manifest
            .get(key)
            .and_then(serde_json::Value::as_u64)
            .and_then(|value| usize::try_from(value).ok())
    };
    // Schema 1 manifests have no completion flag; they are written whole.
    let complete = manifest
        .get("complete")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(true);
    let completed = number("completed_units").unwrap_or(chunk_count);
    let total = number("total_units").unwrap_or(chunk_count).max(completed);
    ManifestProgress {
        completed,
        total,
        complete,
    }
}

/// The session metadata in a manifest, with no passages yet.
fn session_header(
    manifest: &serde_json::Value,
    source_path: &Path,
    canonical_output: PathBuf,
) -> Result<ReaderSession, String> {
    let source_name = source_path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("Document")
        .to_owned();
    let source_sha256 = manifest
        .get("document_source_sha256")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| "The audio manifest has no document identity.".to_owned())?
        .to_owned();
    validate_hash(&source_sha256)?;
    let audio_format = manifest
        .get("audio_format")
        .ok_or_else(|| "The audio manifest has no audio format.".to_owned())?;
    let format_value = |key: &str| {
        audio_format
            .get(key)
            .and_then(serde_json::Value::as_u64)
            .filter(|value| *value > 0)
    };
    let sample_rate = format_value("sample_rate")
        .and_then(|value| u32::try_from(value).ok())
        .ok_or_else(|| "The manifest sample rate is invalid.".to_owned())?;
    let channels = format_value("channels")
        .and_then(|value| u16::try_from(value).ok())
        .ok_or_else(|| "The manifest channel count is invalid.".to_owned())?;
    let sample_width_bytes = format_value("sample_width_bytes")
        .and_then(|value| u16::try_from(value).ok())
        .ok_or_else(|| "The manifest sample width is invalid.".to_owned())?;
    let text = |key: &str| manifest.get(key).and_then(serde_json::Value::as_str);
    Ok(ReaderSession {
        source_name,
        source_sha256,
        narration_ruleset_version: text("narration_ruleset_version")
            .unwrap_or("unknown")
            .to_owned(),
        voice: text("voice").unwrap_or(LEGACY_MANIFEST_VOICE).to_owned(),
        engine: text("engine").unwrap_or("Piper").to_owned(),
        language: text("language")
            .filter(|language| language.len() <= 16)
            .map(str::to_owned),
        page_count: manifest
            .get("page_count")
            .and_then(serde_json::Value::as_u64)
            .and_then(|pages| u32::try_from(pages).ok())
            .filter(|pages| *pages > 0),
        sample_rate,
        channels,
        sample_width_bytes,
        chunks: Vec::new(),
        dir: canonical_output,
    })
}

/// Validate the manifest's passages from `start` on: each must be a file
/// inside the run directory, with a positive duration.
fn manifest_chunks(
    manifest: &serde_json::Value,
    output_dir: &Path,
    canonical_output: &Path,
    start: usize,
) -> Result<Vec<ReaderChunk>, String> {
    let chunk_values = manifest
        .get("chunks")
        .and_then(serde_json::Value::as_array)
        .ok_or_else(|| "The audio manifest contains no playable chunks.".to_owned())?;
    chunk_values
        .iter()
        .enumerate()
        .skip(start)
        .map(|(index, value)| manifest_chunk(value, index, output_dir, canonical_output))
        .collect()
}

/// One passage of a manifest or progress log; `index` is its position.
fn manifest_chunk(
    value: &serde_json::Value,
    index: usize,
    output_dir: &Path,
    canonical_output: &Path,
) -> Result<ReaderChunk, String> {
    let audio_file = value
        .get("audio_file")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| format!("Audio passage {} has no audio file.", index + 1))?;
    let relative = Path::new(audio_file);
    if !is_safe_relative_audio_path(relative) {
        return Err(format!(
            "Audio passage {} has an unsafe local path.",
            index + 1
        ));
    }
    let canonical_file = output_dir
        .join(relative)
        .canonicalize()
        .map_err(|error| format!("Audio passage {} is unavailable: {error}", index + 1))?;
    if !canonical_file.starts_with(canonical_output) || !canonical_file.is_file() {
        return Err(format!(
            "Audio passage {} is outside Sonara's output directory.",
            index + 1
        ));
    }
    let duration_seconds = value
        .get("duration_seconds")
        .and_then(serde_json::Value::as_f64)
        .filter(|duration| duration.is_finite() && *duration > 0.0)
        .ok_or_else(|| format!("Audio passage {} has an invalid duration.", index + 1))?;
    let source = SourceSpan::from_manifest(value);
    let words = words_from_manifest(value, source.as_ref(), duration_seconds);
    Ok(ReaderChunk {
        audio_file: canonical_file.to_string_lossy().into_owned(),
        duration_seconds,
        pause_after_ms: value
            .get("pause_after_ms")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0),
        word_timing: (!words.is_empty())
            .then(|| value.get("word_timing").and_then(serde_json::Value::as_str))
            .flatten()
            .filter(|kind| matches!(*kind, "engine" | "estimate"))
            .map(str::to_owned),
        words,
        source,
        unit_id: value
            .get("unit_id")
            .and_then(serde_json::Value::as_str)
            .filter(|unit| valid_unit_id(unit))
            .map(str::to_owned),
    })
}

/// Build the session for a finished run from its `audio_chunks.json`, and
/// save it as the run's `session.json`.
pub(crate) fn load_reader_session(
    output_dir: &Path,
    source_path: &Path,
) -> Result<ReaderSession, String> {
    let manifest = read_manifest(output_dir)?;
    if !manifest_progress(&manifest).complete {
        return Err("Speech generation stopped before the document was finished.".to_owned());
    }
    let canonical_output = output_dir
        .canonicalize()
        .map_err(|error| format!("Could not inspect generated audio: {error}"))?;
    let mut session = session_header(&manifest, source_path, canonical_output.clone())?;
    session.chunks = manifest_chunks(&manifest, output_dir, &canonical_output, 0)?;
    if session.chunks.is_empty() {
        return Err("The audio manifest contains no playable chunks.".to_owned());
    }
    save_session(&session)?;
    Ok(session)
}

/// Written beside the manifest while synthesis runs (`PROGRESS_LOG` in
/// sonara.py): a header line with the manifest's fields, then one line per
/// finished passage. The manifest itself is written once, at the end.
pub(crate) const PROGRESS_LOG: &str = "audio_chunks.progress.jsonl";

/// Follows a running synthesis through its progress log. Each poll reads
/// only the lines appended since the last one, so following a long document
/// costs the same per passage at the end as at the start. (Re-reading the
/// whole manifest every 150 ms took 16 ms a poll by the end of a
/// 3,000-passage book, and grew with it.)
#[derive(Debug, Default)]
pub(crate) struct ProgressReader {
    offset: u64,
    header: Option<ReaderSession>,
    total: usize,
    completed: usize,
}

/// Passages a running synthesis has finished since the last poll.
#[derive(Debug)]
pub(crate) struct NewPassages {
    pub(crate) chunks: Vec<ReaderChunk>,
    /// Index of the first of `chunks` in the document.
    pub(crate) first_new: usize,
    pub(crate) progress: ManifestProgress,
}

impl ProgressReader {
    /// The session's metadata, with no passages, once the header is read.
    pub(crate) fn header(&self) -> Option<&ReaderSession> {
        self.header.as_ref()
    }

    /// The passages added since the last call; `None` when there are none
    /// yet. Only whole lines are read: one being written is left for the
    /// next poll, and so is a line that cannot be read yet.
    pub(crate) fn poll(
        &mut self,
        output_dir: &Path,
        source_path: &Path,
    ) -> Result<Option<NewPassages>, String> {
        use std::io::{Read, Seek, SeekFrom};
        let read_error =
            |error: std::io::Error| format!("Could not read synthesis progress: {error}");
        let mut file = match File::open(output_dir.join(PROGRESS_LOG)) {
            Ok(file) => file,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(read_error(error)),
        };
        let length = file.metadata().map_err(read_error)?.len();
        if length < self.offset {
            return Err(
                "The synthesis progress log was replaced while it was followed.".to_owned(),
            );
        }
        file.seek(SeekFrom::Start(self.offset))
            .map_err(read_error)?;
        let mut appended = Vec::new();
        file.take(length - self.offset)
            .read_to_end(&mut appended)
            .map_err(read_error)?;

        let first_new = self.completed;
        let mut chunks = Vec::new();
        let mut consumed = 0;
        let mut failure = None;
        while let Some(end) = appended[consumed..].iter().position(|byte| *byte == b'\n') {
            let index = first_new + chunks.len();
            match self.read_line(
                &appended[consumed..consumed + end],
                index,
                output_dir,
                source_path,
            ) {
                Ok(Some(chunk)) => chunks.push(chunk),
                Ok(None) => {}
                Err(error) => {
                    failure = Some(error);
                    break;
                }
            }
            consumed += end + 1;
        }
        self.offset += consumed as u64;
        if chunks.is_empty() {
            return failure.map_or(Ok(None), Err);
        }
        self.completed += chunks.len();
        Ok(Some(NewPassages {
            chunks,
            first_new,
            progress: ManifestProgress {
                completed: self.completed,
                total: self.total.max(self.completed),
                complete: false,
            },
        }))
    }

    fn read_line(
        &mut self,
        line: &[u8],
        index: usize,
        output_dir: &Path,
        source_path: &Path,
    ) -> Result<Option<ReaderChunk>, String> {
        let value: serde_json::Value = serde_json::from_slice(line)
            .map_err(|error| format!("The synthesis progress log is invalid: {error}"))?;
        if let Some(header) = &self.header {
            return manifest_chunk(&value, index, output_dir, &header.dir).map(Some);
        }
        let canonical_output = output_dir
            .canonicalize()
            .map_err(|error| format!("Could not inspect generated audio: {error}"))?;
        self.header = Some(session_header(&value, source_path, canonical_output)?);
        self.total = value
            .get("total_units")
            .and_then(serde_json::Value::as_u64)
            .and_then(|total| usize::try_from(total).ok())
            .unwrap_or(0);
        Ok(None)
    }
}

/// Write `session.json` into the session's own run directory.
pub(crate) fn save_session(session: &ReaderSession) -> Result<(), String> {
    atomic_write_json(
        &session.dir.join(SESSION_FILE),
        &SessionFile {
            version: SESSION_VERSION,
            session: session.clone(),
        },
    )
}

/// Read a run directory's `session.json`, checking that every passage is a
/// file inside that directory.
pub(crate) fn load_saved_session(run_dir: &Path) -> Option<ReaderSession> {
    let bytes = fs::read(run_dir.join(SESSION_FILE)).ok()?;
    let file: SessionFile = serde_json::from_slice(&bytes).ok()?;
    if file.version != SESSION_VERSION {
        return None;
    }
    let mut session = file.session;
    validate_hash(&session.source_sha256).ok()?;
    if session.chunks.is_empty() {
        return None;
    }
    let root = run_dir.canonicalize().ok()?;
    session.dir = root.clone();
    for chunk in &mut session.chunks {
        let path = PathBuf::from(&chunk.audio_file).canonicalize().ok()?;
        if !path.starts_with(&root)
            || !path.is_file()
            || !chunk.duration_seconds.is_finite()
            || chunk.duration_seconds <= 0.0
        {
            return None;
        }
        chunk.audio_file = path.to_string_lossy().into_owned();
    }
    Some(session)
}

pub(crate) fn progress_path(app: &AppHandle, source_sha256: &str) -> Result<PathBuf, String> {
    let root = app
        .path()
        .app_local_data_dir()
        .map_err(|error| format!("Could not find Sonara's local data directory: {error}"))?
        .join("progress");
    fs::create_dir_all(&root)
        .map_err(|error| format!("Could not create progress storage: {error}"))?;
    Ok(root.join(format!("{source_sha256}.json")))
}

pub(crate) fn atomic_write_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    let temp = path.with_file_name(format!(
        ".{}.{}.tmp",
        path.file_name().unwrap_or_default().to_string_lossy(),
        make_job_id()
    ));
    let bytes = serde_json::to_vec_pretty(value)
        .map_err(|error| format!("Could not encode local reader state: {error}"))?;
    let result = (|| {
        let mut file = File::create(&temp)?;
        file.write_all(&bytes)?;
        file.sync_all()?;
        fs::rename(&temp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temp);
    }
    result.map_err(|error| format!("Could not save local reader state: {error}"))
}

pub(crate) fn validate_hash(hash: &str) -> Result<(), String> {
    if hash.len() == 64 && hash.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        Ok(())
    } else {
        Err("Document identity is invalid.".to_owned())
    }
}

pub(crate) fn is_safe_relative_audio_path(path: &Path) -> bool {
    !path.as_os_str().is_empty()
        && !path.is_absolute()
        && path
            .components()
            .all(|item| matches!(item, Component::Normal(_)))
}

/// Map an audio route to a manifest entry: of the session being
/// synthesized when it is for this document, otherwise of the open session.
/// Each lock is held only long enough to copy one path.
pub(crate) fn session_audio_lookup(
    state: &AppState,
    document_hash: &str,
    index: usize,
) -> AudioLookup {
    {
        let Ok(streaming) = state.streaming.lock() else {
            return AudioLookup::StateError;
        };
        if let Some(streaming) = streaming
            .as_ref()
            .filter(|streaming| streaming.session.source_sha256 == document_hash)
        {
            // A passage the new run has not written yet is not served from
            // an older run of the same document.
            return chunk_lookup(&streaming.session, index);
        }
    }
    let Ok(session) = state.session.lock() else {
        return AudioLookup::StateError;
    };
    match session
        .as_ref()
        .filter(|session| session.source_sha256 == document_hash)
    {
        Some(session) => chunk_lookup(session, index),
        None => AudioLookup::NotFound,
    }
}

fn chunk_lookup(session: &ReaderSession, index: usize) -> AudioLookup {
    match session.chunks.get(index) {
        Some(_) if session.dir.as_os_str().is_empty() => AudioLookup::Unavailable,
        Some(chunk) => AudioLookup::Passage {
            audio_file: PathBuf::from(&chunk.audio_file),
            chunks_root: session.dir.join("chunks"),
        },
        None => AudioLookup::NotFound,
    }
}

pub(crate) fn validate_progress_shape(progress: &Progress) -> Result<(), String> {
    if progress.version == PROGRESS_VERSION
        && progress.unit_id.as_deref().is_none_or(valid_unit_id)
        && progress.offset_seconds.is_finite()
        && progress.offset_seconds >= 0.0
        && progress.playback_rate.is_finite()
        && (0.7..=1.5).contains(&progress.playback_rate)
    {
        Ok(())
    } else {
        Err("Reading progress is outside the supported range.".to_owned())
    }
}

/// The extracted document as blocks, for the read-along view.
#[derive(Clone, Debug, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ReaderDocument {
    pub(crate) source_sha256: String,
    /// "page" for real source pages (PDF), "section" for the virtual pages
    /// of about 300 words given to TXT, Markdown, DOCX and EPUB.
    pub(crate) page_label: &'static str,
    pub(crate) blocks: Vec<ReaderBlock>,
}

/// How to name a block's page, from the extractor that produced it. Must
/// match `page_label_for` in llm_client.py.
pub(crate) fn page_label_for(extractor: &str) -> &'static str {
    if extractor.starts_with("Poppler") || extractor.starts_with("tesseract") {
        "page"
    } else {
        "section"
    }
}

#[derive(Clone, Debug, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ReaderBlock {
    pub(crate) id: String,
    pub(crate) kind: String,
    pub(crate) text: String,
    /// One-based source page, when the extractor recorded one.
    pub(crate) page: Option<u32>,
    /// 1 (top) to 6 for headings, from the markup the extractor saw; None
    /// for other blocks. Headings found only by their look (PDF, plain
    /// text) are level 1.
    pub(crate) level: Option<u8>,
    /// Where the block is on its page, as fractions of the page's width and
    /// height: left, top, right, bottom. Only for real pages (PDF).
    pub(crate) region: Option<[f32; 4]>,
}

/// A block's box as fractions of its page, from the extractor's points.
fn page_region(source: &serde_json::Value) -> Option<[f32; 4]> {
    let number = |name: &str| source.get(name).and_then(serde_json::Value::as_f64);
    let (width, height) = (number("page_width")?, number("page_height")?);
    if !(width > 0.0 && height > 0.0) {
        return None;
    }
    let fraction = |value: f64, extent: f64| (value / extent).clamp(0.0, 1.0) as f32;
    let region = [
        fraction(number("x_min")?, width),
        fraction(number("y_min")?, height),
        fraction(number("x_max")?, width),
        fraction(number("y_max")?, height),
    ];
    (region[2] > region[0] && region[3] > region[1]).then_some(region)
}

/// A heading's level from how the extractor recognised it.
fn heading_level(kind_source: &str, text: &str) -> u8 {
    let digit = |s: &str| s.parse::<u8>().ok().filter(|level| (1..=6).contains(level));
    if let Some(tag) = kind_source.strip_prefix("epub_h") {
        return digit(tag).unwrap_or(1);
    }
    if let Some(level) = kind_source.strip_prefix("docx_heading_style_") {
        return digit(level).unwrap_or(1);
    }
    // Markdown from reader 2.0 on: the text no longer carries its `#`s.
    if let Some(level) = kind_source.strip_prefix("md_heading_") {
        return digit(level).unwrap_or(1);
    }
    match kind_source {
        "txt_markdown_heading" => {
            let hashes = text.chars().take_while(|c| *c == '#').count();
            u8::try_from(hashes.clamp(1, 6)).unwrap_or(1)
        }
        // "Title\n=====" is level 1, "Title\n-----" level 2.
        "txt_setext_heading" if text.trim_end().ends_with('-') => 2,
        _ => 1,
    }
}

/// Same cap as the text the assistant may read (llm_client.py).
const MAX_EXTRACTED_DOCUMENT_BYTES: u64 = 64 * 1024 * 1024;

/// Read `extracted_document.json` from the reader output, only when it is
/// the extraction of `expected_sha256` (the document of the open session).
pub(crate) fn load_reader_document(
    output_dir: &Path,
    expected_sha256: &str,
) -> Result<ReaderDocument, String> {
    let path = output_dir.join("extracted_document.json");
    let size = fs::metadata(&path)
        .map_err(|_| "The extracted text for this document is not available.".to_owned())?
        .len();
    if size > MAX_EXTRACTED_DOCUMENT_BYTES {
        return Err("The extracted document is too large to show.".to_owned());
    }
    let bytes =
        fs::read(&path).map_err(|error| format!("Could not read the extracted text: {error}"))?;
    let value: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|_| "The extracted document is not valid JSON.".to_owned())?;
    let source_sha256 = value
        .get("source_sha256")
        .and_then(serde_json::Value::as_str)
        .unwrap_or_default();
    if source_sha256 != expected_sha256 {
        return Err("The extracted text belongs to a different document.".to_owned());
    }
    let extractor = value
        .get("extractor")
        .and_then(serde_json::Value::as_str)
        .unwrap_or_default();
    let real_pages = page_label_for(extractor) == "page";
    let blocks = value
        .get("blocks")
        .and_then(serde_json::Value::as_array)
        .ok_or_else(|| "The extracted document has no text blocks.".to_owned())?
        .iter()
        .filter_map(|block| {
            let kind = block
                .get("kind")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("paragraph");
            let kind_source = block
                .get("kind_source")
                .and_then(serde_json::Value::as_str)
                .unwrap_or_default();
            let text = block.get("text")?.as_str()?;
            // A DOCX or Markdown table row is narrated as a paragraph; the
            // reader shows it as a row.
            let shown_kind = if kind_source.ends_with("_table_row") {
                "table_row"
            } else {
                kind
            };
            Some(ReaderBlock {
                id: block.get("id")?.as_str()?.to_owned(),
                kind: shown_kind.to_owned(),
                level: (kind == "heading").then(|| heading_level(kind_source, text)),
                region: if real_pages {
                    block.get("source").and_then(page_region)
                } else {
                    None
                },
                text: text.to_owned(),
                page: block
                    .pointer("/source/page")
                    .and_then(serde_json::Value::as_u64)
                    .and_then(|page| u32::try_from(page).ok())
                    .filter(|page| *page > 0),
            })
        })
        .collect();
    Ok(ReaderDocument {
        source_sha256: source_sha256.to_owned(),
        page_label: page_label_for(extractor),
        blocks,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reader_document_matches_the_session_hash() {
        let root = std::env::temp_dir().join(format!("sonara-reader-doc-{}", make_job_id()));
        fs::create_dir_all(&root).unwrap();
        let sha = "c".repeat(64);
        fs::write(
            root.join("extracted_document.json"),
            serde_json::json!({
                "source_sha256": sha,
                "extractor": "Poppler pdftotext -bbox-layout",
                "blocks": [
                    {"id": "b-0", "kind": "heading", "text": "Title", "source": {"page": 3}},
                    {"id": "b-1", "kind": "paragraph", "text": "Body."},
                    {"kind": "paragraph", "text": "no id: skipped"},
                ],
            })
            .to_string(),
        )
        .unwrap();
        let document = load_reader_document(&root, &sha).unwrap();
        assert_eq!(document.blocks.len(), 2);
        assert_eq!(document.blocks[0].kind, "heading");
        assert_eq!(document.blocks[0].page, Some(3));
        assert_eq!(document.blocks[1].page, None);
        assert_eq!(document.page_label, "page");
        assert_eq!(document.blocks[0].level, Some(1));
        assert_eq!(document.blocks[1].level, None);
        assert_eq!(document.blocks[0].region, None); // no box recorded
        assert_eq!(
            page_region(
                &serde_json::json!({"page": 1, "page_width": 200.0, "page_height": 100.0, "x_min": 20.0, "y_min": 10.0, "x_max": 220.0, "y_max": 30.0})
            ),
            Some([0.1, 0.1, 1.0, 0.3])
        );
        assert_eq!(
            page_region(
                &serde_json::json!({"page_width": 0.0, "page_height": 100.0, "x_min": 0.0, "y_min": 0.0, "x_max": 1.0, "y_max": 1.0})
            ),
            None
        );
        assert_eq!(page_label_for("Native EPUB reader"), "section");
        assert!(load_reader_document(&root, &"d".repeat(64)).is_err());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn manifest_source_spans_are_validated() {
        let span = |value: serde_json::Value| SourceSpan::from_manifest(&value);
        assert_eq!(
            span(
                serde_json::json!({"source_block_id": "p1-b2", "source_start": 0, "source_end": 9})
            ),
            Some(SourceSpan {
                block_id: "p1-b2".to_owned(),
                start: 0,
                end: 9
            })
        );
        assert_eq!(
            span(serde_json::json!({"source_block_id": "x", "source_start": 4, "source_end": 4})),
            None
        );
        assert_eq!(
            span(
                serde_json::json!({"source_block_id": "../x y", "source_start": 0, "source_end": 1})
            ),
            None
        );
        assert_eq!(span(serde_json::json!({"duration_seconds": 1.0})), None);
    }

    #[test]
    fn progress_requires_supported_rate_and_document_hash() {
        assert!(validate_hash(&"a".repeat(64)).is_ok());
        assert!(validate_hash("not-a-hash").is_err());
        let progress = Progress {
            version: PROGRESS_VERSION,
            source_sha256: "a".repeat(64),
            segment: 0,
            offset_seconds: 2.0,
            playback_rate: 1.0,
            unit_id: Some("u-0001".to_owned()),
        };
        assert!(validate_progress_shape(&progress).is_ok());
        let invalid = Progress {
            playback_rate: 2.0,
            ..progress.clone()
        };
        assert!(validate_progress_shape(&invalid).is_err());
        let bad_unit = Progress {
            unit_id: Some("../x y".to_owned()),
            ..progress.clone()
        };
        assert!(validate_progress_shape(&bad_unit).is_err());
        let old = Progress {
            version: 1,
            ..progress
        };
        assert!(validate_progress_shape(&old).is_err());
    }

    #[test]
    fn version_one_progress_is_read_and_newer_versions_are_refused() {
        let v1 = serde_json::json!({
            "version": 1, "sourceSha256": "a".repeat(64), "segment": 3,
            "offsetSeconds": 1.5, "playbackRate": 1.1
        });
        let progress = parse_progress(v1.to_string().as_bytes()).unwrap();
        assert_eq!(progress.version, PROGRESS_VERSION);
        assert_eq!(progress.segment, 3);
        assert_eq!(progress.unit_id, None);

        let v2 = serde_json::json!({
            "version": 2, "sourceSha256": "a".repeat(64), "segment": 3,
            "offsetSeconds": 1.5, "playbackRate": 1.1, "unitId": "u-7"
        });
        assert_eq!(
            parse_progress(v2.to_string().as_bytes())
                .unwrap()
                .unit_id
                .as_deref(),
            Some("u-7")
        );
        let v3 = serde_json::json!({
            "version": 3, "sourceSha256": "a".repeat(64), "segment": 0,
            "offsetSeconds": 0.0, "playbackRate": 1.0
        });
        assert!(parse_progress(v3.to_string().as_bytes())
            .unwrap_err()
            .contains("newer version"));
        assert!(parse_progress(b"{nope").is_err());
    }

    #[test]
    fn word_timings_are_kept_only_inside_their_passage() {
        let source = SourceSpan {
            block_id: "b".to_owned(),
            start: 10,
            end: 30,
        };
        let value = serde_json::json!({"words": [
            [10, 15, 0.0, 0.4],
            [16, 20, 0.5, 0.9],
            [5, 9, 0.9, 1.0],      // before the passage
            [21, 40, 1.0, 1.1],    // past its end
            [21, 25, 0.2, 0.3],    // goes back in time
            [21, 25, 1.0, 9.0],    // past the audio
            [21, 25, "x", 1.0],
            [26, 30, 1.2, 1.4]
        ]});
        assert_eq!(
            words_from_manifest(&value, Some(&source), 1.5),
            vec![(10, 15, 0.0, 0.4), (16, 20, 0.5, 0.9), (26, 30, 1.2, 1.4)]
        );
        assert!(words_from_manifest(&value, None, 1.5).is_empty());
        assert!(words_from_manifest(&serde_json::json!({}), Some(&source), 1.5).is_empty());
    }

    fn write_run(root: &Path, complete: Option<bool>) {
        let chunks = root.join("chunks/run");
        fs::create_dir_all(&chunks).unwrap();
        fs::write(chunks.join("chunk-000000.wav"), b"RIFF").unwrap();
        let mut manifest = serde_json::json!({
            "schema_version": 2,
            "document_source_sha256": "e".repeat(64),
            "narration_ruleset_version": "rules",
            "engine": "Piper",
            "voice": "en_US-test-medium",
            "language": "en",
            "page_count": 4,
            "audio_format": {"sample_rate": 22050, "channels": 1, "sample_width_bytes": 2},
            "chunks": [{
                "unit_id": "u-0", "source_block_id": "b-0", "source_start": 0,
                "source_end": 5, "pause_after_ms": 200, "duration_seconds": 1.25,
                "audio_file": "chunks/run/chunk-000000.wav"
            }],
        });
        if let Some(complete) = complete {
            manifest["complete"] = serde_json::Value::Bool(complete);
        }
        fs::write(root.join("audio_chunks.json"), manifest.to_string()).unwrap();
    }

    #[test]
    fn a_finished_run_saves_a_versioned_session_that_reloads_from_its_directory() {
        let root = std::env::temp_dir().join(format!("sonara-run-{}", make_job_id()));
        write_run(&root, Some(true));
        let session = load_reader_session(&root, Path::new("/docs/report.pdf")).unwrap();
        assert_eq!(session.source_name, "report.pdf");
        assert_eq!(session.page_count, Some(4));
        assert_eq!(session.language.as_deref(), Some("en"));
        assert_eq!(session.chunks[0].unit_id.as_deref(), Some("u-0"));
        assert_eq!(session.dir, root.canonicalize().unwrap());

        let stored: serde_json::Value =
            serde_json::from_slice(&fs::read(root.join(SESSION_FILE)).unwrap()).unwrap();
        assert_eq!(stored["version"], SESSION_VERSION);
        assert!(stored.get("dir").is_none());

        let reloaded = load_saved_session(&root).unwrap();
        assert_eq!(reloaded.dir, session.dir);
        assert_eq!(reloaded.chunks.len(), 1);

        // A chunk that has gone missing makes the saved session unusable.
        fs::remove_file(root.join("chunks/run/chunk-000000.wav")).unwrap();
        assert!(load_saved_session(&root).is_none());
        let _ = fs::remove_dir_all(&root);
    }

    /// A run part-way through: `ready` of `total` passages in its progress
    /// log, and the manifest too once every passage is ready.
    fn write_partial_run(root: &Path, sha: &str, ready: usize, total: usize) {
        let chunks_dir = root.join("chunks/run");
        fs::create_dir_all(&chunks_dir).unwrap();
        let chunks: Vec<_> = (0..ready)
            .map(|index| {
                let name = format!("chunk-{index:06}.wav");
                fs::write(chunks_dir.join(&name), b"RIFF").unwrap();
                serde_json::json!({
                    "unit_id": format!("u-{index}"), "pause_after_ms": 0,
                    "duration_seconds": 1.0 + index as f64,
                    "audio_file": format!("chunks/run/{name}")
                })
            })
            .collect();
        let header = serde_json::json!({
            "schema_version": 2, "document_source_sha256": sha, "engine": "Piper",
            "voice": "en_US-test-medium",
            "audio_format": {"sample_rate": 22050, "channels": 1, "sample_width_bytes": 2},
            "total_units": total, "complete": false,
        });
        let log: String = std::iter::once(&header)
            .chain(&chunks)
            .map(|line| format!("{line}\n"))
            .collect();
        fs::write(root.join(PROGRESS_LOG), log).unwrap();
        if ready == total {
            let mut manifest = header;
            manifest["complete"] = true.into();
            manifest["completed_units"] = ready.into();
            manifest["chunks"] = chunks.into();
            fs::write(root.join("audio_chunks.json"), manifest.to_string()).unwrap();
        }
    }

    #[test]
    fn a_streaming_run_is_followed_one_batch_of_passages_at_a_time() {
        let root = std::env::temp_dir().join(format!("sonara-stream-{}", make_job_id()));
        fs::create_dir_all(&root).unwrap();
        let source = Path::new("/docs/long.pdf");
        let sha = "a1".repeat(32);
        let mut reader = ProgressReader::default();
        // Before the worker writes anything there is nothing to read.
        assert!(reader.poll(&root, source).unwrap().is_none());
        write_partial_run(&root, &sha, 0, 5);
        assert!(reader.poll(&root, source).unwrap().is_none());
        assert_eq!(reader.header().unwrap().source_sha256, sha);

        write_partial_run(&root, &sha, 2, 5);
        let first = reader.poll(&root, source).unwrap().unwrap();
        assert_eq!(first.first_new, 0);
        assert_eq!(first.chunks.len(), 2);
        assert_eq!(
            first.progress,
            ManifestProgress {
                completed: 2,
                total: 5,
                complete: false
            }
        );
        assert!(
            !root.join(SESSION_FILE).exists(),
            "a partial run is not saved"
        );
        // Nothing new: nothing to publish.
        assert!(reader.poll(&root, source).unwrap().is_none());

        // A passage being written is left until its line is whole.
        write_partial_run(&root, &sha, 4, 5);
        let whole = fs::read(root.join(PROGRESS_LOG)).unwrap();
        fs::write(root.join(PROGRESS_LOG), &whole[..whole.len() - 10]).unwrap();
        let second = reader.poll(&root, source).unwrap().unwrap();
        assert_eq!((second.first_new, second.chunks.len()), (2, 1));
        fs::write(root.join(PROGRESS_LOG), &whole).unwrap();
        let third = reader.poll(&root, source).unwrap().unwrap();
        assert_eq!((third.first_new, third.chunks.len()), (3, 1));
        assert_eq!(third.chunks[0].unit_id.as_deref(), Some("u-3"));
        assert_eq!(third.progress.completed, 4);

        // A passage whose audio is missing stops the read there, and is
        // read again on the next poll.
        let mut log = whole.clone();
        log.extend_from_slice(
            b"{\"unit_id\":\"u-4\",\"duration_seconds\":1,\"audio_file\":\"chunks/run/chunk-000004.wav\"}\n",
        );
        fs::write(root.join(PROGRESS_LOG), &log).unwrap();
        assert!(reader.poll(&root, source).is_err());
        fs::write(root.join("chunks/run/chunk-000004.wav"), b"RIFF").unwrap();
        assert_eq!(reader.poll(&root, source).unwrap().unwrap().first_new, 4);

        // A log that was replaced is refused, not merged.
        write_partial_run(&root, &"b2".repeat(32), 1, 5);
        assert!(reader.poll(&root, source).is_err());

        write_partial_run(&root, &sha, 5, 5);
        let done = load_reader_session(&root, source).unwrap();
        assert_eq!(done.chunks.len(), 5);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn audio_for_a_streaming_document_comes_only_from_the_new_run() {
        let root = std::env::temp_dir().join(format!("sonara-stream-lookup-{}", make_job_id()));
        let (old_run, new_run) = (root.join("old"), root.join("new"));
        fs::create_dir_all(&old_run).unwrap();
        fs::create_dir_all(&new_run).unwrap();
        let sha = "c3".repeat(32);
        write_partial_run(&old_run, &sha, 3, 3);
        write_partial_run(&new_run, &sha, 1, 3);
        let source = Path::new("/docs/a.pdf");
        let state = AppState::default();
        *state.session.lock().unwrap() = Some(load_reader_session(&old_run, source).unwrap());
        let mut reader = ProgressReader::default();
        let first = reader.poll(&new_run, source).unwrap().unwrap();
        let mut streaming = reader.header().unwrap().clone();
        streaming.chunks = first.chunks;
        *state.streaming.lock().unwrap() = Some(crate::StreamingSession {
            job_id: "job".to_owned(),
            total_chunks: 3,
            session: streaming,
        });

        match session_audio_lookup(&state, &sha, 0) {
            AudioLookup::Passage { chunks_root, .. } => {
                assert!(chunks_root.starts_with(new_run.canonicalize().unwrap()));
            }
            _ => panic!("the ready passage is served from the streaming run"),
        }
        // Passage 2 exists only in the old run; it must not be served.
        assert!(matches!(
            session_audio_lookup(&state, &sha, 2),
            AudioLookup::NotFound
        ));

        *state.streaming.lock().unwrap() = None;
        assert!(matches!(
            session_audio_lookup(&state, &sha, 2),
            AudioLookup::Passage { .. }
        ));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn an_unfinished_manifest_is_not_a_session() {
        let root = std::env::temp_dir().join(format!("sonara-partial-{}", make_job_id()));
        write_run(&root, Some(false));
        assert!(load_reader_session(&root, Path::new("/docs/a.pdf")).is_err());
        assert!(!root.join(SESSION_FILE).exists());
        // Schema 1 manifests carry no flag and were always written whole.
        write_run(&root, None);
        assert!(load_reader_session(&root, Path::new("/docs/a.pdf")).is_ok());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn manifest_paths_cannot_escape_output_root() {
        let path = Path::new("chunks/../../outside.wav");
        assert!(!is_safe_relative_audio_path(path));
        assert!(is_safe_relative_audio_path(Path::new(
            "chunks/run/chunk.wav"
        )));
        assert!(!is_safe_relative_audio_path(Path::new("")));
    }

    #[test]
    fn progress_file_round_trips_through_atomic_storage() {
        let root = std::env::temp_dir().join(format!("sonara-progress-{}", make_job_id()));
        fs::create_dir_all(&root).unwrap();
        let path = root.join("progress.json");
        let progress = Progress {
            version: PROGRESS_VERSION,
            source_sha256: "f".repeat(64),
            segment: 4,
            offset_seconds: 12.75,
            playback_rate: 1.2,
            unit_id: None,
        };
        atomic_write_json(&path, &progress).unwrap();
        let restored: Progress = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(restored.segment, 4);
        assert_eq!(restored.offset_seconds, 12.75);
        assert_eq!(restored.playback_rate, 1.2);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn heading_levels_come_from_the_markup() {
        assert_eq!(heading_level("epub_h3", "Sampling"), 3);
        assert_eq!(heading_level("docx_heading_style_2", "Methods"), 2);
        assert_eq!(heading_level("docx_heading_style", "Old document"), 1);
        assert_eq!(heading_level("txt_markdown_heading", "## Methods"), 2);
        assert_eq!(heading_level("txt_markdown_heading", "######## Deep"), 6);
        assert_eq!(heading_level("txt_setext_heading", "Results\n-------"), 2);
        assert_eq!(heading_level("txt_setext_heading", "Results\n======="), 1);
        assert_eq!(heading_level("md_heading_3", "Methods"), 3);
        assert_eq!(heading_level("md_heading_9", "Out of range"), 1);
        assert_eq!(heading_level("relative_line_height", "INTRODUCTION"), 1);
        assert_eq!(heading_level("epub_h9", "Odd"), 1);
    }
}

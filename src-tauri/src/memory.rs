//! Room for a local language model while speech is being prepared.
//!
//! Loading a large GGUF model while the speech worker runs can push the
//! system out of memory, and the kernel then kills a process: possibly the
//! one making the audio. While a synthesis job runs, Sonara estimates what
//! the model needs and does not load it if that is more than the memory
//! the system reports available. The user is told how much is needed and
//! free, and can load it once speech is ready or choose a smaller model.
//!
//! The estimate is the CPU-only worst case, measured with llama-server on
//! Llama 3.2 1B and 3B and Qwen3 8B (Q4_K_M) at 2,048 to 8,192 tokens of
//! context (docs/BENCHMARKS.md, "Language model memory"): resident memory
//! was 1.7–1.8 times the file, plus the f16 KV cache for the context, which
//! the GGUF header gives exactly. A build that offloads layers to a GPU
//! needs less system memory than this.
//!
//! Only Linux reports available memory here (`MemAvailable`); elsewhere
//! there is no check.

use std::fs::File;
use std::io::{BufReader, Read};
use std::path::Path;

/// Resident memory per byte of model file, CPU only (measured 1.70–1.81).
const WEIGHT_FACTOR: f64 = 1.75;
/// KV cache per token when the header cannot be read: the largest measured
/// (Qwen3 8B, 0.14 MiB).
const FALLBACK_KV_BYTES_PER_TOKEN: u64 = 147_456;
/// llama-server's context when Sonara does not choose one.
pub(crate) const DEFAULT_CONTEXT: u32 = 4096;

/// Memory the system can give new work without swapping, from
/// `/proc/meminfo`'s `MemAvailable`.
pub(crate) fn available_bytes() -> Option<u64> {
    if !cfg!(target_os = "linux") {
        return None;
    }
    let meminfo = std::fs::read_to_string("/proc/meminfo").ok()?;
    parse_mem_available(&meminfo)
}

fn parse_mem_available(meminfo: &str) -> Option<u64> {
    meminfo.lines().find_map(|line| {
        let kib = line
            .strip_prefix("MemAvailable:")?
            .trim()
            .strip_suffix("kB")?;
        kib.trim().parse::<u64>().ok()?.checked_mul(1024)
    })
}

/// Resident memory of Sonara's processes by role, and the system's.
#[derive(Debug, Default, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct MemoryUsage {
    pub(crate) available_bytes: Option<u64>,
    pub(crate) total_bytes: Option<u64>,
    pub(crate) roles: Vec<RoleUsage>,
}

#[derive(Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct RoleUsage {
    pub(crate) role: &'static str,
    pub(crate) bytes: u64,
    pub(crate) processes: u32,
}

/// What a process does, from its command line.
fn role_of(command: &str) -> &'static str {
    let program = command.split('\0').next().unwrap_or_default();
    if command.contains("piper_worker") {
        "voice"
    } else if command.contains("llm_client") {
        "assistant"
    } else if program.ends_with("llama-server") || program.ends_with("llama-server.exe") {
        "llama-server"
    } else if command.contains("sonara.py") || command.contains("sonara-backend") {
        "speech"
    } else if program.contains("WebKit") {
        "window"
    } else {
        "other"
    }
}

/// Sonara and every process it started (Linux; empty elsewhere).
pub(crate) fn usage() -> MemoryUsage {
    let meminfo = std::fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let total = meminfo.lines().find_map(|line| {
        let kib = line.strip_prefix("MemTotal:")?.trim().strip_suffix("kB")?;
        kib.trim().parse::<u64>().ok()?.checked_mul(1024)
    });
    let mut usage = MemoryUsage {
        available_bytes: parse_mem_available(&meminfo),
        total_bytes: total,
        roles: Vec::new(),
    };
    let Ok(entries) = std::fs::read_dir("/proc") else {
        return usage;
    };
    // (pid, parent, resident bytes, command line) for every process.
    let page = 4096;
    let processes: Vec<(u32, u32, u64, String)> = entries
        .flatten()
        .filter_map(|entry| {
            let pid: u32 = entry.file_name().to_str()?.parse().ok()?;
            let stat = std::fs::read_to_string(entry.path().join("stat")).ok()?;
            let parent = stat.rsplit_once(") ")?.1.split(' ').nth(1)?.parse().ok()?;
            let pages: u64 = std::fs::read_to_string(entry.path().join("statm"))
                .ok()?
                .split(' ')
                .nth(1)?
                .parse()
                .ok()?;
            let command = std::fs::read_to_string(entry.path().join("cmdline")).unwrap_or_default();
            Some((pid, parent, pages * page, command))
        })
        .collect();
    let mut family = vec![std::process::id()];
    let mut index = 0;
    while index < family.len() {
        let parent = family[index];
        family.extend(processes.iter().filter(|p| p.1 == parent).map(|p| p.0));
        index += 1;
    }
    for (pid, _, bytes, command) in &processes {
        if !family.contains(pid) {
            continue;
        }
        let role = if *pid == std::process::id() {
            "app"
        } else {
            role_of(command)
        };
        // Sandboxing helpers and the like are not worth a row.
        if role == "other" && *bytes < 16 << 20 {
            continue;
        }
        match usage.roles.iter_mut().find(|entry| entry.role == role) {
            Some(entry) => {
                entry.bytes += bytes;
                entry.processes += 1;
            }
            None => usage.roles.push(RoleUsage {
                role,
                bytes: *bytes,
                processes: 1,
            }),
        }
    }
    usage
}

/// The worst-case memory a llama.cpp model needs with `context` tokens.
pub(crate) fn model_estimate(path: &Path, context: u32) -> Option<u64> {
    let file = std::fs::metadata(path).ok()?.len();
    let per_token = kv_bytes_per_token(path).unwrap_or(FALLBACK_KV_BYTES_PER_TOKEN);
    #[allow(
        clippy::cast_possible_truncation,
        clippy::cast_sign_loss,
        clippy::cast_precision_loss
    )]
    let weights = (file as f64 * WEIGHT_FACTOR) as u64;
    Some(weights + per_token * u64::from(context))
}

/// Why `models` should not be loaded now, or `None` if they fit (or no
/// estimate can be made). `what` names the action for the message.
pub(crate) fn refusal_while_synthesizing(models: &[(&Path, u32)], what: &str) -> Option<String> {
    let needed: u64 = models
        .iter()
        .map(|(path, context)| model_estimate(path, *context))
        .sum::<Option<u64>>()?;
    let available = available_bytes()?;
    (needed > available).then(|| {
        format!(
            "Speech is being prepared, and {what} could need up to {} of memory; {} is free. \
             Try again when the speech is ready, or choose a smaller model or context.",
            gib(needed),
            gib(available)
        )
    })
}

fn gib(bytes: u64) -> String {
    #[allow(clippy::cast_precision_loss)]
    let value = bytes as f64 / f64::from(1u32 << 30);
    format!("{value:.1} GB")
}

/// The f16 KV cache per token of context: layers × KV heads × (key + value
/// size) × 2 bytes, from the GGUF header.
pub(crate) fn kv_bytes_per_token(path: &Path) -> Option<u64> {
    let header = read_header(path)?;
    let arch = header.text("general.architecture")?;
    let number = |key: &str| header.number(&format!("{arch}.{key}"));
    let layers = number("block_count")?;
    let heads = number("attention.head_count")?;
    let kv_heads = number("attention.head_count_kv").unwrap_or(heads);
    let head_size = number("embedding_length")?.checked_div(heads)?;
    let key = number("attention.key_length").unwrap_or(head_size);
    let value = number("attention.value_length").unwrap_or(head_size);
    layers
        .checked_mul(kv_heads)?
        .checked_mul(key.checked_add(value)?)?
        .checked_mul(2)
}

/// The scalar metadata of a GGUF file (arrays are skipped).
#[derive(Default)]
struct Header {
    numbers: Vec<(String, u64)>,
    texts: Vec<(String, String)>,
}

impl Header {
    fn number(&self, key: &str) -> Option<u64> {
        self.numbers
            .iter()
            .find(|(name, _)| name == key)
            .map(|(_, value)| *value)
    }

    fn text(&self, key: &str) -> Option<&str> {
        self.texts
            .iter()
            .find(|(name, _)| name == key)
            .map(|(_, value)| value.as_str())
    }
}

/// Strings and arrays longer than this are not a real header.
const MAX_STRING: u64 = 1 << 20;
const MAX_KEYS: u64 = 1 << 16;

fn read_header(path: &Path) -> Option<Header> {
    let mut reader = BufReader::new(File::open(path).ok()?);
    let mut magic = [0u8; 4];
    reader.read_exact(&mut magic).ok()?;
    if &magic != b"GGUF" {
        return None;
    }
    let version = read_u32(&mut reader)?;
    if !(2..=3).contains(&version) {
        return None;
    }
    let _tensors = read_u64(&mut reader)?;
    let keys = read_u64(&mut reader)?;
    if keys > MAX_KEYS {
        return None;
    }
    let mut header = Header::default();
    for _ in 0..keys {
        let key = read_string(&mut reader)?;
        let kind = read_u32(&mut reader)?;
        match kind {
            // Unsigned and signed integers of each width.
            0..=5 | 10 | 11 => {
                let value = read_integer(&mut reader, kind)?;
                header.numbers.push((key, value));
            }
            8 => {
                let value = read_string(&mut reader)?;
                header.texts.push((key, value));
            }
            9 => skip_array(&mut reader)?,
            _ => skip_value(&mut reader, kind)?,
        }
    }
    Some(header)
}

fn read_u32(reader: &mut impl Read) -> Option<u32> {
    let mut bytes = [0u8; 4];
    reader.read_exact(&mut bytes).ok()?;
    Some(u32::from_le_bytes(bytes))
}

fn read_u64(reader: &mut impl Read) -> Option<u64> {
    let mut bytes = [0u8; 8];
    reader.read_exact(&mut bytes).ok()?;
    Some(u64::from_le_bytes(bytes))
}

fn read_string(reader: &mut impl Read) -> Option<String> {
    let length = read_u64(reader)?;
    if length > MAX_STRING {
        return None;
    }
    let mut bytes = vec![0u8; usize::try_from(length).ok()?];
    reader.read_exact(&mut bytes).ok()?;
    String::from_utf8(bytes).ok()
}

/// An integer value; negative ones are not counts and read as `None`.
fn read_integer(reader: &mut impl Read, kind: u32) -> Option<u64> {
    let width = value_width(kind)?;
    let mut bytes = [0u8; 8];
    reader.read_exact(&mut bytes[..width]).ok()?;
    let signed = matches!(kind, 1 | 3 | 5 | 11);
    let negative = signed && bytes[width - 1] & 0x80 != 0;
    (!negative).then(|| u64::from_le_bytes(bytes))
}

/// The size of a fixed-width value type.
fn value_width(kind: u32) -> Option<usize> {
    match kind {
        0 | 1 | 7 => Some(1),
        2 | 3 => Some(2),
        4..=6 => Some(4),
        10..=12 => Some(8),
        _ => None,
    }
}

fn skip_value(reader: &mut impl Read, kind: u32) -> Option<()> {
    if kind == 8 {
        let length = read_u64(reader)?;
        return skip(reader, length);
    }
    skip(reader, u64::try_from(value_width(kind)?).ok()?)
}

fn skip_array(reader: &mut impl Read) -> Option<()> {
    let kind = read_u32(reader)?;
    let count = read_u64(reader)?;
    match kind {
        // An array of strings (a tokenizer's vocabulary): each has a length.
        8 => (0..count).try_for_each(|_| {
            let length = read_u64(reader)?;
            (length <= MAX_STRING).then_some(())?;
            skip(reader, length)
        }),
        _ => skip(
            reader,
            count.checked_mul(u64::try_from(value_width(kind)?).ok()?)?,
        ),
    }
}

fn skip(reader: &mut impl Read, length: u64) -> Option<()> {
    let copied = std::io::copy(&mut reader.take(length), &mut std::io::sink()).ok()?;
    (copied == length).then_some(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A minimal GGUF v3 header with the given scalar and array metadata.
    fn gguf(entries: &[(&str, u32, Vec<u8>)]) -> Vec<u8> {
        let mut bytes = b"GGUF".to_vec();
        bytes.extend(3u32.to_le_bytes());
        bytes.extend(0u64.to_le_bytes());
        bytes.extend((entries.len() as u64).to_le_bytes());
        for (key, kind, value) in entries {
            bytes.extend((key.len() as u64).to_le_bytes());
            bytes.extend(key.as_bytes());
            bytes.extend(kind.to_le_bytes());
            bytes.extend(value);
        }
        bytes
    }

    fn text(value: &str) -> Vec<u8> {
        let mut bytes = (value.len() as u64).to_le_bytes().to_vec();
        bytes.extend(value.as_bytes());
        bytes
    }

    #[test]
    fn the_kv_cache_size_comes_from_the_header() {
        // Llama 3.2 3B: 28 layers, 24 heads (8 for keys and values), 3,072 wide.
        let mut vocabulary = 8u32.to_le_bytes().to_vec();
        vocabulary.extend(2u64.to_le_bytes());
        vocabulary.extend(text("<s>"));
        vocabulary.extend(text("hello"));
        let mut scores = 6u32.to_le_bytes().to_vec();
        scores.extend(2u64.to_le_bytes());
        scores.extend([0u8; 8]);
        let header = gguf(&[
            ("general.architecture", 8, text("llama")),
            ("tokenizer.ggml.tokens", 9, vocabulary),
            ("tokenizer.ggml.scores", 9, scores),
            ("llama.block_count", 4, 28u32.to_le_bytes().to_vec()),
            ("llama.embedding_length", 4, 3072u32.to_le_bytes().to_vec()),
            (
                "llama.attention.head_count",
                4,
                24u32.to_le_bytes().to_vec(),
            ),
            (
                "llama.attention.head_count_kv",
                4,
                8u32.to_le_bytes().to_vec(),
            ),
            ("general.file_type", 4, 15u32.to_le_bytes().to_vec()),
        ]);
        let path = std::env::temp_dir().join(format!("sonara-gguf-{}.gguf", crate::make_job_id()));
        std::fs::write(&path, &header).unwrap();
        // 28 × 8 × (128 + 128) × 2 bytes: the 0.109 MiB a token measured.
        assert_eq!(kv_bytes_per_token(&path), Some(114_688));
        let file = header.len() as u64;
        assert_eq!(
            model_estimate(&path, 4096),
            Some((file as f64 * WEIGHT_FACTOR) as u64 + 114_688 * 4096)
        );
        std::fs::remove_file(&path).unwrap();
    }

    #[test]
    fn a_file_that_is_not_gguf_has_no_header() {
        let path = std::env::temp_dir().join(format!("sonara-gguf-{}.gguf", crate::make_job_id()));
        std::fs::write(&path, b"not a model at all").unwrap();
        assert_eq!(kv_bytes_per_token(&path), None);
        // The file size still gives an estimate, with the largest KV cache.
        assert_eq!(
            model_estimate(&path, 1000),
            Some((18.0 * WEIGHT_FACTOR) as u64 + FALLBACK_KV_BYTES_PER_TOKEN * 1000)
        );
        std::fs::remove_file(&path).unwrap();
        // A header that claims an absurd string length is refused.
        let mut bad = b"GGUF".to_vec();
        bad.extend(3u32.to_le_bytes());
        bad.extend(0u64.to_le_bytes());
        bad.extend(1u64.to_le_bytes());
        bad.extend(u64::MAX.to_le_bytes());
        std::fs::write(&path, bad).unwrap();
        assert_eq!(kv_bytes_per_token(&path), None);
        std::fs::remove_file(&path).unwrap();
    }

    #[test]
    fn processes_are_named_by_what_they_run() {
        assert_eq!(
            role_of("/usr/bin/python3\0/app/piper_worker.py\0voice.onnx"),
            "voice"
        );
        assert_eq!(
            role_of("/usr/bin/python3\0/app/sonara.py\0read\0a.pdf"),
            "speech"
        );
        assert_eq!(
            role_of("/usr/bin/python3\0/app/llm_client.py\0worker"),
            "assistant"
        );
        assert_eq!(role_of("/usr/bin/llama-server\0-m\0x.gguf"), "llama-server");
        assert_eq!(
            role_of("/usr/lib/webkitgtk-6.0/WebKitWebProcess\x0013"),
            "window"
        );
        assert_eq!(role_of("bwrap\0--args"), "other");
    }

    #[test]
    #[cfg(target_os = "linux")]
    fn this_process_is_counted() {
        let usage = usage();
        assert!(usage.available_bytes.is_some_and(|bytes| bytes > 0));
        let app = usage.roles.iter().find(|role| role.role == "app").unwrap();
        assert!(app.bytes > 0);
    }

    #[test]
    fn available_memory_is_read_from_meminfo() {
        let meminfo =
            "MemTotal:       23692672 kB\nMemFree:  100 kB\nMemAvailable:   14020352 kB\n";
        assert_eq!(parse_mem_available(meminfo), Some(14_020_352 * 1024));
        assert_eq!(parse_mem_available("MemTotal: 1 kB\n"), None);
    }

    #[test]
    #[ignore = "needs a GGUF model; set SONARA_TEST_GGUF"]
    fn estimates_a_real_model() {
        let path = std::path::PathBuf::from(std::env::var("SONARA_TEST_GGUF").unwrap());
        let per_token = kv_bytes_per_token(&path).unwrap();
        let estimate = model_estimate(&path, 4096).unwrap();
        eprintln!(
            "{}: {per_token} bytes a token, {} at 4,096 tokens",
            path.display(),
            gib(estimate)
        );
    }
}

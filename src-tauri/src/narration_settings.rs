//! The pronunciation dictionary and engine-specific synthesis settings
//! (ROADMAP Phase 11.A and 11.C).
//!
//! The dictionary is a JSON file in the app's data directory, in the format
//! `narration.py` reads (`--pronunciations`). It is validated here with the
//! same rules so the Settings editor can show a problem when saving, rather
//! than the next reading failing. Engine settings arrive with each reading
//! and become `sonara.py read` flags; each engine has its own, never shared.

use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::{Path, PathBuf};

use crate::session::atomic_write_json;

pub(crate) const DICTIONARY_FILE: &str = "pronunciations.json";
const DICTIONARY_VERSION: u32 = 1;
const MAX_ENTRIES: usize = 2000;
const MAX_TEXT: usize = 200;
const MAX_DICTIONARY_BYTES: u64 = 2 * 1024 * 1024;

#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq)]
pub(crate) struct PronunciationEntry {
    pub(crate) id: String,
    pub(crate) source: String,
    pub(crate) spoken: String,
    #[serde(default)]
    pub(crate) language: String,
    #[serde(default)]
    pub(crate) case_sensitive: bool,
}

#[derive(Deserialize, Serialize)]
struct DictionaryFile {
    version: u32,
    entries: Vec<PronunciationEntry>,
}

pub(crate) fn dictionary_path(app_data: &Path) -> PathBuf {
    app_data.join(DICTIONARY_FILE)
}

/// The saved entries; a missing file is an empty dictionary.
pub(crate) fn load_dictionary(app_data: &Path) -> Result<Vec<PronunciationEntry>, String> {
    let path = dictionary_path(app_data);
    match std::fs::metadata(&path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => {
            return Err(format!(
                "Could not read the pronunciation dictionary: {error}"
            ))
        }
        Ok(metadata) if metadata.len() > MAX_DICTIONARY_BYTES => {
            return Err("The pronunciation dictionary is larger than 2 MB.".to_owned())
        }
        Ok(_) => {}
    }
    let bytes = std::fs::read(&path)
        .map_err(|error| format!("Could not read the pronunciation dictionary: {error}"))?;
    let file: DictionaryFile = serde_json::from_slice(&bytes)
        .map_err(|error| format!("The pronunciation dictionary is not valid: {error}"))?;
    if file.version != DICTIONARY_VERSION {
        return Err("The pronunciation dictionary has an unsupported version.".to_owned());
    }
    validate_entries(&file.entries)?;
    Ok(file.entries)
}

/// Validate and save the entries; an empty list removes the file.
pub(crate) fn save_dictionary(
    app_data: &Path,
    entries: Vec<PronunciationEntry>,
) -> Result<Vec<PronunciationEntry>, String> {
    let entries: Vec<PronunciationEntry> = entries
        .into_iter()
        .map(|entry| PronunciationEntry {
            id: entry.id.trim().to_owned(),
            source: entry.source.trim().to_owned(),
            spoken: entry.spoken.trim().to_owned(),
            language: entry.language.trim().to_owned(),
            case_sensitive: entry.case_sensitive,
        })
        .collect();
    validate_entries(&entries)?;
    let path = dictionary_path(app_data);
    if entries.is_empty() {
        match std::fs::remove_file(&path) {
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
                return Err(format!(
                    "Could not clear the pronunciation dictionary: {error}"
                ))
            }
            _ => return Ok(entries),
        }
    }
    atomic_write_json(
        &path,
        &DictionaryFile {
            version: DICTIONARY_VERSION,
            entries: entries.clone(),
        },
    )?;
    Ok(entries)
}

/// The dictionary to pass to the worker, if it has any entries.
pub(crate) fn dictionary_for_worker(app_data: &Path) -> Option<PathBuf> {
    let path = dictionary_path(app_data);
    path.is_file().then_some(path)
}

fn valid_id(id: &str) -> bool {
    (1..=64).contains(&id.len())
        && id
            .chars()
            .all(|c| c.is_alphanumeric() || c == '.' || c == '-' || c == '_')
}

fn valid_language(language: &str) -> bool {
    if language.is_empty() {
        return true;
    }
    let (base, region) = match language.split_once('_') {
        Some((base, region)) => (base, Some(region)),
        None => (language, None),
    };
    (2..=3).contains(&base.len())
        && base.chars().all(|c| c.is_ascii_lowercase())
        && region.is_none_or(|region| {
            region.len() == 2 && region.chars().all(|c| c.is_ascii_uppercase())
        })
}

pub(crate) fn validate_entries(entries: &[PronunciationEntry]) -> Result<(), String> {
    if entries.len() > MAX_ENTRIES {
        return Err(format!(
            "The dictionary can hold at most {MAX_ENTRIES} words."
        ));
    }
    let mut ids = HashSet::new();
    let mut words = HashSet::new();
    for (index, entry) in entries.iter().enumerate() {
        let row = index + 1;
        if !valid_id(&entry.id) {
            return Err(format!("Entry {row} has an invalid id."));
        }
        if entry.source.trim().is_empty() || entry.spoken.trim().is_empty() {
            return Err(format!("Entry {row} needs both a word and how to say it."));
        }
        if entry.source.chars().count() > MAX_TEXT || entry.spoken.chars().count() > MAX_TEXT {
            return Err(format!("Entry {row} is longer than {MAX_TEXT} characters."));
        }
        if !valid_language(&entry.language) {
            return Err(format!(
                "Entry {row}: the language must look like \"en\" or \"en_GB\", or be empty for every language."
            ));
        }
        if !ids.insert(entry.id.clone()) {
            return Err(format!("Entry {row} repeats an id."));
        }
        let word = entry
            .source
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase();
        if !words.insert((word, entry.language.to_lowercase())) {
            return Err(format!(
                "\"{}\" is listed twice for the same language.",
                entry.source
            ));
        }
    }
    Ok(())
}

/// Engine-specific settings for one reading. `None` keeps the voice's own
/// value; Piper fields are ignored for Kokoro and the other way round.
#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct EngineSettings {
    pub(crate) piper_length_scale: Option<f64>,
    pub(crate) piper_noise_scale: Option<f64>,
    pub(crate) piper_noise_w: Option<f64>,
    pub(crate) kokoro_sentence_pause: Option<f64>,
    pub(crate) kokoro_clause_pause: Option<f64>,
    pub(crate) kokoro_joins: Option<String>,
    pub(crate) kokoro_grouping: Option<String>,
    pub(crate) sentence_pauses: Option<String>,
}

fn in_range(name: &str, value: Option<f64>, low: f64, high: f64) -> Result<(), String> {
    match value {
        Some(value) if !(value.is_finite() && (low..=high).contains(&value)) => {
            Err(format!("{name} must be between {low} and {high}."))
        }
        _ => Ok(()),
    }
}

impl EngineSettings {
    pub(crate) fn validate(&self) -> Result<(), String> {
        in_range("Piper tempo", self.piper_length_scale, 0.5, 2.0)?;
        in_range("Piper voice variation", self.piper_noise_scale, 0.0, 1.0)?;
        in_range("Piper rhythm variation", self.piper_noise_w, 0.0, 1.0)?;
        in_range(
            "Kokoro sentence pause",
            self.kokoro_sentence_pause,
            0.0,
            1.5,
        )?;
        in_range("Kokoro comma pause", self.kokoro_clause_pause, 0.0, 1.0)?;
        if let Some(joins) = &self.kokoro_joins {
            if !["batch", "continuous"].contains(&joins.as_str()) {
                return Err("Choose batch or continuous Kokoro joins.".to_owned());
            }
        }
        if let Some(grouping) = &self.kokoro_grouping {
            if !["off", "on"].contains(&grouping.as_str()) {
                return Err("Kokoro grouping must be off or on.".to_owned());
            }
        }
        if let Some(style) = &self.sentence_pauses {
            if !["fixed", "punctuation"].contains(&style.as_str()) {
                return Err("Choose a fixed or punctuation sentence pause style.".to_owned());
            }
        }
        Ok(())
    }

    /// `sonara.py read` flags for `engine`.
    pub(crate) fn worker_args(&self, engine: &str) -> Vec<String> {
        let mut args = Vec::new();
        let mut number = |flag: &str, value: Option<f64>| {
            if let Some(value) = value {
                args.push(flag.to_owned());
                args.push(value.to_string());
            }
        };
        if engine == "kokoro" {
            number("--kokoro-sentence-pause", self.kokoro_sentence_pause);
            number("--kokoro-clause-pause", self.kokoro_clause_pause);
        } else {
            number("--piper-length-scale", self.piper_length_scale);
            number("--piper-noise-scale", self.piper_noise_scale);
            number("--piper-noise-w", self.piper_noise_w);
        }
        if engine == "kokoro" {
            if let Some(joins) = &self.kokoro_joins {
                args.push("--kokoro-joins".to_owned());
                args.push(joins.clone());
            }
            if let Some(grouping) = &self.kokoro_grouping {
                args.push("--kokoro-grouping".to_owned());
                args.push(grouping.clone());
            }
        }
        if let Some(style) = &self.sentence_pauses {
            args.push("--sentence-pauses".to_owned());
            args.push(style.clone());
        }
        args
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(id: &str, source: &str, spoken: &str, language: &str) -> PronunciationEntry {
        PronunciationEntry {
            id: id.to_owned(),
            source: source.to_owned(),
            spoken: spoken.to_owned(),
            language: language.to_owned(),
            case_sensitive: false,
        }
    }

    #[test]
    fn dictionary_round_trips_and_an_empty_one_removes_the_file() {
        let dir = std::env::temp_dir().join(format!("sonara-dictionary-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert!(load_dictionary(&dir).unwrap().is_empty());
        assert!(dictionary_for_worker(&dir).is_none());
        let saved = save_dictionary(&dir, vec![entry("a", " Siobhan ", "shiv-AWN", "en")]).unwrap();
        assert_eq!(saved[0].source, "Siobhan");
        assert_eq!(load_dictionary(&dir).unwrap(), saved);
        assert!(dictionary_for_worker(&dir).is_some());
        save_dictionary(&dir, Vec::new()).unwrap();
        assert!(dictionary_for_worker(&dir).is_none());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn invalid_entries_are_refused_with_a_reason() {
        for entries in [
            vec![entry("a", "", "x", "")],
            vec![entry("a b", "x", "y", "")],
            vec![entry("a", "x", "y", "English")],
            vec![entry("a", "x", "y", "en_gb")],
            vec![entry("a", "x", "y", ""), entry("a", "z", "y", "")],
            vec![entry("a", "Word", "y", "en"), entry("b", "word", "z", "en")],
        ] {
            assert!(validate_entries(&entries).is_err(), "{entries:?}");
        }
        // The same word may have different pronunciations per language.
        assert!(
            validate_entries(&[entry("a", "Word", "y", "en"), entry("b", "word", "z", "fr")])
                .is_ok()
        );
    }

    #[test]
    fn engine_settings_become_flags_for_their_own_engine_only() {
        let settings = EngineSettings {
            piper_noise_w: Some(0.4),
            kokoro_sentence_pause: Some(0.3),
            kokoro_joins: Some("continuous".to_owned()),
            kokoro_grouping: Some("on".to_owned()),
            sentence_pauses: Some("punctuation".to_owned()),
            ..EngineSettings::default()
        };
        settings.validate().unwrap();
        assert_eq!(
            settings.worker_args("piper"),
            ["--piper-noise-w", "0.4", "--sentence-pauses", "punctuation"]
        );
        assert_eq!(
            settings.worker_args("kokoro"),
            [
                "--kokoro-sentence-pause",
                "0.3",
                "--kokoro-joins",
                "continuous",
                "--kokoro-grouping",
                "on",
                "--sentence-pauses",
                "punctuation"
            ]
        );
        for bad in [
            EngineSettings {
                piper_noise_scale: Some(1.5),
                ..EngineSettings::default()
            },
            EngineSettings {
                piper_length_scale: Some(f64::NAN),
                ..EngineSettings::default()
            },
            EngineSettings {
                kokoro_joins: Some("stream".to_owned()),
                ..EngineSettings::default()
            },
            EngineSettings {
                kokoro_grouping: Some("yes".to_owned()),
                ..EngineSettings::default()
            },
            EngineSettings {
                sentence_pauses: Some("slow".to_owned()),
                ..EngineSettings::default()
            },
        ] {
            assert!(bad.validate().is_err());
        }
    }
}

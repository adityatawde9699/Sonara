//! The app's own commands are declared here so that Tauri checks them
//! against the capabilities like plugin commands. Without this list Tauri
//! lets any page in the window call them, including a page the window was
//! navigated to (docs/SECURITY_REVIEW.md). Each must also be allowed in
//! `capabilities/default.json`; a command missing from either is refused.

const COMMANDS: &[&str] = &[
    "pick_document",
    "preview_narration",
    "get_pronunciations",
    "save_pronunciations",
    "engine_controls",
    "current_session",
    "streaming_session",
    "start_reading",
    "cancel_reading",
    "load_progress",
    "save_progress",
    "list_voices",
    "list_kokoro_voices",
    "list_models",
    "install_model",
    "cancel_model_download",
    "get_reader_document",
    "render_pdf_page",
    "llm_test_connection",
    "llm_chat",
    "llm_summarize",
    "llm_cancel",
    "llama_server_status",
    "llama_server_executable",
    "llama_server_choose_executable",
    "llama_server_start",
    "llama_server_stop",
    "storage_usage",
    "memory_usage",
    "clear_cache",
    "llm_set_api_key",
    "llm_api_key_status",
    "llm_clear_api_key",
    "llm_model_status",
    "llm_discover_models",
    "llm_choose_model",
    "get_document_text",
    "list_library",
    "open_library_document",
    "remove_library_document",
    "clear_library",
    "desktop_settings",
    "desktop_update_settings",
    "desktop_set_autostart",
    "desktop_set_playing",
    "take_opened_document",
    "toggle_fullscreen",
    "notify_reading_finished",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("failed to run the Tauri build script");
}

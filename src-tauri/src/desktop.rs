//! Desktop integration: preferences, the tray, window visibility, documents
//! opened from outside Sonara (command line, Open With, a second launch, drag
//! and drop), notifications, launch at login and OS-wide shortcuts.
//!
//! Everything here runs in Rust. The webview receives events and calls a few
//! narrow commands; it never sends a path, a notification text or a
//! shortcut handler.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};

use crate::session::atomic_write_json;
use crate::{library, validate_document, with_library, AppState};

pub(crate) const SETTINGS_FILE: &str = "desktop-settings.json";
pub(crate) const SETTINGS_VERSION: u32 = 1;
/// Passed by the login item, so a login launch can stay in the tray.
pub(crate) const AUTOSTART_ARG: &str = "--autostart";
/// Start without showing the window (when the tray is available).
pub(crate) const MINIMIZED_ARG: &str = "--minimized";
const MAIN_WINDOW: &str = "main";

/// Things the tray, a global shortcut or the OS can ask the app to do.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub(crate) enum Action {
    ToggleWindow,
    PlayPause,
    NextPassage,
    PreviousPassage,
    OpenDocument,
    QuickSearch,
    OpenLibrary,
    OpenSettings,
    /// Pause if playing (the computer is about to sleep). Never bound to a key.
    Pause,
}

impl Action {
    /// Actions that can be bound to an OS-wide shortcut.
    pub(crate) const SHORTCUTS: [Action; 6] = [
        Action::ToggleWindow,
        Action::PlayPause,
        Action::NextPassage,
        Action::PreviousPassage,
        Action::OpenDocument,
        Action::QuickSearch,
    ];

    pub(crate) fn id(self) -> &'static str {
        match self {
            Action::ToggleWindow => "toggle-window",
            Action::PlayPause => "play-pause",
            Action::NextPassage => "next-passage",
            Action::PreviousPassage => "previous-passage",
            Action::OpenDocument => "open-document",
            Action::QuickSearch => "quick-search",
            Action::OpenLibrary => "open-library",
            Action::OpenSettings => "open-settings",
            Action::Pause => "pause",
        }
    }

    pub(crate) fn from_id(id: &str) -> Option<Action> {
        [
            Action::ToggleWindow,
            Action::PlayPause,
            Action::NextPassage,
            Action::PreviousPassage,
            Action::OpenDocument,
            Action::QuickSearch,
            Action::OpenLibrary,
            Action::OpenSettings,
            Action::Pause,
        ]
        .into_iter()
        .find(|action| action.id() == id)
    }

    pub(crate) fn description(self) -> &'static str {
        match self {
            Action::ToggleWindow => "Show or hide Sonara",
            Action::PlayPause => "Play or pause reading",
            Action::NextPassage => "Next passage",
            Action::PreviousPassage => "Previous passage",
            Action::OpenDocument => "Open a document",
            Action::QuickSearch => "Search the library",
            Action::OpenLibrary => "Open the library",
            Action::OpenSettings => "Open settings",
            Action::Pause => "Pause reading",
        }
    }

    /// Whether the window must be visible for the action to make sense.
    fn needs_window(self) -> bool {
        !matches!(
            self,
            Action::PlayPause
                | Action::Pause
                | Action::NextPassage
                | Action::PreviousPassage
                | Action::ToggleWindow
        )
    }

    fn default_shortcut(self) -> &'static str {
        match self {
            Action::ToggleWindow => "CommandOrControl+Alt+S",
            Action::PlayPause => "CommandOrControl+Alt+P",
            Action::NextPassage => "CommandOrControl+Alt+Period",
            Action::PreviousPassage => "CommandOrControl+Alt+Comma",
            Action::OpenDocument => "CommandOrControl+Alt+O",
            Action::QuickSearch => "CommandOrControl+Alt+F",
            Action::OpenLibrary | Action::OpenSettings | Action::Pause => "",
        }
    }
}

/// Desktop preferences, saved as versioned JSON beside the library.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub(crate) struct DesktopSettings {
    pub version: u32,
    /// Closing the window hides it to the tray instead of quitting.
    pub close_to_tray: bool,
    /// When launched at login, stay in the tray instead of opening the window.
    pub start_hidden_at_login: bool,
    /// Notify when a long task ends while Sonara is not in front.
    pub notifications: bool,
    /// OS-wide shortcuts are opt-in: they take keys from every other app.
    pub global_shortcuts: bool,
    /// Action id → accelerator ("CommandOrControl+Alt+P"); empty = unbound.
    pub shortcuts: BTreeMap<String, String>,
}

impl Default for DesktopSettings {
    fn default() -> Self {
        Self {
            version: SETTINGS_VERSION,
            close_to_tray: false,
            start_hidden_at_login: true,
            notifications: true,
            global_shortcuts: false,
            shortcuts: Action::SHORTCUTS
                .iter()
                .map(|action| (action.id().to_owned(), action.default_shortcut().to_owned()))
                .collect(),
        }
    }
}

impl DesktopSettings {
    /// The accelerator bound to `action`, if any.
    pub(crate) fn shortcut(&self, action: Action) -> Option<&str> {
        self.shortcuts
            .get(action.id())
            .map(String::as_str)
            .filter(|value| !value.is_empty())
    }
}

/// Read the settings file. A missing or unreadable file gives the defaults;
/// a file from a newer Sonara is refused so it is never overwritten.
pub(crate) fn load_settings(path: &Path) -> Result<DesktopSettings, String> {
    let bytes = match std::fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(DesktopSettings::default())
        }
        Err(error) => return Err(format!("Could not read desktop settings: {error}")),
    };
    let value: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|_| "Desktop settings are not valid JSON.".to_owned())?;
    if value
        .get("version")
        .and_then(serde_json::Value::as_u64)
        .is_some_and(|version| version > u64::from(SETTINGS_VERSION))
    {
        return Err("Desktop settings were saved by a newer version of Sonara.".to_owned());
    }
    let mut settings: DesktopSettings = serde_json::from_value(value)
        .map_err(|_| "Desktop settings have an unexpected shape.".to_owned())?;
    settings.version = SETTINGS_VERSION;
    // Keep every known action; drop unknown ones.
    let defaults = DesktopSettings::default();
    settings
        .shortcuts
        .retain(|id, _| Action::from_id(id).is_some_and(|a| Action::SHORTCUTS.contains(&a)));
    for (id, value) in defaults.shortcuts {
        settings.shortcuts.entry(id).or_insert(value);
    }
    validate_settings(&settings).map(|()| settings)
}

/// Check settings sent by the webview before they are saved or applied.
pub(crate) fn validate_settings(settings: &DesktopSettings) -> Result<(), String> {
    let mut seen: BTreeMap<String, String> = BTreeMap::new();
    for (id, accelerator) in &settings.shortcuts {
        let action = Action::from_id(id)
            .filter(|action| Action::SHORTCUTS.contains(action))
            .ok_or_else(|| format!("Unknown shortcut action: {id}"))?;
        if accelerator.is_empty() {
            continue;
        }
        let normalized = normalize_accelerator(accelerator)
            .map_err(|error| format!("{}: {error}", action.description()))?;
        if let Some(other_id) = seen.insert(normalized, id.clone()) {
            let other = Action::from_id(&other_id).map_or("Another shortcut", Action::description);
            return Err(format!(
                "{} and {} use the same shortcut.",
                other,
                action.description()
            ));
        }
    }
    Ok(())
}

/// Parse an accelerator and return a canonical form, used to compare two
/// bindings. A global shortcut must hold Ctrl, Alt or Super (Cmd), unless it
/// is a media or F13–F24 key, so it can never swallow ordinary typing.
pub(crate) fn normalize_accelerator(accelerator: &str) -> Result<String, String> {
    use tauri_plugin_global_shortcut::{Code, Modifiers, Shortcut};
    if accelerator.len() > 64 {
        return Err("the shortcut is too long.".to_owned());
    }
    let shortcut: Shortcut = accelerator
        .parse()
        .map_err(|_| format!("\"{accelerator}\" is not a shortcut Sonara understands."))?;
    let modifier_free = matches!(
        shortcut.key,
        Code::MediaPlayPause
            | Code::MediaPlay
            | Code::MediaPause
            | Code::MediaStop
            | Code::MediaTrackNext
            | Code::MediaTrackPrevious
            | Code::F13
            | Code::F14
            | Code::F15
            | Code::F16
            | Code::F17
            | Code::F18
            | Code::F19
            | Code::F20
            | Code::F21
            | Code::F22
            | Code::F23
            | Code::F24
    );
    if !modifier_free
        && !shortcut
            .mods
            .intersects(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SUPER | Modifiers::META)
    {
        return Err(
            "add Ctrl, Alt or Super so the shortcut does not interfere with typing.".to_owned(),
        );
    }
    Ok(shortcut.into_string())
}

// ── Runtime state ───────────────────────────────────────────────────

/// A shortcut as the settings screen shows it.
#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ShortcutStatus {
    pub action: String,
    pub description: String,
    pub accelerator: String,
    pub registered: bool,
    pub error: Option<String>,
}

/// A document opened from outside the webview, waiting to be shown.
#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct OpenedDocument {
    pub display_name: String,
    /// The library entry for this file, if it was prepared before.
    pub source_sha256: Option<String>,
    /// The document is the session already open.
    pub is_current: bool,
    /// Further dropped or passed files that were not opened.
    pub ignored: usize,
    /// Where it came from: "launch", "drop" or "instance".
    pub origin: &'static str,
}

#[derive(Default)]
pub(crate) struct Desktop {
    pub settings: Mutex<DesktopSettings>,
    settings_path: Mutex<Option<PathBuf>>,
    pub shortcut_status: Mutex<Vec<ShortcutStatus>>,
    /// Registered shortcut id → action.
    pub shortcut_actions: Mutex<BTreeMap<u32, Action>>,
    tray: Mutex<Option<TrayHandles>>,
    pub pending_open: Mutex<Option<OpenedDocument>>,
    pub window_state: crate::window_state::WindowStateStore,
    /// The latest open failure, for a webview that was not listening yet.
    pending_open_error: Mutex<Option<String>>,
    pub(crate) playing: AtomicBool,
    track_pending: AtomicBool,
    /// Set once the user has been told the window went to the tray.
    told_about_tray: AtomicBool,
    shut_down: AtomicBool,
}

#[derive(Clone)]
struct TrayHandles {
    // Keeps the icon alive.
    _icon: TrayIcon,
    toggle: MenuItem<tauri::Wry>,
    playback: MenuItem<tauri::Wry>,
    previous: MenuItem<tauri::Wry>,
    next: MenuItem<tauri::Wry>,
    document: MenuItem<tauri::Wry>,
}

impl Desktop {
    pub(crate) fn settings(&self) -> DesktopSettings {
        self.settings
            .lock()
            .map(|settings| settings.clone())
            .unwrap_or_default()
    }

    pub(crate) fn tray_available(&self) -> bool {
        self.tray.lock().map(|tray| tray.is_some()).unwrap_or(false)
    }

    /// Run the app-wide cleanup only once (window close and app exit both
    /// reach it).
    pub(crate) fn is_shutting_down(&self) -> bool {
        self.shut_down.load(Ordering::SeqCst)
    }

    pub(crate) fn begin_shutdown(&self) -> bool {
        !self.shut_down.swap(true, Ordering::SeqCst)
    }
}

pub(crate) fn init(app: &AppHandle, app_data: &Path) {
    let path = app_data.join(SETTINGS_FILE);
    let desktop = app.state::<Desktop>();
    let settings = load_settings(&path).unwrap_or_else(|error| {
        eprintln!("sonara: {error} Using default desktop settings.");
        DesktopSettings::default()
    });
    if let Ok(mut slot) = desktop.settings.lock() {
        *slot = settings;
    }
    if let Ok(mut slot) = desktop.settings_path.lock() {
        *slot = Some(path);
    }
    match build_tray(app) {
        Ok(handles) => {
            if let Ok(mut tray) = desktop.tray.lock() {
                *tray = Some(handles);
            }
        }
        // Without a tray (no status-notifier host), closing always quits.
        Err(error) => eprintln!("sonara: the system tray is unavailable: {error}"),
    }
    refresh_tray(app);
}

pub(crate) fn save_settings(app: &AppHandle, settings: DesktopSettings) -> Result<(), String> {
    validate_settings(&settings)?;
    let desktop = app.state::<Desktop>();
    let path = desktop
        .settings_path
        .lock()
        .map_err(|_| "Desktop settings are unavailable.".to_owned())?
        .clone()
        .ok_or_else(|| "Desktop settings are unavailable.".to_owned())?;
    // Never overwrite settings written by a newer Sonara.
    load_settings(&path)?;
    let settings = DesktopSettings {
        version: SETTINGS_VERSION,
        ..settings
    };
    atomic_write_json(&path, &settings)?;
    *desktop
        .settings
        .lock()
        .map_err(|_| "Desktop settings are unavailable.".to_owned())? = settings;
    Ok(())
}

// ── Window ──────────────────────────────────────────────────────────

pub(crate) fn main_window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window(MAIN_WINDOW)
}

pub(crate) fn show_window(app: &AppHandle) {
    if let Some(window) = main_window(app) {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
    refresh_tray(app);
}

pub(crate) fn hide_window(app: &AppHandle) {
    save_window(app);
    if let Some(window) = main_window(app) {
        let _ = window.hide();
    }
    refresh_tray(app);
}

fn window_shown(app: &AppHandle) -> bool {
    main_window(app)
        .map(|window| {
            window.is_visible().unwrap_or(false) && !window.is_minimized().unwrap_or(false)
        })
        .unwrap_or(false)
}

/// Whether Sonara is the window the user is looking at.
pub(crate) fn window_in_front(app: &AppHandle) -> bool {
    window_shown(app)
        && main_window(app)
            .and_then(|window| window.is_focused().ok())
            .unwrap_or(false)
}

pub(crate) fn toggle_window(app: &AppHandle) {
    if window_in_front(app) && app.state::<Desktop>().tray_available() {
        hide_window(app);
    } else if window_in_front(app) {
        if let Some(window) = main_window(app) {
            let _ = window.minimize();
        }
    } else {
        show_window(app);
    }
}

/// Close requested on the main window: hide it to the tray when the user
/// chose that and a tray exists to bring it back. Returns true when hidden.
pub(crate) fn close_to_tray(app: &AppHandle) -> bool {
    let desktop = app.state::<Desktop>();
    if !(desktop.settings().close_to_tray && desktop.tray_available()) {
        return false;
    }
    hide_window(app);
    if !desktop.told_about_tray.swap(true, Ordering::SeqCst) {
        let what = if desktop.playing.load(Ordering::SeqCst) {
            "Reading continues. "
        } else {
            ""
        };
        notify_always(
            app,
            "Sonara is still running",
            &format!("{what}Open it again or quit from the tray icon."),
        );
    }
    true
}

/// The window opens hidden (tauri.conf.json) so its saved size and position
/// are applied before it appears, with no flash at the default size. Show it unless this launch stays in the
/// tray.
pub(crate) fn show_on_launch(app: &AppHandle, args: &[String], app_data: &Path) {
    if let Some(window) = main_window(app) {
        crate::window_state::restore(&app.state::<Desktop>().window_state, &window, app_data);
        let stay_hidden = app.state::<Desktop>().tray_available()
            && (args.iter().any(|arg| arg == MINIMIZED_ARG)
                || (args.iter().any(|arg| arg == AUTOSTART_ARG)
                    && app.state::<Desktop>().settings().start_hidden_at_login));
        if !stay_hidden {
            let _ = window.show();
            let _ = window.set_focus();
        }
    }
    refresh_tray(app);
}

/// Record the window's size and position once a resize or move settles. The
/// webview is resized after the window, so reading it on the event itself
/// would record the size from before.
pub(crate) fn track_window_soon(app: &AppHandle) {
    let desktop = app.state::<Desktop>();
    if desktop.track_pending.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    let spawned = std::thread::Builder::new()
        .name("sonara-window-state".to_owned())
        .spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(300));
            app.state::<Desktop>()
                .track_pending
                .store(false, Ordering::SeqCst);
            track_window(&app);
        });
    if spawned.is_err() {
        desktop.track_pending.store(false, Ordering::SeqCst);
    }
}

/// Record the window's size and position now.
pub(crate) fn track_window(app: &AppHandle) {
    if let Some(window) = main_window(app) {
        crate::window_state::track(&app.state::<Desktop>().window_state, &window);
    }
}

/// Save the window's size and position to disk.
pub(crate) fn save_window(app: &AppHandle) {
    track_window(app);
    crate::window_state::save(&app.state::<Desktop>().window_state);
}

pub(crate) fn toggle_fullscreen(app: &AppHandle) -> Result<bool, String> {
    let window = main_window(app).ok_or_else(|| "The Sonara window is unavailable.".to_owned())?;
    let next = !window.is_fullscreen().unwrap_or(false);
    window
        .set_fullscreen(next)
        .map_err(|error| format!("Could not change full screen: {error}"))?;
    track_window(app);
    Ok(next)
}

// ── Actions ─────────────────────────────────────────────────────────

/// Carry out an action from the tray or a shortcut. Playback lives in the
/// webview, so those actions are forwarded to it as `desktop-action`.
pub(crate) fn dispatch(app: &AppHandle, action: Action) {
    if action == Action::ToggleWindow {
        toggle_window(app);
        return;
    }
    if action.needs_window() {
        show_window(app);
    }
    let _ = app.emit_to(MAIN_WINDOW, "desktop-action", action.id());
}

// ── Tray ────────────────────────────────────────────────────────────

/// Whether the status-notifier library the Linux tray needs can be loaded.
/// libappindicator-sys panics when it cannot (and release builds abort on a
/// panic), so Sonara checks first and runs without a tray instead.
#[cfg(target_os = "linux")]
fn tray_library_available() -> bool {
    [
        c"libayatana-appindicator3.so.1",
        c"libappindicator3.so.1",
        c"libayatana-appindicator3.so",
        c"libappindicator3.so",
    ]
    .iter()
    .any(|name| {
        // SAFETY: dlopen with a NUL-terminated name; the handle is closed
        // straight away. The library stays loaded only if something else
        // holds it.
        unsafe {
            let handle = libc::dlopen(name.as_ptr(), libc::RTLD_LAZY | libc::RTLD_LOCAL);
            if handle.is_null() {
                false
            } else {
                libc::dlclose(handle);
                true
            }
        }
    })
}

#[cfg(not(target_os = "linux"))]
fn tray_library_available() -> bool {
    true
}

fn build_tray(app: &AppHandle) -> tauri::Result<TrayHandles> {
    if !tray_library_available() {
        return Err(tauri::Error::Io(std::io::Error::other(
            "neither libayatana-appindicator3 nor libappindicator3 is installed",
        )));
    }
    let toggle = MenuItem::with_id(app, "tray-toggle", "Hide Sonara", true, None::<&str>)?;
    let document = MenuItem::with_id(
        app,
        "tray-document",
        "No document open",
        false,
        None::<&str>,
    )?;
    let playback = MenuItem::with_id(app, "tray-playback", "Play", false, None::<&str>)?;
    let next = MenuItem::with_id(app, "tray-next", "Next passage", false, None::<&str>)?;
    let previous = MenuItem::with_id(
        app,
        "tray-previous",
        "Previous passage",
        false,
        None::<&str>,
    )?;
    let open = MenuItem::with_id(
        app,
        "tray-open-document",
        "Open document…",
        true,
        None::<&str>,
    )?;
    let library = MenuItem::with_id(app, "tray-library", "Library", true, None::<&str>)?;
    let settings = MenuItem::with_id(app, "tray-settings", "Settings", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "tray-quit", "Quit Sonara", true, None::<&str>)?;
    let menu = Menu::with_items(
        app,
        &[
            &toggle,
            &PredefinedMenuItem::separator(app)?,
            &document,
            &playback,
            &previous,
            &next,
            &PredefinedMenuItem::separator(app)?,
            &open,
            &library,
            &settings,
            &PredefinedMenuItem::separator(app)?,
            &quit,
        ],
    )?;
    let mut builder = TrayIconBuilder::with_id("sonara")
        .tooltip("Sonara")
        .menu(&menu)
        // Windows and macOS: a left click shows the window, the menu is on
        // the right button. Linux status-notifier trays always show the menu.
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "tray-toggle" => {
                if window_shown(app) {
                    hide_window(app);
                } else {
                    show_window(app);
                }
            }
            "tray-playback" => dispatch(app, Action::PlayPause),
            "tray-next" => dispatch(app, Action::NextPassage),
            "tray-previous" => dispatch(app, Action::PreviousPassage),
            "tray-open-document" => dispatch(app, Action::OpenDocument),
            "tray-library" => dispatch(app, Action::OpenLibrary),
            "tray-settings" => dispatch(app, Action::OpenSettings),
            "tray-quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_window(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    let icon = builder.build(app)?;
    Ok(TrayHandles {
        _icon: icon,
        toggle,
        playback,
        previous,
        next,
        document,
    })
}

/// Bring the tray menu up to date with the window, the open document and
/// playback.
pub(crate) fn refresh_tray(app: &AppHandle) {
    let desktop = app.state::<Desktop>();
    if desktop.is_shutting_down() {
        return;
    }
    // Copy the handles and let go of the lock first: changing a menu item
    // or asking whether the window is shown waits for the main thread, and
    // the main thread takes this lock to remove the tray when Sonara quits.
    // Holding it across those calls deadlocked a SIGTERM that arrived as a
    // speech job ended.
    let Some(tray) = desktop.tray.lock().ok().and_then(|tray| tray.clone()) else {
        return;
    };
    let title = crate::listening_session(app.state::<AppState>().inner())
        .ok()
        .flatten()
        .map(|session| session.source_name);
    let playing = desktop.playing.load(Ordering::SeqCst);
    let _ = tray.toggle.set_text(if window_shown(app) {
        "Hide Sonara"
    } else {
        "Show Sonara"
    });
    let _ = tray.document.set_text(match &title {
        Some(title) => truncate(title, 60),
        None => "No document open".to_owned(),
    });
    let _ = tray.playback.set_enabled(title.is_some());
    let _ = tray.previous.set_enabled(title.is_some());
    let _ = tray.next.set_enabled(title.is_some());
    let _ = tray
        .playback
        .set_text(if playing { "Pause" } else { "Play" });
    let tooltip = match (&title, playing) {
        (Some(title), true) => format!("Sonara · reading {}", truncate(title, 60)),
        (Some(title), false) => format!("Sonara · paused · {}", truncate(title, 60)),
        _ => "Sonara".to_owned(),
    };
    let _ = tray._icon.set_tooltip(Some(tooltip));
}

/// The webview reports playback state changes.
pub(crate) fn set_playing(app: &AppHandle, playing: bool) {
    app.state::<Desktop>()
        .playing
        .store(playing, Ordering::SeqCst);
    crate::power::playing_changed(playing);
    refresh_tray(app);
}

fn truncate(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_owned();
    }
    let mut short: String = text.chars().take(limit - 1).collect();
    short.push('…');
    short
}

// ── Documents opened from outside ───────────────────────────────────

/// Paths in a command line: everything that is not a flag, resolved against
/// the directory the command ran in.
pub(crate) fn document_args(args: &[String], cwd: &Path) -> Vec<PathBuf> {
    args.iter()
        .skip(1)
        .filter(|arg| !arg.starts_with('-'))
        .map(|arg| {
            let arg = arg.strip_prefix("file://").map_or_else(
                || PathBuf::from(arg),
                |rest| PathBuf::from(percent_decode(rest)),
            );
            if arg.is_absolute() {
                arg
            } else {
                cwd.join(arg)
            }
        })
        .collect()
}

/// Decode `%XX` escapes in a file URI path.
fn percent_decode(text: &str) -> String {
    fn hex(byte: u8) -> Option<u8> {
        char::from(byte)
            .to_digit(16)
            .and_then(|value| u8::try_from(value).ok())
    }
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let (Some(high), Some(low)) = (hex(bytes[index + 1]), hex(bytes[index + 2])) {
                out.push(high << 4 | low);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// Select the first supported document among `paths`, as the picker would,
/// and tell the webview. Runs in Rust so paths never pass through the
/// webview.
pub(crate) fn open_external(app: &AppHandle, paths: Vec<PathBuf>, origin: &'static str) {
    if paths.is_empty() {
        return;
    }
    let result = select_external(app, &paths, origin);
    let desktop = app.state::<Desktop>();
    match result {
        Ok(opened) => {
            if let Ok(mut pending) = desktop.pending_open.lock() {
                *pending = Some(opened);
            }
            if let Ok(mut error) = desktop.pending_open_error.lock() {
                *error = None;
            }
        }
        Err(message) => {
            if let Ok(mut error) = desktop.pending_open_error.lock() {
                *error = Some(message);
            }
        }
    }
    show_window(app);
    // The webview takes the document (or the error) with `take_opened_document`.
    let _ = app.emit_to(MAIN_WINDOW, "document-opened", ());
}

fn select_external(
    app: &AppHandle,
    paths: &[PathBuf],
    origin: &'static str,
) -> Result<OpenedDocument, String> {
    let mut accepted = None;
    let mut ignored = 0;
    let mut first_error = None;
    for path in paths {
        if accepted.is_some() {
            ignored += 1;
            continue;
        }
        match validate_document(path) {
            Ok(canonical) => accepted = Some(canonical),
            Err(error) => {
                ignored += 1;
                first_error.get_or_insert(error);
            }
        }
    }
    let Some(canonical) = accepted else {
        return Err(first_error.unwrap_or_else(|| "Sonara cannot open that file.".to_owned()));
    };
    let state = app.state::<AppState>();
    let busy = state
        .active
        .lock()
        .map_err(|_| "Synthesis state is unavailable.".to_owned())?
        .is_some();
    if busy {
        return Err(
            "Sonara is preparing speech for another document. Cancel it before opening a new one."
                .to_owned(),
        );
    }
    let source_sha256 = with_library(app, |path| library::find_by_source_path(path, &canonical))
        .ok()
        .flatten();
    let current_sha = crate::listening_session(state.inner())
        .ok()
        .flatten()
        .map(|session| session.source_sha256);
    let is_current = source_sha256.is_some() && source_sha256 == current_sha;
    let display_name = canonical
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("Selected document")
        .to_owned();
    *state
        .selected_document
        .lock()
        .map_err(|_| "Document selection state is unavailable.".to_owned())? = Some(canonical);
    Ok(OpenedDocument {
        display_name,
        source_sha256,
        is_current,
        ignored,
        origin,
    })
}

/// The document (or the reason it could not be opened) waiting for the
/// webview, taken once.
pub(crate) fn take_opened(app: &AppHandle) -> Result<Option<OpenedDocument>, String> {
    let desktop = app.state::<Desktop>();
    if let Some(error) = desktop
        .pending_open_error
        .lock()
        .map_err(|_| "Desktop state is unavailable.".to_owned())?
        .take()
    {
        return Err(error);
    }
    let opened = desktop
        .pending_open
        .lock()
        .map_err(|_| "Desktop state is unavailable.".to_owned())?
        .take();
    Ok(opened)
}

/// Whether a drag over the window carries a document Sonara can open.
pub(crate) fn drag_has_document(paths: &[PathBuf]) -> bool {
    paths.iter().any(|path| {
        path.extension()
            .and_then(|extension| extension.to_str())
            .is_some_and(|extension| {
                crate::SUPPORTED_DOCUMENT_EXTENSIONS
                    .iter()
                    .any(|supported| extension.eq_ignore_ascii_case(supported))
            })
    })
}

// ── Notifications ───────────────────────────────────────────────────

/// Notify about the end of a long task, if the user wants notifications and
/// is not looking at Sonara already.
pub(crate) fn notify(app: &AppHandle, title: &str, body: &str) {
    if !app.state::<Desktop>().settings().notifications || window_in_front(app) {
        return;
    }
    notify_always(app, title, body);
}

fn notify_always(app: &AppHandle, title: &str, body: &str) {
    if !app.state::<Desktop>().settings().notifications {
        return;
    }
    use tauri_plugin_notification::NotificationExt;
    if let Err(error) = app.notification().builder().title(title).body(body).show() {
        eprintln!("sonara: could not show a notification: {error}");
    }
}

// ── Launch at login ─────────────────────────────────────────────────

pub(crate) fn autostart_enabled(app: &AppHandle) -> Result<bool, String> {
    use tauri_plugin_autostart::ManagerExt;
    app.autolaunch()
        .is_enabled()
        .map_err(|error| format!("Could not read the login item: {error}"))
}

pub(crate) fn set_autostart(app: &AppHandle, enabled: bool) -> Result<bool, String> {
    use tauri_plugin_autostart::ManagerExt;
    let manager = app.autolaunch();
    // auto-launch 0.5 creates only the last level of ~/.config/autostart, so
    // it fails for an account that has no ~/.config yet.
    #[cfg(target_os = "linux")]
    if enabled {
        if let Some(home) = std::env::var_os("HOME") {
            let directory = std::path::Path::new(&home).join(".config/autostart");
            std::fs::create_dir_all(&directory)
                .map_err(|error| format!("Could not create {}: {error}", directory.display()))?;
        }
    }
    let result = if enabled {
        manager.enable()
    } else {
        manager.disable()
    };
    result.map_err(|error| format!("Could not change the login item: {error}"))?;
    autostart_enabled(app)
}

// ── Shutdown ────────────────────────────────────────────────────────

pub(crate) fn shutdown(app: &AppHandle) {
    save_window(app);
    crate::shortcuts::unregister_all(app);
    if let Ok(mut tray) = app.state::<Desktop>().tray.lock() {
        // Remove the icon now rather than leaving it until process exit.
        tray.take();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!("sonara-desktop-{}", crate::make_job_id()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn missing_settings_give_safe_defaults() {
        let dir = temp_dir();
        let settings = load_settings(&dir.join(SETTINGS_FILE)).unwrap();
        // Nothing that changes how the app quits or takes keys is on by default.
        assert!(!settings.close_to_tray);
        assert!(!settings.global_shortcuts);
        assert!(settings.notifications);
        assert_eq!(
            settings.shortcut(Action::PlayPause),
            Some("CommandOrControl+Alt+P")
        );
        validate_settings(&settings).unwrap();
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn settings_round_trip_and_newer_versions_are_refused() {
        let dir = temp_dir();
        let path = dir.join(SETTINGS_FILE);
        let mut settings = DesktopSettings {
            close_to_tray: true,
            ..DesktopSettings::default()
        };
        settings
            .shortcuts
            .insert("play-pause".into(), "Alt+Shift+P".into());
        atomic_write_json(&path, &settings).unwrap();
        assert_eq!(load_settings(&path).unwrap(), settings);

        std::fs::write(&path, br#"{"version": 99, "closeToTray": true}"#).unwrap();
        assert!(load_settings(&path).unwrap_err().contains("newer version"));

        // An older file without newer fields keeps the defaults for them,
        // and unknown actions are dropped.
        std::fs::write(
            &path,
            br#"{"version": 1, "closeToTray": true, "shortcuts": {"launch-rockets": "Ctrl+R"}}"#,
        )
        .unwrap();
        let loaded = load_settings(&path).unwrap();
        assert!(loaded.close_to_tray);
        assert!(!loaded.shortcuts.contains_key("launch-rockets"));
        assert_eq!(
            loaded.shortcut(Action::ToggleWindow),
            Some("CommandOrControl+Alt+S")
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn shortcuts_need_a_modifier_and_must_not_collide() {
        assert!(normalize_accelerator("Space").is_err());
        assert!(normalize_accelerator("Shift+K").is_err());
        assert!(normalize_accelerator("Ctrl+Alt+Nonsense").is_err());
        assert!(normalize_accelerator("MediaPlayPause").is_ok());
        assert!(normalize_accelerator("Super+F").is_ok());
        assert_eq!(
            normalize_accelerator("ctrl+alt+p").unwrap(),
            normalize_accelerator("Control+Alt+P").unwrap()
        );

        let mut settings = DesktopSettings::default();
        settings
            .shortcuts
            .insert("next-passage".into(), "CommandOrControl+Alt+P".into());
        assert!(validate_settings(&settings)
            .unwrap_err()
            .contains("same shortcut"));

        settings
            .shortcuts
            .insert("next-passage".into(), String::new());
        validate_settings(&settings).unwrap();
        assert_eq!(settings.shortcut(Action::NextPassage), None);

        settings
            .shortcuts
            .insert("open-library".into(), "Ctrl+Alt+L".into());
        assert!(validate_settings(&settings).is_err());
    }

    #[test]
    fn command_line_documents_skip_flags_and_resolve_relative_paths() {
        let cwd = Path::new("/home/reader/papers");
        let args: Vec<String> = [
            "sonara-desktop",
            "--autostart",
            "notes.md",
            "/tmp/report.pdf",
            "file:///tmp/My%20Book.epub",
        ]
        .iter()
        .map(|arg| (*arg).to_owned())
        .collect();
        assert_eq!(
            document_args(&args, cwd),
            vec![
                PathBuf::from("/home/reader/papers/notes.md"),
                PathBuf::from("/tmp/report.pdf"),
                PathBuf::from("/tmp/My Book.epub"),
            ]
        );
        assert_eq!(percent_decode("a%2"), "a%2");
        assert_eq!(percent_decode("%é"), "%é");
        assert_eq!(percent_decode("%e2%80%a6"), "…");
    }

    #[test]
    fn drags_are_recognized_by_extension() {
        assert!(drag_has_document(&[
            PathBuf::from("/x/a.PNG"),
            PathBuf::from("/x/b.Epub")
        ]));
        assert!(!drag_has_document(&[
            PathBuf::from("/x/a.png"),
            PathBuf::from("/x/dir")
        ]));
    }

    #[test]
    fn long_titles_are_shortened_for_the_tray() {
        assert_eq!(truncate("short", 10), "short");
        assert_eq!(truncate("abcdefghijkl", 5), "abcd…");
    }
}

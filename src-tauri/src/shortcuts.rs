//! OS-wide shortcuts. They are opt-in and registered from Rust only.
//!
//! Windows, macOS and X11 use the global-shortcut plugin (RegisterHotKey,
//! Carbon hot keys, XGrabKey). A Wayland compositor does not let one client
//! grab keys for the whole desktop; X11 grabs reach Sonara only while an
//! XWayland window has focus. On Wayland, Sonara therefore asks the
//! desktop's GlobalShortcuts portal instead (see `portal.rs`), and the
//! desktop decides the final keys.

use tauri::plugin::TauriPlugin;
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

use crate::desktop::{self, Action, Desktop, ShortcutStatus};

pub(crate) fn plugin() -> TauriPlugin<Wry> {
    tauri_plugin_global_shortcut::Builder::new()
        .with_handler(|app, shortcut, event| {
            if event.state != ShortcutState::Pressed {
                return;
            }
            let action = app
                .state::<Desktop>()
                .shortcut_actions
                .lock()
                .ok()
                .and_then(|actions| actions.get(&shortcut.id()).copied());
            if let Some(action) = action {
                desktop::dispatch(app, action);
            }
        })
        .build()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "kebab-case")]
pub(crate) enum Backend {
    /// RegisterHotKey, Carbon or XGrabKey through the plugin.
    Native,
    /// The XDG GlobalShortcuts portal (Wayland).
    Portal,
}

/// Wayland sessions need the portal; GTK runs Sonara on Wayland unless
/// `GDK_BACKEND` forces X11.
pub(crate) fn backend() -> Backend {
    if is_wayland_session() {
        Backend::Portal
    } else {
        Backend::Native
    }
}

/// Whether Sonara's window is a Wayland client.
pub(crate) fn is_wayland_session() -> bool {
    cfg!(target_os = "linux") && is_wayland(|name| std::env::var(name).ok())
}

fn is_wayland(var: impl Fn(&str) -> Option<String>) -> bool {
    let wayland = var("WAYLAND_DISPLAY").is_some_and(|value| !value.is_empty());
    let forced_x11 = var("GDK_BACKEND").is_some_and(|value| value.trim().starts_with("x11"));
    wayland && !forced_x11
}

/// Register the shortcuts the settings ask for, replacing any registered
/// before, and record what happened to each.
pub(crate) fn apply(app: &AppHandle) -> Vec<ShortcutStatus> {
    let settings = app.state::<Desktop>().settings();
    let statuses = match backend() {
        Backend::Native => apply_native(app, &settings),
        Backend::Portal => crate::portal::apply(app, &settings),
    };
    if let Ok(mut slot) = app.state::<Desktop>().shortcut_status.lock() {
        *slot = statuses.clone();
    }
    statuses
}

fn apply_native(app: &AppHandle, settings: &desktop::DesktopSettings) -> Vec<ShortcutStatus> {
    let manager = app.global_shortcut();
    let _ = manager.unregister_all();
    let desktop = app.state::<Desktop>();
    let mut actions = std::collections::BTreeMap::new();
    let statuses = Action::SHORTCUTS
        .iter()
        .map(|&action| {
            let accelerator = settings.shortcut(action).unwrap_or_default().to_owned();
            let mut status = ShortcutStatus {
                action: action.id().to_owned(),
                description: action.description().to_owned(),
                accelerator: accelerator.clone(),
                registered: false,
                error: None,
            };
            if !settings.global_shortcuts || accelerator.is_empty() {
                return status;
            }
            match accelerator.parse::<Shortcut>() {
                Ok(shortcut) => match manager.register(shortcut) {
                    Ok(()) => {
                        actions.insert(shortcut.id(), action);
                        status.registered = true;
                    }
                    // Another application already owns it.
                    Err(error) => {
                        status.error = Some(format!("Not available: {error}"));
                    }
                },
                Err(error) => status.error = Some(format!("Not a valid shortcut: {error}")),
            }
            status
        })
        .collect();
    if let Ok(mut slot) = desktop.shortcut_actions.lock() {
        *slot = actions;
    }
    statuses
}

pub(crate) fn unregister_all(app: &AppHandle) {
    if let Some(manager) = app.try_state::<tauri_plugin_global_shortcut::GlobalShortcut<Wry>>() {
        let _ = manager.unregister_all();
    }
    crate::portal::close(app);
    if let Ok(mut actions) = app.state::<Desktop>().shortcut_actions.lock() {
        actions.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wayland_is_detected_unless_gtk_is_forced_onto_x11() {
        let env = |pairs: &'static [(&'static str, &'static str)]| {
            move |name: &str| {
                pairs
                    .iter()
                    .find(|(key, _)| *key == name)
                    .map(|(_, value)| (*value).to_owned())
            }
        };
        assert!(is_wayland(env(&[("WAYLAND_DISPLAY", "wayland-0")])));
        assert!(!is_wayland(env(&[
            ("WAYLAND_DISPLAY", "wayland-0"),
            ("GDK_BACKEND", "x11")
        ])));
        assert!(!is_wayland(env(&[("WAYLAND_DISPLAY", "")])));
        assert!(!is_wayland(env(&[("DISPLAY", ":0")])));
    }
}

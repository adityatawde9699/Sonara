//! The main window's size, position, and maximized and full-screen state,
//! saved between launches.
//!
//! The size saved is the webview's, in logical pixels. On Wayland with
//! GTK's client-side decorations, a mapped window reports its whole
//! allocation, header bar and shadow included, as its inner size, so
//! restoring that figure grew the window by its decoration on every launch.
//! The webview's size is the content alone, on every platform. Logical
//! units keep the size right when the window moves to a display with
//! another scale.
//!
//! Wayland does not let a client place its window or read its position,
//! so the position is restored only where the platform reports one.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use tauri::{LogicalSize, Monitor, PhysicalPosition, PhysicalSize, WebviewWindow};

use crate::session::atomic_write_json;

pub(crate) const STATE_FILE: &str = "window-state.json";
const STATE_VERSION: u32 = 1;
/// tauri.conf.json's minimum size.
const MIN_WIDTH: f64 = 640.0;
const MIN_HEIGHT: f64 = 520.0;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct WindowState {
    pub version: u32,
    /// Content size in logical pixels, while neither maximized nor full screen.
    pub width: f64,
    pub height: f64,
    /// Outer position in physical pixels, where the platform reports one.
    pub x: Option<i32>,
    pub y: Option<i32>,
    pub maximized: bool,
    pub fullscreen: bool,
}

#[derive(Default)]
pub(crate) struct WindowStateStore {
    path: Mutex<Option<PathBuf>>,
    state: Mutex<Option<WindowState>>,
}

pub(crate) fn load(path: &Path) -> Option<WindowState> {
    let state: WindowState = serde_json::from_slice(&std::fs::read(path).ok()?).ok()?;
    let usable = state.version == STATE_VERSION
        && state.width.is_finite()
        && state.height.is_finite()
        && state.width >= 1.0
        && state.height >= 1.0;
    usable.then_some(state)
}

/// The size to open at: the saved size, no smaller than the window's
/// minimum and no larger than the display it opens on.
pub(crate) fn fit_size(
    state: &WindowState,
    work_area: Option<LogicalSize<f64>>,
) -> LogicalSize<f64> {
    let (max_width, max_height) = work_area.map_or((f64::MAX, f64::MAX), |area| {
        (area.width.max(MIN_WIDTH), area.height.max(MIN_HEIGHT))
    });
    LogicalSize::new(
        state.width.clamp(MIN_WIDTH, max_width),
        state.height.clamp(MIN_HEIGHT, max_height),
    )
}

/// Whether a window at `position` with `size` would show on one of the
/// displays (at least a corner of its title area on screen).
pub(crate) fn on_some_monitor(
    position: PhysicalPosition<i32>,
    size: PhysicalSize<u32>,
    monitors: &[(PhysicalPosition<i32>, PhysicalSize<u32>)],
) -> bool {
    // A strip along the top, where the title bar is, must be reachable.
    let grab = 48_i64;
    let (left, top) = (i64::from(position.x), i64::from(position.y));
    let right = left + i64::from(size.width);
    monitors.iter().any(|(origin, extent)| {
        let (m_left, m_top) = (i64::from(origin.x), i64::from(origin.y));
        let (m_right, m_bottom) = (
            m_left + i64::from(extent.width),
            m_top + i64::from(extent.height),
        );
        right - grab > m_left
            && left + grab < m_right
            && top + grab > m_top
            && top < m_bottom - grab
    })
}

fn monitor_rect(monitor: &Monitor) -> (PhysicalPosition<i32>, PhysicalSize<u32>) {
    (*monitor.position(), *monitor.size())
}

/// Apply the saved state to the hidden main window, before it is shown.
pub(crate) fn restore(store: &WindowStateStore, window: &WebviewWindow, app_data: &Path) {
    let path = app_data.join(STATE_FILE);
    let saved = load(&path);
    if let Ok(mut slot) = store.path.lock() {
        *slot = Some(path);
    }
    let Some(saved) = saved else {
        return;
    };
    let monitors: Vec<_> = window
        .available_monitors()
        .unwrap_or_default()
        .iter()
        .map(monitor_rect)
        .collect();
    let scale = window.scale_factor().unwrap_or(1.0);
    let position = saved
        .x
        .zip(saved.y)
        .map(|(x, y)| PhysicalPosition::new(x, y));
    // The display the window will open on: where it was, else the current one.
    let target = position
        .and_then(|position| {
            window
                .available_monitors()
                .ok()?
                .into_iter()
                .find(|monitor| {
                    let (origin, extent) = monitor_rect(monitor);
                    on_some_monitor(position, PhysicalSize::new(1, 1), &[(origin, extent)])
                })
        })
        .or_else(|| window.current_monitor().ok().flatten());
    let work_area = target.as_ref().map(|monitor| {
        let area = monitor.work_area();
        area.size.to_logical::<f64>(monitor.scale_factor())
    });
    let size = fit_size(&saved, work_area);
    let _ = window.set_size(size);
    if let Some(position) = position {
        let physical = size.to_physical::<u32>(scale);
        if on_some_monitor(position, physical, &monitors) {
            let _ = window.set_position(position);
        }
    }
    if saved.maximized {
        let _ = window.maximize();
    }
    if saved.fullscreen {
        let _ = window.set_fullscreen(true);
    }
    if let Ok(mut slot) = store.state.lock() {
        *slot = Some(saved);
    }
}

/// Record the window's current state. Size and position are kept from the
/// last time the window was neither maximized nor full screen, so leaving
/// those modes later returns to the right size.
pub(crate) fn track(store: &WindowStateStore, window: &WebviewWindow) {
    if window.is_minimized().unwrap_or(false) || !window.is_visible().unwrap_or(false) {
        return;
    }
    let maximized = window.is_maximized().unwrap_or(false);
    let fullscreen = window.is_fullscreen().unwrap_or(false);
    let Ok(mut slot) = store.state.lock() else {
        return;
    };
    let mut state = slot.clone().unwrap_or(WindowState {
        version: STATE_VERSION,
        width: 980.0,
        height: 720.0,
        x: None,
        y: None,
        maximized,
        fullscreen,
    });
    state.maximized = maximized;
    state.fullscreen = fullscreen;
    if !maximized && !fullscreen {
        let scale = window.scale_factor().unwrap_or(1.0);
        if let Ok(size) = window.as_ref().size() {
            let logical = size.to_logical::<f64>(scale);
            if logical.width >= 1.0 && logical.height >= 1.0 {
                state.width = logical.width.round();
                state.height = logical.height.round();
            }
        }
        // Wayland reports (0, 0) for every window; keep no position there.
        state.x = None;
        state.y = None;
        if !crate::shortcuts::is_wayland_session() {
            if let Ok(position) = window.outer_position() {
                state.x = Some(position.x);
                state.y = Some(position.y);
            }
        }
    }
    *slot = Some(state);
}

/// Write the last recorded state to disk.
pub(crate) fn save(store: &WindowStateStore) {
    let path = store.path.lock().ok().and_then(|path| path.clone());
    let state = store.state.lock().ok().and_then(|state| state.clone());
    if let (Some(path), Some(state)) = (path, state) {
        if let Err(error) = atomic_write_json(&path, &state) {
            eprintln!("sonara: could not save the window size: {error}");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(width: f64, height: f64) -> WindowState {
        WindowState {
            version: STATE_VERSION,
            width,
            height,
            x: Some(100),
            y: Some(80),
            maximized: false,
            fullscreen: false,
        }
    }

    #[test]
    fn saved_state_round_trips_and_bad_files_are_ignored() {
        let dir = std::env::temp_dir().join(format!("sonara-window-{}", crate::make_job_id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join(STATE_FILE);
        assert_eq!(load(&path), None);
        atomic_write_json(&path, &state(1200.0, 800.0)).unwrap();
        assert_eq!(load(&path), Some(state(1200.0, 800.0)));
        std::fs::write(&path, br#"{"version": 2, "width": 1, "height": 1}"#).unwrap();
        assert_eq!(load(&path), None);
        std::fs::write(&path, b"not json").unwrap();
        assert_eq!(load(&path), None);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn sizes_are_kept_within_the_minimum_and_the_display() {
        let display = Some(LogicalSize::new(1440.0, 900.0));
        assert_eq!(
            fit_size(&state(1200.0, 800.0), display),
            LogicalSize::new(1200.0, 800.0)
        );
        assert_eq!(
            fit_size(&state(3000.0, 2000.0), display),
            LogicalSize::new(1440.0, 900.0)
        );
        assert_eq!(
            fit_size(&state(200.0, 100.0), display),
            LogicalSize::new(MIN_WIDTH, MIN_HEIGHT)
        );
        // A display smaller than the minimum still gets the minimum.
        assert_eq!(
            fit_size(&state(900.0, 700.0), Some(LogicalSize::new(600.0, 400.0))),
            LogicalSize::new(MIN_WIDTH, MIN_HEIGHT)
        );
        assert_eq!(
            fit_size(&state(5000.0, 5000.0), None),
            LogicalSize::new(5000.0, 5000.0)
        );
    }

    #[test]
    fn a_position_on_a_disconnected_display_is_not_restored() {
        let monitors = [
            (PhysicalPosition::new(0, 0), PhysicalSize::new(1920, 1080)),
            (
                PhysicalPosition::new(1920, 0),
                PhysicalSize::new(2560, 1440),
            ),
        ];
        let size = PhysicalSize::new(1000, 700);
        assert!(on_some_monitor(
            PhysicalPosition::new(100, 100),
            size,
            &monitors
        ));
        assert!(on_some_monitor(
            PhysicalPosition::new(3000, 200),
            size,
            &monitors
        ));
        // Off every display, or with only the title bar's edge showing.
        assert!(!on_some_monitor(
            PhysicalPosition::new(5000, 100),
            size,
            &monitors
        ));
        assert!(!on_some_monitor(
            PhysicalPosition::new(100, 1070),
            size,
            &monitors
        ));
        assert!(!on_some_monitor(
            PhysicalPosition::new(-990, 100),
            size,
            &monitors
        ));
        assert!(!on_some_monitor(PhysicalPosition::new(100, 100), size, &[]));
    }
}

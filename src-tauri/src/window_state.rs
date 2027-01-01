//! Remembers the main window's size, position and maximized state between runs.
//!
//! `tauri-plugin-window-state` is not a dependency here, so this module does
//! the same job with a small JSON file in the app data folder. It is
//! deliberately forgiving: a missing, corrupt or off-screen record simply falls
//! back to the size declared in `tauri.conf.json`.

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use tauri::window::Window;
use tauri::webview::WebviewWindow;
use tauri::{AppHandle, Manager, Monitor, PhysicalPosition, PhysicalSize};

const FILE: &str = "window-state.json";
const LOGICAL_MIN_WIDTH: u32 = 980;
const LOGICAL_MIN_HEIGHT: u32 = 680;
// A saved position is only reused when at least this much of the window would
// still be visible on a connected monitor.
const VISIBLE_MARGIN: i32 = 120;

#[derive(Clone, Copy, Deserialize, Serialize)]
pub struct Saved {
    pub width: u32,
    pub height: u32,
    pub x: i32,
    pub y: i32,
    pub maximized: bool,
}

/// Serialises writes so a burst of resize events cannot interleave two saves.
fn write_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

fn state_path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_data_dir().ok().map(|dir| dir.join(FILE))
}

fn read(app: &AppHandle) -> Option<Saved> {
    let path = state_path(app)?;
    let text = fs::read_to_string(path).ok()?;
    let saved: Saved = serde_json::from_str(&text).ok()?;
    (saved.width >= 200 && saved.height >= 200).then_some(saved)
}

pub fn write(app: &AppHandle, saved: Saved) {
    let Some(path) = state_path(app) else { return };
    let Ok(_guard) = write_lock().lock() else { return };
    if let Some(parent) = path.parent() {
        if fs::create_dir_all(parent).is_err() {
            return;
        }
    }
    if let Ok(text) = serde_json::to_string(&saved) {
        let _ = fs::write(path, text);
    }
}

/// True when the saved position leaves enough of the window on a monitor that
/// is still connected. Monitors come and go, so an off-screen position must
/// never be restored blindly.
pub fn on_screen(window: &WebviewWindow, saved: &Saved) -> bool {
    let Ok(monitors) = window.available_monitors() else { return false };
    monitors.iter().any(|monitor| intersects(monitor, saved))
}

fn intersects(monitor: &Monitor, saved: &Saved) -> bool {
    let area = *monitor.size();
    let origin = *monitor.position();
    let left = saved.x.max(origin.x);
    let top = saved.y.max(origin.y);
    let right = (saved.x + saved.width as i32).min(origin.x + area.width as i32);
    let bottom = (saved.y + saved.height as i32).min(origin.y + area.height as i32);
    right - left >= VISIBLE_MARGIN && bottom - top >= VISIBLE_MARGIN
}

/// Clamps a saved size to the window's minimum so a tiny record cannot shrink
/// the app below its usable layout.
pub fn clamp_size(saved: &Saved, scale: f64) -> (u32, u32) {
    let min_width = (LOGICAL_MIN_WIDTH as f64 * scale).round() as u32;
    let min_height = (LOGICAL_MIN_HEIGHT as f64 * scale).round() as u32;
    (saved.width.max(min_width), saved.height.max(min_height))
}

/// Restores the saved geometry onto the main window. Safe to call once, after
/// the window exists.
pub fn restore(app: &AppHandle) {
    let Some(window) = app.get_webview_window("main") else { return };
    let Some(saved) = read(app) else { return };
    let scale = window.scale_factor().unwrap_or(1.0);
    let (width, height) = clamp_size(&saved, scale);
    let _ = window.set_size(PhysicalSize::new(width, height));
    if on_screen(&window, &saved) {
        let _ = window.set_position(PhysicalPosition::new(saved.x, saved.y));
    }
    if saved.maximized {
        let _ = window.maximize();
    }
}

/// Reads the current geometry and stores it. Called on a debounce while the
/// window is dragged or resized and once more when it is closing.
pub fn remember(window: &Window) {
    let maximized = window.is_maximized().unwrap_or(false);
    // While maximized, keep the restored ("normal") geometry instead of the
    // maximized bounds, otherwise un-maximizing later would fill the screen.
    let current = if maximized {
        None
    } else {
        match (window.inner_size(), window.outer_position()) {
            (Ok(size), Ok(position)) => Some((size, position)),
            _ => None,
        }
    };
    let app = window.app_handle();
    let (size, position) = match current {
        Some(pair) => pair,
        None => match read(app) {
            Some(prev) => (PhysicalSize::new(prev.width, prev.height), PhysicalPosition::new(prev.x, prev.y)),
            None => return,
        },
    };
    if size.width < 200 || size.height < 200 {
        return;
    }
    write(app, Saved { width: size.width, height: size.height, x: position.x, y: position.y, maximized });
}

/// Delay used to coalesce a burst of move/resize events into one write.
pub fn debounce() -> Duration {
    Duration::from_millis(600)
}

/// Queues a debounced save. A drag emits dozens of `Moved` events, so only the
/// last one in each burst reaches the disk.
pub fn schedule(window: &Window) {
    static PENDING: AtomicBool = AtomicBool::new(false);
    if PENDING.swap(true, Ordering::SeqCst) {
        return;
    }
    let target = window.clone();
    let delay = debounce();
    std::thread::spawn(move || {
        std::thread::sleep(delay);
        PENDING.store(false, Ordering::SeqCst);
        if target.is_minimized().unwrap_or(false) {
            return;
        }
        remember(&target);
    });
}

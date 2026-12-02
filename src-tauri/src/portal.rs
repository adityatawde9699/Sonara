//! OS-wide shortcuts on Wayland through the XDG GlobalShortcuts portal
//! (org.freedesktop.portal.GlobalShortcuts, GNOME 48+, KDE Plasma 5.27+).
//!
//! Sonara proposes its shortcuts with their preferred keys; the desktop shows
//! its own dialog, where the user confirms or changes them, and reports the
//! keys it bound. Presses arrive as `Activated` signals. One thread owns the
//! D-Bus connection and the portal session; closing the session releases
//! every shortcut.

#[cfg(target_os = "linux")]
pub(crate) use linux::{apply, close};

#[cfg(not(target_os = "linux"))]
pub(crate) fn apply(
    _app: &tauri::AppHandle,
    _settings: &crate::desktop::DesktopSettings,
) -> Vec<crate::desktop::ShortcutStatus> {
    Vec::new()
}

#[cfg(not(target_os = "linux"))]
pub(crate) fn close(_app: &tauri::AppHandle) {}

/// The XDG shortcut-trigger form ("CTRL+ALT+p") of an accelerator, when its
/// key has a well-known keysym name. `None` lets the desktop ask the user.
// Only the Linux portal backend registers shortcuts by their XDG trigger.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
pub(crate) fn xdg_trigger(accelerator: &str) -> Option<String> {
    use tauri_plugin_global_shortcut::{Code, Modifiers, Shortcut};
    let shortcut: Shortcut = accelerator.parse().ok()?;
    let mut parts = Vec::new();
    if shortcut.mods.contains(Modifiers::CONTROL) {
        parts.push("CTRL".to_owned());
    }
    if shortcut.mods.contains(Modifiers::ALT) {
        parts.push("ALT".to_owned());
    }
    if shortcut.mods.contains(Modifiers::SHIFT) {
        parts.push("SHIFT".to_owned());
    }
    if shortcut.mods.intersects(Modifiers::SUPER | Modifiers::META) {
        parts.push("LOGO".to_owned());
    }
    let name = format!("{:?}", shortcut.key);
    let key = if let Some(letter) = name.strip_prefix("Key") {
        letter.to_ascii_lowercase()
    } else if let Some(digit) = name.strip_prefix("Digit") {
        digit.to_owned()
    } else if name.starts_with('F') && name[1..].parse::<u8>().is_ok() {
        name
    } else {
        match shortcut.key {
            Code::Space => "space",
            Code::Period => "period",
            Code::Comma => "comma",
            Code::Slash => "slash",
            Code::Semicolon => "semicolon",
            Code::BracketLeft => "bracketleft",
            Code::BracketRight => "bracketright",
            Code::ArrowLeft => "Left",
            Code::ArrowRight => "Right",
            Code::ArrowUp => "Up",
            Code::ArrowDown => "Down",
            Code::Home => "Home",
            Code::End => "End",
            Code::PageUp => "Page_Up",
            Code::PageDown => "Page_Down",
            Code::MediaPlayPause => "XF86AudioPlay",
            Code::MediaStop => "XF86AudioStop",
            Code::MediaTrackNext => "XF86AudioNext",
            Code::MediaTrackPrevious => "XF86AudioPrev",
            _ => return None,
        }
        .to_owned()
    };
    parts.push(key);
    Some(parts.join("+"))
}

#[cfg(target_os = "linux")]
mod linux {
    use super::xdg_trigger;
    use crate::desktop::{self, Action, Desktop, DesktopSettings, ShortcutStatus};
    use std::collections::HashMap;
    use std::sync::mpsc::{self, Receiver, Sender};
    use std::sync::{Arc, Mutex};
    use std::time::Duration;
    use tauri::{AppHandle, Emitter, Manager};
    use zbus::blocking::{Connection, MessageIterator, Proxy};
    use zbus::zvariant::{ObjectPath, OwnedObjectPath, OwnedValue, Value};
    use zbus::MatchRule;

    const DESTINATION: &str = "org.freedesktop.portal.Desktop";
    const PATH: &str = "/org/freedesktop/portal/desktop";
    const INTERFACE: &str = "org.freedesktop.portal.GlobalShortcuts";
    /// The desktop's confirmation dialog waits for the user.
    const RESPONSE_TIMEOUT: Duration = Duration::from_secs(300);
    pub(crate) const WAITING: &str = "Waiting for the desktop to confirm the shortcut…";

    enum Command {
        Bind(Vec<(Action, String)>),
        Close,
    }

    static WORKER: Mutex<Option<Sender<Command>>> = Mutex::new(None);

    /// Ask the portal for the enabled shortcuts. The outcome arrives later, as
    /// a `shortcut-status` event, once the desktop's dialog is answered; until
    /// then each requested shortcut is reported as waiting.
    pub(crate) fn apply(app: &AppHandle, settings: &DesktopSettings) -> Vec<ShortcutStatus> {
        let wanted: Vec<(Action, String)> = if settings.global_shortcuts {
            Action::SHORTCUTS
                .iter()
                .filter_map(|&action| Some((action, settings.shortcut(action)?.to_owned())))
                .collect()
        } else {
            Vec::new()
        };
        let statuses = statuses_for(&wanted, |action| {
            wanted
                .iter()
                .any(|(wanted, _)| *wanted == action)
                .then(|| WAITING.to_owned())
        });
        send(
            app,
            if wanted.is_empty() {
                Command::Close
            } else {
                Command::Bind(wanted)
            },
        );
        statuses
    }

    /// Release every shortcut (app exit).
    pub(crate) fn close(_app: &AppHandle) {
        if let Ok(mut worker) = WORKER.lock() {
            if let Some(sender) = worker.take() {
                let _ = sender.send(Command::Close);
            }
        }
    }

    fn statuses_for(
        wanted: &[(Action, String)],
        error: impl Fn(Action) -> Option<String>,
    ) -> Vec<ShortcutStatus> {
        Action::SHORTCUTS
            .iter()
            .map(|&action| ShortcutStatus {
                action: action.id().to_owned(),
                description: action.description().to_owned(),
                accelerator: wanted
                    .iter()
                    .find(|(wanted, _)| *wanted == action)
                    .map(|(_, accelerator)| accelerator.clone())
                    .unwrap_or_default(),
                registered: false,
                error: error(action),
            })
            .collect()
    }

    fn send(app: &AppHandle, command: Command) {
        let Ok(mut worker) = WORKER.lock() else {
            return;
        };
        if let Some(sender) = worker.as_ref() {
            if sender.send(command).is_ok() {
                return;
            }
            return;
        }
        if matches!(command, Command::Close) {
            return;
        }
        let (sender, receiver) = mpsc::channel();
        let _ = sender.send(command);
        let thread_app = app.clone();
        if std::thread::Builder::new()
            .name("sonara-shortcut-portal".to_owned())
            .spawn(move || run(&thread_app, &receiver))
            .is_ok()
        {
            *worker = Some(sender);
        }
    }

    fn publish(app: &AppHandle, statuses: Vec<ShortcutStatus>) {
        if let Ok(mut slot) = app.state::<Desktop>().shortcut_status.lock() {
            *slot = statuses;
        }
        let _ = app.emit("shortcut-status", ());
    }

    fn run(app: &AppHandle, commands: &Receiver<Command>) {
        let mut portal: Option<Portal> = None;
        // Ends when the sender is dropped (close) or the app exits.
        while let Ok(command) = commands.recv() {
            match command {
                Command::Close => {
                    if let Some(portal) = portal.as_mut() {
                        portal.close_session();
                    }
                    break;
                }
                Command::Bind(wanted) => {
                    if portal.is_none() {
                        match Portal::connect(app) {
                            Ok(connected) => portal = Some(connected),
                            Err(error) => {
                                let message = format!(
                                    "This desktop offers no global-shortcut service ({error})."
                                );
                                publish(
                                    app,
                                    statuses_for(&wanted, |action| {
                                        wanted
                                            .iter()
                                            .any(|(wanted, _)| *wanted == action)
                                            .then(|| message.clone())
                                    }),
                                );
                                continue;
                            }
                        }
                    }
                    let Some(connected) = portal.as_mut() else {
                        continue;
                    };
                    connected.close_session();
                    match connected.bind(&wanted) {
                        Ok(statuses) => publish(app, statuses),
                        Err(error) => {
                            connected.close_session();
                            publish(
                                app,
                                statuses_for(&wanted, |action| {
                                    wanted
                                        .iter()
                                        .any(|(wanted, _)| *wanted == action)
                                        .then(|| error.clone())
                                }),
                            );
                        }
                    }
                }
            }
        }
        if let Some(portal) = portal.as_mut() {
            portal.close_session();
        }
        if let Ok(mut worker) = WORKER.lock() {
            *worker = None;
        }
    }

    struct Portal {
        connection: Connection,
        /// The open session; presses from any other session are ignored.
        session: Arc<Mutex<Option<OwnedObjectPath>>>,
        token: u64,
    }

    impl Portal {
        fn connect(app: &AppHandle) -> Result<Self, String> {
            let connection = Connection::session().map_err(|error| error.to_string())?;
            // Unsandboxed apps name themselves to the portal (xdg-desktop-portal
            // 1.19+); older portals identify the app from its process instead.
            if let Ok(registry) = Proxy::new(
                &connection,
                DESTINATION,
                PATH,
                "org.freedesktop.host.portal.Registry",
            ) {
                let options: HashMap<&str, Value<'_>> = HashMap::new();
                let _ = registry.call_method("Register", &(crate::APP_ID, options));
            }
            let proxy = Proxy::new(&connection, DESTINATION, PATH, INTERFACE)
                .map_err(|error| error.to_string())?;
            proxy
                .get_property::<u32>("version")
                .map_err(|error| error.to_string())?;

            // One thread receives every press for the life of the connection.
            let session: Arc<Mutex<Option<OwnedObjectPath>>> = Arc::default();
            let rule = MatchRule::builder()
                .msg_type(zbus::message::Type::Signal)
                .interface(INTERFACE)
                .and_then(|rule| rule.member("Activated"))
                .map_err(|error| error.to_string())?
                .build();
            let activations = MessageIterator::for_match_rule(rule, &connection, Some(64))
                .map_err(|error| error.to_string())?;
            let current = Arc::clone(&session);
            let press_app = app.clone();
            std::thread::Builder::new()
                .name("sonara-shortcut-presses".to_owned())
                .spawn(move || {
                    for message in activations.flatten() {
                        let Ok((from, id, _time, _options)) = message.body().deserialize::<(
                            OwnedObjectPath,
                            String,
                            u64,
                            HashMap<String, OwnedValue>,
                        )>(
                        ) else {
                            continue;
                        };
                        let open = current.lock().ok().and_then(|session| session.clone());
                        if open.as_ref() != Some(&from) {
                            continue;
                        }
                        if let Some(action) = Action::from_id(&id) {
                            desktop::dispatch(&press_app, action);
                        }
                    }
                })
                .map_err(|error| error.to_string())?;
            Ok(Self {
                connection,
                session,
                token: 0,
            })
        }

        fn next_token(&mut self) -> String {
            self.token += 1;
            format!("sonara{}_{}", std::process::id(), self.token)
        }

        /// Make a portal request and wait for its `Response`. The request path
        /// is predictable, so the signal is subscribed to before the call.
        fn request(
            &mut self,
            method: &str,
            call: impl FnOnce(&Connection, String) -> zbus::Result<zbus::Message>,
        ) -> Result<HashMap<String, OwnedValue>, String> {
            let token = self.next_token();
            let sender = self
                .connection
                .unique_name()
                .map(|name| name.trim_start_matches(':').replace('.', "_"))
                .ok_or_else(|| "No D-Bus name.".to_owned())?;
            let path = format!("/org/freedesktop/portal/desktop/request/{sender}/{token}");
            let rule = MatchRule::builder()
                .msg_type(zbus::message::Type::Signal)
                .interface("org.freedesktop.portal.Request")
                .and_then(|rule| rule.member("Response"))
                .and_then(|rule| rule.path(path.as_str()))
                .map_err(|error| error.to_string())?
                .build();
            let mut responses = MessageIterator::for_match_rule(rule, &self.connection, Some(4))
                .map_err(|error| error.to_string())?;
            call(&self.connection, token).map_err(|error| format!("{method} failed: {error}"))?;
            let (done, outcome) = mpsc::channel();
            std::thread::spawn(move || {
                let _ = done.send(responses.next());
            });
            let message = match outcome.recv_timeout(RESPONSE_TIMEOUT) {
                Ok(Some(Ok(message))) => message,
                Ok(_) => return Err("The desktop's shortcut service stopped.".to_owned()),
                Err(_) => return Err("The desktop did not answer.".to_owned()),
            };
            let (code, results) = message
                .body()
                .deserialize::<(u32, HashMap<String, OwnedValue>)>()
                .map_err(|error| error.to_string())?;
            match code {
                0 => Ok(results),
                1 => Err("The shortcuts were not approved.".to_owned()),
                _ => Err("The desktop could not set up the shortcuts.".to_owned()),
            }
        }

        fn call(
            connection: &Connection,
            method: &str,
            body: &(impl serde::Serialize + zbus::zvariant::DynamicType),
        ) -> zbus::Result<zbus::Message> {
            connection.call_method(Some(DESTINATION), PATH, Some(INTERFACE), method, body)
        }

        fn bind(&mut self, wanted: &[(Action, String)]) -> Result<Vec<ShortcutStatus>, String> {
            let session_token = self.next_token();
            let created = self.request("CreateSession", |connection, token| {
                let mut options: HashMap<&str, Value<'_>> = HashMap::new();
                options.insert("handle_token", Value::from(token));
                options.insert("session_handle_token", Value::from(session_token));
                Self::call(connection, "CreateSession", &(options,))
            })?;
            // A string in the specification; some portals send an object path.
            let session = created
                .get("session_handle")
                .and_then(|value| {
                    let text = match &**value {
                        Value::Str(text) => text.to_string(),
                        Value::ObjectPath(path) => path.to_string(),
                        _ => return None,
                    };
                    OwnedObjectPath::try_from(text).ok()
                })
                .ok_or_else(|| "The desktop did not open a shortcut session.".to_owned())?;
            if let Ok(mut open) = self.session.lock() {
                *open = Some(session.clone());
            }

            let shortcuts: Vec<(&str, HashMap<&str, Value<'_>>)> = wanted
                .iter()
                .map(|(action, accelerator)| {
                    let mut properties = HashMap::new();
                    properties.insert("description", Value::from(action.description()));
                    if let Some(trigger) = xdg_trigger(accelerator) {
                        properties.insert("preferred_trigger", Value::from(trigger));
                    }
                    (action.id(), properties)
                })
                .collect();
            let bound = self.request("BindShortcuts", |connection, token| {
                let mut options: HashMap<&str, Value<'_>> = HashMap::new();
                options.insert("handle_token", Value::from(token));
                Self::call(
                    connection,
                    "BindShortcuts",
                    &(ObjectPath::from(&session), shortcuts, "", options),
                )
            })?;
            let confirmed: Vec<(String, HashMap<String, OwnedValue>)> = bound
                .get("shortcuts")
                .and_then(|value| value.try_clone().ok())
                .and_then(|value| value.try_into().ok())
                .unwrap_or_default();
            let trigger_for =
                |action: Action| -> Option<String> {
                    confirmed.iter().find(|(id, _)| id == action.id()).and_then(
                        |(_, properties)| match &**properties.get("trigger_description")? {
                            Value::Str(text) if !text.is_empty() => Some(text.to_string()),
                            _ => None,
                        },
                    )
                };
            Ok(Action::SHORTCUTS
                .iter()
                .map(|&action| {
                    let requested = wanted
                        .iter()
                        .find(|(wanted, _)| *wanted == action)
                        .map(|(_, accelerator)| accelerator.clone());
                    let trigger = trigger_for(action);
                    ShortcutStatus {
                        action: action.id().to_owned(),
                        description: action.description().to_owned(),
                        registered: trigger.is_some(),
                        error: match (&requested, &trigger) {
                            (Some(_), None) => Some(
                                "The desktop did not assign a key to this shortcut.".to_owned(),
                            ),
                            _ => None,
                        },
                        // What the desktop bound, which the user may have changed.
                        accelerator: trigger.or(requested).unwrap_or_default(),
                    }
                })
                .collect())
        }

        fn close_session(&mut self) {
            let session = self.session.lock().ok().and_then(|mut open| open.take());
            if let Some(session) = session {
                if let Ok(proxy) = Proxy::new(
                    &self.connection,
                    DESTINATION,
                    session.as_str().to_owned(),
                    "org.freedesktop.portal.Session",
                ) {
                    let _ = proxy.call_method("Close", &());
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::xdg_trigger;

    // CommandOrControl is Cmd on macOS; the portal is only used on Linux.
    #[cfg(target_os = "linux")]
    #[test]
    fn accelerators_become_xdg_triggers() {
        assert_eq!(
            xdg_trigger("CommandOrControl+Alt+P").as_deref(),
            Some("CTRL+ALT+p")
        );
        assert_eq!(
            xdg_trigger("Ctrl+Alt+Period").as_deref(),
            Some("CTRL+ALT+period")
        );
        assert_eq!(
            xdg_trigger("Super+Shift+F5").as_deref(),
            Some("SHIFT+LOGO+F5")
        );
        assert_eq!(
            xdg_trigger("MediaPlayPause").as_deref(),
            Some("XF86AudioPlay")
        );
        assert_eq!(xdg_trigger("Alt+Digit1").as_deref(), Some("ALT+1"));
        assert_eq!(xdg_trigger("not a shortcut"), None);
    }
}

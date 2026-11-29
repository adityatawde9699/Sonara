//! Pause reading before the computer sleeps (Linux).
//!
//! Without this, narration that was playing when the lid closed carries on
//! by itself when the computer wakes, possibly somewhere quiet. While
//! Sonara plays, it holds a logind "delay" inhibitor. When logind announces
//! sleep (`PrepareForSleep(true)`), Sonara asks the webview to pause. The
//! pause reports playback stopped, which releases the inhibitor and lets
//! the system sleep. If the webview does not answer within two seconds,
//! the inhibitor is released anyway. After waking, Sonara stays paused.
//!
//! Windows and macOS: not implemented (WM_POWERBROADCAST and
//! NSWorkspaceWillSleepNotification would be the equivalents).

#[cfg(target_os = "linux")]
mod linux {
    use std::sync::atomic::Ordering;
    use std::sync::{Mutex, OnceLock};
    use std::time::{Duration, Instant};

    use tauri::{AppHandle, Manager};
    use zbus::blocking::{Connection, MessageIterator};
    use zbus::zvariant::OwnedFd;
    use zbus::MatchRule;

    use crate::desktop::{self, Action, Desktop};

    const DESTINATION: &str = "org.freedesktop.login1";
    const PATH: &str = "/org/freedesktop/login1";
    const MANAGER: &str = "org.freedesktop.login1.Manager";
    /// logind waits at most InhibitDelayMaxSec (5 s by default).
    const PAUSE_WAIT: Duration = Duration::from_secs(2);

    struct Power {
        connection: Connection,
        lock: Mutex<Option<OwnedFd>>,
    }

    static POWER: OnceLock<Option<Power>> = OnceLock::new();

    fn power() -> Option<&'static Power> {
        POWER
            .get_or_init(|| match Connection::system() {
                Ok(connection) => Some(Power {
                    connection,
                    lock: Mutex::new(None),
                }),
                Err(error) => {
                    eprintln!("sonara: not watching for system sleep: {error}");
                    None
                }
            })
            .as_ref()
    }

    fn inhibit(connection: &Connection) -> zbus::Result<OwnedFd> {
        connection
            .call_method(
                Some(DESTINATION),
                PATH,
                Some(MANAGER),
                "Inhibit",
                &(
                    "sleep",
                    "Sonara",
                    "Pause reading before the computer sleeps",
                    "delay",
                ),
            )?
            .body()
            .deserialize::<OwnedFd>()
    }

    /// Hold the inhibitor while narration plays, and only then.
    pub(crate) fn playing_changed(playing: bool) {
        let Some(power) = power() else {
            return;
        };
        let Ok(mut lock) = power.lock.lock() else {
            return;
        };
        if !playing {
            lock.take();
        } else if lock.is_none() {
            match inhibit(&power.connection) {
                Ok(fd) => *lock = Some(fd),
                Err(error) => eprintln!("sonara: could not ask to be told before sleep: {error}"),
            }
        }
    }

    pub(crate) fn install(app: &AppHandle) {
        let app = app.clone();
        let spawned = std::thread::Builder::new()
            .name("sonara-sleep".to_owned())
            .spawn(move || {
                if let Err(error) = watch(&app) {
                    eprintln!("sonara: not watching for system sleep: {error}");
                }
            });
        if spawned.is_err() {
            eprintln!("sonara: not watching for system sleep");
        }
    }

    fn watch(app: &AppHandle) -> zbus::Result<()> {
        let Some(power) = power() else {
            return Ok(());
        };
        let rule = MatchRule::builder()
            .msg_type(zbus::message::Type::Signal)
            .sender(DESTINATION)?
            .path(PATH)?
            .interface(MANAGER)?
            .member("PrepareForSleep")?
            .build();
        let signals = MessageIterator::for_match_rule(rule, &power.connection, Some(8))?;
        for message in signals.flatten() {
            let Ok(going_to_sleep) = message.body().deserialize::<bool>() else {
                continue;
            };
            if going_to_sleep {
                before_sleep(app, power);
            }
        }
        Ok(())
    }

    fn before_sleep(app: &AppHandle, power: &Power) {
        let state = app.state::<Desktop>();
        if state.playing.load(Ordering::SeqCst) {
            eprintln!("sonara: the computer is going to sleep; pausing");
            desktop::dispatch(app, Action::Pause);
            let deadline = Instant::now() + PAUSE_WAIT;
            while state.playing.load(Ordering::SeqCst) && Instant::now() < deadline {
                std::thread::sleep(Duration::from_millis(25));
            }
        }
        if let Ok(mut lock) = power.lock.lock() {
            lock.take();
        }
    }
}

#[cfg(target_os = "linux")]
pub(crate) use linux::{install, playing_changed};

#[cfg(not(target_os = "linux"))]
pub(crate) fn install(_app: &tauri::AppHandle) {}

#[cfg(not(target_os = "linux"))]
pub(crate) fn playing_changed(_playing: bool) {}

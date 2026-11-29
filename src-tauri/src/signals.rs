//! Quit cleanly on SIGTERM, SIGINT and SIGHUP (Unix).
//!
//! A desktop session ending, `kill`, or Ctrl+C in a terminal sends one of
//! these. Without a handler Sonara would die on the spot: its exit path
//! (stopping workers, releasing shortcuts, saving the window) would not run,
//! and only the workers' parent watch would clean up after it.
//!
//! The handler only writes a byte to a pipe (async-signal-safe); a thread
//! reading the pipe asks Tauri to exit, which runs `RunEvent::Exit`.

#[cfg(unix)]
pub(crate) fn install(app: &tauri::AppHandle) {
    use std::sync::atomic::{AtomicI32, Ordering};

    static WRITE_FD: AtomicI32 = AtomicI32::new(-1);

    extern "C" fn on_signal(_signal: libc::c_int) {
        let fd = WRITE_FD.load(Ordering::Relaxed);
        if fd >= 0 {
            let byte = 1u8;
            // SAFETY: write(2) is async-signal-safe; the buffer is a local.
            unsafe {
                libc::write(fd, (&raw const byte).cast(), 1);
            }
        }
    }

    let mut fds = [0 as libc::c_int; 2];
    // SAFETY: `fds` has room for the two descriptors pipe(2) writes.
    if unsafe { libc::pipe(fds.as_mut_ptr()) } != 0 {
        eprintln!("sonara: could not watch for termination signals");
        return;
    }
    let [read_fd, write_fd] = fds;
    // SAFETY: setting FD_CLOEXEC on descriptors this function owns, so
    // workers do not inherit them.
    unsafe {
        libc::fcntl(read_fd, libc::F_SETFD, libc::FD_CLOEXEC);
        libc::fcntl(write_fd, libc::F_SETFD, libc::FD_CLOEXEC);
    }
    WRITE_FD.store(write_fd, Ordering::Relaxed);

    let handler = on_signal as extern "C" fn(libc::c_int);
    for signal in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP] {
        // SAFETY: a zeroed sigaction with a valid handler and an empty mask
        // is a well-formed argument to sigaction(2).
        unsafe {
            let mut action: libc::sigaction = std::mem::zeroed();
            action.sa_sigaction = handler as libc::sighandler_t;
            action.sa_flags = libc::SA_RESTART;
            libc::sigemptyset(&raw mut action.sa_mask);
            libc::sigaction(signal, &raw const action, std::ptr::null_mut());
        }
    }

    let app = app.clone();
    let spawned = std::thread::Builder::new()
        .name("sonara-signals".to_owned())
        .spawn(move || {
            let mut byte = 0u8;
            // SAFETY: reading one byte into a local from a pipe this thread owns.
            let read = unsafe { libc::read(read_fd, (&raw mut byte).cast(), 1) };
            if read == 1 {
                eprintln!("sonara: termination requested, shutting down");
                app.exit(0);
            }
        });
    if spawned.is_err() {
        eprintln!("sonara: could not watch for termination signals");
    }
}

#[cfg(not(unix))]
pub(crate) fn install(_app: &tauri::AppHandle) {}

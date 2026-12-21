//! Native file pickers. Each platform runs a fixed script through a system tool; no
//! user input is interpolated into it.

use std::path::PathBuf;
use std::process::{Command, Stdio};

#[cfg(target_os = "linux")]
pub(crate) fn choose_document_path() -> Result<Option<PathBuf>, String> {
    linux_dialog(
        &[
            "--file-selection",
            "--title=Open a Document in Sonara",
            "--file-filter=Supported Documents | *.pdf *.txt *.text *.md *.docx *.epub",
            "--file-filter=All Files | *",
        ],
        &[
            "--getopenfilename",
            ".",
            "*.pdf *.txt *.text *.md *.docx *.epub|Supported Documents (*.pdf *.txt *.text *.md *.docx *.epub)\n*|All Files (*)",
        ],
    )
}

#[cfg(target_os = "macos")]
pub(crate) fn choose_document_path() -> Result<Option<PathBuf>, String> {
    let script = r#"POSIX path of (choose file with prompt "Open a Document in Sonara" of type {"pdf", "txt", "text", "md", "docx", "epub", "public.plain-text", "net.daringfireball.markdown", "com.adobe.pdf", "org.openxmlformats.wordprocessingml.document", "org.idpf.epub-folder"})"#;
    let output = Command::new("osascript")
        .arg("-e")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .map_err(|err| format!("Could not open macOS file picker: {err}"))?;
    if !output.status.success() {
        return Ok(None);
    }
    let selected =
        String::from_utf8(output.stdout).map_err(|_| "Picker returned non-UTF-8 path.")?;
    let selected = selected.trim();
    if selected.is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(selected)))
    }
}

#[cfg(target_os = "windows")]
pub(crate) fn choose_document_path() -> Result<Option<PathBuf>, String> {
    let script = r#"
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Filter = "Supported Documents (*.pdf;*.txt;*.text;*.md;*.docx;*.epub)|*.pdf;*.txt;*.text;*.md;*.docx;*.epub|All files (*.*)|*.*"
$dialog.Title = "Open a Document in Sonara"
if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    Write-Output $dialog.FileName
}
"#;
    let output = Command::new("powershell")
        .arg("-NoProfile")
        .arg("-Command")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .map_err(|err| format!("Could not open Windows file picker: {err}"))?;
    if !output.status.success() {
        return Ok(None);
    }
    let selected =
        String::from_utf8(output.stdout).map_err(|_| "Picker returned non-UTF-8 path.")?;
    let selected = selected.trim();
    if selected.is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(selected)))
    }
}

#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
pub(crate) fn choose_document_path() -> Result<Option<PathBuf>, String> {
    Err("File selection is not supported on this operating system.".to_owned())
}

#[cfg(target_os = "linux")]
pub(crate) fn choose_gguf_path() -> Result<Option<PathBuf>, String> {
    linux_dialog(
        &[
            "--file-selection",
            "--title=Choose a GGUF model for Sonara",
            "--file-filter=GGUF Models | *.gguf",
            "--file-filter=All Files | *",
        ],
        &[
            "--getopenfilename",
            ".",
            "*.gguf|GGUF models\n*|All files (*)",
        ],
    )
}

#[cfg(target_os = "macos")]
pub(crate) fn choose_gguf_path() -> Result<Option<PathBuf>, String> {
    let output = Command::new("osascript").arg("-e")
        .arg(r#"POSIX path of (choose file with prompt "Choose a GGUF model for Sonara" of type {"gguf"})"#)
        .stdout(Stdio::piped()).stderr(Stdio::null()).output()
        .map_err(|error| format!("Could not open macOS model picker: {error}"))?;
    if !output.status.success() {
        return Ok(None);
    }
    let value = String::from_utf8(output.stdout)
        .map_err(|_| "The model picker returned an invalid path.".to_owned())?;
    let value = value.trim();
    if value.is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(value)))
    }
}

#[cfg(target_os = "windows")]
pub(crate) fn choose_gguf_path() -> Result<Option<PathBuf>, String> {
    let script = r#"Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Filter = "GGUF models (*.gguf)|*.gguf|All files (*.*)|*.*"
$dialog.Title = "Choose a GGUF model for Sonara"
if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dialog.FileName }"#;
    let output = Command::new("powershell")
        .arg("-NoProfile")
        .arg("-Command")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .map_err(|error| format!("Could not open Windows model picker: {error}"))?;
    if !output.status.success() {
        return Ok(None);
    }
    let value = String::from_utf8(output.stdout)
        .map_err(|_| "The model picker returned an invalid path.".to_owned())?;
    let value = value.trim();
    if value.is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(value)))
    }
}

#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
pub(crate) fn choose_gguf_path() -> Result<Option<PathBuf>, String> {
    Err("Model file selection is not supported on this operating system.".to_owned())
}

/// Pick a program, such as llama.cpp's `llama-server`.
#[cfg(target_os = "linux")]
pub(crate) fn choose_executable_path(title: &str) -> Result<Option<PathBuf>, String> {
    let zenity_title = format!("--title={title}");
    linux_dialog(
        &["--file-selection", &zenity_title],
        &[
            "--getopenfilename",
            ".",
            "*|All files (*)",
            "--title",
            title,
        ],
    )
}

#[cfg(target_os = "macos")]
pub(crate) fn choose_executable_path(title: &str) -> Result<Option<PathBuf>, String> {
    let script = format!(
        r#"POSIX path of (choose file with prompt "{}")"#,
        title.replace('"', "")
    );
    let output = Command::new("osascript")
        .arg("-e")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .map_err(|error| format!("Could not open the macOS file picker: {error}"))?;
    picked_path(output)
}

#[cfg(target_os = "windows")]
pub(crate) fn choose_executable_path(title: &str) -> Result<Option<PathBuf>, String> {
    let script = format!(
        r#"Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Filter = "Programs (*.exe)|*.exe|All files (*.*)|*.*"
$dialog.Title = "{}"
if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {{ Write-Output $dialog.FileName }}"#,
        title.replace('"', "")
    );
    let output = Command::new("powershell")
        .arg("-NoProfile")
        .arg("-Command")
        .arg(script)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .map_err(|error| format!("Could not open the Windows file picker: {error}"))?;
    picked_path(output)
}

#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
pub(crate) fn choose_executable_path(_title: &str) -> Result<Option<PathBuf>, String> {
    Err("File selection is not supported on this operating system.".to_owned())
}

#[cfg(any(target_os = "macos", target_os = "windows"))]
fn picked_path(output: std::process::Output) -> Result<Option<PathBuf>, String> {
    if !output.status.success() {
        return Ok(None);
    }
    let value = String::from_utf8(output.stdout)
        .map_err(|_| "The file picker returned an invalid path.".to_owned())?;
    let value = value.trim();
    Ok((!value.is_empty()).then(|| PathBuf::from(value)))
}

/// Variables an AppImage sets so Sonara finds its own bundled libraries,
/// GTK modules, schemas and GStreamer plugins. A system program such as
/// Zenity must not inherit them: with the bundled libraries first on its
/// library path it fails to start (a symbol lookup error, exit status 127).
#[cfg(target_os = "linux")]
const APPIMAGE_ONLY_VARIABLES: &[&str] = &[
    "LD_LIBRARY_PATH",
    "GDK_BACKEND",
    "GDK_PIXBUF_MODULE_FILE",
    "GI_TYPELIB_PATH",
    "GIO_EXTRA_MODULES",
    "GSETTINGS_SCHEMA_DIR",
    "GST_PLUGIN_PATH_1_0",
    "GST_PLUGIN_SCANNER_1_0",
    "GST_PLUGIN_SYSTEM_PATH",
    "GST_PLUGIN_SYSTEM_PATH_1_0",
    "GST_PTP_HELPER_1_0",
    "GST_REGISTRY_REUSE_PLUGIN_SCANNER",
    "GTK_DATA_PREFIX",
    "GTK_EXE_PREFIX",
    "GTK_IM_MODULE_FILE",
    "GTK_PATH",
    "GTK_THEME",
    "PERLLIB",
    "PYTHONHOME",
    "PYTHONPATH",
    "QT_PLUGIN_PATH",
];

/// A system program, started with the desktop's environment rather than the
/// one an AppImage set up for Sonara's bundled libraries.
#[cfg(target_os = "linux")]
fn system_program(program: &str) -> Command {
    let mut command = Command::new(program);
    if let Some(appdir) =
        std::env::var_os("APPDIR").filter(|_| std::env::var_os("APPIMAGE").is_some())
    {
        for name in APPIMAGE_ONLY_VARIABLES {
            command.env_remove(name);
        }
        if let Some(dirs) = std::env::var_os("XDG_DATA_DIRS") {
            command.env("XDG_DATA_DIRS", without_appdir(&dirs, &appdir));
        }
    }
    command
}

/// `XDG_DATA_DIRS` without the entries inside the AppImage.
#[cfg(target_os = "linux")]
fn without_appdir(dirs: &std::ffi::OsStr, appdir: &std::ffi::OsStr) -> std::ffi::OsString {
    let appdir = std::path::Path::new(appdir);
    let kept: Vec<PathBuf> = std::env::split_paths(dirs)
        .filter(|dir| !dir.as_os_str().is_empty() && !dir.starts_with(appdir))
        .collect();
    std::env::join_paths(kept).unwrap_or_default()
}

/// Run Zenity, or KDialog when Zenity is not installed, and return the chosen
/// path. Both exit with status 1 when the user cancels; any other failure is
/// reported, so a picker that cannot start is not mistaken for a cancel.
#[cfg(target_os = "linux")]
fn linux_dialog(zenity_args: &[&str], kdialog_args: &[&str]) -> Result<Option<PathBuf>, String> {
    let run = |program: &str, args: &[&str]| {
        system_program(program)
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .output()
    };
    let output = match run("zenity", zenity_args) {
        Ok(output) => output,
        Err(_) => run("kdialog", kdialog_args).map_err(|error| {
            format!("Could not open the system file picker ({error}). Install Zenity or KDialog.")
        })?,
    };
    dialog_outcome(output)
}

#[cfg(target_os = "linux")]
fn dialog_outcome(output: std::process::Output) -> Result<Option<PathBuf>, String> {
    if !output.status.success() {
        if output.status.code() == Some(1) {
            return Ok(None);
        }
        let detail = String::from_utf8_lossy(&output.stderr);
        let detail = detail
            .lines()
            .map(str::trim)
            .find(|line| !line.is_empty())
            .unwrap_or("");
        return Err(if detail.is_empty() {
            format!("The system file picker failed ({}).", output.status)
        } else {
            format!(
                "The system file picker failed ({}): {detail}",
                output.status
            )
        });
    }
    let value = String::from_utf8(output.stdout)
        .map_err(|_| "The system file picker returned a path that is not UTF-8.".to_owned())?;
    let value = value.trim_end_matches(['\r', '\n']);
    Ok((!value.is_empty()).then(|| PathBuf::from(value)))
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;
    use std::os::unix::process::ExitStatusExt;
    use std::process::{ExitStatus, Output};

    fn output(code: i32, stdout: &str, stderr: &str) -> Output {
        Output {
            status: ExitStatus::from_raw(code << 8),
            stdout: stdout.as_bytes().to_vec(),
            stderr: stderr.as_bytes().to_vec(),
        }
    }

    #[test]
    fn a_chosen_path_is_returned_and_cancel_is_none() {
        assert_eq!(
            dialog_outcome(output(0, "/tmp/a b.pdf\n", "")).unwrap(),
            Some(PathBuf::from("/tmp/a b.pdf"))
        );
        assert_eq!(dialog_outcome(output(1, "", "")).unwrap(), None);
    }

    #[test]
    fn a_picker_that_cannot_start_is_an_error_not_a_cancel() {
        let error = dialog_outcome(output(
            127,
            "",
            "zenity: symbol lookup error: libgstplay-1.0.so.0: undefined symbol\n",
        ))
        .unwrap_err();
        assert!(error.contains("127"), "{error}");
        assert!(error.contains("symbol lookup error"), "{error}");
    }

    #[test]
    fn data_dirs_inside_the_appimage_are_dropped() {
        let dirs =
            std::ffi::OsString::from("/tmp/.mount_SonaraX/usr/share:/usr/share::/usr/local/share");
        assert_eq!(
            without_appdir(&dirs, std::ffi::OsStr::new("/tmp/.mount_SonaraX")),
            std::ffi::OsString::from("/usr/share:/usr/local/share")
        );
    }
}

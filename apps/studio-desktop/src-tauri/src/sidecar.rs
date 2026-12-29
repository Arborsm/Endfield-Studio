//! Python backend sidecar lifecycle and JSON-RPC stdio forwarding.
//!
//! The frontend never touches stdio directly: it invokes `studio_invoke`
//! with one JSON-RPC message object, this module appends the newline and
//! writes it to the backend stdin. A reader thread parses stdout lines,
//! updates the local root registry for `fs.roots` messages *before*
//! re-emitting, and forwards everything to the webview as `studio-rpc`
//! events.

use std::ffi::{OsStr, OsString};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

use serde_json::value::RawValue;
use tauri::{AppHandle, Emitter, Manager, State};

use crate::roots::RootRegistry;

const STDOUT_BUF_CAPACITY: usize = 64 * 1024;

pub struct SidecarState {
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    child: Mutex<Option<Child>>,
}

impl Default for SidecarState {
    fn default() -> Self {
        Self::new()
    }
}

impl SidecarState {
    pub fn new() -> Self {
        Self {
            stdin: Arc::new(Mutex::new(None)),
            child: Mutex::new(None),
        }
    }
}

impl Drop for SidecarState {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
            }
        }
    }
}

/// Compile-time source-tree root: `<repo>/apps/studio-desktop/src-tauri`
/// is the manifest dir, so the repo root is three levels up. Only valid in
/// development checkouts; release builds resolve the backend relative to
/// the executable instead.
fn dev_repo_root() -> Option<PathBuf> {
    if !cfg!(debug_assertions) {
        return None;
    }
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo = manifest.ancestors().nth(3)?.to_path_buf();
    if repo
        .join("studio")
        .join("server")
        .join("__main__.py")
        .is_file()
    {
        Some(repo)
    } else {
        None
    }
}

fn dev_python(repo: &std::path::Path) -> PathBuf {
    if let Ok(explicit) = std::env::var("STUDIO_PYTHON") {
        if !explicit.trim().is_empty() {
            return PathBuf::from(explicit);
        }
    }
    // On Windows, python3.exe is often only a Microsoft Store alias.
    let (candidates, names): (&[&str], _) = if cfg!(windows) {
        (&[".venv/Scripts/python.exe"], ["python", "python3"])
    } else {
        (
            &[".venv/bin/python", ".venv/bin/python3"],
            ["python3", "python"],
        )
    };
    for relative in candidates {
        let candidate = repo.join(relative);
        if candidate.is_file() {
            return candidate;
        }
    }
    for name in names {
        if let Some(found) = which_on_path(name) {
            return found;
        }
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

/// Minimal PATH lookup so development launches work without a shell.
fn which_on_path(name: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path) {
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
        if cfg!(windows) {
            let exe = dir.join(format!("{name}.exe"));
            if exe.is_file() {
                return Some(exe);
            }
        }
    }
    None
}

struct BackendLaunch {
    program: PathBuf,
    args: Vec<String>,
    cwd: Option<PathBuf>,
    is_frozen: bool,
}

fn is_pyinstaller_env_key(key: &OsStr) -> bool {
    let Some(name) = key.to_str() else {
        return false;
    };
    let upper = name.to_ascii_uppercase();
    upper.starts_with("_PYI_") || upper == "_MEIPASS2" || upper == "PYINSTALLER_RESET_ENVIRONMENT"
}

/// Scrub inherited PyInstaller bootloader variables so a frozen backend
/// spawned after an in-app self-update never tries to load DLLs from a
/// deleted predecessor `_MEI*` directory.
fn apply_clean_backend_env<I>(command: &mut Command, inherited: I, reset_pyinstaller_env: bool)
where
    I: IntoIterator<Item = (OsString, OsString)>,
{
    let mut orig_lib_paths: Vec<(&'static str, OsString, OsString)> = Vec::new();
    for (key, value) in inherited {
        if is_pyinstaller_env_key(&key) {
            command.env_remove(&key);
            continue;
        }
        if let Some(name) = key.to_str() {
            for var in ["LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "LIBPATH"] {
                if name == format!("{var}_ORIG") {
                    orig_lib_paths.push((var, key.clone(), value));
                    break;
                }
            }
        }
    }
    for (var, orig_key, orig_val) in orig_lib_paths {
        command.env_remove(&orig_key);
        if orig_val.is_empty() {
            command.env_remove(var);
        } else {
            command.env(var, orig_val);
        }
    }
    if reset_pyinstaller_env {
        command.env("PYINSTALLER_RESET_ENVIRONMENT", "1");
    }
}

fn resolve_backend_launch() -> Result<BackendLaunch, String> {
    // 1. Explicit override for tests and development.
    if let Ok(exe) = std::env::var("STUDIO_BACKEND_EXE") {
        let resource = std::env::var("STUDIO_RESOURCE_ROOT").ok();
        let data = std::env::var("STUDIO_DATA_ROOT").ok();
        let mut args = Vec::new();
        if let Some(r) = resource {
            args.push("--resource-root".into());
            args.push(r);
        }
        if let Some(d) = data {
            args.push("--data-root".into());
            args.push(d);
        }
        return Ok(BackendLaunch {
            program: PathBuf::from(exe),
            args,
            cwd: None,
            is_frozen: true,
        });
    }

    // 2. Development: run the Python module straight from the checkout.
    if let Some(repo) = dev_repo_root() {
        let root = repo.to_string_lossy().to_string();
        return Ok(BackendLaunch {
            program: dev_python(&repo),
            args: vec![
                "-m".into(),
                "studio.server".into(),
                "--resource-root".into(),
                root,
            ],
            cwd: Some(repo),
            is_frozen: false,
        });
    }

    // 3. Release layout: frozen backend next to the host executable.
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let names: &[&str] = if cfg!(windows) {
                &[
                    "studio_backend-x86_64-pc-windows-msvc.exe",
                    "studio_backend.exe",
                ]
            } else if cfg!(target_os = "macos") {
                &[
                    "studio_backend-aarch64-apple-darwin",
                    "studio_backend-x86_64-apple-darwin",
                    "studio_backend",
                ]
            } else {
                &[
                    "studio_backend-x86_64-unknown-linux-gnu",
                    "studio_backend-aarch64-unknown-linux-gnu",
                    "studio_backend",
                ]
            };
            for name in names.iter().copied() {
                let candidate = dir.join(name);
                if candidate.is_file() {
                    return Ok(BackendLaunch {
                        program: candidate,
                        args: Vec::new(),
                        cwd: None,
                        is_frozen: true,
                    });
                }
            }
        }
    }

    Err("no usable studio backend found".into())
}

pub fn spawn_backend(app: &AppHandle) {
    let launch = match resolve_backend_launch() {
        Ok(l) => l,
        Err(err) => {
            let _ = app.emit("studio-backend-error", err);
            return;
        }
    };

    let mut command = Command::new(&launch.program);
    command
        .args(&launch.args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_clean_backend_env(&mut command, std::env::vars_os(), launch.is_frozen);
    if let Some(cwd) = &launch.cwd {
        command.current_dir(cwd);
    }
    // Avoid flashing a console window for the console-subsystem python.exe.
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = match command.spawn() {
        Ok(c) => c,
        Err(err) => {
            let _ = app.emit(
                "studio-backend-error",
                format!("failed to spawn backend: {err}"),
            );
            return;
        }
    };

    let child_stdin = child.stdin.take();
    let child_stdout = child.stdout.take();
    let child_stderr = child.stderr.take();

    let state = app.state::<SidecarState>();
    if let Ok(mut guard) = state.stdin.lock() {
        *guard = child_stdin;
    }
    if let Ok(mut guard) = state.child.lock() {
        *guard = Some(child);
    }

    // stdout reader: the only protocol channel.
    if let Some(stdout) = child_stdout {
        let handle = app.clone();
        thread::spawn(move || {
            let mut reader = BufReader::with_capacity(STDOUT_BUF_CAPACITY, stdout);
            let mut line = String::new();
            loop {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {}
                }
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                let raw = match parse_rpc_raw(trimmed) {
                    Some(v) => v,
                    None => continue,
                };
                // Update the local root registry before the frontend can
                // observe the roots, so studiofs never lags behind.
                if maybe_fs_roots(raw.get()) {
                    if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(raw.get()) {
                        if parsed.get("method").and_then(|m| m.as_str()) == Some("fs.roots") {
                            update_roots(&handle, &parsed);
                        }
                    }
                }
                let _ = handle.emit("studio-rpc", raw);
            }
            let _ = handle.emit("studio-backend-exit", serde_json::json!({}));
        });
    }

    // stderr reader: free-form diagnostics, forwarded for the logs page.
    if let Some(stderr) = child_stderr {
        let handle = app.clone();
        thread::spawn(move || {
            let reader = BufReader::new(stderr);
            for line in reader.lines().map_while(Result::ok) {
                let _ = handle.emit("studio-backend-stderr", serde_json::json!({ "line": line }));
            }
        });
    }
}

fn update_roots(app: &AppHandle, message: &serde_json::Value) {
    let roots = message
        .get("params")
        .and_then(|p| p.get("roots"))
        .and_then(|r| r.as_array());
    let Some(roots) = roots else { return };
    let registry = app.state::<RootRegistry>();
    for entry in roots {
        let id = entry.get("id").and_then(|v| v.as_str());
        let path = entry.get("path").and_then(|v| v.as_str());
        if let (Some(id), Some(path)) = (id, path) {
            registry.register(id, std::path::Path::new(path));
        }
    }
}

fn parse_rpc_raw(trimmed: &str) -> Option<&RawValue> {
    serde_json::from_str::<&RawValue>(trimmed).ok()
}

fn maybe_fs_roots(raw_json: &str) -> bool {
    raw_json.contains("\"fs.roots\"")
}

#[tauri::command]
pub async fn studio_invoke(
    state: State<'_, SidecarState>,
    message: serde_json::Value,
) -> Result<(), String> {
    let mut buf = serde_json::to_vec(&message).map_err(|e| e.to_string())?;
    buf.push(b'\n');
    let stdin = Arc::clone(&state.stdin);
    tauri::async_runtime::spawn_blocking(move || {
        let mut guard = stdin.lock().map_err(|_| "sidecar lock poisoned")?;
        let stdin = guard.as_mut().ok_or("backend is not running")?;
        stdin
            .write_all(&buf)
            .and_then(|_| stdin.flush())
            .map_err(|e| format!("failed to write to backend stdin: {e}"))
    })
    .await
    .map_err(|e| format!("sidecar write task failed: {e}"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn env_map(cmd: &Command) -> HashMap<String, Option<String>> {
        cmd.get_envs()
            .map(|(k, v)| {
                (
                    k.to_string_lossy().into_owned(),
                    v.map(|val| val.to_string_lossy().into_owned()),
                )
            })
            .collect()
    }

    #[test]
    fn frozen_backend_scrubs_pyi_vars_and_sets_reset_flag() {
        let mut cmd = Command::new("studio_backend.exe");
        let inherited = vec![
            (
                OsString::from("_PYI_PARENT_PROCESS_LEVEL"),
                OsString::from("1"),
            ),
            (
                OsString::from("_PYI_ARCHIVE_FILE"),
                OsString::from(r"C:\Endfield-Studio\studio_backend.exe"),
            ),
            (
                OsString::from("_PYI_APPLICATION_HOME_DIR"),
                OsString::from(r"C:\Users\u\AppData\Local\Temp\_MEI12345"),
            ),
            (OsString::from("_MEIPASS2"), OsString::from(r"C:\old")),
            (OsString::from("PATH"), OsString::from(r"C:\Windows")),
        ];

        apply_clean_backend_env(&mut cmd, inherited, true);
        let envs = env_map(&cmd);

        assert_eq!(envs.get("_PYI_PARENT_PROCESS_LEVEL"), Some(&None));
        assert_eq!(envs.get("_PYI_ARCHIVE_FILE"), Some(&None));
        assert_eq!(envs.get("_PYI_APPLICATION_HOME_DIR"), Some(&None));
        assert_eq!(envs.get("_MEIPASS2"), Some(&None));
        assert_eq!(
            envs.get("PYINSTALLER_RESET_ENVIRONMENT"),
            Some(&Some("1".to_string()))
        );
        assert!(!envs.contains_key("PATH"));
    }

    #[test]
    fn dev_backend_scrubs_pyi_vars_without_setting_reset_flag() {
        let mut cmd = Command::new("python");
        let inherited = vec![
            (
                OsString::from("_PYI_APPLICATION_HOME_DIR"),
                OsString::from("/tmp/_MEI999"),
            ),
            (
                OsString::from("PYINSTALLER_RESET_ENVIRONMENT"),
                OsString::from("1"),
            ),
            (
                OsString::from("LD_LIBRARY_PATH_ORIG"),
                OsString::from("/usr/lib"),
            ),
        ];

        apply_clean_backend_env(&mut cmd, inherited, false);
        let envs = env_map(&cmd);

        assert_eq!(envs.get("_PYI_APPLICATION_HOME_DIR"), Some(&None));
        assert_eq!(envs.get("PYINSTALLER_RESET_ENVIRONMENT"), Some(&None));
        assert_eq!(envs.get("LD_LIBRARY_PATH_ORIG"), Some(&None));
        assert_eq!(
            envs.get("LD_LIBRARY_PATH"),
            Some(&Some("/usr/lib".to_string()))
        );
    }

    #[test]
    fn raw_value_rpc_preserves_json_verbatim_and_detects_fs_roots() {
        let rpc = r#"{"jsonrpc":"2.0","id":7,"result":{"items":[1,2,3],"note":"hello"}}"#;
        let raw = parse_rpc_raw(rpc).expect("valid rpc json");
        assert!(!maybe_fs_roots(raw.get()));
        // Tauri's `Emitter::emit` serializes `&RawValue` via `serde_json::to_string`.
        assert_eq!(serde_json::to_string(&raw).unwrap(), rpc);

        let roots = r#"{"jsonrpc":"2.0","method":"fs.roots","params":{"roots":[]}}"#;
        let raw_roots = parse_rpc_raw(roots).expect("valid roots json");
        assert!(maybe_fs_roots(raw_roots.get()));
        assert_eq!(serde_json::to_string(&raw_roots).unwrap(), roots);

        assert!(parse_rpc_raw("{not valid json").is_none());
    }
}

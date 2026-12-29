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

#[derive(Default)]
struct EarlyBuffer {
    pending_error: Option<String>,
    pending_roots: Vec<(String, PathBuf)>,
    pending_rpc: Vec<String>,
    pending_stderr: Vec<String>,
    pending_exit: bool,
}

struct DispatchState<S> {
    sink: Option<S>,
    buffer: EarlyBuffer,
}

impl<S> Default for DispatchState<S> {
    fn default() -> Self {
        Self {
            sink: None,
            buffer: EarlyBuffer::default(),
        }
    }
}

trait DispatchSink {
    fn register_root(&self, id: &str, path: &std::path::Path);
    fn emit_error(&self, err: &str);
    fn emit_rpc(&self, raw_json: &str);
    fn emit_stderr(&self, line: &str);
    fn emit_exit(&self);
}

struct TauriSink {
    app: AppHandle,
}

impl DispatchSink for TauriSink {
    fn register_root(&self, id: &str, path: &std::path::Path) {
        let registry = self.app.state::<RootRegistry>();
        registry.register(id, path);
    }

    fn emit_error(&self, err: &str) {
        let _ = self.app.emit("studio-backend-error", err);
    }

    fn emit_rpc(&self, raw_json: &str) {
        if let Some(raw) = parse_rpc_raw(raw_json) {
            let _ = self.app.emit("studio-rpc", raw);
        }
    }

    fn emit_stderr(&self, line: &str) {
        let _ = self
            .app
            .emit("studio-backend-stderr", serde_json::json!({ "line": line }));
    }

    fn emit_exit(&self) {
        let _ = self.app.emit("studio-backend-exit", serde_json::json!({}));
    }
}

impl<S: DispatchSink> DispatchState<S> {
    fn attach(&mut self, sink: S) {
        let buf = std::mem::take(&mut self.buffer);
        if let Some(err) = buf.pending_error {
            sink.emit_error(&err);
        }
        for (id, path) in buf.pending_roots {
            sink.register_root(&id, &path);
        }
        for raw_json in buf.pending_rpc {
            sink.emit_rpc(&raw_json);
        }
        for line in buf.pending_stderr {
            sink.emit_stderr(&line);
        }
        if buf.pending_exit {
            sink.emit_exit();
        }
        self.sink = Some(sink);
    }

    fn send_error(&mut self, err: String) {
        if let Some(sink) = &self.sink {
            sink.emit_error(&err);
        } else {
            self.buffer.pending_error = Some(err);
        }
    }

    fn send_rpc(&mut self, raw_json: &str, roots: &[(String, PathBuf)]) {
        if let Some(sink) = &self.sink {
            for (id, path) in roots {
                sink.register_root(id, path);
            }
            sink.emit_rpc(raw_json);
        } else {
            if !roots.is_empty() {
                self.buffer.pending_roots.extend(roots.iter().cloned());
            }
            self.buffer.pending_rpc.push(raw_json.to_string());
        }
    }

    fn send_stderr(&mut self, line: String) {
        if let Some(sink) = &self.sink {
            sink.emit_stderr(&line);
        } else {
            self.buffer.pending_stderr.push(line);
        }
    }

    fn send_exit(&mut self) {
        if let Some(sink) = &self.sink {
            sink.emit_exit();
        } else {
            self.buffer.pending_exit = true;
        }
    }
}

pub struct SidecarState {
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    child: Mutex<Option<Child>>,
    dispatch: Arc<Mutex<DispatchState<TauriSink>>>,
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
            dispatch: Arc::new(Mutex::new(DispatchState::default())),
        }
    }

    /// Spawn the Python backend immediately (before Tauri/WebView2 starts).
    /// Early protocol frames and `fs.roots` updates are buffered until
    /// [`attach_app`] binds the `AppHandle` in `.setup()`.
    pub fn spawn_early(&self) {
        if let Ok(guard) = self.child.lock() {
            if guard.is_some() {
                return;
            }
        }
        let launch = match resolve_backend_launch() {
            Ok(l) => l,
            Err(err) => {
                if let Ok(mut d) = self.dispatch.lock() {
                    d.send_error(err);
                }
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
                if let Ok(mut d) = self.dispatch.lock() {
                    d.send_error(format!("failed to spawn backend: {err}"));
                }
                return;
            }
        };

        let child_stdin = child.stdin.take();
        let child_stdout = child.stdout.take();
        let child_stderr = child.stderr.take();

        if let Ok(mut guard) = self.stdin.lock() {
            *guard = child_stdin;
        }
        if let Ok(mut guard) = self.child.lock() {
            *guard = Some(child);
        }

        // stdout reader: the only protocol channel.
        if let Some(stdout) = child_stdout {
            let dispatch = Arc::clone(&self.dispatch);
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
                    if parse_rpc_raw(trimmed).is_none() {
                        continue;
                    }
                    // Extract any fs.roots entries before emitting so studiofs
                    // never lags behind the webview observing the notification.
                    let roots = if maybe_fs_roots(trimmed) {
                        extract_fs_roots(trimmed)
                    } else {
                        Vec::new()
                    };
                    if let Ok(mut d) = dispatch.lock() {
                        d.send_rpc(trimmed, &roots);
                    }
                }
                if let Ok(mut d) = dispatch.lock() {
                    d.send_exit();
                }
            });
        }

        // stderr reader: free-form diagnostics, forwarded for the logs page.
        if let Some(stderr) = child_stderr {
            let dispatch = Arc::clone(&self.dispatch);
            thread::spawn(move || {
                let reader = BufReader::new(stderr);
                for line in reader.lines().map_while(Result::ok) {
                    if let Ok(mut d) = dispatch.lock() {
                        d.send_stderr(line);
                    }
                }
            });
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

/// Bind the Tauri `AppHandle` to the early-spawned sidecar, immediately
/// registering any buffered `fs.roots` in `RootRegistry` before flushing
/// queued protocol frames to the webview.
pub fn attach_app(app: &AppHandle) {
    let state = app.state::<SidecarState>();
    // Fallback if a caller skipped `spawn_early()`.
    let needs_spawn = state.child.lock().map(|g| g.is_none()).unwrap_or(false)
        && state
            .dispatch
            .lock()
            .map(|d| d.buffer.pending_error.is_none() && !d.buffer.pending_exit)
            .unwrap_or(false);
    if needs_spawn {
        state.spawn_early();
    }
    if let Ok(mut d) = state.dispatch.lock() {
        d.attach(TauriSink { app: app.clone() });
    };
}

fn extract_fs_roots(raw_json: &str) -> Vec<(String, PathBuf)> {
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(raw_json) else {
        return Vec::new();
    };
    if parsed.get("method").and_then(|m| m.as_str()) != Some("fs.roots") {
        return Vec::new();
    }
    let Some(roots) = parsed
        .get("params")
        .and_then(|p| p.get("roots"))
        .and_then(|r| r.as_array())
    else {
        return Vec::new();
    };
    roots
        .iter()
        .filter_map(|entry| {
            let id = entry.get("id").and_then(|v| v.as_str())?;
            let path = entry.get("path").and_then(|v| v.as_str())?;
            Some((id.to_string(), PathBuf::from(path)))
        })
        .collect()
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

    #[derive(Default)]
    struct MockSink {
        events: Arc<Mutex<Vec<String>>>,
    }

    impl DispatchSink for MockSink {
        fn register_root(&self, id: &str, path: &std::path::Path) {
            self.events
                .lock()
                .unwrap()
                .push(format!("root:{id}:{}", path.display()));
        }

        fn emit_error(&self, err: &str) {
            self.events.lock().unwrap().push(format!("err:{err}"));
        }

        fn emit_rpc(&self, raw_json: &str) {
            self.events.lock().unwrap().push(format!("rpc:{raw_json}"));
        }

        fn emit_stderr(&self, line: &str) {
            self.events.lock().unwrap().push(format!("stderr:{line}"));
        }

        fn emit_exit(&self) {
            self.events.lock().unwrap().push("exit".to_string());
        }
    }

    #[test]
    fn early_dispatch_buffers_and_registers_roots_before_flushing_rpc() {
        let mut state: DispatchState<MockSink> = DispatchState::default();
        let roots_msg = r#"{"jsonrpc":"2.0","method":"fs.roots","params":{"roots":[{"id":"data","path":"/tmp/data"}]}}"#;
        let rpc_msg = r#"{"jsonrpc":"2.0","id":1,"result":{"ok":true}}"#;
        let roots = extract_fs_roots(roots_msg);
        assert_eq!(
            roots,
            vec![("data".to_string(), PathBuf::from("/tmp/data"))]
        );

        state.send_rpc(roots_msg, &roots);
        state.send_stderr("boot line".to_string());
        state.send_rpc(rpc_msg, &[]);
        state.send_exit();

        let events = Arc::new(Mutex::new(Vec::new()));
        state.attach(MockSink {
            events: Arc::clone(&events),
        });

        assert_eq!(
            *events.lock().unwrap(),
            vec![
                "root:data:/tmp/data".to_string(),
                format!("rpc:{roots_msg}"),
                format!("rpc:{rpc_msg}"),
                "stderr:boot line".to_string(),
                "exit".to_string(),
            ]
        );

        // Post-attach messages forward directly without buffering.
        state.send_rpc(r#"{"jsonrpc":"2.0","id":2,"result":{}}"#, &[]);
        assert_eq!(
            events.lock().unwrap().last().map(String::as_str),
            Some(r#"rpc:{"jsonrpc":"2.0","id":2,"result":{}}"#)
        );
    }

    #[test]
    fn early_dispatch_flushes_pending_error_on_attach() {
        let mut state: DispatchState<MockSink> = DispatchState::default();
        state.send_error("missing backend".to_string());
        let events = Arc::new(Mutex::new(Vec::new()));
        state.attach(MockSink {
            events: Arc::clone(&events),
        });
        assert_eq!(
            *events.lock().unwrap(),
            vec!["err:missing backend".to_string()]
        );
    }
}

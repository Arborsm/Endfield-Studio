//! `studiofs` custom protocol handler.
//!
//! URL shape: `studiofs://localhost/<rootId>/<percent-encoded-relative-path>`
//! (in the WebView2 runtime this arrives as `http://studiofs.localhost/...`).
//!
//! Security rules:
//! - only registered rootIds are served, everything else is 403;
//! - each path segment is percent-decoded separately; decoded segments may
//!   not be empty, `.`, `..` or contain `\` / control characters;
//! - the joined path is canonicalized and must stay inside the canonical
//!   root, so junction/symlink escapes are rejected with 403;
//! - single-range `Range: bytes=a-b` requests are supported (206); invalid
//!   or unsatisfiable ranges get 416.

use std::collections::VecDeque;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::UNIX_EPOCH;

use tauri::http::{Method, Request, Response, StatusCode};
use tauri::{AppHandle, Manager, UriSchemeResponder};

use crate::roots::RootRegistry;

const MAX_CONCURRENT_REQUESTS: usize = 16;

struct SemaphoreState {
    available: usize,
    waiters: VecDeque<tauri::async_runtime::Sender<()>>,
}

struct AsyncSemaphore {
    state: Mutex<SemaphoreState>,
}

struct SemaphorePermit<'a> {
    sem: &'a AsyncSemaphore,
}

impl AsyncSemaphore {
    fn new(permits: usize) -> Self {
        Self {
            state: Mutex::new(SemaphoreState {
                available: permits,
                waiters: VecDeque::new(),
            }),
        }
    }

    async fn acquire(&self) -> SemaphorePermit<'_> {
        let mut rx = {
            let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
            if state.available > 0 {
                state.available -= 1;
                return SemaphorePermit { sem: self };
            }
            let (tx, rx) = tauri::async_runtime::channel(1);
            state.waiters.push_back(tx);
            rx
        };
        let _ = rx.recv().await;
        SemaphorePermit { sem: self }
    }

    fn release(&self) {
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        while let Some(waiter) = state.waiters.pop_front() {
            // Transfer the permit directly to the first live waiter.
            if waiter.try_send(()).is_ok() {
                return;
            }
        }
        state.available += 1;
    }
}

impl Drop for SemaphorePermit<'_> {
    fn drop(&mut self) {
        self.sem.release();
    }
}

fn request_semaphore() -> &'static AsyncSemaphore {
    static SEM: OnceLock<AsyncSemaphore> = OnceLock::new();
    SEM.get_or_init(|| AsyncSemaphore::new(MAX_CONCURRENT_REQUESTS))
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn percent_decode(input: &str) -> Option<Vec<u8>> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            if i + 3 > bytes.len() {
                return None;
            }
            let hi = hex_val(bytes[i + 1])?;
            let lo = hex_val(bytes[i + 2])?;
            out.push((hi << 4) | lo);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    Some(out)
}

fn decode_segment(segment: &str) -> Option<String> {
    let raw = percent_decode(segment)?;
    let text = String::from_utf8(raw).ok()?;
    if text.is_empty()
        || text == "."
        || text == ".."
        || text
            .chars()
            .any(|c| c < '\u{20}' || c == '\\' || c == '\u{7f}')
    {
        return None;
    }
    // Reject drive/namespace injection in any segment position.
    if text.contains(':') {
        return None;
    }
    Some(text)
}

fn mime_for(path: &std::path::Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .as_deref()
    {
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("gif") => "image/gif",
        Some("svg") => "image/svg+xml",
        Some("m4a") => "audio/mp4",
        Some("mp3") => "audio/mpeg",
        Some("ogg") => "audio/ogg",
        Some("opus") => "audio/opus",
        Some("wav") => "audio/wav",
        Some("aac") => "audio/aac",
        Some("flac") => "audio/flac",
        Some("webm") => "audio/webm",
        Some("json") => "application/json",
        Some("glb") => "model/gltf-binary",
        Some("txt") | Some("log") => "text/plain; charset=utf-8",
        Some("ini") => "text/plain; charset=utf-8",
        Some("html") => "text/html; charset=utf-8",
        _ => "application/octet-stream",
    }
}

fn cache_control_for(root_id: &str) -> &'static str {
    if root_id == "resource" || root_id.starts_with("thumbnails-") {
        return "public, max-age=86400, immutable";
    }
    if root_id.starts_with("weapon-icons") || root_id.starts_with("viewer-") {
        return "public, max-age=3600";
    }
    "private, no-cache"
}

fn etag_for(meta: &std::fs::Metadata) -> String {
    let mtime_ns = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("\"{:x}-{:x}\"", meta.len(), mtime_ns)
}

fn if_none_match_matches(header: Option<&str>, etag: &str) -> bool {
    let Some(raw) = header else {
        return false;
    };
    raw.split(',').any(|part| {
        let token = part.trim();
        token == "*" || token == etag || token.strip_prefix("W/") == Some(etag)
    })
}

fn build_response(
    status: StatusCode,
    mime: &str,
    cache_control: &str,
    body: Vec<u8>,
    extra_headers: &[(&str, String)],
) -> Response<Vec<u8>> {
    let mut builder = Response::builder()
        .status(status)
        .header("Content-Type", mime)
        .header("Accept-Ranges", "bytes")
        .header("Cache-Control", cache_control)
        .header("Access-Control-Allow-Origin", "*")
        .header("Access-Control-Expose-Headers", "*");
    for (key, value) in extra_headers {
        builder = builder.header(*key, value);
    }
    builder
        .body(body)
        .unwrap_or_else(|_| Response::new(Vec::new()))
}

fn error_response(status: StatusCode) -> Response<Vec<u8>> {
    Response::builder()
        .status(status)
        .header("Access-Control-Allow-Origin", "*")
        .header("Access-Control-Expose-Headers", "*")
        .body(Vec::new())
        .unwrap_or_else(|_| Response::new(Vec::new()))
}

/// Parse a single-range `bytes=start-end` header value.
/// Returns Ok(Some((start, end_inclusive))) for a valid satisfiable range
/// against `len`, Ok(None) when no range header is present, and Err(())
/// for malformed/unsatisfiable ranges.
fn parse_range(header: Option<&str>, len: u64) -> Result<Option<(u64, u64)>, ()> {
    let value = match header {
        Some(v) => v.trim(),
        None => return Ok(None),
    };
    let spec = match value.strip_prefix("bytes=") {
        Some(s) => s,
        None => return Err(()),
    };
    if spec.contains(',') {
        // Multipart ranges are not supported.
        return Err(());
    }
    let (start_s, end_s) = spec.split_once('-').ok_or(())?;
    if len == 0 {
        return Err(());
    }
    if start_s.is_empty() {
        // Suffix range: last N bytes.
        let suffix: u64 = end_s.parse().map_err(|_| ())?;
        if suffix == 0 {
            return Err(());
        }
        let start = len.saturating_sub(suffix);
        return Ok(Some((start, len - 1)));
    }
    let start: u64 = start_s.parse().map_err(|_| ())?;
    if start >= len {
        return Err(());
    }
    let end = if end_s.is_empty() {
        len - 1
    } else {
        end_s.parse::<u64>().map_err(|_| ())?.min(len - 1)
    };
    if end < start {
        return Err(());
    }
    Ok(Some((start, end)))
}

fn resolve_canonical_path(
    app: &AppHandle,
    uri_path: &str,
) -> Result<(String, PathBuf, String), StatusCode> {
    let trimmed = uri_path.trim_start_matches('/');
    let mut segments = trimmed.split('/');
    let root_id = segments.next().unwrap_or("");
    let registry = app.state::<RootRegistry>();
    let root = registry.resolve(root_id).ok_or(StatusCode::FORBIDDEN)?;

    let mut path = root.clone();
    let mut rel_parts = Vec::new();
    for raw_segment in segments {
        if raw_segment.is_empty() {
            continue;
        }
        let segment = decode_segment(raw_segment).ok_or(StatusCode::FORBIDDEN)?;
        path.push(&segment);
        rel_parts.push(segment);
    }
    if rel_parts.is_empty() {
        // Root directory itself is never served.
        return Err(StatusCode::FORBIDDEN);
    }

    let canonical = std::fs::canonicalize(&path).map_err(|_| StatusCode::NOT_FOUND)?;
    if !canonical.starts_with(&root) {
        return Err(StatusCode::FORBIDDEN);
    }
    Ok((root_id.to_string(), canonical, rel_parts.join("/")))
}

fn resolve_request(
    app: &AppHandle,
    uri_path: &str,
) -> Result<(String, PathBuf, String), StatusCode> {
    let (root_id, canonical, rel) = resolve_canonical_path(app, uri_path)?;
    if !canonical.is_file() {
        return Err(StatusCode::NOT_FOUND);
    }
    Ok((root_id, canonical, rel))
}

pub fn handle_request_async(
    app: AppHandle,
    request: Request<Vec<u8>>,
    responder: UriSchemeResponder,
) {
    tauri::async_runtime::spawn(async move {
        let _permit = request_semaphore().acquire().await;
        let response = tauri::async_runtime::spawn_blocking(move || handle_request(&app, request))
            .await
            .unwrap_or_else(|_| error_response(StatusCode::INTERNAL_SERVER_ERROR));
        responder.respond(response);
    });
}

pub fn handle_request(app: &AppHandle, request: Request<Vec<u8>>) -> Response<Vec<u8>> {
    let method = request.method().clone();
    if method != Method::GET && method != Method::HEAD {
        return error_response(StatusCode::METHOD_NOT_ALLOWED);
    }

    let (root_id, path, _rel) = match resolve_canonical_path(app, request.uri().path()) {
        Ok(v) => v,
        Err(status) => return error_response(status),
    };

    let mut file = match File::open(&path) {
        Ok(f) => f,
        Err(_) => return error_response(StatusCode::NOT_FOUND),
    };
    let meta = match file.metadata() {
        Ok(m) => m,
        Err(_) => return error_response(StatusCode::NOT_FOUND),
    };
    if !meta.is_file() {
        return error_response(StatusCode::NOT_FOUND);
    }
    let len = meta.len();
    let mime = mime_for(&path);
    let cache_control = cache_control_for(&root_id);
    let etag = etag_for(&meta);

    let range_header = request.headers().get("range").and_then(|v| v.to_str().ok());
    let inm_header = request
        .headers()
        .get("if-none-match")
        .and_then(|v| v.to_str().ok());
    if range_header.is_none() && if_none_match_matches(inm_header, &etag) {
        return build_response(
            StatusCode::NOT_MODIFIED,
            mime,
            cache_control,
            Vec::new(),
            &[("ETag", etag)],
        );
    }

    if len == 0 {
        return build_response(
            StatusCode::OK,
            mime,
            cache_control,
            Vec::new(),
            &[("Content-Length", "0".to_string()), ("ETag", etag)],
        );
    }

    let (status, start, end) = match parse_range(range_header, len) {
        Ok(None) => (StatusCode::OK, 0u64, len.saturating_sub(1)),
        Ok(Some((s, e))) => (StatusCode::PARTIAL_CONTENT, s, e),
        Err(()) => {
            return build_response(
                StatusCode::RANGE_NOT_SATISFIABLE,
                "text/plain; charset=utf-8",
                cache_control,
                Vec::new(),
                &[("Content-Range", format!("bytes */{len}"))],
            );
        }
    };

    let body = if method == Method::HEAD {
        Vec::new()
    } else {
        match read_range(&mut file, start, end) {
            Some(bytes) => bytes,
            None => return error_response(StatusCode::INTERNAL_SERVER_ERROR),
        }
    };

    let content_len = if len == 0 { 0 } else { end - start + 1 };
    let mut extra: Vec<(&str, String)> =
        vec![("Content-Length", content_len.to_string()), ("ETag", etag)];
    if status == StatusCode::PARTIAL_CONTENT {
        extra.push(("Content-Range", format!("bytes {start}-{end}/{len}")));
    }
    build_response(status, mime, cache_control, body, &extra)
}

/// Precondition: `file` is positioned at byte 0 (freshly opened handle).
fn read_range(file: &mut File, start: u64, end: u64) -> Option<Vec<u8>> {
    if end < start {
        return Some(Vec::new());
    }
    if start > 0 {
        file.seek(SeekFrom::Start(start)).ok()?;
    }
    let count = end - start + 1;
    let mut buf = Vec::with_capacity(count as usize);
    file.by_ref().take(count).read_to_end(&mut buf).ok()?;
    if buf.len() as u64 != count {
        return None;
    }
    Some(buf)
}

/// Debug/test command: expose how a studiofs-ish path resolves, so the
/// frontend spike page can verify traversal rejection without screenshots.
#[tauri::command]
pub fn studiofs_check(
    app: AppHandle,
    root_id: String,
    relative_path: String,
) -> Result<String, String> {
    let encoded = relative_path
        .split('/')
        .map(|s| s.to_string())
        .collect::<Vec<_>>()
        .join("/");
    let uri_path = format!("/{root_id}/{encoded}");
    match resolve_request(&app, &uri_path) {
        Ok((_root_id, path, rel)) => Ok(format!("ok:{rel}:{}", path.display())),
        Err(status) => Err(format!("status:{}", status.as_u16())),
    }
}

#[cfg(test)]
mod tests {
    use std::fs::{self, File};
    use std::io::Write;
    use std::path::Path;
    use std::time::{SystemTime, UNIX_EPOCH};

    use super::{cache_control_for, if_none_match_matches, mime_for, parse_range, read_range};

    #[test]
    fn cache_control_caches_bundled_thumbnails_and_icon_roots() {
        assert_eq!(
            cache_control_for("resource"),
            "public, max-age=86400, immutable"
        );
        assert_eq!(
            cache_control_for("thumbnails-1"),
            "public, max-age=86400, immutable"
        );
        assert_eq!(
            cache_control_for("thumbnails-abc"),
            "public, max-age=86400, immutable"
        );
        assert_eq!(cache_control_for("weapon-icons-1"), "public, max-age=3600");
        assert_eq!(
            cache_control_for("viewer-official-icons-1"),
            "public, max-age=3600"
        );
        assert_eq!(cache_control_for("mods"), "private, no-cache");
        assert_eq!(cache_control_for("thumbnails"), "private, no-cache");
        assert!(if_none_match_matches(Some("\"a-b\""), "\"a-b\""));
        assert!(if_none_match_matches(Some("W/\"a-b\""), "\"a-b\""));
        assert!(if_none_match_matches(Some("*"), "\"a-b\""));
        assert!(!if_none_match_matches(Some("\"c-d\""), "\"a-b\""));
    }

    #[test]
    fn read_range_reads_exact_slices_without_zero_fill() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "studiofs_read_range_{}_{nonce}.bin",
            std::process::id()
        ));
        let data: Vec<u8> = (0u8..=99).collect();
        {
            let mut f = File::create(&path).unwrap();
            f.write_all(&data).unwrap();
        }

        let open = || File::open(&path).unwrap();
        assert_eq!(read_range(&mut open(), 0, 99), Some(data.clone()));
        assert_eq!(read_range(&mut open(), 0, 0), Some(vec![0]));
        assert_eq!(
            read_range(&mut open(), 10, 24),
            Some(data[10..=24].to_vec())
        );
        assert_eq!(
            read_range(&mut open(), 90, 99),
            Some(data[90..=99].to_vec())
        );
        assert_eq!(read_range(&mut open(), 5, 4), Some(Vec::new()));
        // Beyond EOF must fail rather than return truncated bytes matching Content-Length.
        assert_eq!(read_range(&mut open(), 95, 105), None);

        let _ = fs::remove_file(&path);
    }

    #[test]
    fn mime_for_resolves_viewer_audio_extensions_case_insensitively() {
        assert_eq!(mime_for(Path::new("425a5f35e9dafaf5.m4a")), "audio/mp4");
        assert_eq!(mime_for(Path::new("VOICE.M4A")), "audio/mp4");
        assert_eq!(mime_for(Path::new("cue.ogg")), "audio/ogg");
        assert_eq!(mime_for(Path::new("cue.opus")), "audio/opus");
        assert_eq!(mime_for(Path::new("cue.mp3")), "audio/mpeg");
        assert_eq!(mime_for(Path::new("cue.wav")), "audio/wav");
        assert_eq!(mime_for(Path::new("cue.aac")), "audio/aac");
        assert_eq!(mime_for(Path::new("cue.flac")), "audio/flac");
        assert_eq!(mime_for(Path::new("cue.webm")), "audio/webm");
        assert_eq!(mime_for(Path::new("clip.bin")), "application/octet-stream");
    }

    #[test]
    fn parse_range_handles_standard_and_suffix_byte_ranges() {
        assert_eq!(parse_range(None, 100), Ok(None));
        assert_eq!(parse_range(Some("bytes=0-49"), 100), Ok(Some((0, 49))));
        assert_eq!(parse_range(Some("bytes=50-"), 100), Ok(Some((50, 99))));
        assert_eq!(parse_range(Some("bytes=-20"), 100), Ok(Some((80, 99))));
        assert_eq!(parse_range(Some("bytes=100-120"), 100), Err(()));
    }
}

//! Pure-std, zero-dependency Rust Fast-Boot Local Gateway for UltimateDESIGN Desktop.
//!
//! Binds `127.0.0.1:<port>` in < 15 ms so Electron opens the desktop workbench
//! immediately while the Python spatial backend cold-starts in parallel:
//! - Serves `/api/v1/system/health`, `OPTIONS` CORS preflight, buffered
//!   `/api/urban-draw/session`, `/api/v1/system/jobs`, `/api/v1/system/projects`
//!   (from `registry.json`), and static `/output/*`, `/static/*`, `/legacy-assets/*`
//!   natively in < 1 ms without touching DuckDB.
//! - Polls Python `/api/v1/system/health` every 30 ms; once ready, replays any
//!   in-memory cached UrbanDraw device session BEFORE unblocking queued requests.
//! - Transparently reverse-proxies all other HTTP/1.1 traffic (including chunked
//!   request uploads up to 256 MB, binary Float32Array/MVT/GZip responses, and
//!   zero-buffered `text/event-stream` SSE streams) to `127.0.0.1:<backend_port>`.

use std::env;
use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const DEFAULT_HOST: &str = "127.0.0.1";
const DEFAULT_PORT: u16 = 8765;
const DEFAULT_VERSION: &str = "7.3.2";
const DEFAULT_PROJECT_ID: &str = "changchun_default";
const TRUSTED_API_ORIGIN: &str = "https://draw.239020.xyz";
const TRUSTED_WEB_ORIGIN: &str = "https://draw.jiyan.ink";

const MAX_HEADER_BYTES: usize = 64 * 1024;
const MAX_BODY_BYTES: usize = 256 * 1024 * 1024;
const MAX_JSON_DEPTH: usize = 64;
const PROXY_STREAM_BUF_SIZE: usize = 4096;
const STATIC_STREAM_BUF_SIZE: usize = 64 * 1024;
const DEFAULT_BACKEND_WAIT_SECS: u64 = 45;
const POLL_INTERVAL_MS: u64 = 30;

// ============================================================================
// 1. Parent Process Watchdog (Windows Win32 FFI / Unix kill(pid, 0))
// ============================================================================

#[cfg(windows)]
mod parent_watch {
    use std::ffi::c_void;

    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const STILL_ACTIVE: u32 = 259;

    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(desired_access: u32, inherit_handle: i32, process_id: u32) -> *mut c_void;
        fn GetExitCodeProcess(process: *mut c_void, exit_code: *mut u32) -> i32;
        fn CloseHandle(object: *mut c_void) -> i32;
    }

    pub fn is_parent_alive(pid: u32) -> bool {
        if pid == 0 {
            return true;
        }
        unsafe {
            let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if handle.is_null() {
                return false;
            }
            let mut exit_code: u32 = 0;
            let ok = GetExitCodeProcess(handle, &mut exit_code);
            CloseHandle(handle);
            if ok == 0 {
                return true;
            }
            exit_code == STILL_ACTIVE
        }
    }
}

#[cfg(unix)]
mod parent_watch {
    extern "C" {
        fn kill(pid: i32, sig: i32) -> i32;
    }

    pub fn is_parent_alive(pid: u32) -> bool {
        if pid == 0 {
            return true;
        }
        let Ok(pid_i32) = i32::try_from(pid) else {
            return false;
        };
        if pid_i32 <= 0 {
            return false;
        }
        let res = unsafe { kill(pid_i32, 0) };
        if res == 0 {
            return true;
        }
        matches!(
            std::io::Error::last_os_error().kind(),
            std::io::ErrorKind::PermissionDenied
        )
    }
}

#[cfg(not(any(windows, unix)))]
mod parent_watch {
    pub fn is_parent_alive(_pid: u32) -> bool {
        true
    }
}

fn spawn_parent_watchdog(pid: u32) {
    if pid == 0 {
        return;
    }
    let _ = thread::Builder::new()
        .name("ud-parent-watchdog".to_string())
        .spawn(move || loop {
            thread::sleep(Duration::from_secs(2));
            if !parent_watch::is_parent_alive(pid) {
                std::process::exit(0);
            }
        });
}

// ============================================================================
// 2. Minimal Spec-Compliant RFC 8259 JSON Parser & Serializer (Zero Deps)
// ============================================================================

mod json {
    use super::MAX_JSON_DEPTH;

    #[derive(Clone, Debug, PartialEq)]
    pub enum JsonValue {
        Null,
        Bool(bool),
        Number(String),
        Str(String),
        Array(Vec<JsonValue>),
        Object(Vec<(String, JsonValue)>),
    }

    impl JsonValue {
        pub fn as_object(&self) -> Option<&[(String, JsonValue)]> {
            match self {
                JsonValue::Object(entries) => Some(entries),
                _ => None,
            }
        }

        pub fn as_str(&self) -> Option<&str> {
            match self {
                JsonValue::Str(s) => Some(s.as_str()),
                _ => None,
            }
        }

        pub fn get(&self, key: &str) -> Option<&JsonValue> {
            self.as_object()?
                .iter()
                .rev()
                .find(|(k, _)| k == key)
                .map(|(_, v)| v)
        }

        pub fn get_str(&self, key: &str) -> Option<&str> {
            self.get(key)?.as_str()
        }

        pub fn set_key(&mut self, key: impl Into<String>, value: JsonValue) {
            if let JsonValue::Object(entries) = self {
                let key_str = key.into();
                if let Some(existing) = entries.iter_mut().find(|(k, _)| k == &key_str) {
                    existing.1 = value;
                } else {
                    entries.push((key_str, value));
                }
            }
        }

        pub fn to_json_string(&self) -> String {
            let mut out = String::new();
            self.write_to(&mut out);
            out
        }

        fn write_to(&self, out: &mut String) {
            match self {
                JsonValue::Null => out.push_str("null"),
                JsonValue::Bool(true) => out.push_str("true"),
                JsonValue::Bool(false) => out.push_str("false"),
                JsonValue::Number(raw) => out.push_str(raw),
                JsonValue::Str(s) => write_escaped_str(out, s),
                JsonValue::Array(items) => {
                    out.push('[');
                    for (idx, item) in items.iter().enumerate() {
                        if idx > 0 {
                            out.push(',');
                        }
                        item.write_to(out);
                    }
                    out.push(']');
                }
                JsonValue::Object(entries) => {
                    out.push('{');
                    for (idx, (k, v)) in entries.iter().enumerate() {
                        if idx > 0 {
                            out.push(',');
                        }
                        write_escaped_str(out, k);
                        out.push(':');
                        v.write_to(out);
                    }
                    out.push('}');
                }
            }
        }
    }

    pub fn write_escaped_str(out: &mut String, s: &str) {
        out.push('"');
        for ch in s.chars() {
            match ch {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\u{0008}' => out.push_str("\\b"),
                '\u{000C}' => out.push_str("\\f"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                c if (c as u32) < 0x20 => {
                    let code = c as u32;
                    out.push_str(&format!("\\u{:04x}", code));
                }
                c => out.push(c),
            }
        }
        out.push('"');
    }

    pub fn parse(input: &str) -> Result<JsonValue, &'static str> {
        let mut p = Parser {
            bytes: input.as_bytes(),
            pos: 0,
        };
        p.skip_ws();
        let val = p.parse_value(0)?;
        p.skip_ws();
        if p.pos != p.bytes.len() {
            return Err("trailing characters after JSON value");
        }
        Ok(val)
    }

    struct Parser<'a> {
        bytes: &'a [u8],
        pos: usize,
    }

    impl<'a> Parser<'a> {
        fn peek(&self) -> Option<u8> {
            self.bytes.get(self.pos).copied()
        }

        fn next_byte(&mut self) -> Option<u8> {
            let b = self.peek()?;
            self.pos += 1;
            Some(b)
        }

        fn skip_ws(&mut self) {
            while let Some(b) = self.peek() {
                if matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
                    self.pos += 1;
                } else {
                    break;
                }
            }
        }

        fn parse_value(&mut self, depth: usize) -> Result<JsonValue, &'static str> {
            if depth > MAX_JSON_DEPTH {
                return Err("JSON nesting depth exceeded");
            }
            self.skip_ws();
            match self.peek() {
                Some(b'{') => self.parse_object(depth + 1),
                Some(b'[') => self.parse_array(depth + 1),
                Some(b'"') => self.parse_string().map(JsonValue::Str),
                Some(b't') => self.expect_literal(b"true", JsonValue::Bool(true)),
                Some(b'f') => self.expect_literal(b"false", JsonValue::Bool(false)),
                Some(b'n') => self.expect_literal(b"null", JsonValue::Null),
                Some(b'-') | Some(b'0'..=b'9') => self.parse_number(),
                _ => Err("unexpected token in JSON"),
            }
        }

        fn expect_literal(
            &mut self,
            lit: &[u8],
            val: JsonValue,
        ) -> Result<JsonValue, &'static str> {
            if self.bytes[self.pos..].starts_with(lit) {
                self.pos += lit.len();
                Ok(val)
            } else {
                Err("invalid JSON literal")
            }
        }

        fn parse_object(&mut self, depth: usize) -> Result<JsonValue, &'static str> {
            self.pos += 1; // '{'
            let mut entries = Vec::new();
            self.skip_ws();
            if self.peek() == Some(b'}') {
                self.pos += 1;
                return Ok(JsonValue::Object(entries));
            }
            loop {
                self.skip_ws();
                if self.peek() != Some(b'"') {
                    return Err("expected string key in JSON object");
                }
                let key = self.parse_string()?;
                self.skip_ws();
                if self.next_byte() != Some(b':') {
                    return Err("expected ':' after JSON object key");
                }
                let val = self.parse_value(depth)?;
                entries.push((key, val));
                self.skip_ws();
                match self.next_byte() {
                    Some(b',') => continue,
                    Some(b'}') => break,
                    _ => return Err("expected ',' or '}' in JSON object"),
                }
            }
            Ok(JsonValue::Object(entries))
        }

        fn parse_array(&mut self, depth: usize) -> Result<JsonValue, &'static str> {
            self.pos += 1; // '['
            let mut items = Vec::new();
            self.skip_ws();
            if self.peek() == Some(b']') {
                self.pos += 1;
                return Ok(JsonValue::Array(items));
            }
            loop {
                let val = self.parse_value(depth)?;
                items.push(val);
                self.skip_ws();
                match self.next_byte() {
                    Some(b',') => continue,
                    Some(b']') => break,
                    _ => return Err("expected ',' or ']' in JSON array"),
                }
            }
            Ok(JsonValue::Array(items))
        }

        fn parse_string(&mut self) -> Result<String, &'static str> {
            if self.next_byte() != Some(b'"') {
                return Err("expected opening quote");
            }
            let mut out = String::new();
            let mut chunk_start = self.pos;
            while let Some(b) = self.peek() {
                if b == b'"' {
                    let s = std::str::from_utf8(&self.bytes[chunk_start..self.pos])
                        .map_err(|_| "invalid UTF-8 in JSON string")?;
                    out.push_str(s);
                    self.pos += 1;
                    return Ok(out);
                }
                if b == b'\\' {
                    let s = std::str::from_utf8(&self.bytes[chunk_start..self.pos])
                        .map_err(|_| "invalid UTF-8 in JSON string")?;
                    out.push_str(s);
                    self.pos += 1;
                    let esc = self.next_byte().ok_or("unterminated JSON escape")?;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{0008}'),
                        b'f' => out.push('\u{000C}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let code1 = self.parse_hex4()?;
                            if (0xD800..=0xDBFF).contains(&code1) {
                                if self.bytes[self.pos..].starts_with(b"\\u") {
                                    self.pos += 2;
                                    let code2 = self.parse_hex4()?;
                                    if !(0xDC00..=0xDFFF).contains(&code2) {
                                        return Err("invalid low surrogate in JSON");
                                    }
                                    let combined = 0x10000
                                        + (((code1 as u32 - 0xD800) << 10)
                                            | (code2 as u32 - 0xDC00));
                                    let ch = char::from_u32(combined)
                                        .ok_or("invalid unicode scalar")?;
                                    out.push(ch);
                                } else {
                                    return Err("unpaired high surrogate in JSON");
                                }
                            } else {
                                let ch = char::from_u32(code1 as u32)
                                    .ok_or("invalid unicode escape in JSON")?;
                                out.push(ch);
                            }
                        }
                        _ => return Err("unknown JSON escape sequence"),
                    }
                    chunk_start = self.pos;
                } else if b < 0x20 {
                    return Err("unescaped control character in JSON string");
                } else {
                    self.pos += 1;
                }
            }
            Err("unterminated JSON string")
        }

        fn parse_hex4(&mut self) -> Result<u16, &'static str> {
            if self.pos + 4 > self.bytes.len() {
                return Err("truncated \\u escape");
            }
            let slice = std::str::from_utf8(&self.bytes[self.pos..self.pos + 4])
                .map_err(|_| "invalid hex escape")?;
            let val = u16::from_str_radix(slice, 16).map_err(|_| "invalid hex digits")?;
            self.pos += 4;
            Ok(val)
        }

        fn parse_number(&mut self) -> Result<JsonValue, &'static str> {
            let start = self.pos;
            if self.peek() == Some(b'-') {
                self.pos += 1;
            }
            match self.peek() {
                Some(b'0') => self.pos += 1,
                Some(b'1'..=b'9') => {
                    self.pos += 1;
                    while matches!(self.peek(), Some(b'0'..=b'9')) {
                        self.pos += 1;
                    }
                }
                _ => return Err("invalid JSON number"),
            }
            if self.peek() == Some(b'.') {
                self.pos += 1;
                if !matches!(self.peek(), Some(b'0'..=b'9')) {
                    return Err("invalid JSON fractional number");
                }
                while matches!(self.peek(), Some(b'0'..=b'9')) {
                    self.pos += 1;
                }
            }
            if matches!(self.peek(), Some(b'e' | b'E')) {
                self.pos += 1;
                if matches!(self.peek(), Some(b'+' | b'-')) {
                    self.pos += 1;
                }
                if !matches!(self.peek(), Some(b'0'..=b'9')) {
                    return Err("invalid JSON exponent");
                }
                while matches!(self.peek(), Some(b'0'..=b'9')) {
                    self.pos += 1;
                }
            }
            let raw = std::str::from_utf8(&self.bytes[start..self.pos])
                .map_err(|_| "invalid UTF-8 in number")?;
            Ok(JsonValue::Number(raw.to_string()))
        }
    }
}

use json::JsonValue;

// ============================================================================
// 3. Gateway Configuration & Shared State
// ============================================================================

#[derive(Clone, Debug)]
struct GatewayConfig {
    host: String,
    port: u16,
    backend_port: u16,
    session_token: String,
    workspace_root: PathBuf,
    hot_workspace_dir: Option<PathBuf>,
    user_data_dir: Option<PathBuf>,
    parent_pid: Option<u32>,
    backend_wait_timeout: Duration,
}

impl GatewayConfig {
    fn from_args_and_env() -> Result<Self, String> {
        let mut host = env::var("UD_HOST")
            .ok()
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| DEFAULT_HOST.to_string());
        let mut port = env::var("UD_PORT")
            .ok()
            .and_then(|s| s.trim().parse::<u16>().ok())
            .unwrap_or(DEFAULT_PORT);
        let mut backend_port = env::var("UD_BACKEND_PORT")
            .ok()
            .and_then(|s| s.trim().parse::<u16>().ok())
            .unwrap_or(0);

        let args: Vec<String> = env::args().skip(1).collect();
        let mut i = 0;
        while i < args.len() {
            let arg = args[i].as_str();
            if arg == "--host" {
                i += 1;
                let val = args.get(i).ok_or("Missing value for --host")?;
                host = val.trim().to_string();
            } else if let Some(val) = arg.strip_prefix("--host=") {
                host = val.trim().to_string();
            } else if arg == "--port" {
                i += 1;
                let val = args.get(i).ok_or("Missing value for --port")?;
                port = val
                    .trim()
                    .parse::<u16>()
                    .map_err(|_| format!("Invalid --port value: {}", val))?;
            } else if let Some(val) = arg.strip_prefix("--port=") {
                port = val
                    .trim()
                    .parse::<u16>()
                    .map_err(|_| format!("Invalid --port value: {}", val))?;
            } else if arg == "--backend-port" {
                i += 1;
                let val = args.get(i).ok_or("Missing value for --backend-port")?;
                backend_port = val
                    .trim()
                    .parse::<u16>()
                    .map_err(|_| format!("Invalid --backend-port value: {}", val))?;
            } else if let Some(val) = arg.strip_prefix("--backend-port=") {
                backend_port = val
                    .trim()
                    .parse::<u16>()
                    .map_err(|_| format!("Invalid --backend-port value: {}", val))?;
            }
            i += 1;
        }

        let session_token = env::var("UD_SESSION_TOKEN")
            .unwrap_or_default()
            .trim()
            .to_string();
        let workspace_root = env::var("UD_WORKSPACE_ROOT")
            .ok()
            .filter(|s| !s.trim().is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));
        let hot_workspace_dir = env::var("UD_HOT_WORKSPACE_DIR")
            .ok()
            .filter(|s| !s.trim().is_empty())
            .map(PathBuf::from);
        let user_data_dir = env::var("UD_USER_DATA_DIR")
            .ok()
            .filter(|s| !s.trim().is_empty())
            .map(PathBuf::from);
        let parent_pid = env::var("UD_PARENT_PID")
            .ok()
            .and_then(|s| s.trim().parse::<u32>().ok())
            .filter(|&p| p > 0);

        Ok(Self {
            host,
            port,
            backend_port,
            session_token,
            workspace_root,
            hot_workspace_dir,
            user_data_dir,
            parent_pid,
            backend_wait_timeout: Duration::from_secs(DEFAULT_BACKEND_WAIT_SECS),
        })
    }
}

#[derive(Clone, Debug)]
struct UrbanDrawMeta {
    device_id: String,
    device_name: String,
    email_masked: String,
    username: String,
    expires_at: String,
    api_base_url: String,
    web_base_url: String,
}

impl UrbanDrawMeta {
    fn to_json_value(meta: Option<&UrbanDrawMeta>) -> JsonValue {
        match meta {
            None => JsonValue::Object(vec![
                ("connected".into(), JsonValue::Bool(false)),
                ("device_id".into(), JsonValue::Str(String::new())),
                ("device_name".into(), JsonValue::Str(String::new())),
                ("email_masked".into(), JsonValue::Str(String::new())),
                ("username".into(), JsonValue::Str(String::new())),
                ("expires_at".into(), JsonValue::Str(String::new())),
                (
                    "api_base_url".into(),
                    JsonValue::Str(TRUSTED_API_ORIGIN.to_string()),
                ),
                (
                    "web_base_url".into(),
                    JsonValue::Str(TRUSTED_WEB_ORIGIN.to_string()),
                ),
            ]),
            Some(m) => JsonValue::Object(vec![
                ("connected".into(), JsonValue::Bool(true)),
                ("device_id".into(), JsonValue::Str(m.device_id.clone())),
                ("device_name".into(), JsonValue::Str(m.device_name.clone())),
                (
                    "email_masked".into(),
                    JsonValue::Str(m.email_masked.clone()),
                ),
                ("username".into(), JsonValue::Str(m.username.clone())),
                ("expires_at".into(), JsonValue::Str(m.expires_at.clone())),
                (
                    "api_base_url".into(),
                    JsonValue::Str(m.api_base_url.clone()),
                ),
                (
                    "web_base_url".into(),
                    JsonValue::Str(m.web_base_url.clone()),
                ),
            ]),
        }
    }
}

#[derive(Default)]
struct UrbanDrawSessionCache {
    generation: u64,
    /// Kept strictly in memory; NEVER written to disk or logged.
    raw_json: Option<Vec<u8>>,
    masked_meta: Option<UrbanDrawMeta>,
}

struct GatewayState {
    config: GatewayConfig,
    version: String,
    backend_ready_fast: AtomicBool,
    ready_lock: Mutex<bool>,
    ready_cvar: Condvar,
    shutdown: AtomicBool,
    /// Strict lock ordering: ALWAYS acquire `urban_draw_session` BEFORE `ready_lock` if both needed.
    urban_draw_session: Mutex<UrbanDrawSessionCache>,
}

impl GatewayState {
    fn new(config: GatewayConfig) -> Self {
        let version = read_app_version(&config);
        Self {
            config,
            version,
            backend_ready_fast: AtomicBool::new(false),
            ready_lock: Mutex::new(false),
            ready_cvar: Condvar::new(),
            shutdown: AtomicBool::new(false),
            urban_draw_session: Mutex::new(UrbanDrawSessionCache::default()),
        }
    }

    fn is_backend_ready(&self) -> bool {
        self.backend_ready_fast.load(Ordering::Acquire)
    }

    fn wait_for_backend_ready(&self, timeout: Duration) -> bool {
        if self.is_backend_ready() {
            return true;
        }
        if self.config.backend_port == 0 {
            return false;
        }
        let deadline = Instant::now() + timeout;
        let mut guard = self.ready_lock.lock().unwrap_or_else(|e| e.into_inner());
        while !*guard {
            if self.shutdown.load(Ordering::Acquire) {
                return false;
            }
            let now = Instant::now();
            if now >= deadline {
                return false;
            }
            let remaining = deadline.saturating_duration_since(now);
            let wait_slice = remaining.min(Duration::from_millis(250));
            let (new_guard, _) = self
                .ready_cvar
                .wait_timeout(guard, wait_slice)
                .unwrap_or_else(|e| e.into_inner());
            guard = new_guard;
        }
        true
    }

    fn has_cached_urban_draw_session(&self) -> bool {
        let guard = self
            .urban_draw_session
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        guard.raw_json.is_some()
    }
}

// ============================================================================
// 4. Security, CORS, Origin Sanitization & Config Readers
// ============================================================================

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    let max_len = a.len().max(b.len());
    let mut diff: usize = a.len() ^ b.len();
    for i in 0..max_len {
        let x = if i < a.len() { a[i] } else { 0 };
        let y = if i < b.len() { b[i] } else { 0 };
        diff |= (x ^ y) as usize;
    }
    std::hint::black_box(diff) == 0
}

fn sanitize_header_value(val: &str) -> Option<&str> {
    let trimmed = val.trim();
    if trimmed.is_empty() || trimmed.bytes().any(|b| b == b'\r' || b == b'\n' || b == 0) {
        None
    } else {
        Some(trimmed)
    }
}

fn is_allowed_origin(origin: &str) -> bool {
    let Some(clean) = sanitize_header_value(origin) else {
        return false;
    };
    if clean == "app://ultimatedesign" {
        return true;
    }
    let rest = if let Some(r) = clean.strip_prefix("http://") {
        r
    } else if let Some(r) = clean.strip_prefix("https://") {
        r
    } else {
        return false;
    };
    let after_host = if let Some(r) = rest.strip_prefix("127.0.0.1") {
        r
    } else if let Some(r) = rest.strip_prefix("localhost") {
        r
    } else {
        return false;
    };
    if after_host.is_empty() {
        return true;
    }
    if let Some(port_part) = after_host.strip_prefix(':') {
        !port_part.is_empty() && port_part.bytes().all(|b| b.is_ascii_digit())
    } else {
        false
    }
}

fn is_allowed_host(host: &str) -> bool {
    let Some(clean) = sanitize_header_value(host) else {
        return false;
    };
    let lower = clean.to_ascii_lowercase();
    let after_host = if let Some(r) = lower.strip_prefix("127.0.0.1") {
        r
    } else if let Some(r) = lower.strip_prefix("localhost") {
        r
    } else if let Some(r) = lower.strip_prefix("[::1]") {
        r
    } else {
        return false;
    };
    if after_host.is_empty() {
        return true;
    }
    if let Some(port_part) = after_host.strip_prefix(':') {
        !port_part.is_empty() && port_part.bytes().all(|b| b.is_ascii_digit())
    } else {
        false
    }
}

fn sanitize_trusted_api_origin(raw: &str) -> &'static str {
    let cleaned = raw.trim();
    let Some(rest) = cleaned
        .strip_prefix("https://")
        .or_else(|| cleaned.strip_prefix("HTTPS://"))
    else {
        return TRUSTED_API_ORIGIN;
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.contains('@') {
        return TRUSTED_API_ORIGIN;
    }
    let (host, port_ok) = match authority.split_once(':') {
        Some((h, p)) => (h, p == "443"),
        None => (authority, true),
    };
    if !port_ok {
        return TRUSTED_API_ORIGIN;
    }
    let host_lc = host.trim_end_matches('.').to_ascii_lowercase();
    match host_lc.as_str() {
        "draw.239020.xyz" => TRUSTED_API_ORIGIN,
        "draw.jiyan.ink" => TRUSTED_WEB_ORIGIN,
        _ => TRUSTED_API_ORIGIN,
    }
}

fn sanitize_trusted_web_origin(raw: &str) -> &'static str {
    let cleaned = raw.trim();
    let Some(rest) = cleaned
        .strip_prefix("https://")
        .or_else(|| cleaned.strip_prefix("HTTPS://"))
    else {
        return TRUSTED_WEB_ORIGIN;
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.contains('@') {
        return TRUSTED_WEB_ORIGIN;
    }
    let (host, port_ok) = match authority.split_once(':') {
        Some((h, p)) => (h, p == "443"),
        None => (authority, true),
    };
    if port_ok && host.trim_end_matches('.').eq_ignore_ascii_case("draw.jiyan.ink") {
        TRUSTED_WEB_ORIGIN
    } else {
        TRUSTED_WEB_ORIGIN
    }
}

fn read_app_version(config: &GatewayConfig) -> String {
    let mut candidates = Vec::new();
    if let Some(hot_dir) = &config.hot_workspace_dir {
        candidates.push(hot_dir.join("src").join("__version__.py"));
    }
    candidates.push(config.workspace_root.join("src").join("__version__.py"));

    for path in candidates {
        if let Ok(content) = fs::read_to_string(&path) {
            if let Some(ver) = parse_python_version_file(&content) {
                return ver;
            }
        }
    }
    DEFAULT_VERSION.to_string()
}

fn parse_python_version_file(content: &str) -> Option<String> {
    for line in content.lines() {
        let trimmed = line.trim();
        if !trimmed.starts_with("__version__") {
            continue;
        }
        let (_, rhs) = trimmed.split_once('=')?;
        let rhs = rhs.trim();
        for quote in ['"', '\''] {
            if let Some(rest) = rhs.strip_prefix(quote) {
                if let Some(end) = rest.find(quote) {
                    let candidate = rest[..end].trim();
                    if !candidate.is_empty() {
                        return Some(candidate.to_string());
                    }
                }
            }
        }
    }
    None
}

fn registry_json_path(config: &GatewayConfig) -> PathBuf {
    if let Some(user_dir) = &config.user_data_dir {
        user_dir.join("projects").join("registry.json")
    } else {
        config
            .workspace_root
            .join("data")
            .join("projects")
            .join("registry.json")
    }
}

fn read_active_project_id(config: &GatewayConfig) -> String {
    let path = registry_json_path(config);
    let Ok(raw) = fs::read_to_string(&path) else {
        return DEFAULT_PROJECT_ID.to_string();
    };
    let Ok(val) = json::parse(&raw) else {
        return DEFAULT_PROJECT_ID.to_string();
    };
    val.get_str("active_project_id")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
        .unwrap_or_else(|| DEFAULT_PROJECT_ID.to_string())
}

fn user_home_dir() -> Option<PathBuf> {
    #[cfg(windows)]
    {
        env::var_os("USERPROFILE")
            .or_else(|| env::var_os("HOME"))
            .map(PathBuf::from)
    }
    #[cfg(not(windows))]
    {
        env::var_os("HOME").map(PathBuf::from)
    }
}

fn is_valid_manual_key(raw: &str) -> bool {
    let key = raw.trim();
    if key.is_empty() {
        return false;
    }
    let upper = key.to_ascii_uppercase();
    if upper == "PLACEHOLDER" || upper.starts_with("YOUR_") || key.contains("****") {
        return false;
    }
    true
}

fn is_local_ollama_url(raw: &str) -> bool {
    let trimmed = raw.trim();
    let rest = if let Some(r) = trimmed.strip_prefix("http://") {
        r
    } else if let Some(r) = trimmed.strip_prefix("https://") {
        r
    } else {
        return false;
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let lower = authority.to_ascii_lowercase();
    lower == "127.0.0.1:11434" || lower == "localhost:11434" || lower == "[::1]:11434"
}

fn is_urban_draw_url(raw: &str) -> bool {
    let lower = raw.trim().to_ascii_lowercase();
    lower.contains("draw.239020.xyz") || lower.contains("draw.jiyan.ink")
}

fn check_llm_configured(state: &GatewayState) -> bool {
    if state.has_cached_urban_draw_session() {
        return true;
    }

    let cfg_json = user_home_dir()
        .map(|h| h.join(".ultimatedesign").join("config.json"))
        .and_then(|p| fs::read_to_string(p).ok())
        .and_then(|s| json::parse(&s).ok());

    let effective_str = |key: &str| -> String {
        if let Ok(v) = env::var(key) {
            if !v.trim().is_empty() {
                return v;
            }
        }
        cfg_json
            .as_ref()
            .and_then(|j| j.get_str(key))
            .unwrap_or("")
            .to_string()
    };

    let api_url = effective_str("LLM_API_URL");
    if is_local_ollama_url(&api_url) {
        return true;
    }

    let deepseek_key = effective_str("DEEPSEEK_API_KEY");
    if is_urban_draw_url(&api_url) {
        if is_valid_manual_key(&deepseek_key)
            && (deepseek_key.trim().starts_with("ud_live_")
                || deepseek_key.trim().starts_with("ud_dev_"))
        {
            return true;
        }
        let gemini_key = effective_str("GEMINI_API_KEY");
        if is_valid_manual_key(&gemini_key)
            && (gemini_key.trim().starts_with("ud_live_")
                || gemini_key.trim().starts_with("ud_dev_"))
        {
            return true;
        }
        return false;
    }

    is_valid_manual_key(&deepseek_key)
}

// ============================================================================
// 5. HTTP/1.1 Request Parser & Response Helpers
// ============================================================================

struct HttpRequest {
    method: String,
    target: String,
    path: String,
    query: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl HttpRequest {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    fn query_param(&self, key: &str) -> Option<String> {
        if self.query.is_empty() {
            return None;
        }
        for pair in self.query.split('&') {
            if pair.is_empty() {
                continue;
            }
            let (k, v) = match pair.split_once('=') {
                Some((k, v)) => (k, v),
                None => (pair, ""),
            };
            if k == key {
                return Some(percent_decode(v));
            }
        }
        None
    }
}

enum HttpReadError {
    Eof,
    BadRequest(&'static str),
    HeaderTooLarge,
    PayloadTooLarge,
    Io,
}

fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || haystack.len() < needle.len() {
        return None;
    }
    haystack.windows(needle.len()).position(|w| w == needle)
}

fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(h), Some(l)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2])) {
                out.push((h << 4) | l);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

struct BufferedReader<'a> {
    stream: &'a mut TcpStream,
    buf: Vec<u8>,
    pos: usize,
}

impl<'a> BufferedReader<'a> {
    fn new(stream: &'a mut TcpStream, initial: Vec<u8>) -> Self {
        Self {
            stream,
            buf: initial,
            pos: 0,
        }
    }

    fn remaining(&self) -> &[u8] {
        &self.buf[self.pos..]
    }

    fn compact_if_needed(&mut self) {
        if self.pos > 0 && (self.pos >= 8192 || self.pos == self.buf.len()) {
            self.buf.drain(..self.pos);
            self.pos = 0;
        }
    }

    fn fill_more(&mut self) -> Result<usize, HttpReadError> {
        self.compact_if_needed();
        let mut tmp = [0u8; 8192];
        loop {
            match self.stream.read(&mut tmp) {
                Ok(n) => {
                    self.buf.extend_from_slice(&tmp[..n]);
                    return Ok(n);
                }
                Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(_) => return Err(HttpReadError::Io),
            }
        }
    }

    fn read_line_crlf(&mut self, max_len: usize) -> Result<Vec<u8>, HttpReadError> {
        loop {
            if let Some(rel) = find_subslice(self.remaining(), b"\r\n") {
                let start = self.pos;
                let end = self.pos + rel;
                let line = self.buf[start..end].to_vec();
                self.pos = end + 2;
                return Ok(line);
            }
            if self.remaining().len() > max_len {
                return Err(HttpReadError::BadRequest("chunk header line too long"));
            }
            if self.fill_more()? == 0 {
                return Err(HttpReadError::BadRequest("unexpected EOF in chunked body"));
            }
        }
    }

    fn read_exact_bytes(&mut self, mut count: usize, dst: &mut Vec<u8>) -> Result<(), HttpReadError> {
        while count > 0 {
            let avail = self.remaining().len();
            if avail > 0 {
                let take = avail.min(count);
                dst.extend_from_slice(&self.buf[self.pos..self.pos + take]);
                self.pos += take;
                count -= take;
                continue;
            }
            if self.fill_more()? == 0 {
                return Err(HttpReadError::BadRequest("unexpected EOF while reading body"));
            }
        }
        Ok(())
    }

    fn expect_crlf(&mut self) -> Result<(), HttpReadError> {
        let mut crlf = Vec::with_capacity(2);
        self.read_exact_bytes(2, &mut crlf)?;
        if crlf == b"\r\n" {
            Ok(())
        } else {
            Err(HttpReadError::BadRequest("missing CRLF after chunk"))
        }
    }
}

fn read_http_request(stream: &mut TcpStream) -> Result<HttpRequest, HttpReadError> {
    let mut raw = Vec::with_capacity(2048);
    let mut tmp = [0u8; 4096];

    let header_end = loop {
        if let Some(pos) = find_subslice(&raw, b"\r\n\r\n") {
            break pos;
        }
        if raw.len() > MAX_HEADER_BYTES {
            return Err(HttpReadError::HeaderTooLarge);
        }
        match stream.read(&mut tmp) {
            Ok(0) => {
                if raw.is_empty() {
                    return Err(HttpReadError::Eof);
                }
                return Err(HttpReadError::BadRequest("incomplete HTTP headers"));
            }
            Ok(n) => raw.extend_from_slice(&tmp[..n]),
            Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(HttpReadError::Io),
        }
    };

    let head_str = std::str::from_utf8(&raw[..header_end])
        .map_err(|_| HttpReadError::BadRequest("non-UTF-8 HTTP headers"))?;
    let mut lines = head_str.split("\r\n");
    let request_line = lines
        .next()
        .ok_or(HttpReadError::BadRequest("missing request line"))?;
    let mut parts = request_line.split_whitespace();
    let method = parts
        .next()
        .ok_or(HttpReadError::BadRequest("missing HTTP method"))?
        .to_string();
    let target = parts
        .next()
        .ok_or(HttpReadError::BadRequest("missing request target"))?
        .to_string();
    let _version = parts
        .next()
        .ok_or(HttpReadError::BadRequest("missing HTTP version"))?;

    let mut headers = Vec::new();
    for line in lines {
        if line.is_empty() {
            continue;
        }
        let Some((name, value)) = line.split_once(':') else {
            return Err(HttpReadError::BadRequest("malformed HTTP header"));
        };
        headers.push((name.trim().to_string(), value.trim().to_string()));
    }

    let (path, query) = match target.split_once('?') {
        Some((p, q)) => (p.to_string(), q.to_string()),
        None => (target.clone(), String::new()),
    };

    // Honor Expect: 100-continue before reading request body
    if headers.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("expect") && v.to_ascii_lowercase().contains("100-continue")
    }) {
        let _ = stream.write_all(b"HTTP/1.1 100 Continue\r\n\r\n");
        let _ = stream.flush();
    }

    let leftover = raw[header_end + 4..].to_vec();
    let is_chunked = headers.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("transfer-encoding") && v.to_ascii_lowercase().contains("chunked")
    });

    let body = if is_chunked {
        let mut reader = BufferedReader::new(stream, leftover);
        let mut decoded = Vec::new();
        loop {
            let line = reader.read_line_crlf(1024)?;
            let line_str = std::str::from_utf8(&line)
                .map_err(|_| HttpReadError::BadRequest("invalid chunk size line"))?;
            let size_hex = line_str.split(';').next().unwrap_or("").trim();
            let chunk_size = usize::from_str_radix(size_hex, 16)
                .map_err(|_| HttpReadError::BadRequest("invalid hex chunk size"))?;
            if chunk_size == 0 {
                // Consume optional trailer headers until blank line
                loop {
                    let trailer = reader.read_line_crlf(8192)?;
                    if trailer.is_empty() {
                        break;
                    }
                }
                break;
            }
            if decoded.len().saturating_add(chunk_size) > MAX_BODY_BYTES {
                return Err(HttpReadError::PayloadTooLarge);
            }
            reader.read_exact_bytes(chunk_size, &mut decoded)?;
            reader.expect_crlf()?;
        }
        decoded
    } else if let Some((_, cl_val)) = headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
    {
        let content_len = cl_val
            .trim()
            .parse::<usize>()
            .map_err(|_| HttpReadError::BadRequest("invalid Content-Length"))?;
        if content_len > MAX_BODY_BYTES {
            return Err(HttpReadError::PayloadTooLarge);
        }
        let mut body = Vec::with_capacity(content_len.min(64 * 1024));
        let mut reader = BufferedReader::new(stream, leftover);
        reader.read_exact_bytes(content_len, &mut body)?;
        body
    } else {
        Vec::new()
    };

    Ok(HttpRequest {
        method,
        target,
        path,
        query,
        headers,
        body,
    })
}

fn verify_session_token(req: &HttpRequest, expected: &str) -> bool {
    if expected.is_empty() {
        return true;
    }
    let expected_bytes = expected.as_bytes();

    for (k, v) in &req.headers {
        if k.eq_ignore_ascii_case("x-ud-token") || k.eq_ignore_ascii_case("x-ud-session-token") {
            if constant_time_eq(v.trim().as_bytes(), expected_bytes) {
                return true;
            }
        } else if k.eq_ignore_ascii_case("authorization") {
            let trimmed = v.trim();
            if trimmed.len() >= 7 && trimmed[..7].eq_ignore_ascii_case("bearer ") {
                let bearer = trimmed[7..].trim();
                if constant_time_eq(bearer.as_bytes(), expected_bytes) {
                    return true;
                }
            }
        }
    }

    if let Some(qtok) = req.query_param("token") {
        if constant_time_eq(qtok.trim().as_bytes(), expected_bytes) {
            return true;
        }
    }

    false
}

fn append_cors_headers(out: &mut String, req: &HttpRequest, is_preflight: bool) {
    let Some(origin) = req.header("origin").and_then(sanitize_header_value) else {
        return;
    };
    if !is_allowed_origin(origin) {
        return;
    }
    out.push_str("Access-Control-Allow-Origin: ");
    out.push_str(origin);
    out.push_str("\r\nAccess-Control-Allow-Credentials: true\r\n");
    out.push_str("Access-Control-Expose-Headers: X-UD-Token, Content-Disposition, Retry-After\r\n");

    if is_preflight {
        out.push_str(
            "Access-Control-Allow-Methods: DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT\r\n",
        );
        if let Some(req_headers) = req
            .header("access-control-request-headers")
            .and_then(sanitize_header_value)
        {
            out.push_str("Access-Control-Allow-Headers: ");
            out.push_str(req_headers);
            out.push_str("\r\n");
        } else {
            out.push_str("Access-Control-Allow-Headers: *\r\n");
        }
        out.push_str("Access-Control-Max-Age: 600\r\n");
        out.push_str(
            "Vary: Origin, Access-Control-Request-Method, Access-Control-Request-Headers\r\n",
        );
    } else {
        out.push_str("Vary: Origin\r\n");
    }
}

fn send_json_response(
    stream: &mut TcpStream,
    req: &HttpRequest,
    status_code: u16,
    reason: &str,
    body_json: &str,
) {
    let body_bytes = body_json.as_bytes();
    let mut head = format!(
        "HTTP/1.1 {} {}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n",
        status_code,
        reason,
        body_bytes.len()
    );
    append_cors_headers(&mut head, req, false);
    head.push_str("\r\n");

    let _ = stream.write_all(head.as_bytes());
    if !req.method.eq_ignore_ascii_case("HEAD") {
        let _ = stream.write_all(body_bytes);
    }
    let _ = stream.flush();
}

fn send_error_json(
    stream: &mut TcpStream,
    req: Option<&HttpRequest>,
    status_code: u16,
    reason: &str,
    detail: &str,
) {
    let payload = JsonValue::Object(vec![("detail".into(), JsonValue::Str(detail.to_string()))])
        .to_json_string();
    let body_bytes = payload.as_bytes();
    let mut head = format!(
        "HTTP/1.1 {} {}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n",
        status_code,
        reason,
        body_bytes.len()
    );
    if let Some(r) = req {
        append_cors_headers(&mut head, r, false);
    }
    head.push_str("\r\n");
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body_bytes);
    let _ = stream.flush();
}

fn send_options_preflight(stream: &mut TcpStream, req: &HttpRequest) {
    let mut head = String::from("HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n");
    append_cors_headers(&mut head, req, true);
    head.push_str("\r\n");
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.flush();
}

// ============================================================================
// 6. Native Fast Handlers (< 1 ms, Zero DuckDB Lock)
// ============================================================================

fn handle_health(stream: &mut TcpStream, req: &HttpRequest, state: &GatewayState) {
    let active_project_id = read_active_project_id(&state.config);
    let rag_protected = state
        .config
        .workspace_root
        .join("data")
        .join("rag_knowledge.json")
        .exists();
    let llm_configured = check_llm_configured(state);
    let mode = if llm_configured { "online" } else { "unconfigured" };
    let backend_ready = state.is_backend_ready();

    let payload = JsonValue::Object(vec![
        ("status".into(), JsonValue::Str("ok".into())),
        ("version".into(), JsonValue::Str(state.version.clone())),
        (
            "active_project_id".into(),
            JsonValue::Str(active_project_id),
        ),
        ("rag_protected".into(), JsonValue::Bool(rag_protected)),
        ("llm_configured".into(), JsonValue::Bool(llm_configured)),
        ("mode".into(), JsonValue::Str(mode.into())),
        ("gateway".into(), JsonValue::Str("rust".into())),
        ("backend_ready".into(), JsonValue::Bool(backend_ready)),
    ])
    .to_json_string();

    send_json_response(stream, req, 200, "OK", &payload);
}

fn parse_urban_draw_session_meta(body: &[u8]) -> Result<UrbanDrawMeta, &'static str> {
    let body_str = std::str::from_utf8(body).map_err(|_| "请求体必须为 UTF-8 JSON")?;
    let val = json::parse(body_str).map_err(|_| "无效的会话 JSON 负载")?;
    let device_token = val
        .get_str("device_token")
        .map(str::trim)
        .unwrap_or("");
    if device_token.len() < 4 || device_token.len() > 512 {
        return Err("设备令牌不能为空");
    }

    let str_field = |k: &str| -> String {
        val.get_str(k).map(str::trim).unwrap_or("").to_string()
    };

    Ok(UrbanDrawMeta {
        device_id: str_field("device_id"),
        device_name: str_field("device_name"),
        email_masked: str_field("email_masked"),
        username: str_field("username"),
        expires_at: str_field("expires_at"),
        api_base_url: sanitize_trusted_api_origin(&str_field("api_base_url")).to_string(),
        web_base_url: sanitize_trusted_web_origin(&str_field("web_base_url")).to_string(),
    })
}

fn handle_post_urban_draw_session(
    stream: &mut TcpStream,
    req: &HttpRequest,
    state: &GatewayState,
) {
    if !verify_session_token(req, &state.config.session_token) {
        send_error_json(stream, Some(req), 401, "Unauthorized", "未授权的桌面会话请求");
        return;
    }

    match parse_urban_draw_session_meta(&req.body) {
        Ok(meta) => {
            // Check backend readiness while holding `urban_draw_session` lock so there is
            // zero TOCTOU race with the readiness poller's replay loop.
            let backend_is_ready = {
                let mut cache = state
                    .urban_draw_session
                    .lock()
                    .unwrap_or_else(|e| e.into_inner());
                cache.generation = cache.generation.wrapping_add(1);
                cache.raw_json = Some(req.body.clone());
                cache.masked_meta = Some(meta.clone());
                state.is_backend_ready()
            };

            if backend_is_ready {
                proxy_to_backend(stream, req, state);
            } else {
                let payload = UrbanDrawMeta::to_json_value(Some(&meta)).to_json_string();
                send_json_response(stream, req, 200, "OK", &payload);
            }
        }
        Err(msg) => {
            if state.is_backend_ready() {
                proxy_to_backend(stream, req, state);
            } else {
                send_error_json(stream, Some(req), 400, "Bad Request", msg);
            }
        }
    }
}

fn handle_get_urban_draw_session(
    stream: &mut TcpStream,
    req: &HttpRequest,
    state: &GatewayState,
) {
    if !verify_session_token(req, &state.config.session_token) {
        send_error_json(stream, Some(req), 401, "Unauthorized", "未授权的桌面会话请求");
        return;
    }
    if state.is_backend_ready() {
        proxy_to_backend(stream, req, state);
        return;
    }
    let meta = {
        let cache = state
            .urban_draw_session
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        cache.masked_meta.clone()
    };
    let payload = UrbanDrawMeta::to_json_value(meta.as_ref()).to_json_string();
    send_json_response(stream, req, 200, "OK", &payload);
}

fn handle_delete_urban_draw_session(
    stream: &mut TcpStream,
    req: &HttpRequest,
    state: &GatewayState,
) {
    if !verify_session_token(req, &state.config.session_token) {
        send_error_json(stream, Some(req), 401, "Unauthorized", "未授权的桌面会话请求");
        return;
    }
    let backend_is_ready = {
        let mut cache = state
            .urban_draw_session
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        cache.generation = cache.generation.wrapping_add(1);
        cache.raw_json = None;
        cache.masked_meta = None;
        state.is_backend_ready()
    };
    if backend_is_ready {
        proxy_to_backend(stream, req, state);
    } else {
        send_json_response(
            stream,
            req,
            200,
            "OK",
            r#"{"status":"ok","connected":false}"#,
        );
    }
}

fn handle_get_jobs(stream: &mut TcpStream, req: &HttpRequest, state: &GatewayState) {
    if !verify_session_token(req, &state.config.session_token) {
        send_error_json(stream, Some(req), 401, "Unauthorized", "未授权的桌面会话请求");
        return;
    }
    if state.is_backend_ready() {
        proxy_to_backend(stream, req, state);
    } else {
        send_json_response(
            stream,
            req,
            200,
            "OK",
            r#"{"status":"ok","jobs":[],"count":0}"#,
        );
    }
}

fn build_projects_json_from_disk(config: &GatewayConfig) -> Option<String> {
    let reg_path = registry_json_path(config);
    let raw = fs::read_to_string(&reg_path).ok()?;
    let reg = json::parse(&raw).ok()?;
    let active_id = reg
        .get_str("active_project_id")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(DEFAULT_PROJECT_ID)
        .to_string();

    let projects_entries = reg.get("projects")?.as_object()?;
    if projects_entries.is_empty() {
        return None;
    }

    let mut items: Vec<(u8, String, JsonValue)> = Vec::with_capacity(projects_entries.len());
    for (pid, meta_val) in projects_entries {
        let mut obj = match meta_val {
            JsonValue::Object(_) => meta_val.clone(),
            _ => continue,
        };
        let created_at = obj.get_str("created_at").unwrap_or("").to_string();
        obj.set_key("project_id", JsonValue::Str(pid.clone()));
        obj.set_key("is_active", JsonValue::Bool(pid == &active_id));
        let sort_bucket = if pid == DEFAULT_PROJECT_ID { 0 } else { 1 };
        items.push((sort_bucket, created_at, obj));
    }

    if items.is_empty() {
        return None;
    }
    items.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
    let sorted_projects = items.into_iter().map(|(_, _, v)| v).collect();

    let resp = JsonValue::Object(vec![
        ("status".into(), JsonValue::Str("ok".into())),
        ("active_project_id".into(), JsonValue::Str(active_id)),
        ("projects".into(), JsonValue::Array(sorted_projects)),
    ]);
    Some(resp.to_json_string())
}

fn handle_get_projects(stream: &mut TcpStream, req: &HttpRequest, state: &GatewayState) {
    if !verify_session_token(req, &state.config.session_token) {
        send_error_json(stream, Some(req), 401, "Unauthorized", "未授权的桌面会话请求");
        return;
    }
    if !state.is_backend_ready() {
        if let Some(payload) = build_projects_json_from_disk(&state.config) {
            send_json_response(stream, req, 200, "OK", &payload);
            return;
        }
    }
    proxy_to_backend(stream, req, state);
}

// ============================================================================
// 7. Direct Static File Serving (/output/*, /static/*, /legacy-assets/*)
// ============================================================================

fn mime_type_for_path(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("html") | Some("htm") => "text/html; charset=utf-8",
        Some("js") | Some("mjs") => "application/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("json") | Some("geojson") => "application/json; charset=utf-8",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("gif") => "image/gif",
        Some("svg") => "image/svg+xml",
        Some("ico") => "image/x-icon",
        Some("mp4") => "video/mp4",
        Some("webm") => "video/webm",
        Some("pdf") => "application/pdf",
        Some("txt") | Some("md") => "text/plain; charset=utf-8",
        Some("csv") => "text/csv; charset=utf-8",
        Some("woff2") => "font/woff2",
        Some("woff") => "font/woff",
        Some("ttf") => "font/ttf",
        Some("wasm") => "application/wasm",
        Some("xml") => "application/xml; charset=utf-8",
        _ => "application/octet-stream",
    }
}

fn resolve_safe_static_file(base_dir: &Path, raw_rel: &str) -> Option<PathBuf> {
    let decoded = percent_decode(raw_rel);
    if decoded.contains('\0') || decoded.contains('\\') {
        return None;
    }
    let rel_path = Path::new(decoded.trim_start_matches('/'));
    let mut clean_rel = PathBuf::new();
    for comp in rel_path.components() {
        match comp {
            Component::Normal(seg) => clean_rel.push(seg),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => return None,
        }
    }
    if clean_rel.as_os_str().is_empty() {
        return None;
    }
    let canonical_base = fs::canonicalize(base_dir).ok()?;
    let candidate = canonical_base.join(&clean_rel);
    let canonical_file = fs::canonicalize(&candidate).ok()?;
    if !canonical_file.starts_with(&canonical_base) {
        return None;
    }
    let meta = fs::metadata(&canonical_file).ok()?;
    if !meta.is_file() {
        return None;
    }
    Some(canonical_file)
}

fn parse_byte_range(header: &str, total_len: u64) -> Option<(u64, u64)> {
    if total_len == 0 {
        return None;
    }
    let spec = header.trim().strip_prefix("bytes=")?;
    if spec.contains(',') {
        return None;
    }
    let (start_s, end_s) = spec.split_once('-')?;
    let start_s = start_s.trim();
    let end_s = end_s.trim();
    if start_s.is_empty() {
        let suffix: u64 = end_s.parse().ok()?;
        if suffix == 0 {
            return None;
        }
        let start = total_len.saturating_sub(suffix);
        return Some((start, total_len - 1));
    }
    let start: u64 = start_s.parse().ok()?;
    if start >= total_len {
        return None;
    }
    let end = if end_s.is_empty() {
        total_len - 1
    } else {
        end_s.parse::<u64>().ok()?.min(total_len - 1)
    };
    if end < start {
        return None;
    }
    Some((start, end))
}

fn try_serve_static(stream: &mut TcpStream, req: &HttpRequest, state: &GatewayState) -> bool {
    if req.path == "/output" || req.path.starts_with("/output/") {
        if !verify_session_token(req, &state.config.session_token) {
            send_error_json(
                stream,
                Some(req),
                401,
                "Unauthorized",
                "未授权的桌面会话请求",
            );
            return true;
        }
    }

    if !req.method.eq_ignore_ascii_case("GET") && !req.method.eq_ignore_ascii_case("HEAD") {
        return false;
    }

    let (base_dir, rel) = if let Some(rest) = req.path.strip_prefix("/output/") {
        let dir = match &state.config.user_data_dir {
            Some(user_dir) => user_dir.join("output"),
            None => state.config.workspace_root.join("output"),
        };
        (dir, rest)
    } else if let Some(rest) = req.path.strip_prefix("/static/") {
        (state.config.workspace_root.join("static"), rest)
    } else if let Some(rest) = req.path.strip_prefix("/legacy-assets/") {
        (state.config.workspace_root.join("assets"), rest)
    } else {
        return false;
    };

    let Some(file_path) = resolve_safe_static_file(&base_dir, rel) else {
        return false;
    };
    let Ok(mut file) = File::open(&file_path) else {
        return false;
    };
    let Ok(meta) = file.metadata() else {
        return false;
    };
    let total_len = meta.len();
    let mime = mime_type_for_path(&file_path);

    let (status_line, remaining_to_send, content_range_hdr) =
        if let Some((s, e)) = req.header("range").and_then(|h| parse_byte_range(h, total_len)) {
            if file.seek(SeekFrom::Start(s)).is_err() {
                return false;
            }
            (
                "HTTP/1.1 206 Partial Content",
                e - s + 1,
                Some(format!("Content-Range: bytes {}-{}/{}\r\n", s, e, total_len)),
            )
        } else {
            ("HTTP/1.1 200 OK", total_len, None)
        };

    let mut head = format!(
        "{}\r\nContent-Type: {}\r\nContent-Length: {}\r\nAccept-Ranges: bytes\r\nConnection: close\r\n",
        status_line, mime, remaining_to_send
    );
    if let Some(cr) = content_range_hdr {
        head.push_str(&cr);
    }
    append_cors_headers(&mut head, req, false);
    head.push_str("\r\n");

    if stream.write_all(head.as_bytes()).is_err() {
        return true;
    }

    if !req.method.eq_ignore_ascii_case("HEAD") {
        let mut buf = [0u8; STATIC_STREAM_BUF_SIZE];
        let mut left = remaining_to_send;
        while left > 0 {
            let to_read = (left as usize).min(buf.len());
            match file.read(&mut buf[..to_read]) {
                Ok(0) => break,
                Ok(n) => {
                    if stream.write_all(&buf[..n]).is_err() {
                        break;
                    }
                    left -= n as u64;
                }
                Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
        }
    }
    let _ = stream.flush();
    true
}

// ============================================================================
// 8. Background Readiness Poller & UrbanDraw Session Replay
// ============================================================================

fn probe_backend_health(backend_port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], backend_port));
    let Ok(mut conn) = TcpStream::connect_timeout(&addr, Duration::from_millis(200)) else {
        return false;
    };
    let _ = conn.set_nodelay(true);
    let _ = conn.set_read_timeout(Some(Duration::from_millis(500)));
    let _ = conn.set_write_timeout(Some(Duration::from_millis(500)));

    let req = format!(
        "GET /api/v1/system/health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        backend_port
    );
    if conn.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let _ = conn.flush();

    let mut resp = [0u8; 256];
    let Ok(n) = conn.read(&mut resp) else {
        return false;
    };
    if n < 12 {
        return false;
    }
    let line = std::str::from_utf8(&resp[..n]).unwrap_or("");
    let status_code = line
        .lines()
        .next()
        .and_then(|l| l.split_whitespace().nth(1))
        .unwrap_or("");
    status_code == "200"
}

fn replay_urban_draw_session(
    backend_port: u16,
    session_token: &str,
    method: &str,
    body: Option<&[u8]>,
) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], backend_port));
    for attempt in 0..3 {
        if attempt > 0 {
            thread::sleep(Duration::from_millis(50));
        }
        let Ok(mut conn) = TcpStream::connect_timeout(&addr, Duration::from_secs(2)) else {
            continue;
        };
        let _ = conn.set_nodelay(true);
        let _ = conn.set_read_timeout(Some(Duration::from_secs(5)));
        let _ = conn.set_write_timeout(Some(Duration::from_secs(5)));

        let mut head = format!(
            "{} /api/urban-draw/session HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n",
            method, backend_port
        );
        if !session_token.is_empty() {
            head.push_str("X-UD-Session-Token: ");
            head.push_str(session_token);
            head.push_str("\r\nX-UD-Token: ");
            head.push_str(session_token);
            head.push_str("\r\n");
        }
        if let Some(bytes) = body {
            head.push_str(&format!(
                "Content-Type: application/json\r\nContent-Length: {}\r\n",
                bytes.len()
            ));
        }
        head.push_str("\r\n");

        if conn.write_all(head.as_bytes()).is_err() {
            continue;
        }
        if let Some(bytes) = body {
            if conn.write_all(bytes).is_err() {
                continue;
            }
        }
        if conn.flush().is_err() {
            continue;
        }

        let mut resp = [0u8; 512];
        let Ok(n) = conn.read(&mut resp) else {
            continue;
        };
        if n >= 12 {
            let line = std::str::from_utf8(&resp[..n]).unwrap_or("");
            let code = line
                .lines()
                .next()
                .and_then(|l| l.split_whitespace().nth(1))
                .and_then(|c| c.parse::<u16>().ok())
                .unwrap_or(0);
            if (200..300).contains(&code) || code == 400 || code == 422 {
                return true;
            }
        }
    }
    false
}

fn spawn_readiness_poller(state: Arc<GatewayState>) {
    let backend_port = state.config.backend_port;
    if backend_port == 0 {
        return;
    }
    let _ = thread::Builder::new()
        .name("ud-backend-poller".to_string())
        .spawn(move || {
            while !state.shutdown.load(Ordering::Acquire) {
                if probe_backend_health(backend_port) {
                    let mut replayed_gen: u64 = 0;
                    loop {
                        let pending = {
                            let cache = state
                                .urban_draw_session
                                .lock()
                                .unwrap_or_else(|e| e.into_inner());
                            if cache.generation == replayed_gen {
                                let mut ready_guard = state
                                    .ready_lock
                                    .lock()
                                    .unwrap_or_else(|e| e.into_inner());
                                *ready_guard = true;
                                state.backend_ready_fast.store(true, Ordering::Release);
                                state.ready_cvar.notify_all();
                                return;
                            }
                            (cache.generation, cache.raw_json.clone())
                        };

                        let (gen, raw_opt) = pending;
                        match raw_opt {
                            Some(raw_body) => {
                                let _ = replay_urban_draw_session(
                                    backend_port,
                                    &state.config.session_token,
                                    "POST",
                                    Some(&raw_body),
                                );
                            }
                            None => {
                                if replayed_gen > 0 {
                                    let _ = replay_urban_draw_session(
                                        backend_port,
                                        &state.config.session_token,
                                        "DELETE",
                                        None,
                                    );
                                }
                            }
                        }
                        replayed_gen = gen;
                    }
                }
                thread::sleep(Duration::from_millis(POLL_INTERVAL_MS));
            }
        });
}

// ============================================================================
// 9. Transparent Streaming HTTP/1.1 Reverse Proxy (Zero SSE Buffering)
// ============================================================================

fn is_hop_by_hop_request_header(name: &str, connection_tokens: &[String]) -> bool {
    let lc = name.to_ascii_lowercase();
    if matches!(
        lc.as_str(),
        "connection"
            | "keep-alive"
            | "proxy-authenticate"
            | "proxy-authorization"
            | "te"
            | "trailer"
            | "transfer-encoding"
            | "upgrade"
            | "expect"
            | "host"
            | "content-length"
    ) {
        return true;
    }
    connection_tokens.iter().any(|tok| tok == &lc)
}

fn connect_backend(backend_port: u16) -> io::Result<TcpStream> {
    let addr = SocketAddr::from(([127, 0, 0, 1], backend_port));
    let mut last_err = None;
    for attempt in 0..3 {
        if attempt > 0 {
            thread::sleep(Duration::from_millis(40));
        }
        match TcpStream::connect_timeout(&addr, Duration::from_secs(5)) {
            Ok(stream) => {
                let _ = stream.set_nodelay(true);
                return Ok(stream);
            }
            Err(e) => last_err = Some(e),
        }
    }
    Err(last_err.unwrap_or_else(|| io::Error::new(io::ErrorKind::ConnectionRefused, "connect failed")))
}

fn proxy_to_backend(client: &mut TcpStream, req: &HttpRequest, state: &GatewayState) {
    if !state.wait_for_backend_ready(state.config.backend_wait_timeout) {
        let payload = JsonValue::Object(vec![
            (
                "detail".into(),
                JsonValue::Str("本地空间计算内核仍在启动中，请稍候重试".into()),
            ),
            ("backend_ready".into(), JsonValue::Bool(false)),
        ])
        .to_json_string();
        send_json_response(client, req, 503, "Service Unavailable", &payload);
        return;
    }

    let backend_port = state.config.backend_port;
    let Ok(mut upstream) = connect_backend(backend_port) else {
        send_error_json(
            client,
            Some(req),
            502,
            "Bad Gateway",
            "无法连接到本地空间计算内核",
        );
        return;
    };

    // Disable short read timeouts for long-running spatial / AIGC / SSE streaming endpoints
    let _ = upstream.set_read_timeout(None);
    let _ = upstream.set_write_timeout(Some(Duration::from_secs(120)));
    let _ = client.set_write_timeout(Some(Duration::from_secs(120)));

    // Collect any header names explicitly listed in incoming `Connection:`
    let mut connection_tokens: Vec<String> = Vec::new();
    for (k, v) in &req.headers {
        if k.eq_ignore_ascii_case("connection") {
            for tok in v.split(',') {
                let t = tok.trim().to_ascii_lowercase();
                if !t.is_empty() {
                    connection_tokens.push(t);
                }
            }
        }
    }

    let mut out_head = format!("{} {} HTTP/1.1\r\n", req.method, req.target);
    out_head.push_str(&format!("Host: 127.0.0.1:{}\r\n", backend_port));
    out_head.push_str("Connection: close\r\n");

    for (k, v) in &req.headers {
        if is_hop_by_hop_request_header(k, &connection_tokens) {
            continue;
        }
        if sanitize_header_value(k).is_none() || v.bytes().any(|b| b == b'\r' || b == b'\n' || b == 0) {
            continue;
        }
        out_head.push_str(k);
        out_head.push_str(": ");
        out_head.push_str(v);
        out_head.push_str("\r\n");
    }

    let should_send_cl = !req.body.is_empty()
        || req.method.eq_ignore_ascii_case("POST")
        || req.method.eq_ignore_ascii_case("PUT")
        || req.method.eq_ignore_ascii_case("PATCH");
    if should_send_cl {
        out_head.push_str(&format!("Content-Length: {}\r\n", req.body.len()));
    }
    out_head.push_str("\r\n");

    if upstream.write_all(out_head.as_bytes()).is_err()
        || (!req.body.is_empty() && upstream.write_all(&req.body).is_err())
        || upstream.flush().is_err()
    {
        send_error_json(
            client,
            Some(req),
            502,
            "Bad Gateway",
            "向本地空间计算内核转发请求失败",
        );
        return;
    }

    // Read upstream response headers (skipping any 1xx interim responses)
    let mut resp_buf = Vec::with_capacity(2048);
    let mut tmp = [0u8; PROXY_STREAM_BUF_SIZE];

    let (status_line, resp_headers, body_tail) = loop {
        let header_end = loop {
            if let Some(pos) = find_subslice(&resp_buf, b"\r\n\r\n") {
                break pos;
            }
            if resp_buf.len() > MAX_HEADER_BYTES {
                send_error_json(
                    client,
                    Some(req),
                    502,
                    "Bad Gateway",
                    "本地空间计算内核响应头异常过大",
                );
                return;
            }
            match upstream.read(&mut tmp) {
                Ok(0) => {
                    send_error_json(
                        client,
                        Some(req),
                        502,
                        "Bad Gateway",
                        "本地空间计算内核意外关闭连接",
                    );
                    return;
                }
                Ok(n) => resp_buf.extend_from_slice(&tmp[..n]),
                Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(_) => {
                    send_error_json(
                        client,
                        Some(req),
                        502,
                        "Bad Gateway",
                        "读取本地空间计算内核响应失败",
                    );
                    return;
                }
            }
        };

        let head_str = match std::str::from_utf8(&resp_buf[..header_end]) {
            Ok(s) => s,
            Err(_) => {
                send_error_json(
                    client,
                    Some(req),
                    502,
                    "Bad Gateway",
                    "本地空间计算内核响应头编码无效",
                );
                return;
            }
        };

        let mut lines = head_str.split("\r\n");
        let status = lines.next().unwrap_or("HTTP/1.1 502 Bad Gateway").to_string();
        let code = status
            .split_whitespace()
            .nth(1)
            .and_then(|c| c.parse::<u16>().ok())
            .unwrap_or(502);

        if (100..200).contains(&code) && code != 101 {
            resp_buf.drain(..header_end + 4);
            continue;
        }

        let mut hdrs: Vec<String> = Vec::new();
        for line in lines {
            if line.is_empty() {
                continue;
            }
            if let Some((k, _)) = line.split_once(':') {
                let k_trim = k.trim();
                if k_trim.eq_ignore_ascii_case("connection")
                    || k_trim.eq_ignore_ascii_case("keep-alive")
                {
                    continue;
                }
            }
            hdrs.push(line.to_string());
        }
        let tail = resp_buf[header_end + 4..].to_vec();
        break (status, hdrs, tail);
    };

    // Write rewritten response headers (forcing `Connection: close`, preserving Transfer-Encoding / Content-Length / SSE headers)
    let mut client_head = String::with_capacity(512);
    client_head.push_str(&status_line);
    client_head.push_str("\r\n");
    for h in &resp_headers {
        client_head.push_str(h);
        client_head.push_str("\r\n");
    }
    client_head.push_str("Connection: close\r\n\r\n");

    if client.write_all(client_head.as_bytes()).is_err() {
        return;
    }
    if !body_tail.is_empty() && client.write_all(&body_tail).is_err() {
        return;
    }
    if client.flush().is_err() {
        return;
    }

    // Stream upstream response body directly in 4 KB chunks with immediate flush (zero SSE buffering!)
    let mut stream_buf = [0u8; PROXY_STREAM_BUF_SIZE];
    loop {
        match upstream.read(&mut stream_buf) {
            Ok(0) => break,
            Ok(n) => {
                if client.write_all(&stream_buf[..n]).is_err() {
                    break;
                }
                if client.flush().is_err() {
                    break;
                }
            }
            Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        }
    }
}

// ============================================================================
// 10. Connection Dispatcher & Server Entrypoint
// ============================================================================

fn handle_connection(mut stream: TcpStream, state: Arc<GatewayState>) {
    let _ = stream.set_nodelay(true);
    let _ = stream.set_read_timeout(Some(Duration::from_secs(60)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(60)));

    let req = match read_http_request(&mut stream) {
        Ok(r) => r,
        Err(HttpReadError::Eof) => return,
        Err(HttpReadError::HeaderTooLarge) => {
            send_error_json(&mut stream, None, 431, "Request Header Fields Too Large", "请求头过大");
            return;
        }
        Err(HttpReadError::PayloadTooLarge) => {
            send_error_json(&mut stream, None, 413, "Payload Too Large", "请求体超过 256 MB 限制");
            return;
        }
        Err(HttpReadError::BadRequest(msg)) => {
            send_error_json(&mut stream, None, 400, "Bad Request", msg);
            return;
        }
        Err(HttpReadError::Io) => return,
    };

    // DNS Rebinding protection: reject missing or non-loopback Host headers before any route
    match req.header("host") {
        Some(host) if is_allowed_host(host) => {}
        _ => {
            send_error_json(
                &mut stream,
                None,
                403,
                "Forbidden",
                "禁止非本机 Host 访问",
            );
            return;
        }
    }

    // Instant CORS preflight on all routes
    if req.method.eq_ignore_ascii_case("OPTIONS") {
        send_options_preflight(&mut stream, &req);
        return;
    }

    // Public instant health check
    if req.path == "/api/v1/system/health"
        && (req.method.eq_ignore_ascii_case("GET") || req.method.eq_ignore_ascii_case("HEAD"))
    {
        handle_health(&mut stream, &req, &state);
        return;
    }

    // Native buffered UrbanDraw session endpoints
    if req.path == "/api/urban-draw/session" {
        if req.method.eq_ignore_ascii_case("POST") {
            handle_post_urban_draw_session(&mut stream, &req, &state);
            return;
        }
        if req.method.eq_ignore_ascii_case("DELETE") {
            handle_delete_urban_draw_session(&mut stream, &req, &state);
            return;
        }
        if req.method.eq_ignore_ascii_case("GET") {
            handle_get_urban_draw_session(&mut stream, &req, &state);
            return;
        }
    }

    // Native instant jobs & projects reads before Python cold-start completes
    if req.path == "/api/v1/system/jobs" && req.method.eq_ignore_ascii_case("GET") {
        handle_get_jobs(&mut stream, &req, &state);
        return;
    }
    if req.path == "/api/v1/system/projects" && req.method.eq_ignore_ascii_case("GET") {
        handle_get_projects(&mut stream, &req, &state);
        return;
    }

    // Direct disk serving for static mounts (fallback to Python if absent on disk)
    if req.path == "/output"
        || req.path.starts_with("/output/")
        || req.path.starts_with("/static/")
        || req.path.starts_with("/legacy-assets/")
    {
        if try_serve_static(&mut stream, &req, &state) {
            return;
        }
    }

    // Everything else: transparent streaming HTTP/1.1 reverse proxy
    proxy_to_backend(&mut stream, &req, &state);
}

fn start_server(
    config: GatewayConfig,
) -> io::Result<(SocketAddr, Arc<GatewayState>, thread::JoinHandle<()>)> {
    let bind_addr = format!("{}:{}", config.host, config.port);
    let listener = TcpListener::bind(&bind_addr)?;
    let local_addr = listener.local_addr()?;

    let state = Arc::new(GatewayState::new(config));
    spawn_readiness_poller(Arc::clone(&state));

    let accept_state = Arc::clone(&state);
    let handle = thread::Builder::new()
        .name("ud-gateway-accept".to_string())
        .spawn(move || {
            for incoming in listener.incoming() {
                if accept_state.shutdown.load(Ordering::Acquire) {
                    break;
                }
                match incoming {
                    Ok(stream) => {
                        let conn_state = Arc::clone(&accept_state);
                        let _ = thread::Builder::new()
                            .name("ud-gateway-conn".to_string())
                            .spawn(move || handle_connection(stream, conn_state));
                    }
                    Err(ref e) if e.kind() == io::ErrorKind::Interrupted => continue,
                    Err(_) => {
                        if accept_state.shutdown.load(Ordering::Acquire) {
                            break;
                        }
                        thread::sleep(Duration::from_millis(5));
                    }
                }
            }
        })?;

    Ok((local_addr, state, handle))
}

fn main() {
    let config = match GatewayConfig::from_args_and_env() {
        Ok(c) => c,
        Err(msg) => {
            eprintln!("[ud-gateway] configuration error: {}", msg);
            std::process::exit(2);
        }
    };

    if let Some(pid) = config.parent_pid {
        spawn_parent_watchdog(pid);
    }

    let backend_port = config.backend_port;
    let (local_addr, _state, handle) = match start_server(config) {
        Ok(res) => res,
        Err(err) => {
            eprintln!("[ud-gateway] failed to bind listener: {}", err);
            std::process::exit(1);
        }
    };

    eprintln!(
        "[ud-gateway] listening on http://{} (backend 127.0.0.1:{})",
        local_addr, backend_port
    );

    let _ = handle.join();
}

// ============================================================================
// 11. Unit & Loopback Integration Tests
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    fn pick_free_port() -> u16 {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind ephemeral port");
        listener.local_addr().unwrap().port()
    }

    fn send_raw_http_bytes(addr: SocketAddr, raw: &[u8]) -> Vec<u8> {
        let mut s = TcpStream::connect(addr).expect("connect to gateway");
        s.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
        s.write_all(raw).unwrap();
        s.flush().unwrap();
        let mut resp = Vec::new();
        s.read_to_end(&mut resp).unwrap();
        resp
    }

    fn send_raw_http(addr: SocketAddr, raw: &[u8]) -> String {
        String::from_utf8_lossy(&send_raw_http_bytes(addr, raw)).into_owned()
    }

    fn split_http_response(raw: &str) -> (u16, String, String) {
        let (head, body) = raw.split_once("\r\n\r\n").expect("valid HTTP response");
        let status_code = head
            .lines()
            .next()
            .unwrap()
            .split_whitespace()
            .nth(1)
            .unwrap()
            .parse::<u16>()
            .unwrap();
        (status_code, head.to_string(), body.to_string())
    }

    static TEMP_DIR_SEQ: AtomicUsize = AtomicUsize::new(0);

    fn make_temp_dir(label: &str) -> PathBuf {
        let seq = TEMP_DIR_SEQ.fetch_add(1, Ordering::Relaxed);
        let base = env::temp_dir().join(format!(
            "ud_gateway_test_{}_{}_{}",
            label,
            std::process::id(),
            seq
        ));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        base
    }

    fn shutdown_test_server(addr: SocketAddr, state: &Arc<GatewayState>) {
        state.shutdown.store(true, Ordering::Release);
        state.ready_cvar.notify_all();
        let _ = TcpStream::connect(addr);
    }

    #[test]
    fn test_constant_time_eq_and_origin_validation() {
        assert!(constant_time_eq(b"secret123", b"secret123"));
        assert!(!constant_time_eq(b"secret123", b"secret124"));
        assert!(!constant_time_eq(b"secret123", b"secret12"));
        assert!(!constant_time_eq(b"", b"a"));

        assert!(is_allowed_origin("app://ultimatedesign"));
        assert!(is_allowed_origin("http://127.0.0.1:5173"));
        assert!(is_allowed_origin("http://localhost:8765"));
        assert!(is_allowed_origin("https://localhost"));
        assert!(!is_allowed_origin("app://other-app"));
        assert!(!is_allowed_origin("file://"));
        assert!(!is_allowed_origin("file:///C:/Users/test/index.html"));
        assert!(!is_allowed_origin("null"));
        assert!(!is_allowed_origin("https://evil.example.com"));
        assert!(!is_allowed_origin("http://127.0.0.1.evil.com"));
        assert!(!is_allowed_origin("http://localhost:80\r\nX-Injected: 1"));

        assert!(is_allowed_host("127.0.0.1"));
        assert!(is_allowed_host("127.0.0.1:8765"));
        assert!(is_allowed_host("localhost"));
        assert!(is_allowed_host("LOCALHOST:5173"));
        assert!(is_allowed_host("[::1]"));
        assert!(is_allowed_host("[::1]:8765"));
        assert!(!is_allowed_host("evil.com"));
        assert!(!is_allowed_host("127.0.0.1.evil.com"));
        assert!(!is_allowed_host("localhost:abc"));
        assert!(!is_allowed_host(""));
    }

    #[test]
    fn test_dns_rebinding_origin_null_and_output_auth_protection() {
        let ws = make_temp_dir("sec_hardening");
        fs::create_dir_all(ws.join("output").join("aigc")).unwrap();
        fs::write(ws.join("output").join("aigc").join("plan.txt"), "confidential-plan").unwrap();

        let token = "sec_tok_987654";
        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port: 0,
            session_token: token.into(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_millis(100),
        };
        let (addr, state, _handle) = start_server(cfg).expect("start gateway");

        // 1. Non-loopback Host header must return 403 on health, OPTIONS, and /output/
        let bad_host = send_raw_http(
            addr,
            b"GET /api/v1/system/health HTTP/1.1\r\nHost: evil.com\r\nConnection: close\r\n\r\n",
        );
        assert_eq!(split_http_response(&bad_host).0, 403);

        let bad_host_opt = send_raw_http(
            addr,
            b"OPTIONS /api/v1/system/jobs HTTP/1.1\r\nHost: 127.0.0.1.evil.com\r\nOrigin: http://127.0.0.1:5173\r\nConnection: close\r\n\r\n",
        );
        assert_eq!(split_http_response(&bad_host_opt).0, 403);

        // 2. Origin: null must NOT receive Access-Control-Allow-Origin
        let null_origin = send_raw_http(
            addr,
            b"GET /api/v1/system/health HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: null\r\nConnection: close\r\n\r\n",
        );
        let (no_code, no_headers, _) = split_http_response(&null_origin);
        assert_eq!(no_code, 200);
        assert!(
            !no_headers.to_ascii_lowercase().contains("access-control-allow-origin"),
            "Origin: null must be rejected, got headers: {}",
            no_headers
        );

        // 3. /output/* without token returns 401 (does NOT fall through to 503 backend proxy)
        let out_unauth = send_raw_http(
            addr,
            b"GET /output/aigc/plan.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        let (u_code, _, u_body) = split_http_response(&out_unauth);
        assert_eq!(u_code, 401);
        assert!(!u_body.contains("confidential-plan"));

        // 4. /output/* with ?token= returns 200
        let out_q = format!(
            "GET /output/aigc/plan.txt?token={} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            token
        );
        let (q_code, _, q_body) = split_http_response(&send_raw_http(addr, out_q.as_bytes()));
        assert_eq!(q_code, 200);
        assert_eq!(q_body, "confidential-plan");

        // 5. /output/* with X-UD-Token header returns 200
        let out_h = format!(
            "GET /output/aigc/plan.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nConnection: close\r\n\r\n",
            token
        );
        let (h_code, _, h_body) = split_http_response(&send_raw_http(addr, out_h.as_bytes()));
        assert_eq!(h_code, 200);
        assert_eq!(h_body, "confidential-plan");

        shutdown_test_server(addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }

    #[test]
    fn test_instant_health_while_backend_offline() {
        let ws = make_temp_dir("health");
        fs::create_dir_all(ws.join("src")).unwrap();
        fs::create_dir_all(ws.join("data").join("projects")).unwrap();
        fs::write(
            ws.join("src").join("__version__.py"),
            "__version__ = \"7.3.0\"\n",
        )
        .unwrap();
        fs::write(ws.join("data").join("rag_knowledge.json"), "{}").unwrap();
        fs::write(
            ws.join("data").join("projects").join("registry.json"),
            r#"{"active_project_id":"demo_site_01","projects":{"demo_site_01":{"project_id":"demo_site_01","name":"测试街区","created_at":"2026-01-01"}}}"#,
        )
        .unwrap();

        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port: 0, // backend offline
            session_token: "tok_health_test".into(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_millis(300),
        };

        let (addr, state, _handle) = start_server(cfg).expect("start gateway");

        let t0 = Instant::now();
        let raw = send_raw_http(
            addr,
            b"GET /api/v1/system/health HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: app://ultimatedesign\r\nConnection: close\r\n\r\n",
        );
        let elapsed_ms = t0.elapsed().as_millis();

        let (status, headers, body) = split_http_response(&raw);
        assert_eq!(status, 200);
        assert!(
            elapsed_ms < 200,
            "health endpoint should respond instantly, took {} ms",
            elapsed_ms
        );
        assert!(headers.contains("Access-Control-Allow-Origin: app://ultimatedesign"));

        let parsed = json::parse(&body).expect("valid health JSON");
        assert_eq!(parsed.get_str("status"), Some("ok"));
        assert_eq!(parsed.get_str("version"), Some("7.3.0"));
        assert_eq!(parsed.get_str("active_project_id"), Some("demo_site_01"));
        assert_eq!(parsed.get("rag_protected"), Some(&JsonValue::Bool(true)));
        assert_eq!(parsed.get_str("gateway"), Some("rust"));
        assert_eq!(parsed.get("backend_ready"), Some(&JsonValue::Bool(false)));

        // Verify OPTIONS preflight returns 204 immediately
        let preflight = send_raw_http(
            addr,
            b"OPTIONS /api/v1/system/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: app://ultimatedesign\r\nAccess-Control-Request-Headers: X-UD-Token, Content-Type\r\nConnection: close\r\n\r\n",
        );
        let (pf_status, pf_headers, _) = split_http_response(&preflight);
        assert_eq!(pf_status, 204);
        assert!(pf_headers.contains("Access-Control-Allow-Origin: app://ultimatedesign"));
        assert!(pf_headers.contains("Access-Control-Allow-Headers: X-UD-Token, Content-Type"));

        shutdown_test_server(addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }

    #[test]
    fn test_session_token_enforcement_and_native_jobs_projects() {
        let ws = make_temp_dir("auth");
        fs::create_dir_all(ws.join("data").join("projects")).unwrap();
        fs::write(
            ws.join("data").join("projects").join("registry.json"),
            r#"{"active_project_id":"changchun_default","projects":{"changchun_default":{"project_id":"changchun_default","name":"长春示范","created_at":"2026-01-01"}}}"#,
        )
        .unwrap();

        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port: 0,
            session_token: "super_secret_token_abc".into(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_millis(200),
        };
        let (addr, state, _handle) = start_server(cfg).expect("start gateway");

        // 1. Missing token -> 401
        let unauth = send_raw_http(
            addr,
            b"GET /api/v1/system/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        assert_eq!(split_http_response(&unauth).0, 401);

        // 2. Wrong token -> 401
        let wrong = send_raw_http(
            addr,
            b"GET /api/v1/system/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: wrong\r\nConnection: close\r\n\r\n",
        );
        assert_eq!(split_http_response(&wrong).0, 401);

        // 3. Valid X-UD-Token -> 200 instant jobs
        let ok_hdr = send_raw_http(
            addr,
            b"GET /api/v1/system/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: super_secret_token_abc\r\nConnection: close\r\n\r\n",
        );
        let (code, _, body) = split_http_response(&ok_hdr);
        assert_eq!(code, 200);
        let parsed = json::parse(&body).unwrap();
        assert_eq!(parsed.get_str("status"), Some("ok"));
        assert_eq!(parsed.get("count"), Some(&JsonValue::Number("0".into())));

        // 4. Valid Authorization: Bearer -> 200 instant projects from registry.json
        let ok_bearer = send_raw_http(
            addr,
            b"GET /api/v1/system/projects HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer super_secret_token_abc\r\nConnection: close\r\n\r\n",
        );
        let (p_code, _, p_body) = split_http_response(&ok_bearer);
        assert_eq!(p_code, 200);
        let p_json = json::parse(&p_body).unwrap();
        assert_eq!(
            p_json.get_str("active_project_id"),
            Some("changchun_default")
        );

        // 5. Valid ?token= query param -> 200
        let ok_query = send_raw_http(
            addr,
            b"GET /api/v1/system/jobs?token=super_secret_token_abc HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        assert_eq!(split_http_response(&ok_query).0, 200);

        shutdown_test_server(addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }

    #[test]
    fn test_urban_draw_session_buffered_replay_and_queued_proxy_and_sse_streaming() {
        let ws = make_temp_dir("replay_sse");
        let backend_port = pick_free_port();
        let token = "tok_replay_999";

        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port,
            session_token: token.into(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_secs(10),
        };

        let (gw_addr, state, _handle) = start_server(cfg).expect("start gateway");

        // Step 1: POST /api/urban-draw/session BEFORE backend is up -> cached in memory, returns masked meta
        let session_body = r#"{"device_token":"ud_dev_super_secret_xyz","device_id":"dev_01","device_name":"LabPC","email_masked":"u***@edu.cn","username":"student1","expires_at":"2027-01-01T00:00:00Z","api_base_url":"https://draw.239020.xyz","web_base_url":"https://draw.jiyan.ink"}"#;
        let post_req = format!(
            "POST /api/urban-draw/session HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Session-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            token,
            session_body.len(),
            session_body
        );
        let post_resp = send_raw_http(gw_addr, post_req.as_bytes());
        let (p_status, _, p_body) = split_http_response(&post_resp);
        assert_eq!(p_status, 200);
        assert!(
            !p_body.contains("ud_dev_super_secret_xyz"),
            "device_token MUST NEVER be echoed in response"
        );
        let meta_json = json::parse(&p_body).unwrap();
        assert_eq!(meta_json.get("connected"), Some(&JsonValue::Bool(true)));
        assert_eq!(meta_json.get_str("device_id"), Some("dev_01"));
        assert_eq!(meta_json.get_str("username"), Some("student1"));

        // Health should already report llm_configured = true due to cached UrbanDraw session!
        let h_raw = send_raw_http(
            gw_addr,
            b"GET /api/v1/system/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        let h_json = json::parse(&split_http_response(&h_raw).2).unwrap();
        assert_eq!(h_json.get("llm_configured"), Some(&JsonValue::Bool(true)));
        assert_eq!(h_json.get_str("mode"), Some("online"));

        // Step 2: Launch a queued client request while backend is still offline
        let queued_client = thread::spawn(move || {
            let req = format!(
                "GET /api/v1/test/queued?foo=bar HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nConnection: close\r\n\r\n",
                token
            );
            send_raw_http(gw_addr, req.as_bytes())
        });

        // Give the queued request a moment to park on the Condvar
        thread::sleep(Duration::from_millis(80));

        // Step 3: Bring up mock Python backend on `backend_port`!
        let replayed_body: Arc<Mutex<Option<String>>> = Arc::new(Mutex::new(None));
        let replayed_token_ok: Arc<AtomicBool> = Arc::new(AtomicBool::new(false));
        let replayed_before_queued: Arc<AtomicBool> = Arc::new(AtomicBool::new(false));
        let order_counter = Arc::new(AtomicUsize::new(0));
        let backend_stop = Arc::new(AtomicBool::new(false));

        let replayed_body_c = Arc::clone(&replayed_body);
        let replayed_token_c = Arc::clone(&replayed_token_ok);
        let replayed_before_c = Arc::clone(&replayed_before_queued);
        let order_counter_c = Arc::clone(&order_counter);
        let backend_stop_c = Arc::clone(&backend_stop);

        let backend_listener =
            TcpListener::bind(format!("127.0.0.1:{}", backend_port)).expect("bind mock backend");
        let _mock_thread = thread::spawn(move || {
            for incoming in backend_listener.incoming() {
                if backend_stop_c.load(Ordering::Acquire) {
                    break;
                }
                let Ok(mut conn) = incoming else { continue };
                let rb = Arc::clone(&replayed_body_c);
                let rt = Arc::clone(&replayed_token_c);
                let rbf = Arc::clone(&replayed_before_c);
                let oc = Arc::clone(&order_counter_c);
                thread::spawn(move || {
                    let Ok(req) = read_http_request(&mut conn) else {
                        return;
                    };
                    if req.path == "/api/v1/system/health" {
                        let resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 15\r\nConnection: close\r\n\r\n{\"status\":\"ok\"}";
                        let _ = conn.write_all(resp.as_bytes());
                        let _ = conn.flush();
                    } else if req.path == "/api/urban-draw/session" && req.method == "POST" {
                        let seq = oc.fetch_add(1, Ordering::SeqCst);
                        if req.header("x-ud-session-token") == Some(token) {
                            rt.store(true, Ordering::Release);
                        }
                        *rb.lock().unwrap() =
                            Some(String::from_utf8_lossy(&req.body).into_owned());
                        let body = format!("{{\"connected\":true,\"seq\":{}}}", seq);
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = conn.write_all(resp.as_bytes());
                        let _ = conn.flush();
                    } else if req.path == "/api/v1/test/queued" {
                        let already_replayed = rb.lock().unwrap().is_some();
                        rbf.store(already_replayed, Ordering::Release);
                        let body = format!(
                            "{{\"queued_ok\":true,\"query\":\"{}\",\"had_session\":{}}}",
                            req.query, already_replayed
                        );
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = conn.write_all(resp.as_bytes());
                        let _ = conn.flush();
                    } else if req.path == "/api/v1/test/sse" {
                        // Stream two chunked SSE events separated by 180 ms to prove zero-buffering!
                        let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n";
                        let _ = conn.write_all(head.as_bytes());
                        let ev1 = "data: {\"token\":\"hello\"}\n\n";
                        let chunk1 = format!("{:x}\r\n{}\r\n", ev1.len(), ev1);
                        let _ = conn.write_all(chunk1.as_bytes());
                        let _ = conn.flush();

                        thread::sleep(Duration::from_millis(180));

                        let ev2 = "data: {\"token\":\"world\"}\n\n";
                        let chunk2 = format!("{:x}\r\n{}\r\n0\r\n\r\n", ev2.len(), ev2);
                        let _ = conn.write_all(chunk2.as_bytes());
                        let _ = conn.flush();
                    } else if req.path == "/api/v1/test/chunked-upload" && req.method == "POST" {
                        let echo = String::from_utf8_lossy(&req.body).into_owned();
                        let body = format!("{{\"received\":\"{}\",\"len\":{}}}", echo, echo.len());
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                            body.len(),
                            body
                        );
                        let _ = conn.write_all(resp.as_bytes());
                        let _ = conn.flush();
                    } else if req.path == "/api/v1/test/binary" {
                        let payload: [u8; 8] = [0x00, 0xFF, 0x80, 0x7F, 0xDE, 0xAD, 0xBE, 0xEF];
                        let head = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                            payload.len()
                        );
                        let _ = conn.write_all(head.as_bytes());
                        let _ = conn.write_all(&payload);
                        let _ = conn.flush();
                    }
                });
            }
        });

        // Step 4: Verify queued request succeeded WITHOUT 502 and AFTER session replay!
        let queued_resp = queued_client.join().unwrap();
        let (q_status, _, q_body) = split_http_response(&queued_resp);
        assert_eq!(q_status, 200, "queued request should succeed, got: {}", queued_resp);
        let q_json = json::parse(&q_body).unwrap();
        assert_eq!(q_json.get("queued_ok"), Some(&JsonValue::Bool(true)));
        assert_eq!(q_json.get_str("query"), Some("foo=bar"));
        assert_eq!(q_json.get("had_session"), Some(&JsonValue::Bool(true)));
        assert!(replayed_token_ok.load(Ordering::Acquire));
        assert!(replayed_before_queued.load(Ordering::Acquire));
        assert!(replayed_body
            .lock()
            .unwrap()
            .as_deref()
            .unwrap_or("")
            .contains("ud_dev_super_secret_xyz"));

        // Step 5: Verify SSE streams token-by-token WITHOUT buffering until EOF!
        let mut sse_sock = TcpStream::connect(gw_addr).unwrap();
        sse_sock.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        let sse_req = format!(
            "GET /api/v1/test/sse HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nConnection: close\r\n\r\n",
            token
        );
        let sse_t0 = Instant::now();
        sse_sock.write_all(sse_req.as_bytes()).unwrap();
        sse_sock.flush().unwrap();

        let mut received = Vec::new();
        let mut first_event_ms = None;
        let mut buf = [0u8; 512];
        loop {
            match sse_sock.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    received.extend_from_slice(&buf[..n]);
                    if first_event_ms.is_none()
                        && String::from_utf8_lossy(&received).contains("\"hello\"")
                    {
                        first_event_ms = Some(sse_t0.elapsed().as_millis());
                    }
                }
                Err(e) => panic!("SSE read failed: {}", e),
            }
        }
        let total_sse_ms = sse_t0.elapsed().as_millis();
        let sse_text = String::from_utf8_lossy(&received);
        assert!(sse_text.contains("text/event-stream"));
        assert!(sse_text.contains("\"hello\""));
        assert!(sse_text.contains("\"world\""));
        let first_ms = first_event_ms.expect("should observe first SSE event");
        assert!(
            first_ms + 80 <= total_sse_ms,
            "first SSE event ({} ms) must arrive significantly before stream EOF ({} ms) — zero buffering!",
            first_ms,
            total_sse_ms
        );

        // Step 6: Verify chunked request upload forwarding
        let chunked_req = format!(
            "POST /api/v1/test/chunked-upload HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n5\r\nhello\r\n6\r\n-chunk\r\n0\r\n\r\n",
            token
        );
        let chunked_resp = send_raw_http(gw_addr, chunked_req.as_bytes());
        let (c_status, _, c_body) = split_http_response(&chunked_resp);
        assert_eq!(c_status, 200);
        let c_json = json::parse(&c_body).unwrap();
        assert_eq!(c_json.get_str("received"), Some("hello-chunk"));
        assert_eq!(c_json.get("len"), Some(&JsonValue::Number("11".into())));

        // Step 7: Verify byte-for-byte binary response passthrough
        let bin_req = format!(
            "GET /api/v1/test/binary HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nConnection: close\r\n\r\n",
            token
        );
        let bin_raw = send_raw_http_bytes(gw_addr, bin_req.as_bytes());
        let sep = find_subslice(&bin_raw, b"\r\n\r\n").expect("binary response separator");
        assert_eq!(
            &bin_raw[sep + 4..],
            &[0x00, 0xFF, 0x80, 0x7F, 0xDE, 0xAD, 0xBE, 0xEF]
        );

        backend_stop.store(true, Ordering::Release);
        let _ = TcpStream::connect(format!("127.0.0.1:{}", backend_port));
        shutdown_test_server(gw_addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }

    #[test]
    fn test_static_file_serving_and_traversal_block() {
        let ws = make_temp_dir("static");
        fs::create_dir_all(ws.join("static")).unwrap();
        fs::write(ws.join("static").join("sample.json"), r#"{"ok":1}"#).unwrap();
        fs::write(ws.join("secret.txt"), "top-secret").unwrap();

        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port: 0,
            session_token: String::new(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_millis(100),
        };
        let (addr, state, _handle) = start_server(cfg).expect("start gateway");

        // Valid static file served directly without backend
        let ok_raw = send_raw_http(
            addr,
            b"GET /static/sample.json HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        let (code, headers, body) = split_http_response(&ok_raw);
        assert_eq!(code, 200);
        assert!(headers.contains("Content-Type: application/json; charset=utf-8"));
        assert_eq!(body, r#"{"ok":1}"#);

        // Path traversal blocked (falls through to offline backend -> 503, NEVER returns secret.txt!)
        let trav = send_raw_http(
            addr,
            b"GET /static/%2e%2e/secret.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        );
        let (t_code, _, t_body) = split_http_response(&trav);
        assert_eq!(t_code, 503);
        assert!(!t_body.contains("top-secret"));

        // Range 206 partial content works on static files
        let range_raw = send_raw_http(
            addr,
            b"GET /static/sample.json HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=0-4\r\nConnection: close\r\n\r\n",
        );
        let (r_code, r_headers, r_body) = split_http_response(&range_raw);
        assert_eq!(r_code, 206);
        assert!(r_headers.contains("Content-Range: bytes 0-4/8"));
        assert_eq!(r_body, "{\"ok\"");

        shutdown_test_server(addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }

    #[test]
    fn test_delete_urban_draw_session_before_backend_ready() {
        let ws = make_temp_dir("delete_session");
        let token = "tok_del_123";
        let cfg = GatewayConfig {
            host: "127.0.0.1".into(),
            port: 0,
            backend_port: 0,
            session_token: token.into(),
            workspace_root: ws.clone(),
            hot_workspace_dir: None,
            user_data_dir: None,
            parent_pid: None,
            backend_wait_timeout: Duration::from_millis(100),
        };
        let (addr, state, _handle) = start_server(cfg).expect("start gateway");

        let body = r#"{"device_token":"ud_dev_to_be_deleted","device_id":"d1"}"#;
        let post = format!(
            "POST /api/urban-draw/session HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            token,
            body.len(),
            body
        );
        assert_eq!(split_http_response(&send_raw_http(addr, post.as_bytes())).0, 200);
        assert!(state.has_cached_urban_draw_session());

        let del = format!(
            "DELETE /api/urban-draw/session HTTP/1.1\r\nHost: 127.0.0.1\r\nX-UD-Token: {}\r\nConnection: close\r\n\r\n",
            token
        );
        let del_resp = send_raw_http(addr, del.as_bytes());
        let (d_code, _, d_body) = split_http_response(&del_resp);
        assert_eq!(d_code, 200);
        let d_json = json::parse(&d_body).unwrap();
        assert_eq!(d_json.get_str("status"), Some("ok"));
        assert_eq!(d_json.get("connected"), Some(&JsonValue::Bool(false)));
        assert!(!state.has_cached_urban_draw_session());

        shutdown_test_server(addr, &state);
        let _ = fs::remove_dir_all(&ws);
    }
}

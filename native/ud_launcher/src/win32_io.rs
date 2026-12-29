//! Windows-native WinHTTP downloader (Range 206 resume + direct OSS / proxy GitHub),
//! free-space preflight, HKCU Uninstall registry, shortcuts, folder picker, and process helpers.

#![cfg(windows)]
#![allow(non_snake_case, non_camel_case_types, dead_code)]

use std::ffi::{c_void, OsStr, OsString};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use crate::sha256::sha256_file;

pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const HKEY_CURRENT_USER: *mut c_void = 0x8000_0001usize as *mut c_void;
const HKEY_LOCAL_MACHINE: *mut c_void = 0x8000_0002usize as *mut c_void;
const KEY_READ: u32 = 0x0002_0019;
const KEY_WRITE: u32 = 0x0002_0006;
const REG_SZ: u32 = 1;
const REG_DWORD: u32 = 4;

const WINHTTP_ACCESS_TYPE_DEFAULT_PROXY: u32 = 0;
const WINHTTP_ACCESS_TYPE_NO_PROXY: u32 = 1;
const WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY: u32 = 4;
const WINHTTP_FLAG_SECURE: u32 = 0x0080_0000;
const WINHTTP_ADDREQ_FLAG_ADD: u32 = 0x2000_0000;
const WINHTTP_ADDREQ_FLAG_REPLACE: u32 = 0x8000_0000;
const WINHTTP_QUERY_STATUS_CODE: u32 = 19;
const WINHTTP_QUERY_CONTENT_LENGTH: u32 = 5;
const WINHTTP_QUERY_CONTENT_RANGE: u32 = 53;
const WINHTTP_QUERY_FLAG_NUMBER: u32 = 0x2000_0000;

const SYNCHRONIZE: u32 = 0x0010_0000;
const WAIT_OBJECT_0: u32 = 0;

pub const UNINSTALL_REG_SUBKEY: &str =
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\UltimateDESIGN";
// Legacy electron-builder NSIS uninstall key (appId = com.ultimatedesign.studio -> GUID or product name)
const LEGACY_NSIS_REG_SUBKEY: &str = r"Software\UltimateDESIGN";

#[link(name = "kernel32")]
extern "system" {
    fn GetDiskFreeSpaceExW(
        directory_name: *const u16,
        free_bytes_available: *mut u64,
        total_bytes: *mut u64,
        total_free_bytes: *mut u64,
    ) -> i32;
    fn CreateMutexW(
        attrs: *mut c_void,
        initial_owner: i32,
        name: *const u16,
    ) -> *mut c_void;
    fn OpenProcess(desired_access: u32, inherit: i32, pid: u32) -> *mut c_void;
    fn WaitForSingleObject(handle: *mut c_void, millis: u32) -> u32;
    fn CloseHandle(handle: *mut c_void) -> i32;
    fn GetLastError() -> u32;
}

#[link(name = "advapi32")]
extern "system" {
    fn RegCreateKeyExW(
        hkey: *mut c_void,
        subkey: *const u16,
        reserved: u32,
        class: *const u16,
        options: u32,
        sam: u32,
        sec_attrs: *mut c_void,
        result: *mut *mut c_void,
        disposition: *mut u32,
    ) -> i32;
    fn RegOpenKeyExW(
        hkey: *mut c_void,
        subkey: *const u16,
        options: u32,
        sam: u32,
        result: *mut *mut c_void,
    ) -> i32;
    fn RegSetValueExW(
        hkey: *mut c_void,
        value_name: *const u16,
        reserved: u32,
        typ: u32,
        data: *const u8,
        cb_data: u32,
    ) -> i32;
    fn RegQueryValueExW(
        hkey: *mut c_void,
        value_name: *const u16,
        reserved: *mut u32,
        typ: *mut u32,
        data: *mut u8,
        cb_data: *mut u32,
    ) -> i32;
    fn RegDeleteTreeW(hkey: *mut c_void, subkey: *const u16) -> i32;
    fn RegCloseKey(hkey: *mut c_void) -> i32;
}

#[link(name = "winhttp")]
extern "system" {
    fn WinHttpOpen(
        agent: *const u16,
        access_type: u32,
        proxy_name: *const u16,
        proxy_bypass: *const u16,
        flags: u32,
    ) -> *mut c_void;
    fn WinHttpConnect(
        session: *mut c_void,
        server_name: *const u16,
        server_port: u16,
        reserved: u32,
    ) -> *mut c_void;
    fn WinHttpOpenRequest(
        connect: *mut c_void,
        verb: *const u16,
        object_name: *const u16,
        version: *const u16,
        referrer: *const u16,
        accept_types: *const *const u16,
        flags: u32,
    ) -> *mut c_void;
    fn WinHttpSetTimeouts(
        handle: *mut c_void,
        resolve_ms: i32,
        connect_ms: i32,
        send_ms: i32,
        receive_ms: i32,
    ) -> i32;
    fn WinHttpAddRequestHeaders(
        request: *mut c_void,
        headers: *const u16,
        headers_len: u32,
        modifiers: u32,
    ) -> i32;
    fn WinHttpSendRequest(
        request: *mut c_void,
        headers: *const u16,
        headers_len: u32,
        optional: *mut c_void,
        optional_len: u32,
        total_len: u32,
        context: usize,
    ) -> i32;
    fn WinHttpReceiveResponse(request: *mut c_void, reserved: *mut c_void) -> i32;
    fn WinHttpQueryHeaders(
        request: *mut c_void,
        info_level: u32,
        name: *const u16,
        buffer: *mut c_void,
        buffer_len: *mut u32,
        index: *mut u32,
    ) -> i32;
    fn WinHttpReadData(
        request: *mut c_void,
        buffer: *mut c_void,
        to_read: u32,
        bytes_read: *mut u32,
    ) -> i32;
    fn WinHttpCloseHandle(handle: *mut c_void) -> i32;
}

#[repr(C)]
struct BROWSEINFOW {
    hwnd_owner: *mut c_void,
    pidl_root: *const c_void,
    psz_display_name: *mut u16,
    lpsz_title: *const u16,
    ul_flags: u32,
    lpfn: *const c_void,
    lparam: isize,
    i_image: i32,
}

#[link(name = "shell32")]
extern "system" {
    fn SHBrowseForFolderW(bi: *mut BROWSEINFOW) -> *mut c_void;
    fn SHGetPathFromIDListW(pidl: *const c_void, path: *mut u16) -> i32;
}

#[link(name = "ole32")]
extern "system" {
    fn CoInitializeEx(reserved: *mut c_void, coinit: u32) -> i32;
    fn CoTaskMemFree(pv: *mut c_void);
}

#[link(name = "user32")]
extern "system" {
    pub fn MessageBoxW(
        hwnd: *mut c_void,
        text: *const u16,
        caption: *const u16,
        utype: u32,
    ) -> i32;
}

pub fn to_wide_null(s: &str) -> Vec<u16> {
    OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

pub fn path_to_wide_null(p: &Path) -> Vec<u16> {
    p.as_os_str().encode_wide().chain(std::iter::once(0)).collect()
}

pub fn show_message_box(hwnd: *mut c_void, title: &str, body: &str, flags: u32) -> i32 {
    let t = to_wide_null(title);
    let b = to_wide_null(body);
    unsafe { MessageBoxW(hwnd, b.as_ptr(), t.as_ptr(), flags) }
}

pub struct NamedMutex {
    handle: *mut c_void,
    pub already_exists: bool,
}

impl NamedMutex {
    pub fn acquire(name: &str) -> Option<Self> {
        let w = to_wide_null(name);
        let handle = unsafe { CreateMutexW(std::ptr::null_mut(), 1, w.as_ptr()) };
        if handle.is_null() {
            return None;
        }
        let err = unsafe { GetLastError() };
        Some(Self {
            handle,
            already_exists: err == 183, // ERROR_ALREADY_EXISTS
        })
    }
}

impl Drop for NamedMutex {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            unsafe {
                CloseHandle(self.handle);
            }
        }
    }
}

pub fn wait_for_pid_exit(pid: u32, timeout_ms: u32) -> bool {
    if pid == 0 {
        return true;
    }
    let handle = unsafe { OpenProcess(SYNCHRONIZE, 0, pid) };
    if handle.is_null() {
        return true;
    }
    let res = unsafe { WaitForSingleObject(handle, timeout_ms) };
    unsafe {
        CloseHandle(handle);
    }
    res == WAIT_OBJECT_0
}

pub fn kill_processes_in_dir(install_dir: &Path) {
    let norm = install_dir.to_string_lossy().replace('\'', "''");
    let script = format!(
        "$root = '{norm}'; Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase) -and $_.ProcessId -ne $PID }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
    );
    let _ = run_hidden_powershell(&script);
}

pub fn get_free_disk_bytes(dir: &Path) -> io::Result<u64> {
    let mut probe = dir.to_path_buf();
    while !probe.exists() {
        if let Some(p) = probe.parent() {
            probe = p.to_path_buf();
        } else {
            break;
        }
    }
    let w = path_to_wide_null(&probe);
    let mut free_avail: u64 = 0;
    let mut total: u64 = 0;
    let mut total_free: u64 = 0;
    let ok = unsafe {
        GetDiskFreeSpaceExW(
            w.as_ptr(),
            &mut free_avail,
            &mut total,
            &mut total_free,
        )
    };
    if ok != 0 {
        Ok(free_avail)
    } else {
        Err(io::Error::last_os_error())
    }
}

pub fn pick_folder_dialog(hwnd: *mut c_void, title: &str) -> Option<PathBuf> {
    unsafe {
        let _ = CoInitializeEx(std::ptr::null_mut(), 2); // COINIT_APARTMENTTHREADED
    }
    let mut display_buf = [0u16; 260];
    let title_w = to_wide_null(title);
    let mut bi = BROWSEINFOW {
        hwnd_owner: hwnd,
        pidl_root: std::ptr::null(),
        psz_display_name: display_buf.as_mut_ptr(),
        lpsz_title: title_w.as_ptr(),
        ul_flags: 0x0041, // BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
        lpfn: std::ptr::null(),
        lparam: 0,
        i_image: 0,
    };
    let pidl = unsafe { SHBrowseForFolderW(&mut bi) };
    if pidl.is_null() {
        return None;
    }
    let mut path_buf = [0u16; 1024];
    let ok = unsafe { SHGetPathFromIDListW(pidl, path_buf.as_mut_ptr()) };
    unsafe {
        CoTaskMemFree(pidl);
    }
    if ok == 0 {
        return None;
    }
    let end = path_buf.iter().position(|&c| c == 0).unwrap_or(path_buf.len());
    let os = OsString::from_wide(&path_buf[..end]);
    let p = PathBuf::from(os);
    if p.as_os_str().is_empty() {
        None
    } else {
        Some(p)
    }
}

fn reg_read_sz(root: *mut c_void, subkey: &str, value_name: &str) -> Option<String> {
    let sk = to_wide_null(subkey);
    let vn = to_wide_null(value_name);
    let mut hkey: *mut c_void = std::ptr::null_mut();
    if unsafe { RegOpenKeyExW(root, sk.as_ptr(), 0, KEY_READ, &mut hkey) } != 0 {
        return None;
    }
    let mut buf = vec![0u16; 1024];
    let mut cb = (buf.len() * 2) as u32;
    let mut typ: u32 = 0;
    let rc = unsafe {
        RegQueryValueExW(
            hkey,
            vn.as_ptr(),
            std::ptr::null_mut(),
            &mut typ,
            buf.as_mut_ptr() as *mut u8,
            &mut cb,
        )
    };
    unsafe {
        RegCloseKey(hkey);
    }
    if rc != 0 || typ != REG_SZ {
        return None;
    }
    let chars = (cb as usize) / 2;
    let slice = &buf[..chars.min(buf.len())];
    let end = slice.iter().position(|&c| c == 0).unwrap_or(slice.len());
    let s = String::from_utf16_lossy(&slice[..end]).trim().to_string();
    if s.is_empty() {
        None
    } else {
        Some(s)
    }
}

pub fn discover_existing_install_dir() -> Option<PathBuf> {
    for (root, subkey, val) in [
        (HKEY_CURRENT_USER, UNINSTALL_REG_SUBKEY, "InstallLocation"),
        (HKEY_LOCAL_MACHINE, UNINSTALL_REG_SUBKEY, "InstallLocation"),
        (HKEY_CURRENT_USER, LEGACY_NSIS_REG_SUBKEY, "InstallLocation"),
        (HKEY_LOCAL_MACHINE, LEGACY_NSIS_REG_SUBKEY, "InstallLocation"),
    ] {
        if let Some(s) = reg_read_sz(root, subkey, val) {
            let p = PathBuf::from(&s);
            if p.exists() {
                return Some(p);
            }
        }
    }
    // Also probe legacy electron-builder NSIS uninstall registry by DisplayName
    let script = r#"
$roots = @(
  'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
foreach ($r in $roots) {
  $item = Get-ItemProperty $r -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like 'UltimateDESIGN*' -and $_.InstallLocation } | Select-Object -First 1
  if ($item -and $item.InstallLocation) { Write-Output $item.InstallLocation; break }
}
"#;
    if let Ok(out) = run_hidden_powershell(script) {
        let s = out.trim();
        if !s.is_empty() {
            let p = PathBuf::from(s);
            if p.exists() {
                return Some(p);
            }
        }
    }
    None
}

pub fn suggest_default_install_dir() -> PathBuf {
    if let Some(existing) = discover_existing_install_dir() {
        return existing;
    }
    for drive in ["D:\\", "E:\\", "F:\\"] {
        let root = Path::new(drive);
        if root.exists() {
            if let Ok(free) = get_free_disk_bytes(root) {
                if free > 3 * 1024 * 1024 * 1024 {
                    return root.join("UltimateDESIGN");
                }
            }
        }
    }
    if let Ok(local_app) = std::env::var("LOCALAPPDATA") {
        return PathBuf::from(local_app).join("Programs").join("UltimateDESIGN");
    }
    PathBuf::from(r"C:\UltimateDESIGN")
}

pub fn register_uninstall_entry(
    install_dir: &Path,
    launcher_exe: &Path,
    version: &str,
    estimated_kb: u32,
) -> io::Result<()> {
    let sk = to_wide_null(UNINSTALL_REG_SUBKEY);
    let mut hkey: *mut c_void = std::ptr::null_mut();
    let mut disp: u32 = 0;
    let rc = unsafe {
        RegCreateKeyExW(
            HKEY_CURRENT_USER,
            sk.as_ptr(),
            0,
            std::ptr::null(),
            0,
            KEY_WRITE,
            std::ptr::null_mut(),
            &mut hkey,
            &mut disp,
        )
    };
    if rc != 0 {
        return Err(io::Error::from_raw_os_error(rc));
    }

    let set_sz = |name: &str, val: &str| {
        let n = to_wide_null(name);
        let v = to_wide_null(val);
        unsafe {
            RegSetValueExW(
                hkey,
                n.as_ptr(),
                0,
                REG_SZ,
                v.as_ptr() as *const u8,
                (v.len() * 2) as u32,
            );
        }
    };
    let set_dw = |name: &str, val: u32| {
        let n = to_wide_null(name);
        unsafe {
            RegSetValueExW(
                hkey,
                n.as_ptr(),
                0,
                REG_DWORD,
                (&val as *const u32) as *const u8,
                4,
            );
        }
    };

    let uninst_cmd = format!("\"{}\" --uninstall", launcher_exe.display());
    set_sz("DisplayName", "UltimateDESIGN");
    set_sz("DisplayVersion", version);
    set_sz("Publisher", "UltimateDESIGN Team (Chain813)");
    set_sz("InstallLocation", &install_dir.to_string_lossy());
    set_sz("DisplayIcon", &format!("{},0", launcher_exe.display()));
    set_sz("UninstallString", &uninst_cmd);
    set_sz("QuietUninstallString", &format!("{uninst_cmd} --quiet"));
    set_dw("NoModify", 1);
    set_dw("NoRepair", 1);
    set_dw("EstimatedSize", estimated_kb);

    unsafe {
        RegCloseKey(hkey);
    }
    Ok(())
}

pub fn update_uninstall_display_version(version: &str) {
    let sk = to_wide_null(UNINSTALL_REG_SUBKEY);
    let mut hkey: *mut c_void = std::ptr::null_mut();
    if unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, sk.as_ptr(), 0, KEY_WRITE, &mut hkey) } == 0 {
        let n = to_wide_null("DisplayVersion");
        let v = to_wide_null(version);
        unsafe {
            RegSetValueExW(
                hkey,
                n.as_ptr(),
                0,
                REG_SZ,
                v.as_ptr() as *const u8,
                (v.len() * 2) as u32,
            );
            RegCloseKey(hkey);
        }
    }
}

pub fn remove_uninstall_entry() {
    let sk = to_wide_null(UNINSTALL_REG_SUBKEY);
    unsafe {
        let _ = RegDeleteTreeW(HKEY_CURRENT_USER, sk.as_ptr());
    }
}

fn encode_utf16_base64(script: &str) -> String {
    let bytes: Vec<u8> = script
        .encode_utf16()
        .flat_map(|u| u.to_le_bytes())
        .collect();
    const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(B64[((n >> 18) & 63) as usize] as char);
        out.push(B64[((n >> 12) & 63) as usize] as char);
        out.push(if chunk.len() > 1 {
            B64[((n >> 6) & 63) as usize] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            B64[(n & 63) as usize] as char
        } else {
            '='
        });
    }
    out
}

pub fn run_hidden_powershell(script: &str) -> io::Result<String> {
    let encoded = encode_utf16_base64(script);
    let out = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            &encoded,
        ])
        .creation_flags(CREATE_NO_WINDOW)
        .output()?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).to_string())
    } else {
        Err(io::Error::other(
            String::from_utf8_lossy(&out.stderr).trim().to_string(),
        ))
    }
}

pub fn create_shortcuts(launcher_exe: &Path, icon_path: Option<&Path>) {
    let exe_str = launcher_exe.to_string_lossy().replace('\'', "''");
    let work_str = launcher_exe
        .parent()
        .map(|p| p.to_string_lossy().replace('\'', "''"))
        .unwrap_or_default();
    let icon_str = icon_path
        .filter(|p| p.is_file())
        .map(|p| p.to_string_lossy().replace('\'', "''"))
        .unwrap_or_else(|| exe_str.clone());
    let script = format!(
        r#"
$ws = New-Object -ComObject WScript.Shell
$targets = @(
  (Join-Path ([Environment]::GetFolderPath('Desktop')) 'UltimateDESIGN.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Programs')) 'UltimateDESIGN.lnk')
)
foreach ($lnk in $targets) {{
  $dir = Split-Path -Parent $lnk
  if ($dir -and -not (Test-Path $dir)) {{ New-Item -ItemType Directory -Force -Path $dir | Out-Null }}
  $sc = $ws.CreateShortcut($lnk)
  $sc.TargetPath = '{exe_str}'
  $sc.WorkingDirectory = '{work_str}'
  $sc.Description = 'UltimateDESIGN 城市设计与微更新桌面工作站'
  $sc.IconLocation = '{icon_str},0'
  $sc.Save()
}}
"#
    );
    let _ = run_hidden_powershell(&script);
}

pub fn remove_shortcuts() {
    let script = r#"
$targets = @(
  (Join-Path ([Environment]::GetFolderPath('Desktop')) 'UltimateDESIGN.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Programs')) 'UltimateDESIGN.lnk')
)
foreach ($lnk in $targets) {
  if (Test-Path $lnk) { Remove-Item -Force $lnk -ErrorAction SilentlyContinue }
}
"#;
    let _ = run_hidden_powershell(script);
}

// ============================================================================
// WinHTTP HTTPS Client (Direct for Aliyun OSS, System Proxy for GitHub)
// ============================================================================

struct ParsedUrl {
    https: bool,
    host: String,
    port: u16,
    path_and_query: String,
}

fn parse_http_url(url: &str) -> io::Result<ParsedUrl> {
    let (https, rest) = if let Some(r) = url.strip_prefix("https://") {
        (true, r)
    } else if let Some(r) = url.strip_prefix("http://") {
        (false, r)
    } else {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("unsupported URL scheme: {url}"),
        ));
    };
    let (authority, path_and_query) = match rest.find('/') {
        Some(idx) => (&rest[..idx], rest[idx..].to_string()),
        None => (rest, "/".to_string()),
    };
    let (host, port) = match authority.rsplit_once(':') {
        Some((h, p)) if p.chars().all(|c| c.is_ascii_digit()) => (
            h.to_string(),
            p.parse::<u16>().unwrap_or(if https { 443 } else { 80 }),
        ),
        _ => (authority.to_string(), if https { 443 } else { 80 }),
    };
    if host.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("empty host in URL: {url}"),
        ));
    }
    Ok(ParsedUrl {
        https,
        host,
        port,
        path_and_query,
    })
}

fn open_winhttp_session(host: &str) -> io::Result<*mut c_void> {
    let agent = to_wide_null("UltimateDESIGN-Installer/1.0");
    // Direct connection for domestic Aliyun OSS (avoids broken local proxy configs);
    // Automatic system proxy for GitHub / overseas mirrors.
    let direct = host.to_ascii_lowercase().ends_with(".aliyuncs.com");
    let access_type = if direct {
        WINHTTP_ACCESS_TYPE_NO_PROXY
    } else {
        WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
    };
    let mut session = unsafe {
        WinHttpOpen(
            agent.as_ptr(),
            access_type,
            std::ptr::null(),
            std::ptr::null(),
            0,
        )
    };
    if session.is_null() && !direct {
        session = unsafe {
            WinHttpOpen(
                agent.as_ptr(),
                WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                std::ptr::null(),
                std::ptr::null(),
                0,
            )
        };
    }
    if session.is_null() {
        return Err(io::Error::last_os_error());
    }
    Ok(session)
}

fn query_status_code(req: *mut c_void) -> io::Result<u32> {
    let mut code: u32 = 0;
    let mut size: u32 = 4;
    let ok = unsafe {
        WinHttpQueryHeaders(
            req,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            std::ptr::null(),
            (&mut code as *mut u32) as *mut c_void,
            &mut size,
            std::ptr::null_mut(),
        )
    };
    if ok != 0 {
        Ok(code)
    } else {
        Err(io::Error::last_os_error())
    }
}

fn query_header_string(req: *mut c_void, level: u32) -> Option<String> {
    let mut buf = vec![0u16; 256];
    let mut cb = (buf.len() * 2) as u32;
    let ok = unsafe {
        WinHttpQueryHeaders(
            req,
            level,
            std::ptr::null(),
            buf.as_mut_ptr() as *mut c_void,
            &mut cb,
            std::ptr::null_mut(),
        )
    };
    if ok == 0 {
        return None;
    }
    let chars = (cb as usize) / 2;
    Some(String::from_utf16_lossy(&buf[..chars.min(buf.len())]).trim().to_string())
}

pub fn http_get_text(url: &str, timeout_ms: i32) -> io::Result<String> {
    let parsed = parse_http_url(url)?;
    let session = open_winhttp_session(&parsed.host)?;
    let host_w = to_wide_null(&parsed.host);
    let path_w = to_wide_null(&parsed.path_and_query);
    let verb_w = to_wide_null("GET");

    let connect = unsafe { WinHttpConnect(session, host_w.as_ptr(), parsed.port, 0) };
    if connect.is_null() {
        let err = io::Error::last_os_error();
        unsafe { WinHttpCloseHandle(session) };
        return Err(err);
    }
    let flags = if parsed.https { WINHTTP_FLAG_SECURE } else { 0 };
    let req = unsafe {
        WinHttpOpenRequest(
            connect,
            verb_w.as_ptr(),
            path_w.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            flags,
        )
    };
    if req.is_null() {
        let err = io::Error::last_os_error();
        unsafe {
            WinHttpCloseHandle(connect);
            WinHttpCloseHandle(session);
        }
        return Err(err);
    }
    unsafe {
        WinHttpSetTimeouts(req, timeout_ms, timeout_ms, timeout_ms, timeout_ms);
    }
    let hdrs = to_wide_null("Cache-Control: no-cache\r\n");
    let res = (|| -> io::Result<String> {
        if unsafe {
            WinHttpSendRequest(
                req,
                hdrs.as_ptr(),
                u32::MAX,
                std::ptr::null_mut(),
                0,
                0,
                0,
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        if unsafe { WinHttpReceiveResponse(req, std::ptr::null_mut()) } == 0 {
            return Err(io::Error::last_os_error());
        }
        let status = query_status_code(req)?;
        if !(200..300).contains(&status) {
            return Err(io::Error::other(format!("HTTP {status} fetching {url}")));
        }
        let mut body = Vec::new();
        let mut chunk = [0u8; 32 * 1024];
        loop {
            let mut n: u32 = 0;
            if unsafe {
                WinHttpReadData(
                    req,
                    chunk.as_mut_ptr() as *mut c_void,
                    chunk.len() as u32,
                    &mut n,
                )
            } == 0
            {
                return Err(io::Error::last_os_error());
            }
            if n == 0 {
                break;
            }
            body.extend_from_slice(&chunk[..n as usize]);
            if body.len() > 8 * 1024 * 1024 {
                return Err(io::Error::other("manifest exceeds 8 MB safety limit"));
            }
        }
        String::from_utf8(body).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))
    })();

    unsafe {
        WinHttpCloseHandle(req);
        WinHttpCloseHandle(connect);
        WinHttpCloseHandle(session);
    }
    res
}

fn parse_content_range_start(header: &str) -> Option<u64> {
    let rest = header.trim().strip_prefix("bytes ")?;
    let dash = rest.find('-')?;
    rest[..dash].trim().parse::<u64>().ok()
}

/// Download `urls` (primary OSS + mirrors) with HTTP Range 206 resume & fail-closed SHA-256 verification.
pub fn download_verified_file<F>(
    urls: &[String],
    dest_path: &Path,
    expected_sha256: &str,
    expected_bytes: u64,
    cancel: &AtomicBool,
    mut on_delta_bytes: F,
) -> io::Result<()>
where
    F: FnMut(u64),
{
    if let Some(parent) = dest_path.parent() {
        fs::create_dir_all(parent)?;
    }

    // Fast path: already downloaded & SHA-256 verified
    if dest_path.is_file() {
        if let Ok(meta) = fs::metadata(dest_path) {
            if meta.len() == expected_bytes {
                if let Ok(sha) = sha256_file(dest_path) {
                    if sha.eq_ignore_ascii_case(expected_sha256) {
                        on_delta_bytes(expected_bytes);
                        return Ok(());
                    }
                }
            }
        }
        let _ = fs::remove_file(dest_path);
    }

    let part_path = PathBuf::from(format!("{}.part", dest_path.display()));
    let mut last_err: Option<io::Error> = None;

    for url in urls {
        if cancel.load(Ordering::Relaxed) {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "用户已取消安装"));
        }
        let mut force_fresh = false;
        for pass in 0..2 {
            if cancel.load(Ordering::Relaxed) {
                return Err(io::Error::new(io::ErrorKind::Interrupted, "用户已取消安装"));
            }
            let mut existing_bytes = if !force_fresh && part_path.is_file() {
                fs::metadata(&part_path)
                    .map(|m| m.len())
                    .ok()
                    .filter(|&sz| sz > 0 && sz <= expected_bytes)
                    .unwrap_or(0)
            } else {
                let _ = fs::remove_file(&part_path);
                0
            };

            if existing_bytes == expected_bytes && expected_bytes > 0 {
                if sha256_file(&part_path)
                    .map(|s| s.eq_ignore_ascii_case(expected_sha256))
                    .unwrap_or(false)
                {
                    crate::fs_retry::rename_replace_with_retry(&part_path, dest_path)?;
                    on_delta_bytes(expected_bytes);
                    return Ok(());
                }
                let _ = fs::remove_file(&part_path);
                existing_bytes = 0;
            }

            match download_single_attempt(
                url,
                &part_path,
                existing_bytes,
                cancel,
                &mut on_delta_bytes,
            ) {
                Ok(SingleAttemptOutcome::RetryFresh) => {
                    let _ = fs::remove_file(&part_path);
                    force_fresh = true;
                    continue;
                }
                Ok(SingleAttemptOutcome::Finished) => {
                    let actual_len = fs::metadata(&part_path)?.len();
                    if expected_bytes > 0 && actual_len != expected_bytes {
                        let _ = fs::remove_file(&part_path);
                        let err = io::Error::other(format!(
                            "文件长度不匹配 (期望 {expected_bytes}，实际 {actual_len})"
                        ));
                        if pass == 0 && existing_bytes > 0 {
                            last_err = Some(err);
                            force_fresh = true;
                            continue;
                        }
                        last_err = Some(err);
                        break;
                    }
                    let actual_sha = sha256_file(&part_path)?;
                    if !actual_sha.eq_ignore_ascii_case(expected_sha256) {
                        let _ = fs::remove_file(&part_path);
                        let err = io::Error::new(
                            io::ErrorKind::InvalidData,
                            format!("SHA-256 校验失败: {}", &actual_sha[..12]),
                        );
                        if pass == 0 && existing_bytes > 0 {
                            last_err = Some(err);
                            force_fresh = true;
                            continue;
                        }
                        last_err = Some(err);
                        break;
                    }
                    crate::fs_retry::rename_replace_with_retry(&part_path, dest_path)?;
                    return Ok(());
                }
                Err(e) => {
                    if e.kind() == io::ErrorKind::Interrupted {
                        return Err(e);
                    }
                    last_err = Some(e);
                    break;
                }
            }
        }
    }

    Err(last_err.unwrap_or_else(|| io::Error::other("所有下载镜像源均不可用")))
}

enum SingleAttemptOutcome {
    Finished,
    RetryFresh,
}

fn download_single_attempt<F>(
    url: &str,
    part_path: &Path,
    existing_bytes: u64,
    cancel: &AtomicBool,
    on_delta_bytes: &mut F,
) -> io::Result<SingleAttemptOutcome>
where
    F: FnMut(u64),
{
    let parsed = parse_http_url(url)?;
    let session = open_winhttp_session(&parsed.host)?;
    let host_w = to_wide_null(&parsed.host);
    let path_w = to_wide_null(&parsed.path_and_query);
    let verb_w = to_wide_null("GET");

    let connect = unsafe { WinHttpConnect(session, host_w.as_ptr(), parsed.port, 0) };
    if connect.is_null() {
        let err = io::Error::last_os_error();
        unsafe { WinHttpCloseHandle(session) };
        return Err(err);
    }
    let flags = if parsed.https { WINHTTP_FLAG_SECURE } else { 0 };
    let req = unsafe {
        WinHttpOpenRequest(
            connect,
            verb_w.as_ptr(),
            path_w.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            flags,
        )
    };
    if req.is_null() {
        let err = io::Error::last_os_error();
        unsafe {
            WinHttpCloseHandle(connect);
            WinHttpCloseHandle(session);
        }
        return Err(err);
    }

    unsafe {
        WinHttpSetTimeouts(req, 15_000, 15_000, 30_000, 30_000);
    }
    if existing_bytes > 0 {
        let range_hdr = to_wide_null(&format!("Range: bytes={existing_bytes}-\r\n"));
        unsafe {
            WinHttpAddRequestHeaders(
                req,
                range_hdr.as_ptr(),
                u32::MAX,
                WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE,
            );
        }
    }

    let result = (|| -> io::Result<SingleAttemptOutcome> {
        if unsafe {
            WinHttpSendRequest(
                req,
                std::ptr::null(),
                0,
                std::ptr::null_mut(),
                0,
                0,
                0,
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        if unsafe { WinHttpReceiveResponse(req, std::ptr::null_mut()) } == 0 {
            return Err(io::Error::last_os_error());
        }
        let status = query_status_code(req)?;
        if status == 416 && existing_bytes > 0 {
            return Ok(SingleAttemptOutcome::RetryFresh);
        }
        if status != 200 && status != 206 {
            return Err(io::Error::other(format!("HTTP {status} 下载失败")));
        }

        let append = if status == 206 && existing_bytes > 0 {
            let cr = query_header_string(req, WINHTTP_QUERY_CONTENT_RANGE).unwrap_or_default();
            if parse_content_range_start(&cr) != Some(existing_bytes) {
                return Ok(SingleAttemptOutcome::RetryFresh);
            }
            on_delta_bytes(existing_bytes);
            true
        } else {
            let _ = query_header_string(req, WINHTTP_QUERY_CONTENT_LENGTH);
            false
        };

        let mut file = if append {
            OpenOptions::new().create(true).append(true).open(part_path)?
        } else {
            File::create(part_path)?
        };

        let mut buf = vec![0u8; 128 * 1024];
        let mut last_tick = Instant::now();
        let mut pending_delta = 0u64;
        loop {
            if cancel.load(Ordering::Relaxed) {
                return Err(io::Error::new(io::ErrorKind::Interrupted, "用户已取消安装"));
            }
            let mut n: u32 = 0;
            if unsafe {
                WinHttpReadData(
                    req,
                    buf.as_mut_ptr() as *mut c_void,
                    buf.len() as u32,
                    &mut n,
                )
            } == 0
            {
                return Err(io::Error::last_os_error());
            }
            if n == 0 {
                break;
            }
            file.write_all(&buf[..n as usize])?;
            pending_delta += n as u64;
            if last_tick.elapsed().as_millis() >= 60 {
                on_delta_bytes(pending_delta);
                pending_delta = 0;
                last_tick = Instant::now();
            }
        }
        if pending_delta > 0 {
            on_delta_bytes(pending_delta);
        }
        file.flush()?;
        Ok(SingleAttemptOutcome::Finished)
    })();

    unsafe {
        WinHttpCloseHandle(req);
        WinHttpCloseHandle(connect);
        WinHttpCloseHandle(session);
    }
    result
}

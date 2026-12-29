//! Atomic file writes & directory moves resilient to transient Windows antivirus file locks.

use std::fs;
use std::io::{self, Write};
use std::path::Path;
use std::thread;
use std::time::Duration;

const RETRY_DELAYS_MS: [u64; 8] = [40, 80, 120, 180, 250, 300, 350, 400];

fn is_transient_lock_err(err: &io::Error) -> bool {
    matches!(
        err.kind(),
        io::ErrorKind::PermissionDenied | io::ErrorKind::AlreadyExists
    ) || matches!(err.raw_os_error(), Some(5) | Some(32) | Some(33))
}

/// Rename `src` to `dst` with backoff retries for transient Windows Defender locks.
/// On Windows, uses `MoveFileExW(MOVEFILE_REPLACE_EXISTING)` for files so replacement is atomic.
pub fn rename_replace_with_retry(src: &Path, dst: &Path) -> io::Result<()> {
    let mut last_err: Option<io::Error> = None;
    for (idx, &delay_ms) in std::iter::once(&0u64).chain(RETRY_DELAYS_MS.iter()).enumerate() {
        if idx > 0 {
            thread::sleep(Duration::from_millis(delay_ms));
        }
        match rename_replace_once(src, dst) {
            Ok(()) => return Ok(()),
            Err(e) if is_transient_lock_err(&e) => {
                last_err = Some(e);
            }
            Err(e) => return Err(e),
        }
    }
    Err(last_err.unwrap_or_else(|| io::Error::other("rename_replace_with_retry failed")))
}

#[cfg(windows)]
fn rename_replace_once(src: &Path, dst: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;

    const MOVEFILE_REPLACE_EXISTING: u32 = 0x1;
    const MOVEFILE_WRITE_THROUGH: u32 = 0x8;

    #[link(name = "kernel32")]
    extern "system" {
        fn MoveFileExW(existing: *const u16, new: *const u16, flags: u32) -> i32;
    }

    if src.is_dir() {
        if dst.exists() {
            let _ = fs::remove_dir_all(dst);
        }
        return fs::rename(src, dst);
    }

    let mut s_wide: Vec<u16> = src.as_os_str().encode_wide().collect();
    s_wide.push(0);
    let mut d_wide: Vec<u16> = dst.as_os_str().encode_wide().collect();
    d_wide.push(0);
    let ok = unsafe {
        MoveFileExW(
            s_wide.as_ptr(),
            d_wide.as_ptr(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
    };
    if ok != 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

#[cfg(not(windows))]
fn rename_replace_once(src: &Path, dst: &Path) -> io::Result<()> {
    if src.is_dir() && dst.exists() {
        let _ = fs::remove_dir_all(dst);
    }
    fs::rename(src, dst)
}

/// Atomically write UTF-8 text to `dst` via sibling `.tmp` + `sync_all` + atomic rename.
pub fn write_atomic_with_retry(dst: &Path, content: &[u8]) -> io::Result<()> {
    if let Some(parent) = dst.parent() {
        fs::create_dir_all(parent)?;
    }
    let pid = std::process::id();
    let file_name = dst
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("state.json");
    let tmp = dst.with_file_name(format!(".{file_name}.{pid}.tmp"));
    {
        let mut fh = fs::File::create(&tmp)?;
        fh.write_all(content)?;
        let _ = fh.sync_all();
    }
    match rename_replace_with_retry(&tmp, dst) {
        Ok(()) => Ok(()),
        Err(e) => {
            let _ = fs::remove_file(&tmp);
            Err(e)
        }
    }
}

pub fn remove_dir_all_with_retry(dir: &Path) -> io::Result<()> {
    if !dir.exists() {
        return Ok(());
    }
    let mut last_err: Option<io::Error> = None;
    for (idx, &delay_ms) in std::iter::once(&0u64).chain(RETRY_DELAYS_MS.iter()).enumerate() {
        if idx > 0 {
            thread::sleep(Duration::from_millis(delay_ms));
        }
        match fs::remove_dir_all(dir) {
            Ok(()) => return Ok(()),
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
            Err(e) if is_transient_lock_err(&e) => last_err = Some(e),
            Err(e) => return Err(e),
        }
    }
    Err(last_err.unwrap_or_else(|| io::Error::other("remove_dir_all_with_retry failed")))
}

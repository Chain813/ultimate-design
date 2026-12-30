//! Native Win32 Single-Screen Online Installer (`UltimateDESIGN-Installer.exe`).
//!
//! Features:
//! - ~800 KB standalone native executable (zero external runtime/DLLs, Win10 & Win11 high-DPI).
//! - Porcelain `#F5F5F7` canvas, pure white `#FFFFFF` card, `#0071E3` pill button & progress bar.
//! - Free-space preflight (`GetDiskFreeSpaceExW`), Unicode/Chinese install folder picker,
//!   5-worker concurrent WinHTTP downloader with HTTP `Range 206` resume (direct Aliyun Beijing OSS
//!   primary + automatic GitHub Releases system-proxy fallback + offline local `.tar.zst` detection),
//!   fail-closed SHA-256 verification, and pure-Rust streaming `.tar.zst` extraction straight onto
//!   the user's chosen drive.
//! - Supports `--updated --force-run /S` silent migration mode so legacy NSIS v7.4.0 installations
//!   upgrade in-place into the A/B dual-slot layout with zero wizard clicks.

#![cfg_attr(windows, windows_subsystem = "windows")]
#![allow(non_snake_case, non_camel_case_types)]

#[cfg(not(windows))]
fn main() {
    eprintln!("ud-installer is a Windows-only desktop installer.");
}

#[cfg(windows)]
mod app {
    use std::env;
    use std::ffi::c_void;
    use std::fs;
    use std::io;
    use std::path::{Path, PathBuf};
    use std::process::{Command, ExitCode};
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};
    use std::thread;
    use std::time::{Duration, Instant};

    use ud_launcher::fs_retry::{
        remove_dir_all_with_retry, rename_replace_with_retry, write_atomic_with_retry,
    };
    use ud_launcher::json::escape_json_string;
    use ud_launcher::manifest::{
        find_local_offline_archive, ArchiveArtifact, ChannelManifest, DEFAULT_CHANNEL_URL,
        FALLBACK_CHANNEL_URL,
    };
    use ud_launcher::sha256::sha256_file;
    use ud_launcher::slots::{write_current_state, CurrentState};
    use ud_launcher::tar_zst::extract_tar_zst_to_dir;
    use ud_launcher::verify::{
        build_signature_url, is_trusted_update_url, verify_manifest_signature,
    };
    use ud_launcher::win32_io::{
        create_shortcuts, discover_existing_install_dir, download_verified_file,
        get_free_disk_bytes, http_get_text, kill_processes_in_dir, pick_folder_dialog,
        register_uninstall_entry, show_message_box, suggest_default_install_dir, to_wide_null,
        NamedMutex,
    };

    const WM_CREATE: u32 = 0x0001;
    const WM_DESTROY: u32 = 0x0002;
    const WM_PAINT: u32 = 0x000F;
    const WM_CLOSE: u32 = 0x0010;
    const WM_COMMAND: u32 = 0x0111;
    const WM_TIMER: u32 = 0x0113;
    const WM_CTLCOLORSTATIC: u32 = 0x0138;
    const WM_SETFONT: u32 = 0x0030;
    const WM_APP_DONE: u32 = 0x8001;

    const WS_OVERLAPPED: u32 = 0x0000_0000;
    const WS_CAPTION: u32 = 0x00C0_0000;
    const WS_SYSMENU: u32 = 0x0008_0000;
    const WS_MINIMIZEBOX: u32 = 0x0002_0000;
    const WS_VISIBLE: u32 = 0x1000_0000;
    const WS_CHILD: u32 = 0x4000_0000;
    const WS_TABSTOP: u32 = 0x0001_0000;
    const WS_BORDER: u32 = 0x0080_0000;
    const ES_AUTOHSCROLL: u32 = 0x0080;
    const ES_READONLY: u32 = 0x0800;
    const BS_DEFPUSHBUTTON: u32 = 0x0001;
    const BS_PUSHBUTTON: u32 = 0x0000;

    const ID_BROWSE_BTN: usize = 1001;
    const ID_INSTALL_BTN: usize = 1002;
    const ID_CANCEL_BTN: usize = 1003;
    const ID_PATH_EDIT: usize = 1004;
    const TIMER_PROGRESS: usize = 1;

    const DWMWA_WINDOW_CORNER_PREFERENCE: u32 = 33;
    const DWMWCP_ROUND: u32 = 2;

    #[repr(C)]
    struct RECT {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    struct PAINTSTRUCT {
        hdc: *mut c_void,
        f_erase: i32,
        rc_paint: RECT,
        f_restore: i32,
        f_inc_update: i32,
        rgb_reserved: [u8; 32],
    }

    #[repr(C)]
    struct MSG {
        hwnd: *mut c_void,
        message: u32,
        wparam: usize,
        lparam: isize,
        time: u32,
        pt_x: i32,
        pt_y: i32,
    }

    #[repr(C)]
    struct WNDCLASSEXW {
        cb_size: u32,
        style: u32,
        lpfn_wnd_proc: unsafe extern "system" fn(*mut c_void, u32, usize, isize) -> isize,
        cb_cls_extra: i32,
        cb_wnd_extra: i32,
        h_instance: *mut c_void,
        h_icon: *mut c_void,
        h_cursor: *mut c_void,
        hbr_background: *mut c_void,
        lpsz_menu_name: *const u16,
        lpsz_class_name: *const u16,
        h_icon_sm: *mut c_void,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetModuleHandleW(module_name: *const u16) -> *mut c_void;
        fn GetProcAddress(hmod: *mut c_void, name: *const u8) -> *mut c_void;
    }

    #[link(name = "user32")]
    extern "system" {
        fn RegisterClassExW(wc: *const WNDCLASSEXW) -> u16;
        fn CreateWindowExW(
            ex_style: u32,
            class_name: *const u16,
            window_name: *const u16,
            style: u32,
            x: i32,
            y: i32,
            w: i32,
            h: i32,
            parent: *mut c_void,
            menu: *mut c_void,
            hinst: *mut c_void,
            param: *mut c_void,
        ) -> *mut c_void;
        fn ShowWindow(hwnd: *mut c_void, cmd: i32) -> i32;
        fn UpdateWindow(hwnd: *mut c_void) -> i32;
        fn DefWindowProcW(hwnd: *mut c_void, msg: u32, wp: usize, lp: isize) -> isize;
        fn GetMessageW(msg: *mut MSG, hwnd: *mut c_void, min: u32, max: u32) -> i32;
        fn TranslateMessage(msg: *const MSG) -> i32;
        fn DispatchMessageW(msg: *const MSG) -> isize;
        fn PostQuitMessage(code: i32);
        fn PostMessageW(hwnd: *mut c_void, msg: u32, wp: usize, lp: isize) -> i32;
        fn SendMessageW(hwnd: *mut c_void, msg: u32, wp: usize, lp: isize) -> isize;
        fn SetWindowTextW(hwnd: *mut c_void, text: *const u16) -> i32;
        fn EnableWindow(hwnd: *mut c_void, enable: i32) -> i32;
        fn InvalidateRect(hwnd: *mut c_void, rect: *const RECT, erase: i32) -> i32;
        fn BeginPaint(hwnd: *mut c_void, ps: *mut PAINTSTRUCT) -> *mut c_void;
        fn EndPaint(hwnd: *mut c_void, ps: *const PAINTSTRUCT) -> i32;
        fn GetClientRect(hwnd: *mut c_void, rect: *mut RECT) -> i32;
        fn FillRect(hdc: *mut c_void, rect: *const RECT, hbr: *mut c_void) -> i32;
        fn DrawTextW(
            hdc: *mut c_void,
            text: *const u16,
            len: i32,
            rect: *mut RECT,
            format: u32,
        ) -> i32;
        fn LoadCursorW(hinst: *mut c_void, name: *const u16) -> *mut c_void;
        fn GetSystemMetrics(index: i32) -> i32;
        fn SetTimer(hwnd: *mut c_void, id: usize, elapse: u32, func: *const c_void) -> usize;
        fn KillTimer(hwnd: *mut c_void, id: usize) -> i32;
        fn DestroyWindow(hwnd: *mut c_void) -> i32;
    }

    #[link(name = "gdi32")]
    extern "system" {
        fn CreateSolidBrush(color: u32) -> *mut c_void;
        fn CreatePen(style: i32, width: i32, color: u32) -> *mut c_void;
        fn CreateFontW(
            height: i32,
            width: i32,
            esc: i32,
            orient: i32,
            weight: i32,
            italic: u32,
            underline: u32,
            strike: u32,
            charset: u32,
            out_prec: u32,
            clip_prec: u32,
            quality: u32,
            pitch_family: u32,
            face: *const u16,
        ) -> *mut c_void;
        fn SelectObject(hdc: *mut c_void, obj: *mut c_void) -> *mut c_void;
        fn DeleteObject(obj: *mut c_void) -> i32;
        fn RoundRect(
            hdc: *mut c_void,
            l: i32,
            t: i32,
            r: i32,
            b: i32,
            w: i32,
            h: i32,
        ) -> i32;
        fn SetBkMode(hdc: *mut c_void, mode: i32) -> i32;
        fn SetTextColor(hdc: *mut c_void, color: u32) -> u32;
    }

    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmSetWindowAttribute(
            hwnd: *mut c_void,
            attr: u32,
            val: *const c_void,
            size: u32,
        ) -> i32;
    }

    const fn rgb(r: u8, g: u8, b: u8) -> u32 {
        (r as u32) | ((g as u32) << 8) | ((b as u32) << 16)
    }

    fn enable_high_dpi() {
        unsafe {
            let user32 = GetModuleHandleW(to_wide_null("user32.dll").as_ptr());
            if !user32.is_null() {
                let proc = GetProcAddress(user32, b"SetProcessDpiAwarenessContext\0".as_ptr());
                if !proc.is_null() {
                    let f: extern "system" fn(isize) -> i32 = std::mem::transmute(proc);
                    let _ = f(-4); // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                }
            }
        }
    }

    #[derive(Clone)]
    struct SharedProgress {
        status: Arc<Mutex<String>>,
        detail: Arc<Mutex<String>>,
        percent: Arc<AtomicU64>,
        received: Arc<AtomicU64>,
        total: Arc<AtomicU64>,
        running: Arc<AtomicBool>,
        finished_ok: Arc<AtomicBool>,
        error: Arc<Mutex<String>>,
        cancel: Arc<AtomicBool>,
        started_at: Arc<Mutex<Option<Instant>>>,
    }

    impl SharedProgress {
        fn new() -> Self {
            Self {
                status: Arc::new(Mutex::new("选择安装目录后点击「立即安装」".into())),
                detail: Arc::new(Mutex::new(
                    "将从阿里云北京 OSS 直连拉取核心程序与空间算力底座（约 340 MB），装完即可离线运行。"
                        .into(),
                )),
                percent: Arc::new(AtomicU64::new(0)),
                received: Arc::new(AtomicU64::new(0)),
                total: Arc::new(AtomicU64::new(0)),
                running: Arc::new(AtomicBool::new(false)),
                finished_ok: Arc::new(AtomicBool::new(false)),
                error: Arc::new(Mutex::new(String::new())),
                cancel: Arc::new(AtomicBool::new(false)),
                started_at: Arc::new(Mutex::new(None)),
            }
        }

        fn set_status(&self, s: &str, d: &str) {
            if let Ok(mut g) = self.status.lock() {
                *g = s.to_string();
            }
            if let Ok(mut g) = self.detail.lock() {
                *g = d.to_string();
            }
        }
    }

    struct GuiState {
        install_dir: PathBuf,
        path_edit: *mut c_void,
        browse_btn: *mut c_void,
        install_btn: *mut c_void,
        cancel_btn: *mut c_void,
        font_title: *mut c_void,
        font_body: *mut c_void,
        font_small: *mut c_void,
        bg_brush: *mut c_void,
        progress: SharedProgress,
    }

    static GUI_STATE: Mutex<Option<usize>> = Mutex::new(None);

    fn fetch_channel_manifest(exe_dir: &Path, explicit_url: Option<&str>) -> io::Result<ChannelManifest> {
        let local_manifest = exe_dir.join("channel-stable.json");
        let local_sig = exe_dir.join("channel-stable.json.sig");
        if local_manifest.is_file() && local_sig.is_file() {
            let raw = fs::read_to_string(&local_manifest)?;
            let raw_sig = fs::read_to_string(&local_sig)?;
            verify_manifest_signature(raw.as_bytes(), &raw_sig).map_err(|e| {
                io::Error::new(
                    io::ErrorKind::InvalidData,
                    format!("本地 channel-stable.json Ed25519 签名验证失败: {e}"),
                )
            })?;
            return ChannelManifest::from_json(&raw)
                .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e));
        }
        let mut urls: Vec<String> = Vec::new();
        if let Some(u) = explicit_url {
            if !is_trusted_update_url(u) {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    format!("拒绝不受信任的更新清单地址 (仅允许官方 HTTPS 源): {u}"),
                ));
            }
            urls.push(u.to_string());
        } else {
            urls.push(DEFAULT_CHANNEL_URL.to_string());
            urls.push(FALLBACK_CHANNEL_URL.to_string());
        }
        let mut last_err = io::Error::other("无法连接更新清单服务器或签名校验失败");
        for u in &urls {
            if !is_trusted_update_url(u) {
                last_err = io::Error::new(
                    io::ErrorKind::InvalidInput,
                    format!("拒绝不受信任的更新清单地址: {u}"),
                );
                continue;
            }
            let sig_url = build_signature_url(u);
            match (http_get_text(u, 12_000), http_get_text(&sig_url, 12_000)) {
                (Ok(raw), Ok(raw_sig)) => {
                    if let Err(sig_err) = verify_manifest_signature(raw.as_bytes(), &raw_sig) {
                        last_err = io::Error::new(
                            io::ErrorKind::InvalidData,
                            format!("更新清单 Ed25519 签名验证失败: {sig_err}"),
                        );
                        continue;
                    }
                    return ChannelManifest::from_json(&raw)
                        .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e));
                }
                (Err(e), _) => last_err = e,
                (Ok(_), Err(e)) => {
                    last_err = io::Error::new(
                        io::ErrorKind::InvalidData,
                        format!("缺少更新清单 Ed25519 签名文件 (.sig): {e}"),
                    );
                }
            }
        }
        Err(last_err)
    }

    fn resolve_or_download_artifact(
        exe_dir: &Path,
        dl_dir: &Path,
        art: &ArchiveArtifact,
        cancel: &AtomicBool,
        received_counter: &Arc<AtomicU64>,
        total_bytes: u64,
        percent_counter: &Arc<AtomicU64>,
    ) -> io::Result<PathBuf> {
        if let Some(local) = find_local_offline_archive(exe_dir, &art.archive_name) {
            let actual = sha256_file(&local)?;
            if actual.eq_ignore_ascii_case(&art.sha256) {
                let next = received_counter.fetch_add(art.bytes, Ordering::Relaxed) + art.bytes;
                if total_bytes > 0 {
                    percent_counter.store(((next * 75) / total_bytes).min(75), Ordering::Relaxed);
                }
                return Ok(local);
            }
        }
        let dest = dl_dir.join(&art.archive_name);
        download_verified_file(
            &art.urls,
            &dest,
            &art.sha256,
            art.bytes,
            cancel,
            |delta| {
                let next = received_counter.fetch_add(delta, Ordering::Relaxed) + delta;
                if total_bytes > 0 {
                    percent_counter.store(((next * 75) / total_bytes).min(75), Ordering::Relaxed);
                }
            },
        )?;
        Ok(dest)
    }

    fn cleanup_legacy_nsis_root_files(install_dir: &Path, keep_slot: &str) {
        let keep_set = [
            keep_slot,
            "runtime-packs",
            "UltimateDESIGN.exe",
            "icon.ico",
            "current.json",
            "pending-switch.json",
            "_downloads",
        ];
        if let Ok(entries) = fs::read_dir(install_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if keep_set
                    .iter()
                    .any(|k| k.eq_ignore_ascii_case(&name))
                    || name.starts_with("app-")
                {
                    continue;
                }
                let p = entry.path();
                if p.is_dir() {
                    let _ = remove_dir_all_with_retry(&p);
                } else {
                    let _ = fs::remove_file(&p);
                }
            }
        }
        // Reclaim legacy electron-builder cached NSIS installer on C: drive
        if let Ok(local_app) = env::var("LOCALAPPDATA") {
            let legacy_cache = PathBuf::from(local_app).join("ultimatedesign-desktop-updater");
            if legacy_cache.exists() {
                let _ = remove_dir_all_with_retry(&legacy_cache);
            }
        }
    }

    fn execute_install(
        install_dir: &Path,
        progress: &SharedProgress,
        migrate_from_nsis: bool,
        launch_after: bool,
    ) -> io::Result<PathBuf> {
        let _mutex = NamedMutex::acquire("Local\\UltimateDESIGN_Installer");
        if let Ok(mut t) = progress.started_at.lock() {
            *t = Some(Instant::now());
        }
        progress.percent.store(2, Ordering::Relaxed);
        progress.set_status("正在获取最新版本清单…", "连接阿里云北京 OSS 国内直连源");

        let exe_path = env::current_exe()?;
        let exe_dir = exe_path
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_else(|| PathBuf::from("."));
        let override_url = env::var("UD_CHANNEL_URL").ok();
        let manifest = fetch_channel_manifest(&exe_dir, override_url.as_deref())?;

        // Check free disk space on target drive before downloading anything
        fs::create_dir_all(install_dir)?;
        let required_bytes = manifest.required_free_bytes();
        if let Ok(free_bytes) = get_free_disk_bytes(install_dir) {
            if free_bytes < required_bytes {
                return Err(io::Error::other(format!(
                    "目标磁盘剩余空间不足：需要至少 {:.2} GB，当前仅剩 {:.2} GB，请更换安装盘。",
                    required_bytes as f64 / 1024.0 / 1024.0 / 1024.0,
                    free_bytes as f64 / 1024.0 / 1024.0 / 1024.0
                )));
            }
        }

        // Preserve any existing runtime-packs from legacy NSIS resources/runtime-packs
        let legacy_rt_packs = install_dir.join("resources").join("runtime-packs");
        let shared_rt_packs = install_dir.join("runtime-packs");
        if legacy_rt_packs.is_dir() && !shared_rt_packs.exists() {
            let _ = rename_replace_with_retry(&legacy_rt_packs, &shared_rt_packs);
        }

        // Determine if shared runtime pack is already ready on disk (skip 250 MB download!)
        let target_rt_dir = shared_rt_packs.join(&manifest.runtime_id);
        let rt_already_ready = target_rt_dir.join("python").join("python.exe").is_file()
            && target_rt_dir.join(".runtime-ready.json").is_file();

        let mut artifacts: Vec<ArchiveArtifact> = manifest.layers.clone();
        if !rt_already_ready {
            artifacts.push(manifest.runtime.clone());
        }
        let total_dl: u64 = artifacts.iter().map(|a| a.bytes).sum();
        progress.total.store(total_dl, Ordering::Relaxed);
        progress.received.store(0, Ordering::Relaxed);
        progress.set_status(
            &format!("正在下载 UltimateDESIGN v{} 核心与算力底座…", manifest.version),
            &format!(
                "共 {} 个高压缩分层包（约 {:.1} MB），并发直连下载并校验 SHA-256",
                artifacts.len(),
                total_dl as f64 / 1024.0 / 1024.0
            ),
        );

        let dl_dir = install_dir.join("_downloads");
        fs::create_dir_all(&dl_dir)?;

        // Parallel download across all needed layers (max 5 threads — 1 per layer)
        let downloaded_paths: Arc<Mutex<Vec<(String, PathBuf, bool)>>> =
            Arc::new(Mutex::new(Vec::new()));
        let first_err: Arc<Mutex<Option<io::Error>>> = Arc::new(Mutex::new(None));
        let mut handles = Vec::new();
        for art in artifacts {
            let exe_dir_c = exe_dir.clone();
            let dl_dir_c = dl_dir.clone();
            let cancel_c = progress.cancel.clone();
            let recv_c = progress.received.clone();
            let pct_c = progress.percent.clone();
            let out_c = downloaded_paths.clone();
            let err_c = first_err.clone();
            handles.push(thread::spawn(move || {
                let is_offline = find_local_offline_archive(&exe_dir_c, &art.archive_name).is_some();
                match resolve_or_download_artifact(
                    &exe_dir_c,
                    &dl_dir_c,
                    &art,
                    &cancel_c,
                    &recv_c,
                    total_dl,
                    &pct_c,
                ) {
                    Ok(path) => {
                        if let Ok(mut g) = out_c.lock() {
                            g.push((art.id.clone(), path, is_offline));
                        }
                    }
                    Err(e) => {
                        cancel_c.store(true, Ordering::Relaxed);
                        if let Ok(mut g) = err_c.lock() {
                            if g.is_none() {
                                *g = Some(e);
                            }
                        }
                    }
                }
            }));
        }
        for h in handles {
            let _ = h.join();
        }
        if let Some(e) = first_err.lock().ok().and_then(|mut g| g.take()) {
            return Err(e);
        }
        if progress.cancel.load(Ordering::Relaxed) {
            return Err(io::Error::new(io::ErrorKind::Interrupted, "用户已取消安装"));
        }

        let files = downloaded_paths
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default();

        // Extract app layers into `.staging-app-<ver>` and runtime layer into `runtime-packs/.staging-<id>`
        let slot_name = format!("app-{}", manifest.version);
        let staging_slot = install_dir.join(format!(".staging-{slot_name}"));
        let _ = remove_dir_all_with_retry(&staging_slot);
        fs::create_dir_all(&staging_slot)?;

        let total_extract = files.len().max(1) as u64;
        for (idx, (layer_id, archive_path, is_offline)) in files.iter().enumerate() {
            if progress.cancel.load(Ordering::Relaxed) {
                let _ = remove_dir_all_with_retry(&staging_slot);
                return Err(io::Error::new(io::ErrorKind::Interrupted, "用户已取消安装"));
            }
            let pct = 76 + (((idx as u64) * 20) / total_extract);
            progress.percent.store(pct, Ordering::Relaxed);
            if layer_id == "runtime" {
                progress.set_status(
                    "正在极速解压 Python 3.13 + DuckDB 空间算力底座…",
                    "Zstd 流式解压直落安装盘（完成后永久离线可用）",
                );
                fs::create_dir_all(&shared_rt_packs)?;
                let rt_staging = shared_rt_packs.join(format!(".staging-{}", manifest.runtime_id));
                let _ = remove_dir_all_with_retry(&rt_staging);
                extract_tar_zst_to_dir(archive_path, &rt_staging)?;
                let marker = format!(
                    "{{\n  \"runtimeId\": {},\n  \"sha256\": {},\n  \"bytes\": {}\n}}\n",
                    escape_json_string(&manifest.runtime_id),
                    escape_json_string(&manifest.runtime.sha256),
                    manifest.runtime.bytes
                );
                write_atomic_with_retry(&rt_staging.join(".runtime-ready.json"), marker.as_bytes())?;
                if target_rt_dir.exists() {
                    let _ = remove_dir_all_with_retry(&target_rt_dir);
                }
                rename_replace_with_retry(&rt_staging, &target_rt_dir)?;
            } else {
                progress.set_status(
                    &format!("正在部署应用分层 ({layer_id})…"),
                    &format!("目标目录：{}", install_dir.display()),
                );
                extract_tar_zst_to_dir(archive_path, &staging_slot)?;
            }
            if !*is_offline {
                let _ = fs::remove_file(archive_path);
            }
        }
        let _ = remove_dir_all_with_retry(&dl_dir);

        // Stop any running app processes in this install directory before committing slot
        kill_processes_in_dir(install_dir);
        thread::sleep(Duration::from_millis(250));

        let final_slot = install_dir.join(&slot_name);
        if final_slot.exists() {
            let _ = remove_dir_all_with_retry(&final_slot);
        }
        rename_replace_with_retry(&staging_slot, &final_slot)?;

        // Install permanent root stub launcher (`<installDir>\UltimateDESIGN.exe`)
        let embedded_launcher = final_slot
            .join("resources")
            .join("launcher")
            .join("UltimateDESIGN.exe");
        let root_launcher = install_dir.join("UltimateDESIGN.exe");
        if embedded_launcher.is_file() {
            let tmp_launcher = install_dir.join(".UltimateDESIGN.exe.new");
            fs::copy(&embedded_launcher, &tmp_launcher)?;
            rename_replace_with_retry(&tmp_launcher, &root_launcher)?;
        }

        // Copy crisp app icon to install root so shortcuts & Windows Settings display cleanly
        let embedded_icon = final_slot
            .join("resources")
            .join("launcher")
            .join("icon.ico");
        let root_icon = install_dir.join("icon.ico");
        if embedded_icon.is_file() {
            let _ = fs::copy(&embedded_icon, &root_icon);
        }

        let has_legacy_nsis = install_dir.join("resources").join("app.asar").is_file()
            || install_dir.join("Uninstall UltimateDESIGN.exe").is_file();
        if migrate_from_nsis || has_legacy_nsis {
            cleanup_legacy_nsis_root_files(install_dir, &slot_name);
        }

        let state = CurrentState {
            schema_version: 1,
            active_slot: slot_name.clone(),
            active_version: manifest.version.clone(),
            previous_slot: String::new(),
            previous_version: String::new(),
            runtime_id: manifest.runtime_id.clone(),
            confirmed: true,
            boot_attempts: 0,
            last_rollback_from: String::new(),
            updated_at: manifest.published_at.clone(),
        };
        write_current_state(install_dir, &state)?;

        progress.percent.store(98, Ordering::Relaxed);
        progress.set_status("正在创建快捷方式并完成注册…", "桌面与开始菜单快捷方式均指向永久引导器");

        let launch_target = if root_launcher.is_file() {
            root_launcher.clone()
        } else {
            final_slot.join("UltimateDESIGN.exe")
        };
        create_shortcuts(
            &launch_target,
            if root_icon.is_file() {
                Some(&root_icon)
            } else {
                None
            },
        );
        let est_kb = ((manifest.required_free_bytes() - 512 * 1024 * 1024) / 1024) as u32;
        let _ = register_uninstall_entry(
            install_dir,
            &launch_target,
            &manifest.version,
            est_kb,
        );

        progress.percent.store(100, Ordering::Relaxed);
        progress.set_status(
            &format!("UltimateDESIGN v{} 安装完成！", manifest.version),
            "后续版本将在后台增量静默预装，重启 1–2 秒即可瞬切新版。",
        );

        if launch_after {
            let _ = Command::new(&launch_target).current_dir(install_dir).spawn();
        }
        Ok(launch_target)
    }

    fn run_silent_migration() -> ExitCode {
        let install_dir = discover_existing_install_dir().unwrap_or_else(suggest_default_install_dir);
        let progress = SharedProgress::new();
        match execute_install(&install_dir, &progress, true, true) {
            Ok(_) => ExitCode::SUCCESS,
            Err(e) => {
                show_message_box(
                    std::ptr::null_mut(),
                    "UltimateDESIGN 自动升级失败",
                    &format!("原地静默升级未能完成：{e}\n\n请手动重新运行安装器进行修复。"),
                    0x10,
                );
                ExitCode::from(1)
            }
        }
    }

    unsafe extern "system" fn wnd_proc(
        hwnd: *mut c_void,
        msg: u32,
        wparam: usize,
        lparam: isize,
    ) -> isize {
        let ptr_opt = GUI_STATE.lock().ok().and_then(|g| *g);
        match msg {
            WM_CREATE => {
                let corner = DWMWCP_ROUND;
                let _ = DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_WINDOW_CORNER_PREFERENCE,
                    (&corner as *const u32) as *const c_void,
                    4,
                );
                SetTimer(hwnd, TIMER_PROGRESS, 80, std::ptr::null());
                0
            }
            WM_CTLCOLORSTATIC => {
                if let Some(p) = ptr_opt {
                    let st = &*(p as *const GuiState);
                    SetBkMode(wparam as *mut c_void, 1); // TRANSPARENT
                    return st.bg_brush as isize;
                }
                DefWindowProcW(hwnd, msg, wparam, lparam)
            }
            WM_PAINT => {
                let mut ps: PAINTSTRUCT = std::mem::zeroed();
                let hdc = BeginPaint(hwnd, &mut ps);
                let mut rc = RECT {
                    left: 0,
                    top: 0,
                    right: 0,
                    bottom: 0,
                };
                GetClientRect(hwnd, &mut rc);
                let w = rc.right - rc.left;
                let h = rc.bottom - rc.top;

                // Porcelain canvas (#F5F5F7)
                let canvas_br = CreateSolidBrush(rgb(245, 245, 247));
                FillRect(hdc, &rc, canvas_br);
                DeleteObject(canvas_br);

                // Pure white Apple-style card (#FFFFFF) with hairline border
                let card_pen = CreatePen(0, 1, rgb(226, 226, 232));
                let card_br = CreateSolidBrush(rgb(255, 255, 255));
                let old_pen = SelectObject(hdc, card_pen);
                let old_br = SelectObject(hdc, card_br);
                RoundRect(hdc, 24, 20, w - 24, h - 20, 20, 20);
                SelectObject(hdc, old_pen);
                SelectObject(hdc, old_br);
                DeleteObject(card_pen);
                DeleteObject(card_br);

                if let Some(p) = ptr_opt {
                    let st = &*(p as *const GuiState);
                    SetBkMode(hdc, 1);

                    // Title
                    SelectObject(hdc, st.font_title);
                    SetTextColor(hdc, rgb(29, 29, 31));
                    let mut tr = RECT {
                        left: 48,
                        top: 42,
                        right: w - 48,
                        bottom: 84,
                    };
                    let title_w = to_wide_null("UltimateDESIGN 桌面工作站");
                    DrawTextW(hdc, title_w.as_ptr(), -1, &mut tr, 0x0020);

                    // Subtitle
                    SelectObject(hdc, st.font_small);
                    SetTextColor(hdc, rgb(110, 110, 115));
                    let mut sr = RECT {
                        left: 48,
                        top: 80,
                        right: w - 48,
                        bottom: 106,
                    };
                    let sub_w = to_wide_null("城市设计与微更新智能体工作站 · 阿里云北京 OSS 直连高速安装");
                    DrawTextW(hdc, sub_w.as_ptr(), -1, &mut sr, 0x0020);

                    // Label above path input
                    SelectObject(hdc, st.font_body);
                    SetTextColor(hdc, rgb(29, 29, 31));
                    let mut lr = RECT {
                        left: 48,
                        top: 122,
                        right: w - 48,
                        bottom: 146,
                    };
                    let lbl_w = to_wide_null("安装目录（推荐非系统盘，支持中文路径，后续升级自动沿用）");
                    DrawTextW(hdc, lbl_w.as_ptr(), -1, &mut lr, 0x0020);

                    // Status text
                    let status_s = st
                        .progress
                        .status
                        .lock()
                        .map(|g| g.clone())
                        .unwrap_or_default();
                    let detail_s = st
                        .progress
                        .detail
                        .lock()
                        .map(|g| g.clone())
                        .unwrap_or_default();
                    let pct = st.progress.percent.load(Ordering::Relaxed).min(100);
                    let recv = st.progress.received.load(Ordering::Relaxed);
                    let tot = st.progress.total.load(Ordering::Relaxed);

                    let mut st_rc = RECT {
                        left: 48,
                        top: 202,
                        right: w - 130,
                        bottom: 228,
                    };
                    let st_w = to_wide_null(&status_s);
                    DrawTextW(hdc, st_w.as_ptr(), -1, &mut st_rc, 0x0020);

                    // Right-aligned percent
                    SetTextColor(hdc, rgb(0, 113, 227));
                    let mut pct_rc = RECT {
                        left: w - 126,
                        top: 202,
                        right: w - 48,
                        bottom: 228,
                    };
                    let pct_w = to_wide_null(&format!("{pct}%"));
                    DrawTextW(hdc, pct_w.as_ptr(), -1, &mut pct_rc, 0x0022); // DT_RIGHT | DT_SINGLELINE

                    // Progress track & blue fill bar
                    let bar_l = 48;
                    let bar_r = w - 48;
                    let bar_t = 234;
                    let bar_b = 246;
                    let track_pen = CreatePen(5, 0, 0); // PS_NULL
                    let track_br = CreateSolidBrush(rgb(232, 232, 237));
                    let op = SelectObject(hdc, track_pen);
                    let ob = SelectObject(hdc, track_br);
                    RoundRect(hdc, bar_l, bar_t, bar_r, bar_b, 10, 10);
                    if pct > 0 {
                        let fill_w = (((bar_r - bar_l) as u64 * pct) / 100).max(12) as i32;
                        let fill_br = CreateSolidBrush(rgb(0, 113, 227));
                        SelectObject(hdc, fill_br);
                        RoundRect(hdc, bar_l, bar_t, (bar_l + fill_w).min(bar_r), bar_b, 10, 10);
                        SelectObject(hdc, ob);
                        DeleteObject(fill_br);
                    }
                    SelectObject(hdc, op);
                    SelectObject(hdc, ob);
                    DeleteObject(track_pen);
                    DeleteObject(track_br);

                    // Detail / live speed line
                    SelectObject(hdc, st.font_small);
                    SetTextColor(hdc, rgb(110, 110, 115));
                    let speed_line = if st.progress.running.load(Ordering::Relaxed) && tot > 0 && pct < 76 {
                        let elapsed = st
                            .progress
                            .started_at
                            .lock()
                            .ok()
                            .and_then(|g| *g)
                            .map(|t| t.elapsed().as_secs_f64().max(0.2))
                            .unwrap_or(1.0);
                        let mb_s = (recv as f64 / 1024.0 / 1024.0) / elapsed;
                        format!(
                            "已下载 {:.1} MB / {:.1} MB  ·  {:.1} MB/s（断点续传保护中）",
                            recv as f64 / 1024.0 / 1024.0,
                            tot as f64 / 1024.0 / 1024.0,
                            mb_s
                        )
                    } else {
                        detail_s
                    };
                    let mut dt_rc = RECT {
                        left: 48,
                        top: 256,
                        right: w - 48,
                        bottom: 292,
                    };
                    let dt_w = to_wide_null(&speed_line);
                    DrawTextW(hdc, dt_w.as_ptr(), -1, &mut dt_rc, 0x0010); // DT_WORDBREAK
                }

                EndPaint(hwnd, &ps);
                0
            }
            WM_TIMER => {
                if wparam == TIMER_PROGRESS {
                    if let Some(p) = ptr_opt {
                        let st = &*(p as *const GuiState);
                        if st.progress.running.load(Ordering::Relaxed) {
                            InvalidateRect(hwnd, std::ptr::null(), 0);
                        }
                    }
                }
                0
            }
            WM_COMMAND => {
                let id = wparam & 0xFFFF;
                if let Some(p) = ptr_opt {
                    let st = &mut *(p as *mut GuiState);
                    match id {
                        ID_BROWSE_BTN => {
                            if !st.progress.running.load(Ordering::Relaxed) {
                                if let Some(chosen) =
                                    pick_folder_dialog(hwnd, "选择 UltimateDESIGN 安装目录")
                                {
                                    let target = if chosen
                                        .file_name()
                                        .map(|n| n.to_string_lossy().eq_ignore_ascii_case("UltimateDESIGN"))
                                        .unwrap_or(false)
                                    {
                                        chosen
                                    } else {
                                        chosen.join("UltimateDESIGN")
                                    };
                                    st.install_dir = target;
                                    let w = to_wide_null(&st.install_dir.to_string_lossy());
                                    SetWindowTextW(st.path_edit, w.as_ptr());
                                }
                            }
                        }
                        ID_INSTALL_BTN => {
                            if st.progress.finished_ok.load(Ordering::Relaxed) {
                                DestroyWindow(hwnd);
                                return 0;
                            }
                            if !st.progress.running.load(Ordering::Relaxed) {
                                st.progress.running.store(true, Ordering::Relaxed);
                                st.progress.cancel.store(false, Ordering::Relaxed);
                                EnableWindow(st.browse_btn, 0);
                                EnableWindow(st.install_btn, 0);
                                let dir = st.install_dir.clone();
                                let prog = st.progress.clone();
                                let hwnd_val = hwnd as usize;
                                thread::spawn(move || {
                                    let res = execute_install(&dir, &prog, false, true);
                                    prog.running.store(false, Ordering::Relaxed);
                                    match res {
                                        Ok(_) => prog.finished_ok.store(true, Ordering::Relaxed),
                                        Err(e) => {
                                            if let Ok(mut g) = prog.error.lock() {
                                                *g = e.to_string();
                                            }
                                            prog.set_status("安装未完成", &e.to_string());
                                        }
                                    }
                                    PostMessageW(hwnd_val as *mut c_void, WM_APP_DONE, 0, 0);
                                });
                            }
                        }
                        ID_CANCEL_BTN => {
                            if st.progress.running.load(Ordering::Relaxed) {
                                st.progress.cancel.store(true, Ordering::Relaxed);
                                st.progress.set_status("正在取消…", "下次安装可从断点继续");
                            } else {
                                DestroyWindow(hwnd);
                            }
                        }
                        _ => {}
                    }
                }
                0
            }
            WM_APP_DONE => {
                if let Some(p) = ptr_opt {
                    let st = &mut *(p as *mut GuiState);
                    InvalidateRect(hwnd, std::ptr::null(), 0);
                    if st.progress.finished_ok.load(Ordering::Relaxed) {
                        SetWindowTextW(st.install_btn, to_wide_null("完成并关闭").as_ptr());
                        EnableWindow(st.install_btn, 1);
                        DestroyWindow(hwnd);
                    } else {
                        EnableWindow(st.browse_btn, 1);
                        EnableWindow(st.install_btn, 1);
                        SetWindowTextW(st.install_btn, to_wide_null("重试安装").as_ptr());
                        let err = st.progress.error.lock().map(|g| g.clone()).unwrap_or_default();
                        if !err.is_empty() && !err.contains("已取消") {
                            show_message_box(hwnd, "安装提示", &err, 0x30);
                        }
                    }
                }
                0
            }
            WM_CLOSE => {
                if let Some(p) = ptr_opt {
                    let st = &*(p as *const GuiState);
                    if st.progress.running.load(Ordering::Relaxed) {
                        st.progress.cancel.store(true, Ordering::Relaxed);
                        return 0;
                    }
                }
                DestroyWindow(hwnd);
                0
            }
            WM_DESTROY => {
                KillTimer(hwnd, TIMER_PROGRESS);
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wparam, lparam),
        }
    }

    pub fn run() -> ExitCode {
        let args: Vec<String> = env::args().skip(1).collect();
        let silent = args.iter().any(|a| {
            matches!(a.as_str(), "/S" | "--silent" | "--updated" | "--force-run")
        });
        if silent {
            return run_silent_migration();
        }

        enable_high_dpi();

        unsafe {
            let hinst = GetModuleHandleW(std::ptr::null());
            let class_name = to_wide_null("UltimateDesignInstallerWnd");
            let bg_brush = CreateSolidBrush(rgb(245, 245, 247));
            let wc = WNDCLASSEXW {
                cb_size: std::mem::size_of::<WNDCLASSEXW>() as u32,
                style: 0x0003, // CS_HREDRAW | CS_VREDRAW
                lpfn_wnd_proc: wnd_proc,
                cb_cls_extra: 0,
                cb_wnd_extra: 0,
                h_instance: hinst,
                h_icon: std::ptr::null_mut(),
                h_cursor: LoadCursorW(std::ptr::null_mut(), 32512usize as *const u16),
                hbr_background: bg_brush,
                lpsz_menu_name: std::ptr::null(),
                lpsz_class_name: class_name.as_ptr(),
                h_icon_sm: std::ptr::null_mut(),
            };
            RegisterClassExW(&wc);

            let win_w = 580;
            let win_h = 390;
            let sx = GetSystemMetrics(0);
            let sy = GetSystemMetrics(1);
            let x = (sx - win_w) / 2;
            let y = (sy - win_h) / 2;

            let mut state = Box::new(GuiState {
                install_dir: suggest_default_install_dir(),
                path_edit: std::ptr::null_mut(),
                browse_btn: std::ptr::null_mut(),
                install_btn: std::ptr::null_mut(),
                cancel_btn: std::ptr::null_mut(),
                font_title: CreateFontW(
                    -26, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0,
                    to_wide_null("Microsoft YaHei UI").as_ptr(),
                ),
                font_body: CreateFontW(
                    -16, 0, 0, 0, 500, 0, 0, 0, 1, 0, 0, 5, 0,
                    to_wide_null("Microsoft YaHei UI").as_ptr(),
                ),
                font_small: CreateFontW(
                    -14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                    to_wide_null("Microsoft YaHei UI").as_ptr(),
                ),
                bg_brush,
                progress: SharedProgress::new(),
            });

            if let Ok(mut g) = GUI_STATE.lock() {
                *g = Some(&mut *state as *mut GuiState as usize);
            }

            let title = to_wide_null("UltimateDESIGN 安装程序");
            let hwnd = CreateWindowExW(
                0,
                class_name.as_ptr(),
                title.as_ptr(),
                WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_VISIBLE,
                x.max(40),
                y.max(40),
                win_w,
                win_h,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                hinst,
                std::ptr::null_mut(),
            );

            let edit_cls = to_wide_null("EDIT");
            let btn_cls = to_wide_null("BUTTON");
            let init_path = to_wide_null(&state.install_dir.to_string_lossy());
            state.path_edit = CreateWindowExW(
                0,
                edit_cls.as_ptr(),
                init_path.as_ptr(),
                WS_CHILD | WS_VISIBLE | WS_BORDER | ES_AUTOHSCROLL | ES_READONLY,
                48,
                152,
                368,
                32,
                hwnd,
                ID_PATH_EDIT as *mut c_void,
                hinst,
                std::ptr::null_mut(),
            );
            state.browse_btn = CreateWindowExW(
                0,
                btn_cls.as_ptr(),
                to_wide_null("更改目录…").as_ptr(),
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                426,
                152,
                92,
                32,
                hwnd,
                ID_BROWSE_BTN as *mut c_void,
                hinst,
                std::ptr::null_mut(),
            );
            state.cancel_btn = CreateWindowExW(
                0,
                btn_cls.as_ptr(),
                to_wide_null("取消").as_ptr(),
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                308,
                302,
                96,
                36,
                hwnd,
                ID_CANCEL_BTN as *mut c_void,
                hinst,
                std::ptr::null_mut(),
            );
            state.install_btn = CreateWindowExW(
                0,
                btn_cls.as_ptr(),
                to_wide_null("立即安装").as_ptr(),
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
                414,
                302,
                104,
                36,
                hwnd,
                ID_INSTALL_BTN as *mut c_void,
                hinst,
                std::ptr::null_mut(),
            );

            for ctrl in [
                state.path_edit,
                state.browse_btn,
                state.cancel_btn,
                state.install_btn,
            ] {
                SendMessageW(ctrl, WM_SETFONT, state.font_body as usize, 1);
            }

            ShowWindow(hwnd, 5); // SW_SHOW
            UpdateWindow(hwnd);

            let mut msg: MSG = std::mem::zeroed();
            while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }

            if let Ok(mut g) = GUI_STATE.lock() {
                *g = None;
            }
            DeleteObject(state.font_title);
            DeleteObject(state.font_body);
            DeleteObject(state.font_small);
            DeleteObject(state.bg_brush);
        }

        ExitCode::SUCCESS
    }
}

#[cfg(windows)]
fn main() -> std::process::ExitCode {
    app::run()
}

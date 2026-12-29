//! Permanent root stub launcher (`<installDir>\UltimateDESIGN.exe`).
//!
//! Responsibilities:
//! 1. Normal boot: reads `current.json`, enforces 2-strike automatic rollback to `previousSlot`,
//!    and spawns `<installDir>\<activeSlot>\UltimateDESIGN.exe` with `UD_INSTALL_ROOT` & `UD_LAUNCHER_EXE`.
//! 2. `--apply-slot-switch --wait-pid <pid>`: waits for exiting Electron process, atomically commits
//!    `pending-switch.json` -> `current.json`, self-updates the root launcher if the new slot ships
//!    a newer binary, updates HKCU Uninstall `DisplayVersion`, and spawns the new slot in ~1s.
//! 3. `--extract-tar-zst <archive> <destDir>`: safe streaming pure-Rust `.tar.zst` extractor used
//!    by Electron's `casUpdater.cjs` on all Windows 10/11 machines (Unicode-safe, zero `tar.exe` dep).
//! 4. `--uninstall [--quiet]`: cleanly terminates running slot processes, deletes shortcuts & registry
//!    entries, removes slots & shared runtime packs, and schedules clean self-directory deletion.

#![cfg_attr(windows, windows_subsystem = "windows")]

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

use ud_launcher::fs_retry::{remove_dir_all_with_retry, rename_replace_with_retry};
use ud_launcher::sha256::sha256_file;
use ud_launcher::slots::{apply_pending_switch, prepare_slot_for_boot};
use ud_launcher::tar_zst::extract_tar_zst_to_dir;

#[cfg(windows)]
use ud_launcher::win32_io::{
    kill_processes_in_dir, remove_shortcuts, remove_uninstall_entry, show_message_box,
    update_uninstall_display_version, wait_for_pid_exit, NamedMutex, CREATE_NO_WINDOW,
};
#[cfg(windows)]
use std::os::windows::process::CommandExt;

fn show_error(title: &str, msg: &str) {
    #[cfg(windows)]
    {
        show_message_box(std::ptr::null_mut(), title, msg, 0x10);
    }
    #[cfg(not(windows))]
    {
        eprintln!("[{title}] {msg}");
    }
}

fn self_upgrade_launcher_if_needed(install_root: &Path, active_slot: &str) {
    let candidate = install_root
        .join(active_slot)
        .join("resources")
        .join("launcher")
        .join("UltimateDESIGN.exe");
    if !candidate.is_file() {
        return;
    }
    let Ok(current_exe) = env::current_exe() else {
        return;
    };
    let Ok(new_sha) = sha256_file(&candidate) else {
        return;
    };
    let Ok(cur_sha) = sha256_file(&current_exe) else {
        return;
    };
    if new_sha == cur_sha {
        return;
    }
    // Windows allows renaming a running executable on the same volume!
    let backup = current_exe.with_extension("exe.old");
    let _ = fs::remove_file(&backup);
    if rename_replace_with_retry(&current_exe, &backup).is_ok() {
        if fs::copy(&candidate, &current_exe).is_err() {
            let _ = rename_replace_with_retry(&backup, &current_exe);
        }
    }
}

fn cleanup_stale_launcher_backup(install_root: &Path) {
    let old = install_root.join("UltimateDESIGN.exe.old");
    if old.is_file() {
        let _ = fs::remove_file(&old);
    }
}

fn spawn_slot(install_root: &Path, launcher_exe: &Path, slot_exe: &Path, version: &str, forward_args: &[String]) -> Result<(), String> {
    let mut cmd = Command::new(slot_exe);
    cmd.args(forward_args)
        .env("UD_INSTALL_ROOT", install_root)
        .env("UD_LAUNCHER_EXE", launcher_exe)
        .env("UD_SLOT_VERSION", version);
    if let Some(parent) = slot_exe.parent() {
        cmd.current_dir(parent);
    }
    cmd.spawn()
        .map(|_| ())
        .map_err(|e| format!("无法启动应用槽位 ({}): {e}", slot_exe.display()))
}

fn run_uninstall(install_root: &Path, quiet: bool) -> ExitCode {
    #[cfg(windows)]
    {
        if !quiet {
            let ans = show_message_box(
                std::ptr::null_mut(),
                "卸载 UltimateDESIGN",
                &format!(
                    "确定要彻底卸载 UltimateDESIGN 吗？\n\n将删除程序与空间算力运行时目录：\n{}\n\n（个人工程数据与模型设置保留在 %APPDATA%\\UltimateDESIGN 中，不受影响）",
                    install_root.display()
                ),
                0x24, // MB_YESNO | MB_ICONQUESTION
            );
            if ans != 6 {
                // IDYES == 6
                return ExitCode::SUCCESS;
            }
        }
        kill_processes_in_dir(install_root);
        remove_shortcuts();
        remove_uninstall_entry();

        if let Ok(entries) = fs::read_dir(install_root) {
            for entry in entries.flatten() {
                let p = entry.path();
                let name = entry.file_name();
                if name.to_string_lossy().eq_ignore_ascii_case("UltimateDESIGN.exe") {
                    continue;
                }
                if p.is_dir() {
                    let _ = remove_dir_all_with_retry(&p);
                } else {
                    let _ = fs::remove_file(&p);
                }
            }
        }

        // Schedule clean removal of the root launcher & directory after this process exits
        let dir_str = install_root.to_string_lossy().to_string();
        let _ = Command::new("cmd.exe")
            .args([
                "/C",
                &format!("ping 127.0.0.1 -n 2 >NUL & rmdir /S /Q \"{dir_str}\""),
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();

        if !quiet {
            show_message_box(
                std::ptr::null_mut(),
                "UltimateDESIGN 已卸载",
                "UltimateDESIGN 已从您的计算机中清理完成。",
                0x40,
            );
        }
    }
    let _ = (install_root, quiet);
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();

    // Mode 1: Pure-Rust streaming `.tar.zst` extractor CLI for Electron `casUpdater.cjs`
    if args.first().map(String::as_str) == Some("--extract-tar-zst") {
        if args.len() < 3 {
            eprintln!("Usage: ud-launcher --extract-tar-zst <archive.tar.zst> <destDir>");
            return ExitCode::from(2);
        }
        let archive = PathBuf::from(&args[1]);
        let dest = PathBuf::from(&args[2]);
        return match extract_tar_zst_to_dir(&archive, &dest) {
            Ok(stats) => {
                println!(
                    "{{\"ok\":true,\"files\":{},\"dirs\":{},\"bytes\":{}}}",
                    stats.files, stats.dirs, stats.bytes
                );
                ExitCode::SUCCESS
            }
            Err(e) => {
                eprintln!("extract-tar-zst failed: {e}");
                ExitCode::from(1)
            }
        };
    }

    let Ok(launcher_exe) = env::current_exe() else {
        show_error("UltimateDESIGN 启动失败", "无法定位当前引导器路径。");
        return ExitCode::from(1);
    };
    let install_root = launcher_exe
        .parent()
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."));

    cleanup_stale_launcher_backup(&install_root);

    // Mode 2: Uninstall
    if args.iter().any(|a| a == "--uninstall") {
        let quiet = args.iter().any(|a| a == "--quiet" || a == "/S");
        return run_uninstall(&install_root, quiet);
    }

    // Mode 3: Atomic A/B slot switch (`--apply-slot-switch --wait-pid <pid>`)
    if args.iter().any(|a| a == "--apply-slot-switch") {
        #[cfg(windows)]
        let _guard = NamedMutex::acquire("Local\\UltimateDESIGN_SlotSwitch");

        let wait_pid = args
            .windows(2)
            .find(|w| w[0] == "--wait-pid")
            .and_then(|w| w[1].parse::<u32>().ok())
            .unwrap_or(0);
        #[cfg(windows)]
        if wait_pid > 0 {
            let _ = wait_for_pid_exit(wait_pid, 15_000);
        }
        let _ = wait_pid;

        if let Ok(switched) = apply_pending_switch(&install_root) {
            self_upgrade_launcher_if_needed(&install_root, &switched.active_slot);
            #[cfg(windows)]
            if !switched.active_version.is_empty() {
                update_uninstall_display_version(&switched.active_version);
            }
        }
    }

    // Mode 4: Standard A/B boot with automatic 2-strike rollback
    let mut forward_args: Vec<String> = Vec::new();
    let mut idx = 0usize;
    while idx < args.len() {
        match args[idx].as_str() {
            "--apply-slot-switch" => idx += 1,
            "--wait-pid" => idx += 2,
            other => {
                forward_args.push(other.to_string());
                idx += 1;
            }
        }
    }

    match prepare_slot_for_boot(&install_root) {
        Ok((state, slot_exe, _rolled_back)) => {
            if let Err(err) = spawn_slot(
                &install_root,
                &launcher_exe,
                &slot_exe,
                &state.active_version,
                &forward_args,
            ) {
                show_error("UltimateDESIGN 启动失败", &err);
                return ExitCode::from(1);
            }
            ExitCode::SUCCESS
        }
        Err(err) => {
            show_error(
                "UltimateDESIGN 启动失败",
                &format!(
                    "未检测到可用的应用版本槽位：\n{err}\n\n请重新运行 UltimateDESIGN-Installer.exe 进行修复安装。"
                ),
            );
            ExitCode::from(1)
        }
    }
}

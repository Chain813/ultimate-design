//! A/B atomic dual-slot state machine (`current.json` & `pending-switch.json`) with 2-strike auto-rollback.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crate::fs_retry::write_atomic_with_retry;
use crate::json::{escape_json_string, parse_json};

pub const CURRENT_STATE_FILE: &str = "current.json";
pub const PENDING_SWITCH_FILE: &str = "pending-switch.json";
pub const MAX_UNCONFIRMED_BOOT_ATTEMPTS: u64 = 2;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CurrentState {
    pub schema_version: u64,
    pub active_slot: String,
    pub active_version: String,
    pub previous_slot: String,
    pub previous_version: String,
    pub runtime_id: String,
    pub confirmed: bool,
    pub boot_attempts: u64,
    pub last_rollback_from: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PendingSwitch {
    pub target_slot: String,
    pub target_version: String,
    pub runtime_id: String,
    pub requested_at: String,
}

pub fn sanitize_slot_name(raw: &str) -> Result<String, String> {
    let s = raw.trim();
    if s.is_empty()
        || s.contains('/')
        || s.contains('\\')
        || s.contains("..")
        || !s.starts_with("app-")
        || !s
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'))
    {
        return Err(format!("invalid slot directory name: {raw:?}"));
    }
    Ok(s.to_string())
}

impl CurrentState {
    pub fn to_json(&self) -> String {
        format!(
            "{{\n  \"schemaVersion\": {},\n  \"activeSlot\": {},\n  \"activeVersion\": {},\n  \"previousSlot\": {},\n  \"previousVersion\": {},\n  \"runtimeId\": {},\n  \"confirmed\": {},\n  \"bootAttempts\": {},\n  \"lastRollbackFrom\": {},\n  \"updatedAt\": {}\n}}\n",
            self.schema_version,
            escape_json_string(&self.active_slot),
            escape_json_string(&self.active_version),
            escape_json_string(&self.previous_slot),
            escape_json_string(&self.previous_version),
            escape_json_string(&self.runtime_id),
            if self.confirmed { "true" } else { "false" },
            self.boot_attempts,
            escape_json_string(&self.last_rollback_from),
            escape_json_string(&self.updated_at),
        )
    }

    pub fn from_json(raw: &str) -> Result<Self, String> {
        let v = parse_json(raw)?;
        let active_slot = sanitize_slot_name(
            v.get_str("activeSlot")
                .ok_or_else(|| "missing activeSlot in current.json".to_string())?,
        )?;
        let prev_raw = v.get_str("previousSlot").unwrap_or("");
        let previous_slot = if prev_raw.is_empty() {
            String::new()
        } else {
            sanitize_slot_name(prev_raw)?
        };
        Ok(Self {
            schema_version: v.get_u64("schemaVersion").unwrap_or(1),
            active_slot,
            active_version: v.get_str("activeVersion").unwrap_or("").to_string(),
            previous_slot,
            previous_version: v.get_str("previousVersion").unwrap_or("").to_string(),
            runtime_id: v.get_str("runtimeId").unwrap_or("").to_string(),
            confirmed: v.get_bool("confirmed").unwrap_or(false),
            boot_attempts: v.get_u64("bootAttempts").unwrap_or(0),
            last_rollback_from: v.get_str("lastRollbackFrom").unwrap_or("").to_string(),
            updated_at: v.get_str("updatedAt").unwrap_or("").to_string(),
        })
    }
}

impl PendingSwitch {
    pub fn from_json(raw: &str) -> Result<Self, String> {
        let v = parse_json(raw)?;
        let target_slot = sanitize_slot_name(
            v.get_str("targetSlot")
                .ok_or_else(|| "missing targetSlot in pending-switch.json".to_string())?,
        )?;
        Ok(Self {
            target_slot,
            target_version: v.get_str("targetVersion").unwrap_or("").to_string(),
            runtime_id: v.get_str("runtimeId").unwrap_or("").to_string(),
            requested_at: v.get_str("requestedAt").unwrap_or("").to_string(),
        })
    }
}

pub fn read_current_state(install_root: &Path) -> io::Result<CurrentState> {
    let raw = fs::read_to_string(install_root.join(CURRENT_STATE_FILE))?;
    CurrentState::from_json(&raw).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))
}

pub fn write_current_state(install_root: &Path, state: &CurrentState) -> io::Result<()> {
    write_atomic_with_retry(&install_root.join(CURRENT_STATE_FILE), state.to_json().as_bytes())
}

pub fn slot_executable_path(install_root: &Path, slot_name: &str) -> PathBuf {
    install_root.join(slot_name).join("UltimateDESIGN.exe")
}

/// Apply `pending-switch.json` atomically onto `current.json` if target slot is valid on disk.
pub fn apply_pending_switch(install_root: &Path) -> io::Result<CurrentState> {
    let pending_path = install_root.join(PENDING_SWITCH_FILE);
    let raw = fs::read_to_string(&pending_path)?;
    let pending = PendingSwitch::from_json(&raw)
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;

    let target_exe = slot_executable_path(install_root, &pending.target_slot);
    if !target_exe.is_file() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!("target slot executable missing: {}", target_exe.display()),
        ));
    }

    let prev = read_current_state(install_root).ok();
    let next = CurrentState {
        schema_version: 1,
        active_slot: pending.target_slot.clone(),
        active_version: pending.target_version.clone(),
        previous_slot: prev
            .as_ref()
            .filter(|p| p.active_slot != pending.target_slot)
            .map(|p| p.active_slot.clone())
            .unwrap_or_default(),
        previous_version: prev
            .as_ref()
            .filter(|p| p.active_slot != pending.target_slot)
            .map(|p| p.active_version.clone())
            .unwrap_or_default(),
        runtime_id: if !pending.runtime_id.is_empty() {
            pending.runtime_id.clone()
        } else {
            prev.as_ref().map(|p| p.runtime_id.clone()).unwrap_or_default()
        },
        confirmed: false,
        boot_attempts: 0,
        last_rollback_from: String::new(),
        updated_at: pending.requested_at.clone(),
    };
    write_current_state(install_root, &next)?;
    let _ = fs::remove_file(&pending_path);
    Ok(next)
}

/// Prepare slot state before launching Electron.
/// Automatically rolls back to `previous_slot` if `!confirmed` and `boot_attempts >= 2`
/// or if the active slot executable disappeared from disk.
pub fn prepare_slot_for_boot(install_root: &Path) -> io::Result<(CurrentState, PathBuf, bool)> {
    let mut state = read_current_state(install_root)?;
    let active_exe = slot_executable_path(install_root, &state.active_slot);
    let prev_valid = !state.previous_slot.is_empty()
        && slot_executable_path(install_root, &state.previous_slot).is_file();

    let must_rollback =
        (!active_exe.is_file() && prev_valid)
            || (!state.confirmed
                && state.boot_attempts >= MAX_UNCONFIRMED_BOOT_ATTEMPTS
                && prev_valid);

    if must_rollback {
        let failed_slot = state.active_slot.clone();
        state.active_slot = state.previous_slot.clone();
        state.active_version = state.previous_version.clone();
        state.previous_slot.clear();
        state.previous_version.clear();
        state.confirmed = true;
        state.boot_attempts = 0;
        state.last_rollback_from = failed_slot;
        write_current_state(install_root, &state)?;
        let exe = slot_executable_path(install_root, &state.active_slot);
        return Ok((state, exe, true));
    }

    if !active_exe.is_file() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!("active slot executable missing: {}", active_exe.display()),
        ));
    }

    if !state.confirmed {
        state.boot_attempts += 1;
        write_current_state(install_root, &state)?;
    }

    Ok((state, active_exe, false))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk_slot(root: &Path, name: &str) {
        let d = root.join(name);
        fs::create_dir_all(&d).unwrap();
        fs::write(d.join("UltimateDESIGN.exe"), b"MZ").unwrap();
    }

    #[test]
    fn slot_switch_and_two_strike_rollback() {
        let root = std::env::temp_dir().join(format!("ud_slots_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        mk_slot(&root, "app-7.4.0");
        mk_slot(&root, "app-7.5.0");

        let init = CurrentState {
            schema_version: 1,
            active_slot: "app-7.4.0".into(),
            active_version: "7.4.0".into(),
            previous_slot: String::new(),
            previous_version: String::new(),
            runtime_id: "py313-desktop-win64-111111111111".into(),
            confirmed: true,
            boot_attempts: 0,
            last_rollback_from: String::new(),
            updated_at: "2026-12-29T00:00:00Z".into(),
        };
        write_current_state(&root, &init).unwrap();

        // Pending switch to 7.5.0
        fs::write(
            root.join(PENDING_SWITCH_FILE),
            r#"{"targetSlot":"app-7.5.0","targetVersion":"7.5.0","runtimeId":"py313-desktop-win64-222222222222","requestedAt":"2026-12-29T01:00:00Z"}"#,
        )
        .unwrap();
        let switched = apply_pending_switch(&root).unwrap();
        assert_eq!(switched.active_slot, "app-7.5.0");
        assert_eq!(switched.previous_slot, "app-7.4.0");
        assert!(!switched.confirmed);
        assert_eq!(switched.boot_attempts, 0);
        assert!(!root.join(PENDING_SWITCH_FILE).exists());

        // Boot attempt 1 & 2 without confirmation
        let (s1, _, rb1) = prepare_slot_for_boot(&root).unwrap();
        assert!(!rb1);
        assert_eq!(s1.boot_attempts, 1);

        let (s2, _, rb2) = prepare_slot_for_boot(&root).unwrap();
        assert!(!rb2);
        assert_eq!(s2.boot_attempts, 2);

        // Attempt 3 triggers automatic rollback to app-7.4.0!
        let (s3, exe3, rb3) = prepare_slot_for_boot(&root).unwrap();
        assert!(rb3);
        assert_eq!(s3.active_slot, "app-7.4.0");
        assert_eq!(s3.last_rollback_from, "app-7.5.0");
        assert!(s3.confirmed);
        assert!(exe3.ends_with(Path::new("app-7.4.0").join("UltimateDESIGN.exe")));

        let _ = fs::remove_dir_all(&root);
    }
}

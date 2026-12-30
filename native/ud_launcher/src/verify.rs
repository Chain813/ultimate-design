//! Ed25519 detached manifest signature verification, HTTPS trusted-host allowlist,
//! and strict path-segment sanitization for `ud-installer` / `ud-launcher`.

use ed25519_dalek::{Signature, VerifyingKey};

use crate::json::parse_json;
use crate::sha256::{is_valid_sha256_hex, sha256_bytes};

pub const DEFAULT_KEY_ID: &str = "ud-2026-v1";

pub const OFFICIAL_PUBLIC_KEY_V1: [u8; 32] = [
    0x4f, 0xd8, 0x7d, 0xef, 0xba, 0x3a, 0x98, 0x89, 0xa0, 0x97, 0x9b, 0x88, 0xed, 0xbb, 0xad, 0x36,
    0xb3, 0xc8, 0xcc, 0x17, 0x37, 0xc3, 0x48, 0x10, 0xf2, 0x8a, 0xbe, 0x79, 0xac, 0x78, 0x11, 0x56,
];

pub const TRUSTED_UPDATE_HOSTS: &[&str] = &[
    "geodatachain.oss-cn-beijing.aliyuncs.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "raw.githubusercontent.com",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SegmentKind {
    Version,
    RuntimeId,
    ArchiveName,
    LayerId,
}

/// Strictly allow HTTPS URLs targeting official trusted update hosts with no credentials or control chars.
pub fn is_trusted_update_url(raw: &str) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.bytes().any(|b| b < 0x20 || b == 0x7f || b.is_ascii_whitespace()) {
        return false;
    }
    let rest = match trimmed.strip_prefix("https://") {
        Some(r) => r,
        None => return false,
    };
    let authority_end = rest
        .find(|c| c == '/' || c == '?' || c == '#')
        .unwrap_or(rest.len());
    let authority = &rest[..authority_end];
    if authority.is_empty() || authority.contains('@') {
        return false;
    }
    let host = if let Some((h, port)) = authority.split_once(':') {
        if port != "443" {
            return false;
        }
        h
    } else {
        authority
    };
    if host.is_empty() {
        return false;
    }
    let lower = host.to_ascii_lowercase();
    TRUSTED_UPDATE_HOSTS.iter().any(|&allowed| allowed == lower)
}

/// Append `.sig` to the URL path while preserving any query string or fragment.
pub fn build_signature_url(url: &str) -> String {
    let cut = url.find(|c| c == '?' || c == '#').unwrap_or(url.len());
    format!("{}.sig{}", &url[..cut], &url[cut..])
}

/// Validate a single path segment (version / runtimeId / archiveName / layerId) against traversal.
pub fn validate_strict_segment(raw: &str, kind: SegmentKind) -> Result<(), String> {
    if raw.is_empty()
        || raw != raw.trim()
        || raw.contains('/')
        || raw.contains('\\')
        || raw.contains("..")
        || raw.contains(':')
        || raw.contains('\0')
        || raw.bytes().any(|b| b < 0x20 || b == 0x7f)
    {
        return Err(format!("invalid or unsafe {kind:?} segment: {raw:?}"));
    }

    match kind {
        SegmentKind::Version => {
            if raw.len() > 64 {
                return Err(format!("version segment too long: {raw:?}"));
            }
            let (core, suffix) = match raw.split_once('-') {
                Some((c, s)) => (c, Some(s)),
                None => (raw, None),
            };
            let parts: Vec<&str> = core.split('.').collect();
            if parts.len() != 3
                || parts
                    .iter()
                    .any(|p| p.is_empty() || !p.bytes().all(|b| b.is_ascii_digit()))
            {
                return Err(format!("invalid semver version: {raw:?}"));
            }
            if let Some(suf) = suffix {
                if suf.is_empty()
                    || !suf
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
                {
                    return Err(format!("invalid version prerelease suffix: {raw:?}"));
                }
            }
            Ok(())
        }
        SegmentKind::RuntimeId => {
            if raw.len() < 3
                || raw.len() > 80
                || raw.starts_with('.')
                || !raw
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
            {
                return Err(format!("invalid runtimeId: {raw:?}"));
            }
            Ok(())
        }
        SegmentKind::ArchiveName => {
            if raw.len() < 3
                || raw.len() > 160
                || raw.starts_with('.')
                || !raw
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
            {
                return Err(format!("invalid archiveName: {raw:?}"));
            }
            Ok(())
        }
        SegmentKind::LayerId => {
            if raw.is_empty()
                || raw.len() > 64
                || raw.starts_with('.')
                || !raw
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
            {
                return Err(format!("invalid layer id: {raw:?}"));
            }
            Ok(())
        }
    }
}

fn decode_base64_strict(input: &str) -> Result<Vec<u8>, String> {
    let cleaned = input.trim().as_bytes();
    if cleaned.is_empty() || cleaned.len() % 4 != 0 {
        return Err("invalid base64 length".to_string());
    }
    let mut out = Vec::with_capacity((cleaned.len() / 4) * 3);
    let mut i = 0usize;
    while i < cleaned.len() {
        let mut vals = [0u8; 4];
        let mut pad = 0usize;
        for j in 0..4 {
            let b = cleaned[i + j];
            if b == b'=' {
                if j < 2 || i + 4 != cleaned.len() {
                    return Err("misplaced base64 padding".to_string());
                }
                pad += 1;
                vals[j] = 0;
            } else {
                if pad > 0 {
                    return Err("non-padding byte after base64 padding".to_string());
                }
                vals[j] = match b {
                    b'A'..=b'Z' => b - b'A',
                    b'a'..=b'z' => b - b'a' + 26,
                    b'0'..=b'9' => b - b'0' + 52,
                    b'+' => 62,
                    b'/' => 63,
                    _ => return Err(format!("invalid base64 byte 0x{b:02x}")),
                };
            }
        }
        out.push((vals[0] << 2) | (vals[1] >> 4));
        if pad < 2 {
            out.push((vals[1] << 4) | (vals[2] >> 2));
        }
        if pad == 0 {
            out.push((vals[2] << 6) | vals[3]);
        }
        i += 4;
    }
    Ok(out)
}

/// Verify a detached `.sig` JSON against exact raw manifest bytes using the embedded official Ed25519 key.
pub fn verify_manifest_signature(raw_manifest: &[u8], sig_json: &str) -> Result<String, String> {
    verify_manifest_signature_with_key(raw_manifest, sig_json, DEFAULT_KEY_ID, &OFFICIAL_PUBLIC_KEY_V1)
}

/// Verify a detached `.sig` JSON against exact raw manifest bytes with an explicit keyId + 32-byte Ed25519 public key.
pub fn verify_manifest_signature_with_key(
    raw_manifest: &[u8],
    sig_json: &str,
    expected_key_id: &str,
    public_key_bytes: &[u8; 32],
) -> Result<String, String> {
    let sig_obj = parse_json(sig_json).map_err(|e| format!("invalid .sig JSON: {e}"))?;

    let alg = sig_obj.get_str("alg").unwrap_or("");
    if alg != "Ed25519" {
        return Err(format!("unsupported signature algorithm: {alg:?}"));
    }

    let key_id = sig_obj.get_str("keyId").unwrap_or("").trim();
    if key_id != expected_key_id {
        return Err(format!("untrusted signature keyId: {key_id:?}"));
    }

    let expected_sha = sig_obj
        .get_str("sha256")
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if !is_valid_sha256_hex(&expected_sha) {
        return Err("missing or invalid sha256 in .sig".to_string());
    }
    let actual_sha = sha256_bytes(raw_manifest);
    if actual_sha != expected_sha {
        return Err(format!(
            "manifest sha256 mismatch (expected {}, got {})",
            &expected_sha[..12],
            &actual_sha[..12]
        ));
    }

    let sig_b64 = sig_obj
        .get_str("sig")
        .ok_or_else(|| "missing sig field in .sig".to_string())?;
    let sig_bytes = decode_base64_strict(sig_b64)?;
    let sig_arr: [u8; 64] = sig_bytes
        .try_into()
        .map_err(|_| "Ed25519 signature must be exactly 64 bytes".to_string())?;

    let verifying_key = VerifyingKey::from_bytes(public_key_bytes)
        .map_err(|e| format!("invalid Ed25519 verifying key: {e}"))?;
    let signature = Signature::from_bytes(&sig_arr);
    verifying_key
        .verify_strict(raw_manifest, &signature)
        .map_err(|e| format!("Ed25519 signature verification failed: {e}"))?;

    Ok(key_id.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    fn encode_base64(bytes: &[u8]) -> String {
        const TABLE: &[u8; 64] =
            b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let mut out = String::new();
        let mut i = 0;
        while i < bytes.len() {
            let b0 = bytes[i];
            let b1 = if i + 1 < bytes.len() { bytes[i + 1] } else { 0 };
            let b2 = if i + 2 < bytes.len() { bytes[i + 2] } else { 0 };
            out.push(TABLE[(b0 >> 2) as usize] as char);
            out.push(TABLE[(((b0 & 0x03) << 4) | (b1 >> 4)) as usize] as char);
            if i + 1 < bytes.len() {
                out.push(TABLE[(((b1 & 0x0f) << 2) | (b2 >> 6)) as usize] as char);
            } else {
                out.push('=');
            }
            if i + 2 < bytes.len() {
                out.push(TABLE[(b2 & 0x3f) as usize] as char);
            } else {
                out.push('=');
            }
            i += 3;
        }
        out
    }

    #[test]
    fn embedded_public_key_is_valid_ed25519_point() {
        let vk = VerifyingKey::from_bytes(&OFFICIAL_PUBLIC_KEY_V1).expect("valid ud-2026-v1 pubkey");
        assert_eq!(vk.to_bytes(), OFFICIAL_PUBLIC_KEY_V1);
    }

    #[test]
    fn ed25519_verify_roundtrip_and_tamper_rejection() {
        let seed = [0x42u8; 32];
        let sk = SigningKey::from_bytes(&seed);
        let pk = sk.verifying_key().to_bytes();
        let raw = br#"{"version":"7.5.0","layers":[]}"#;
        let sig = sk.sign(raw);
        let sha = sha256_bytes(raw);
        let sig_json = format!(
            r#"{{"alg":"Ed25519","keyId":"test-v1","sha256":"{}","sig":"{}"}}"#,
            sha,
            encode_base64(&sig.to_bytes())
        );

        assert_eq!(
            verify_manifest_signature_with_key(raw, &sig_json, "test-v1", &pk).unwrap(),
            "test-v1"
        );

        // Tampered manifest bytes MUST fail
        let tampered = br#"{"version":"7.5.1","layers":[]}"#;
        assert!(verify_manifest_signature_with_key(tampered, &sig_json, "test-v1", &pk).is_err());

        // Wrong keyId MUST fail
        assert!(verify_manifest_signature_with_key(raw, &sig_json, "ud-2026-v1", &pk).is_err());

        // Wrong public key MUST fail
        assert!(verify_manifest_signature_with_key(raw, &sig_json, "test-v1", &OFFICIAL_PUBLIC_KEY_V1).is_err());
    }

    #[test]
    fn trusted_update_url_enforces_https_and_host_allowlist() {
        assert!(is_trusted_update_url(
            "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-stable.json"
        ));
        assert!(is_trusted_update_url(
            "https://github.com/Chain813/ultimate-design/releases/latest/download/channel-stable.json"
        ));
        assert!(is_trusted_update_url(
            "https://objects.githubusercontent.com/github-production-release-asset/123"
        ));
        assert!(!is_trusted_update_url(
            "http://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-stable.json"
        ));
        assert!(!is_trusted_update_url("https://evil.example.com/channel-stable.json"));
        assert!(!is_trusted_update_url(
            "https://user:pass@github.com/Chain813/ultimate-design/releases/latest/download/channel-stable.json"
        ));
        assert!(!is_trusted_update_url("file:///C:/Windows/System32/calc.exe"));
        assert_eq!(
            build_signature_url("https://github.com/a/b/channel-stable.json?t=1"),
            "https://github.com/a/b/channel-stable.json.sig?t=1"
        );
    }

    #[test]
    fn strict_segments_block_traversal() {
        assert!(validate_strict_segment("7.5.0", SegmentKind::Version).is_ok());
        assert!(validate_strict_segment("7.5.0-hot.1", SegmentKind::Version).is_ok());
        assert!(validate_strict_segment("7.5.0/../../pwn", SegmentKind::Version).is_err());
        assert!(validate_strict_segment("py313-desktop-win64-1234567890ab", SegmentKind::RuntimeId).is_ok());
        assert!(validate_strict_segment("../evil", SegmentKind::RuntimeId).is_err());
        assert!(validate_strict_segment("ud-layer-app-0123456789abcdef.tar.zst", SegmentKind::ArchiveName).is_ok());
        assert!(validate_strict_segment(".hidden.tar.zst", SegmentKind::ArchiveName).is_err());
        assert!(validate_strict_segment("..\\evil.tar.zst", SegmentKind::ArchiveName).is_err());
    }
}

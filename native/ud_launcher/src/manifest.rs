//! Channel manifest (`channel-stable.json`) parser & download planning helpers.

use std::path::{Path, PathBuf};

use crate::json::parse_json;
use crate::sha256::is_valid_sha256_hex;
use crate::verify::{is_trusted_update_url, validate_strict_segment, SegmentKind};

pub const DEFAULT_CHANNEL_URL: &str =
    "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/channel-stable.json";
pub const FALLBACK_CHANNEL_URL: &str =
    "https://github.com/Chain813/ultimate-design/releases/latest/download/channel-stable.json";

#[derive(Debug, Clone)]
pub struct ArchiveArtifact {
    pub id: String,
    pub archive_name: String,
    pub urls: Vec<String>,
    pub sha256: String,
    pub bytes: u64,
    pub unpacked_bytes: u64,
}

#[derive(Debug, Clone)]
pub struct ChannelManifest {
    pub version: String,
    pub release_tag: String,
    pub published_at: String,
    pub notes: String,
    pub runtime_id: String,
    pub runtime: ArchiveArtifact,
    pub layers: Vec<ArchiveArtifact>,
}

fn collect_urls(primary: &str, mirrors: Option<&[crate::json::JsonValue]>) -> Vec<String> {
    let mut out = Vec::new();
    let mut push = |raw: &str| {
        let s = raw.trim();
        if is_trusted_update_url(s) && !out.iter().any(|u| u == s) {
            out.push(s.to_string());
        }
    };
    push(primary);
    if let Some(arr) = mirrors {
        for item in arr {
            if let Some(s) = item.as_str() {
                push(s);
            }
        }
    }
    out
}

impl ChannelManifest {
    pub fn from_json(raw: &str) -> Result<Self, String> {
        let v = parse_json(raw)?;
        let version = v
            .get_str("version")
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "missing version in channel-stable.json".to_string())?
            .to_string();
        validate_strict_segment(&version, SegmentKind::Version)?;
        let release_tag = v
            .get_str("releaseTag")
            .unwrap_or("")
            .trim()
            .to_string();
        let published_at = v.get_str("publishedAt").unwrap_or("").to_string();
        let notes = v.get_str("notes").unwrap_or("").to_string();

        let rt_obj = v
            .get("runtime")
            .ok_or_else(|| "missing runtime object in channel-stable.json".to_string())?;
        let runtime_id = rt_obj
            .get_str("runtimeId")
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "missing runtime.runtimeId".to_string())?
            .to_string();
        validate_strict_segment(&runtime_id, SegmentKind::RuntimeId)?;
        let rt_sha = rt_obj
            .get_str("sha256")
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        if !is_valid_sha256_hex(&rt_sha) {
            return Err("invalid runtime.sha256".to_string());
        }
        let rt_bytes = rt_obj
            .get_u64("bytes")
            .filter(|&b| b > 0)
            .ok_or_else(|| "invalid runtime.bytes".to_string())?;
        let rt_urls = collect_urls(
            rt_obj.get_str("url").unwrap_or(""),
            rt_obj.get("mirrors").and_then(|m| m.as_array()),
        );
        if rt_urls.is_empty() {
            return Err("missing trusted HTTPS runtime download URL".to_string());
        }
        let rt_archive_name = rt_obj
            .get_str("archiveName")
            .unwrap_or("runtime.tar.zst")
            .trim()
            .to_string();
        validate_strict_segment(&rt_archive_name, SegmentKind::ArchiveName)?;
        let runtime = ArchiveArtifact {
            id: "runtime".to_string(),
            archive_name: rt_archive_name,
            urls: rt_urls,
            sha256: rt_sha,
            bytes: rt_bytes,
            unpacked_bytes: rt_obj.get_u64("unpackedBytes").unwrap_or(rt_bytes * 3),
        };

        let layers_arr = v
            .get("layers")
            .and_then(|l| l.as_array())
            .ok_or_else(|| "missing layers array in channel-stable.json".to_string())?;
        if layers_arr.is_empty() {
            return Err("layers array is empty".to_string());
        }
        let mut layers = Vec::with_capacity(layers_arr.len());
        for item in layers_arr {
            let id = item
                .get_str("id")
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .ok_or_else(|| "layer missing id".to_string())?
                .to_string();
            validate_strict_segment(&id, SegmentKind::LayerId)?;
            let sha = item
                .get_str("sha256")
                .unwrap_or("")
                .trim()
                .to_ascii_lowercase();
            if !is_valid_sha256_hex(&sha) {
                return Err(format!("invalid sha256 on layer {id}"));
            }
            let bytes = item
                .get_u64("bytes")
                .filter(|&b| b > 0)
                .ok_or_else(|| format!("invalid bytes on layer {id}"))?;
            let urls = collect_urls(
                item.get_str("url").unwrap_or(""),
                item.get("mirrors").and_then(|m| m.as_array()),
            );
            if urls.is_empty() {
                return Err(format!("missing trusted HTTPS download url on layer {id}"));
            }
            let archive_name = item
                .get_str("archiveName")
                .unwrap_or("layer.tar.zst")
                .trim()
                .to_string();
            validate_strict_segment(&archive_name, SegmentKind::ArchiveName)?;
            layers.push(ArchiveArtifact {
                id,
                archive_name,
                urls,
                sha256: sha,
                bytes,
                unpacked_bytes: item.get_u64("unpackedBytes").unwrap_or(bytes * 3),
            });
        }

        Ok(Self {
            version,
            release_tag,
            published_at,
            notes,
            runtime_id,
            runtime,
            layers,
        })
    }

    pub fn total_download_bytes(&self) -> u64 {
        self.runtime.bytes + self.layers.iter().map(|l| l.bytes).sum::<u64>()
    }

    /// Required free bytes on target drive = total unpacked size + 512 MB safety buffer.
    pub fn required_free_bytes(&self) -> u64 {
        let unpacked = self.runtime.unpacked_bytes
            + self.layers.iter().map(|l| l.unpacked_bytes).sum::<u64>();
        unpacked.saturating_add(512 * 1024 * 1024)
    }
}

/// Check if an offline archive matching `archive_name` exists beside the installer executable.
pub fn find_local_offline_archive(exe_dir: &Path, archive_name: &str) -> Option<PathBuf> {
    let direct = exe_dir.join(archive_name);
    if direct.is_file() {
        return Some(direct);
    }
    let nested = exe_dir.join("offline-layers").join(archive_name);
    if nested.is_file() {
        return Some(nested);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_channel_manifest_and_computes_totals() {
        let sha = "a".repeat(64);
        let raw = format!(
            r#"{{
              "schemaVersion": 1,
              "version": "7.4.0",
              "releaseTag": "v7.4.0",
              "publishedAt": "2026-12-29T00:00:00Z",
              "notes": "ok",
              "runtime": {{
                "runtimeId": "py313-desktop-win64-1234567890ab",
                "archiveName": "rt.tar.zst",
                "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/rt.tar.zst",
                "mirrors": ["https://github.com/Chain813/ultimate-design/releases/download/runtime-x/rt.tar.zst"],
                "sha256": "{sha}",
                "bytes": 250000000,
                "unpackedBytes": 900000000
              }},
              "layers": [
                {{
                  "id": "electron",
                  "archiveName": "el.tar.zst",
                  "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/el.tar.zst",
                  "sha256": "{sha}",
                  "bytes": 88000000,
                  "unpackedBytes": 280000000
                }},
                {{
                  "id": "app",
                  "archiveName": "app.tar.zst",
                  "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/app.tar.zst",
                  "sha256": "{sha}",
                  "bytes": 6000000,
                  "unpackedBytes": 18000000
                }}
              ]
            }}"#
        );
        let m = ChannelManifest::from_json(&raw).unwrap();
        assert_eq!(m.version, "7.4.0");
        assert_eq!(m.layers.len(), 2);
        assert_eq!(m.total_download_bytes(), 344_000_000);
        assert!(m.required_free_bytes() > 1_198_000_000);
    }

    #[test]
    fn rejects_untrusted_http_urls_and_path_traversal_in_manifest() {
        let sha = "a".repeat(64);
        let http_manifest = format!(
            r#"{{
              "version": "7.4.0",
              "runtime": {{
                "runtimeId": "py313-desktop-win64-1234567890ab",
                "archiveName": "rt.tar.zst",
                "url": "http://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/rt.tar.zst",
                "sha256": "{sha}",
                "bytes": 100
              }},
              "layers": [{{
                "id": "app",
                "archiveName": "app.tar.zst",
                "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/app.tar.zst",
                "sha256": "{sha}",
                "bytes": 100
              }}]
            }}"#
        );
        assert!(ChannelManifest::from_json(&http_manifest).is_err());

        let traversal_manifest = format!(
            r#"{{
              "version": "7.4.0/../../pwn",
              "runtime": {{
                "runtimeId": "py313-desktop-win64-1234567890ab",
                "archiveName": "rt.tar.zst",
                "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/rt.tar.zst",
                "sha256": "{sha}",
                "bytes": 100
              }},
              "layers": [{{
                "id": "app",
                "archiveName": "app.tar.zst",
                "url": "https://geodatachain.oss-cn-beijing.aliyuncs.com/releases/cas/layers/app.tar.zst",
                "sha256": "{sha}",
                "bytes": 100
              }}]
            }}"#
        );
        assert!(ChannelManifest::from_json(&traversal_manifest).is_err());
    }
}

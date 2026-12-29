//! Streaming `.tar.zst` archive extractor using pure-Rust `ruzstd` + safe USTAR/PAX/GNU tar reader.
//!
//! Security & cross-locale guarantees:
//! - Rejects absolute paths, Windows drive prefixes, `..` traversal components, and NUL bytes.
//! - Rejects symlinks/hardlinks (no escape outside destination root).
//! - Uses native OS wide-char `PathBuf` APIs (Win32 UTF-16) so Chinese/Unicode directories work
//!   identically across all Windows 10 and Windows 11 locales without spawning external `tar.exe`.

use std::fs::{self, File};
use std::io::{self, BufReader, Read, Write};
use std::path::{Component, Path, PathBuf};

use ruzstd::decoding::StreamingDecoder;

const TAR_BLOCK: usize = 512;

#[derive(Debug, Default, Clone)]
pub struct ExtractStats {
    pub files: u64,
    pub dirs: u64,
    pub bytes: u64,
}

pub fn validate_relative_tar_path(raw: &str) -> io::Result<PathBuf> {
    if raw.contains('\0') {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "rejecting tar entry containing NUL byte",
        ));
    }
    let normalized = raw.replace('\\', "/");
    let trimmed = normalized.trim_start_matches("./");
    if trimmed.is_empty() || trimmed == "." {
        return Ok(PathBuf::new());
    }
    if trimmed.starts_with('/') {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            format!("rejecting absolute tar path: {raw}"),
        ));
    }
    let bytes = trimmed.as_bytes();
    if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            format!("rejecting drive-prefixed tar path: {raw}"),
        ));
    }
    let mut out = PathBuf::new();
    for seg in trimmed.split('/') {
        if seg.is_empty() || seg == "." {
            continue;
        }
        if seg == ".." {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!("rejecting path-traversal tar entry: {raw}"),
            ));
        }
        out.push(seg);
    }
    for comp in out.components() {
        match comp {
            Component::Normal(_) => {}
            _ => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    format!("rejecting unsafe tar component in: {raw}"),
                ))
            }
        }
    }
    Ok(out)
}

fn parse_octal_or_base256(field: &[u8]) -> io::Result<u64> {
    if field.is_empty() {
        return Ok(0);
    }
    // GNU base-256 extension (high bit set)
    if (field[0] & 0x80) != 0 {
        let mut val: u64 = 0;
        for &b in &field[1..] {
            val = (val << 8) | (b as u64);
        }
        return Ok(val);
    }
    let end = field
        .iter()
        .position(|&b| b == 0)
        .unwrap_or(field.len());
    let s = std::str::from_utf8(&field[..end])
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid UTF-8 tar header number"))?
        .trim();
    if s.is_empty() {
        return Ok(0);
    }
    u64::from_str_radix(s, 8).map_err(|_| {
        io::Error::new(
            io::ErrorKind::InvalidData,
            format!("invalid octal field in tar header: {s:?}"),
        )
    })
}

fn cstr_from_field(field: &[u8]) -> String {
    let end = field.iter().position(|&b| b == 0).unwrap_or(field.len());
    String::from_utf8_lossy(&field[..end]).to_string()
}

fn parse_pax_path(pax_bytes: &[u8]) -> Option<String> {
    let mut i = 0usize;
    while i < pax_bytes.len() {
        let sp = pax_bytes[i..].iter().position(|&b| b == b' ')?;
        let len_str = std::str::from_utf8(&pax_bytes[i..i + sp]).ok()?;
        let rec_len: usize = len_str.parse().ok()?;
        if rec_len == 0 || i + rec_len > pax_bytes.len() {
            break;
        }
        let body = &pax_bytes[i + sp + 1..i + rec_len];
        let body = body.strip_suffix(b"\n").unwrap_or(body);
        if let Some(val) = body.strip_prefix(b"path=") {
            return Some(String::from_utf8_lossy(val).to_string());
        }
        i += rec_len;
    }
    None
}

fn read_exact_or_eof<R: Read>(r: &mut R, buf: &mut [u8]) -> io::Result<bool> {
    let mut filled = 0usize;
    while filled < buf.len() {
        let n = r.read(&mut buf[filled..])?;
        if n == 0 {
            if filled == 0 {
                return Ok(false);
            }
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "truncated tar block",
            ));
        }
        filled += n;
    }
    Ok(true)
}

fn discard_exact<R: Read>(r: &mut R, mut count: u64, scratch: &mut [u8]) -> io::Result<()> {
    while count > 0 {
        let want = (count as usize).min(scratch.len());
        let n = r.read(&mut scratch[..want])?;
        if n == 0 {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "unexpected EOF while skipping tar padding",
            ));
        }
        count -= n as u64;
    }
    Ok(())
}

/// Extract a plain uncompressed TAR stream safely into `dest_dir`.
pub fn extract_tar_stream<R: Read>(reader: &mut R, dest_dir: &Path) -> io::Result<ExtractStats> {
    fs::create_dir_all(dest_dir)?;
    let mut stats = ExtractStats::default();
    let mut header = [0u8; TAR_BLOCK];
    let mut copy_buf = vec![0u8; 256 * 1024];
    let mut pending_pax_path: Option<String> = None;
    let mut pending_gnu_longname: Option<String> = None;

    loop {
        if !read_exact_or_eof(reader, &mut header)? {
            break;
        }
        if header.iter().all(|&b| b == 0) {
            // Standard TAR end-of-archive zero block
            continue;
        }

        let size = parse_octal_or_base256(&header[124..136])?;
        let typeflag = header[156];
        let pad = ((TAR_BLOCK as u64) - (size % (TAR_BLOCK as u64))) % (TAR_BLOCK as u64);

        // PAX extended header ('x') or global PAX ('g')
        if typeflag == b'x' || typeflag == b'g' {
            if size > 1024 * 1024 {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "oversized PAX header",
                ));
            }
            let mut pax = vec![0u8; size as usize];
            reader.read_exact(&mut pax)?;
            discard_exact(reader, pad, &mut copy_buf)?;
            if typeflag == b'x' {
                if let Some(p) = parse_pax_path(&pax) {
                    pending_pax_path = Some(p);
                }
            }
            continue;
        }

        // GNU long name ('L')
        if typeflag == b'L' {
            if size > 1024 * 1024 {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "oversized GNU longname",
                ));
            }
            let mut long_bytes = vec![0u8; size as usize];
            reader.read_exact(&mut long_bytes)?;
            discard_exact(reader, pad, &mut copy_buf)?;
            pending_gnu_longname = Some(cstr_from_field(&long_bytes));
            continue;
        }

        let raw_path = if let Some(p) = pending_pax_path.take() {
            pending_gnu_longname = None;
            p
        } else if let Some(p) = pending_gnu_longname.take() {
            p
        } else {
            let name = cstr_from_field(&header[0..100]);
            let prefix = cstr_from_field(&header[345..500]);
            if prefix.is_empty() {
                name
            } else {
                format!("{prefix}/{name}")
            }
        };

        let rel = validate_relative_tar_path(&raw_path)?;
        let out_path = dest_dir.join(&rel);

        match typeflag {
            b'5' => {
                // Directory
                if !rel.as_os_str().is_empty() {
                    fs::create_dir_all(&out_path)?;
                    stats.dirs += 1;
                }
                discard_exact(reader, size + pad, &mut copy_buf)?;
            }
            b'0' | 0 => {
                // Regular file
                if rel.as_os_str().is_empty() {
                    discard_exact(reader, size + pad, &mut copy_buf)?;
                    continue;
                }
                if let Some(parent) = out_path.parent() {
                    fs::create_dir_all(parent)?;
                }
                let mut out_file = File::create(&out_path)?;
                let mut remaining = size;
                while remaining > 0 {
                    let want = (remaining as usize).min(copy_buf.len());
                    let n = reader.read(&mut copy_buf[..want])?;
                    if n == 0 {
                        return Err(io::Error::new(
                            io::ErrorKind::UnexpectedEof,
                            format!("truncated file payload for {raw_path}"),
                        ));
                    }
                    out_file.write_all(&copy_buf[..n])?;
                    remaining -= n as u64;
                    stats.bytes += n as u64;
                }
                discard_exact(reader, pad, &mut copy_buf)?;
                stats.files += 1;
            }
            b'1' | b'2' => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    format!("rejecting tar link entry for safety: {raw_path}"),
                ));
            }
            _ => {
                // Skip non-file metadata entries (e.g. 'K' GNU longlink, FIFO)
                discard_exact(reader, size + pad, &mut copy_buf)?;
            }
        }
    }
    Ok(stats)
}

/// Extract a Zstandard-compressed `.tar.zst` archive directly to `dest_dir` in streaming mode.
pub fn extract_tar_zst_to_dir(archive_path: &Path, dest_dir: &Path) -> io::Result<ExtractStats> {
    let fh = File::open(archive_path)?;
    let buf_reader = BufReader::with_capacity(256 * 1024, fh);
    let mut decoder = StreamingDecoder::new(buf_reader).map_err(|e| {
        io::Error::new(
            io::ErrorKind::InvalidData,
            format!("failed to initialize zstd decoder: {e}"),
        )
    })?;
    extract_tar_stream(&mut decoder, dest_dir)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_tar_entry(name: &str, typeflag: u8, payload: &[u8]) -> Vec<u8> {
        let mut hdr = [0u8; 512];
        let name_bytes = name.as_bytes();
        hdr[..name_bytes.len()].copy_from_slice(name_bytes);
        hdr[100..107].copy_from_slice(b"0000644");
        hdr[108..115].copy_from_slice(b"0000000");
        hdr[116..123].copy_from_slice(b"0000000");
        let sz = format!("{:011o}", payload.len());
        hdr[124..135].copy_from_slice(sz.as_bytes());
        hdr[136..147].copy_from_slice(b"00000000000");
        for b in &mut hdr[148..156] {
            *b = b' ';
        }
        hdr[156] = typeflag;
        hdr[257..263].copy_from_slice(b"ustar\0");
        hdr[263..265].copy_from_slice(b"00");
        let csum: u32 = hdr.iter().map(|&b| b as u32).sum();
        let cs = format!("{:06o}\0 ", csum);
        hdr[148..156].copy_from_slice(cs.as_bytes());

        let mut out = hdr.to_vec();
        out.extend_from_slice(payload);
        let pad = (512 - (payload.len() % 512)) % 512;
        out.extend(std::iter::repeat_n(0u8, pad));
        out
    }

    #[test]
    fn rejects_traversal_absolute_and_symlinks() {
        assert!(validate_relative_tar_path("../evil.exe").is_err());
        assert!(validate_relative_tar_path("a/../../evil.exe").is_err());
        assert!(validate_relative_tar_path("/etc/passwd").is_err());
        assert!(validate_relative_tar_path("C:/Windows/System32/x.dll").is_err());
        assert!(validate_relative_tar_path("a\0b").is_err());
        assert_eq!(
            validate_relative_tar_path("./resources/app.asar").unwrap(),
            PathBuf::from("resources").join("app.asar")
        );

        let mut tar = make_tar_entry("badlink", b'2', b"");
        tar.extend_from_slice(&[0u8; 1024]);
        let tmp = std::env::temp_dir().join(format!("ud_tar_link_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        assert!(extract_tar_stream(&mut &tar[..], &tmp).is_err());
        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn extracts_pax_unicode_and_long_paths() {
        let long_name = format!("deep/{}/中文文件.txt", "segment_".repeat(16));
        let pax_body = format!("path={long_name}\n");
        let mut rec_len = pax_body.len() + 2;
        loop {
            let candidate = format!("{rec_len} {pax_body}");
            if candidate.len() == rec_len {
                break;
            }
            rec_len = candidate.len();
        }
        let pax_rec = format!("{rec_len} {pax_body}");
        let mut tar = make_tar_entry("PaxHeaders.0/x", b'x', pax_rec.as_bytes());
        tar.extend_from_slice(&make_tar_entry("fallback.txt", b'0', b"hello-zstd-pax"));
        tar.extend_from_slice(&[0u8; 1024]);

        let tmp = std::env::temp_dir()
            .join(format!("ud_tar_pax_{}", std::process::id()))
            .join("中文安装目录");
        let _ = fs::remove_dir_all(tmp.parent().unwrap());
        let stats = extract_tar_stream(&mut &tar[..], &tmp).unwrap();
        assert_eq!(stats.files, 1);
        let content = fs::read_to_string(tmp.join(&long_name)).unwrap();
        assert_eq!(content, "hello-zstd-pax");
        let _ = fs::remove_dir_all(tmp.parent().unwrap());
    }
}

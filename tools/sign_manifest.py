#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Detached Ed25519 manifest signing & verification tool for UltimateDESIGN.

Produces `<manifest>.sig` JSON files over exact raw manifest UTF-8 bytes:
  {
    "alg": "Ed25519",
    "keyId": "ud-2026-v1",
    "sha256": "<lowercase 64-hex sha256 of exact raw manifest bytes>",
    "sig": "<base64 of 64-byte Ed25519 signature over exact raw manifest bytes>"
  }

Uses Python `cryptography` when installed, and transparently falls back to
Node.js built-in `node:crypto` (zero extra pip dependencies required).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

DEFAULT_KEY_ID = "ud-2026-v1"
DEFAULT_KEY_ENV = "UD_UPDATE_SIGNING_KEY"

TRUSTED_PUBLIC_KEYS: dict[str, str] = {
    "ud-2026-v1": (
        "-----BEGIN PUBLIC KEY-----\n"
        "MCowBQYDK2VwAyEAT9h977o6mImgl5uI7butNrPIzBc3w0gQ8oq+eax4EVY=\n"
        "-----END PUBLIC KEY-----\n"
    ),
}

SHA256_HEX_RE = re.compile(r"^[a-f0-9]{64}$")


def _normalize_pem(raw: str) -> str:
    cleaned = str(raw or "").strip()
    if "\\n" in cleaned and "\n" not in cleaned:
        cleaned = cleaned.replace("\\n", "\n")
    if cleaned and not cleaned.endswith("\n"):
        cleaned += "\n"
    return cleaned


def load_private_key_pem(
    *,
    private_key_pem: str | None = None,
    key_file: Path | str | None = None,
    key_env: str = DEFAULT_KEY_ENV,
) -> str:
    if private_key_pem:
        pem = _normalize_pem(private_key_pem)
        if pem:
            return pem
    if key_file:
        pem = _normalize_pem(Path(key_file).read_text(encoding="utf-8"))
        if pem:
            return pem
    env_val = os.environ.get(key_env, "").strip()
    if env_val:
        pem = _normalize_pem(env_val)
        if pem:
            return pem
    raise RuntimeError(
        f"Missing Ed25519 private signing key (checked --key-file and env {key_env})"
    )


def _sign_ed25519_cryptography(raw_bytes: bytes, private_key_pem: str) -> bytes | None:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
    except ImportError:
        return None
    key = load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Signing key is not an Ed25519 private key")
    sig = key.sign(raw_bytes)
    if len(sig) != 64:
        raise ValueError(f"Unexpected Ed25519 signature length: {len(sig)}")
    return sig


def _verify_ed25519_cryptography(raw_bytes: bytes, sig_bytes: bytes, public_key_pem: str) -> bool | None:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
    except ImportError:
        return None
    key = load_pem_public_key(public_key_pem.encode("utf-8"))
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Verifying key is not an Ed25519 public key")
    try:
        key.verify(sig_bytes, raw_bytes)
        return True
    except InvalidSignature:
        return False


def _sign_ed25519_node(raw_bytes: bytes, private_key_pem: str) -> bytes:
    script = (
        "const crypto=require('crypto');"
        "const chunks=[];"
        "process.stdin.on('data',c=>chunks.push(c));"
        "process.stdin.on('end',()=>{"
        "const data=Buffer.concat(chunks);"
        "const key=crypto.createPrivateKey(process.env.UD_TMP_SIGN_KEY||'');"
        "const sig=crypto.sign(null,data,key);"
        "process.stdout.write(sig.toString('base64'));"
        "});"
    )
    env = {**os.environ, "UD_TMP_SIGN_KEY": private_key_pem}
    proc = subprocess.run(
        ["node", "-e", script],
        input=raw_bytes,
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Node Ed25519 signing failed (exit {proc.returncode}): {err}")
    sig = base64.b64decode(proc.stdout.decode("ascii").strip(), validate=True)
    if len(sig) != 64:
        raise RuntimeError(f"Unexpected Node Ed25519 signature length: {len(sig)}")
    return sig


def _verify_ed25519_node(raw_bytes: bytes, sig_bytes: bytes, public_key_pem: str) -> bool:
    script = (
        "const crypto=require('crypto');"
        "const chunks=[];"
        "process.stdin.on('data',c=>chunks.push(c));"
        "process.stdin.on('end',()=>{"
        "const data=Buffer.concat(chunks);"
        "const key=crypto.createPublicKey(process.env.UD_TMP_VERIFY_KEY||'');"
        "const sig=Buffer.from(process.env.UD_TMP_VERIFY_SIG||'','base64');"
        "const ok=crypto.verify(null,data,key,sig);"
        "process.exit(ok?0:2);"
        "});"
    )
    env = {
        **os.environ,
        "UD_TMP_VERIFY_KEY": public_key_pem,
        "UD_TMP_VERIFY_SIG": base64.b64encode(sig_bytes).decode("ascii"),
    }
    proc = subprocess.run(
        ["node", "-e", script],
        input=raw_bytes,
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode == 0:
        return True
    if proc.returncode == 2:
        return False
    err = proc.stderr.decode("utf-8", errors="replace").strip()
    raise RuntimeError(f"Node Ed25519 verification error (exit {proc.returncode}): {err}")


def verify_manifest_bytes(
    raw_bytes: bytes,
    sig_json_text: str,
    *,
    public_keys: dict[str, str] | None = None,
) -> dict[str, Any]:
    keys = public_keys if public_keys is not None else TRUSTED_PUBLIC_KEYS
    try:
        sig_obj = json.loads(sig_json_text)
    except Exception as exc:
        raise ValueError(f"Invalid .sig JSON: {exc}") from exc

    if not isinstance(sig_obj, dict):
        raise ValueError("Signature JSON must be an object")
    if sig_obj.get("alg") != "Ed25519":
        raise ValueError(f"Unsupported signature algorithm: {sig_obj.get('alg')!r}")

    key_id = str(sig_obj.get("keyId") or "").strip()
    if not key_id or key_id not in keys:
        raise ValueError(f"Untrusted signature keyId: {key_id!r}")

    expected_sha = str(sig_obj.get("sha256") or "").strip().lower()
    if not SHA256_HEX_RE.fullmatch(expected_sha):
        raise ValueError("Invalid or missing sha256 in signature")
    actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
    if actual_sha != expected_sha:
        raise ValueError(
            f"Manifest SHA-256 mismatch (expected {expected_sha[:12]}, got {actual_sha[:12]})"
        )

    sig_b64 = str(sig_obj.get("sig") or "").strip()
    try:
        sig_bytes = base64.b64decode(sig_b64, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid base64 signature: {exc}") from exc
    if len(sig_bytes) != 64:
        raise ValueError(f"Ed25519 signature must be 64 bytes, got {len(sig_bytes)}")

    pub_pem = _normalize_pem(keys[key_id])
    verified = _verify_ed25519_cryptography(raw_bytes, sig_bytes, pub_pem)
    if verified is None:
        verified = _verify_ed25519_node(raw_bytes, sig_bytes, pub_pem)
    if verified is not True:
        raise ValueError(f"Ed25519 signature verification failed for keyId={key_id!r}")

    return {"ok": True, "keyId": key_id, "sha256": actual_sha}


def sign_manifest_bytes(
    raw_bytes: bytes,
    *,
    private_key_pem: str,
    key_id: str = DEFAULT_KEY_ID,
    public_keys: dict[str, str] | None = None,
) -> dict[str, str]:
    norm_pem = _normalize_pem(private_key_pem)
    sig_bytes = _sign_ed25519_cryptography(raw_bytes, norm_pem)
    if sig_bytes is None:
        sig_bytes = _sign_ed25519_node(raw_bytes, norm_pem)

    payload = {
        "alg": "Ed25519",
        "keyId": key_id,
        "sha256": hashlib.sha256(raw_bytes).hexdigest().lower(),
        "sig": base64.b64encode(sig_bytes).decode("ascii"),
    }

    verify_keys = public_keys if public_keys is not None else TRUSTED_PUBLIC_KEYS
    if key_id in verify_keys:
        verify_manifest_bytes(
            raw_bytes,
            json.dumps(payload, ensure_ascii=False),
            public_keys=verify_keys,
        )
    else:
        raise ValueError(
            f"Refusing to emit unverified signature: keyId={key_id!r} not in public_keys"
        )
    return payload


def sign_manifest_file(
    manifest_path: Path | str,
    *,
    sig_path: Path | str | None = None,
    private_key_pem: str | None = None,
    key_file: Path | str | None = None,
    key_env: str = DEFAULT_KEY_ENV,
    key_id: str = DEFAULT_KEY_ID,
    public_keys: dict[str, str] | None = None,
) -> Path:
    src = Path(manifest_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Manifest file not found: {src}")
    raw_bytes = src.read_bytes()
    pem = load_private_key_pem(
        private_key_pem=private_key_pem,
        key_file=key_file,
        key_env=key_env,
    )
    sig_obj = sign_manifest_bytes(
        raw_bytes,
        private_key_pem=pem,
        key_id=key_id,
        public_keys=public_keys,
    )
    dst = Path(sig_path).resolve() if sig_path else src.with_name(f"{src.name}.sig")
    dst.parent.mkdir(parents=True, exist_ok=True)
    sig_text = json.dumps(sig_obj, ensure_ascii=False, indent=2) + "\n"
    dst.write_text(sig_text, encoding="utf-8")
    # Final disk round-trip self-verification
    verify_manifest_file(src, sig_path=dst, public_keys=public_keys)
    return dst


def verify_manifest_file(
    manifest_path: Path | str,
    *,
    sig_path: Path | str | None = None,
    public_keys: dict[str, str] | None = None,
) -> dict[str, Any]:
    src = Path(manifest_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Manifest file not found: {src}")
    sig_file = Path(sig_path).resolve() if sig_path else src.with_name(f"{src.name}.sig")
    if not sig_file.is_file():
        raise FileNotFoundError(f"Signature file not found: {sig_file}")
    return verify_manifest_bytes(
        src.read_bytes(),
        sig_file.read_text(encoding="utf-8"),
        public_keys=public_keys,
    )


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(
        description="Sign or verify UltimateDESIGN update manifests with detached Ed25519 .sig files"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sign = sub.add_parser("sign", help="Sign a manifest file and write <file>.sig")
    p_sign.add_argument("file", help="Path to manifest file (e.g. hot-update-manifest.json)")
    p_sign.add_argument("--key-file", default="", help="Path to Ed25519 private key PEM file")
    p_sign.add_argument(
        "--key-env",
        default=DEFAULT_KEY_ENV,
        help=f"Environment variable holding Ed25519 private key PEM (default: {DEFAULT_KEY_ENV})",
    )
    p_sign.add_argument("--key-id", default=DEFAULT_KEY_ID, help=f"Key ID (default: {DEFAULT_KEY_ID})")
    p_sign.add_argument("--out", default="", help="Optional output .sig path (default: <file>.sig)")

    p_verify = sub.add_parser("verify", help="Verify a manifest file against its detached .sig")
    p_verify.add_argument("file", help="Path to manifest file")
    p_verify.add_argument("--sig", default="", help="Optional .sig path (default: <file>.sig)")

    args = parser.parse_args()
    if args.cmd == "sign":
        out = sign_manifest_file(
            args.file,
            sig_path=args.out or None,
            key_file=args.key_file or None,
            key_env=args.key_env,
            key_id=args.key_id,
        )
        print(f"[SIGN] Signed & verified {args.file} -> {out} (keyId={args.key_id})")
        return 0

    res = verify_manifest_file(args.file, sig_path=args.sig or None)
    print(f"[VERIFY] OK {args.file} (keyId={res['keyId']}, sha256={res['sha256'][:12]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

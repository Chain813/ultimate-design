"""Tests for detached Ed25519 manifest signing & cross-stack public key consistency."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import subprocess
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) in sys.path:
    sys.path.remove(str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT))

import pytest

from tools.sign_manifest import (
    DEFAULT_KEY_ID,
    TRUSTED_PUBLIC_KEYS,
    sign_manifest_bytes,
    sign_manifest_file,
    verify_manifest_bytes,
    verify_manifest_file,
)


def _generate_ephemeral_ed25519_keypair() -> tuple[str, str]:
    script = (
        "const c=require('crypto');"
        "const {publicKey,privateKey}=c.generateKeyPairSync('ed25519');"
        "console.log(JSON.stringify({"
        "priv:privateKey.export({type:'pkcs8',format:'pem'}),"
        "pub:publicKey.export({type:'spki',format:'pem'})"
        "}));"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)
    return data["priv"], data["pub"]


def test_embedded_ud_2026_v1_public_key_matches_electron_and_rust() -> None:
    py_pem = TRUSTED_PUBLIC_KEYS[DEFAULT_KEY_ID].strip()
    assert DEFAULT_KEY_ID == "ud-2026-v1"
    assert "MCowBQYDK2VwAyEAT9h977o6mImgl5uI7butNrPIzBc3w0gQ8oq+eax4EVY=" in py_pem

    # Verify Electron updateVerify.cjs embeds identical SPKI PEM
    electron_src = (_REPO_ROOT / "desktop" / "electron" / "updateVerify.cjs").read_text(encoding="utf-8")
    assert "MCowBQYDK2VwAyEAT9h977o6mImgl5uI7butNrPIzBc3w0gQ8oq+eax4EVY=" in electron_src

    # Verify Rust native/ud_launcher/src/verify.rs embeds identical 32-byte raw public key
    rust_src = (_REPO_ROOT / "native" / "ud_launcher" / "src" / "verify.rs").read_text(encoding="utf-8")
    hex_bytes = re.findall(r"0x([0-9a-fA-F]{2})", rust_src)
    # Derive expected 32-byte raw key from SPKI DER tail
    b64_body = "".join(line.strip() for line in py_pem.splitlines() if not line.startswith("-----"))
    spki_der = base64.b64decode(b64_body)
    expected_raw32 = spki_der[-32:]
    assert len(expected_raw32) == 32
    expected_hex = expected_raw32.hex()
    assert expected_hex == "4fd87defba3a9889a0979b88edbbad36b3c8cc1737c34810f28abe79ac781156"
    assert expected_hex in "".join(h.lower() for h in hex_bytes)


def test_sign_and_verify_manifest_roundtrip_and_tamper_rejection(tmp_path: Path) -> None:
    priv_pem, pub_pem = _generate_ephemeral_ed25519_keypair()
    pub_keys = {"test-v1": pub_pem}

    manifest_path = tmp_path / "hot-update-manifest.json"
    manifest_bytes = b'{"version":"7.4.0-hot.10","sha256":"' + (b"a" * 64) + b'"}\n'
    manifest_path.write_bytes(manifest_bytes)

    sig_path = sign_manifest_file(
        manifest_path,
        private_key_pem=priv_pem,
        key_id="test-v1",
        public_keys=pub_keys,
    )
    assert sig_path.name == "hot-update-manifest.json.sig"
    assert sig_path.is_file()

    verified = verify_manifest_file(manifest_path, sig_path=sig_path, public_keys=pub_keys)
    assert verified["ok"] is True
    assert verified["keyId"] == "test-v1"

    # Tampering a single byte MUST fail closed
    manifest_path.write_bytes(manifest_bytes + b" ")
    with pytest.raises(ValueError, match="SHA-256|verification failed"):
        verify_manifest_file(manifest_path, sig_path=sig_path, public_keys=pub_keys)


def test_sign_manifest_rejects_untrusted_key_id_and_forged_signature() -> None:
    priv_pem, pub_pem = _generate_ephemeral_ed25519_keypair()
    raw = b'{"version":"7.5.0"}\n'

    with pytest.raises(ValueError, match="not in public_keys"):
        sign_manifest_bytes(raw, private_key_pem=priv_pem, key_id="unregistered", public_keys={"test-v1": pub_pem})

    sig_obj = sign_manifest_bytes(raw, private_key_pem=priv_pem, key_id="test-v1", public_keys={"test-v1": pub_pem})
    forged = dict(sig_obj)
    forged["sig"] = base64.b64encode(b"\x00" * 64).decode("ascii")
    with pytest.raises(ValueError, match="verification failed"):
        verify_manifest_bytes(raw, json.dumps(forged), public_keys={"test-v1": pub_pem})

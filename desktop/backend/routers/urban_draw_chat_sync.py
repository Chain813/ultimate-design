"""Local-First Cloud Chat & Studio Sync Engine for UltimateDESIGN Desktop.

Prefix: `/api/urban-draw/chat-sync` (mounted behind `verify_session_token` in `desktop/backend/main.py`).

Security & Architecture Invariants:
- Local disk (`output/copilot/sessions.json` and `output/nano_banana/sessions.json`) is ALWAYS
  the immediate Source of Truth. Offline/5xx/readonly cloud states never delay or fail local operations.
- Strictly uses revocable PKCE device tokens (`ud_dev_`) with verified `chats` scope against
  official UrbanDraw origins (`draw.jiyan.ink` / `draw.239020.xyz`) with `follow_redirects=False`.
- NEVER transmits `ud_live_` API keys, Cloudflare/R2 credentials, inline base64 blobs, or local
  OS filesystem paths (`C:\\...`, `E:\\...`, `/Users/...`, `/home/...`) to the cloud.
- Generates bounded Pillow WebP previews (`<= 1280px` long edge, `<= 512 KB`) for studio turns,
  rejecting symlinks and directory junctions.
- Partitions pulled remote thread caches strictly by opaque `account_key` (`^u_[0-9a-f]{16}$`),
  enforces job-level `(epoch, account_key)` guards before every outbound HTTP call, and wipes
  all caches immediately upon device session disconnect, revocation, or account switch.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import queue
import re
import threading
from typing import Any

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response
from PIL import Image, ImageOps

from desktop.backend.routers import urban_draw
from src.config import paths as _paths_mod
from src.core.runtime_adapter import get_active_project_id

logger = logging.getLogger("ultimateDESIGN.backend.urban_draw_chat_sync")

router = APIRouter(prefix="/api/urban-draw/chat-sync", tags=["urban-draw-chat-sync"])

MAX_PREVIEW_EDGE = 1280
MAX_PREVIEW_BYTES = 512 * 1024
MAX_PROXY_ATTACHMENT_BYTES = 1024 * 1024
MAX_CLOUD_MESSAGES = 200
MAX_THREAD_JSON_BYTES = 490 * 1024
SYNC_QUEUE_MAXSIZE = 64
UPSTREAM_SYNC_TIMEOUT_SEC = 15.0
UPSTREAM_UPLOAD_TIMEOUT_SEC = 20.0

ALLOWED_PROXY_IMAGE_MIMES = frozenset({"image/webp", "image/png", "image/jpeg"})
VALID_CHANNELS = frozenset({"desktop_copilot", "desktop_studio"})

THREAD_ID_RE = re.compile(r"^th_[A-Za-z0-9_-]{8,48}$")
ATT_ID_RE = re.compile(r"^att_[0-9a-f]{24}$")
ACCOUNT_KEY_RE = re.compile(r"^u_[0-9a-f]{16}$")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
LOCAL_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")

_DATA_URI_RE = re.compile(
    r"data:(?:image|application|video)/[A-Za-z0-9.+-]+(?:;[A-Za-z0-9=._+-]+)*,[A-Za-z0-9+/=_%-]*",
    re.IGNORECASE,
)
_WINDOWS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\"'<>|\)\]\u3002\uff0c\uff1b\uff1a]*"
)
_UNC_PATH_RE = re.compile(r"\\\\[^\s\"'<>|\)\]\u3002\uff0c\uff1b\uff1a]*")
_UNIX_HOME_PATH_RE = re.compile(r"/(?:Users|home)/[^\s\"'<>|\)\]\u3002\uff0c\uff1b\uff1a]*")

_STATE_LOCK = threading.RLock()
_REMOTE_CACHE: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
_CLOUD_VERSIONS: dict[tuple[str, str], int] = {}
_UPLOADED_SHA_CACHE: dict[tuple[str, str, str], dict[str, Any]] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_project_id(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if PROJECT_ID_RE.fullmatch(text):
        return text
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_")
    return cleaned[:64]


def copilot_thread_id(project_id: str) -> str:
    """Deterministic `desktop_copilot` cloud thread ID for a project."""
    clean_pid = _safe_project_id(project_id) or "default"
    digest = hashlib.sha256(clean_pid.encode("utf-8")).hexdigest()[:18]
    return f"th_cop_{digest}"


def studio_thread_id(session_id: str) -> str:
    """Deterministic `desktop_studio` cloud thread ID for a local Nano Banana session."""
    clean_sid = str(session_id or "").strip()
    if THREAD_ID_RE.fullmatch(clean_sid):
        return clean_sid
    candidate = f"th_stu_{clean_sid}"
    if THREAD_ID_RE.fullmatch(candidate):
        return candidate
    digest = hashlib.sha256(clean_sid.encode("utf-8")).hexdigest()[:24]
    return f"th_stu_{digest}"


def local_session_id_from_thread_id(thread_id: str) -> str:
    """Map a cloud `desktop_studio` thread ID back to a local-compatible session ID."""
    clean = str(thread_id or "").strip()
    if clean.startswith("th_stu_"):
        inner = clean[len("th_stu_") :]
        if LOCAL_SESSION_ID_RE.fullmatch(inner):
            return inner
    if LOCAL_SESSION_ID_RE.fullmatch(clean):
        return clean
    return f"nb_{hashlib.sha256(clean.encode('utf-8')).hexdigest()[:10]}"


def _scrub_text(value: Any, *, max_len: int = 16000) -> str:
    if value is None:
        return ""
    text = str(value)
    text = _DATA_URI_RE.sub("", text)
    text = _UNC_PATH_RE.sub("[local-path]", text)
    text = _WINDOWS_PATH_RE.sub("[local-path]", text)
    text = _UNIX_HOME_PATH_RE.sub("[local-path]", text)
    text = text.replace("\x00", "")
    if len(text) > max_len:
        text = text[:max_len]
    return text


def _safe_file_name(raw: Any, fallback: str = "preview.webp") -> str:
    text = str(raw or "").strip().replace("\x00", "")
    if not text:
        return fallback
    parts = re.split(r"[\\/]+", text)
    name = parts[-1] if parts else ""
    name = re.sub(r"^[A-Za-z]:", "", name)
    name = name.replace("..", "").strip(" .")
    name = re.sub(r"[\r\n\t<>:\"|?*]", "_", name)
    name = _scrub_text(name, max_len=120).strip()
    if not name or name == "[local-path]":
        return fallback
    return name[:120]


def _sniff_image_magic(raw: bytes) -> str | None:
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if len(raw) >= 8 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(raw) >= 3 and raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def _is_link_or_junction(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
    except OSError:
        return True
    is_junc = getattr(p, "is_junction", None)
    if callable(is_junc):
        try:
            if is_junc():
                return True
        except OSError:
            return True
    return False


def _assert_safe_preview_path(path: Path) -> Path:
    if ".." in path.parts or "\x00" in str(path):
        raise ValueError("Unsafe preview source path")
    if _is_link_or_junction(path) or _is_link_or_junction(path.parent):
        raise ValueError("Refusing symlink or junction preview source")
    try:
        out_root = Path(_paths_mod.get_writable_output_dir()).resolve()
        abs_p = path.absolute()
        if abs_p != out_root and abs_p.is_relative_to(out_root):
            cur = out_root
            for part in abs_p.relative_to(out_root).parts:
                cur = cur / part
                if _is_link_or_junction(cur):
                    raise ValueError("Refusing symlink or junction inside output directory")
    except ValueError:
        raise
    except OSError:
        pass
    if not path.is_file():
        raise FileNotFoundError(f"Preview source file not found: {path.name}")
    return path


def encode_webp_preview(src_path: Path) -> tuple[bytes, int, int, str]:
    """Encode a verified non-symlink image into WebP preview (`<= 1280px` long edge, `<= 512 KB`).

    Returns `(webp_bytes, width, height, sha256_hex)`.
    """
    path = _assert_safe_preview_path(Path(src_path))

    with Image.open(path) as raw_im:
        im = ImageOps.exif_transpose(raw_im)
        has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        work = im.convert("RGBA" if has_alpha else "RGB")

    def _fit_edge(img: Image.Image, max_edge: int) -> Image.Image:
        w, h = img.size
        longest = max(w, h)
        if longest <= max_edge:
            return img
        scale = max_edge / float(longest)
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        return img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    def _encode(img: Image.Image, quality: int) -> bytes:
        buf = BytesIO()
        img.save(buf, format="WEBP", quality=quality, method=4)
        return buf.getvalue()

    img_1280 = _fit_edge(work, MAX_PREVIEW_EDGE)
    attempts: list[tuple[Image.Image, int]] = [
        (img_1280, 82),
        (img_1280, 68),
        (img_1280, 55),
    ]
    img_960 = _fit_edge(img_1280, 960)
    attempts.extend([(img_960, 68), (img_960, 55), (img_960, 45)])
    img_720 = _fit_edge(img_960, 720)
    attempts.extend([(img_720, 45), (img_720, 35)])
    img_512 = _fit_edge(img_720, 512)
    attempts.extend([(img_512, 35), (img_512, 25)])

    chosen_bytes = b""
    chosen_size = img_1280.size
    for candidate_img, quality in attempts:
        encoded = _encode(candidate_img, quality)
        chosen_bytes = encoded
        chosen_size = candidate_img.size
        if len(encoded) <= MAX_PREVIEW_BYTES:
            break

    if len(chosen_bytes) > MAX_PREVIEW_BYTES:
        img_384 = _fit_edge(img_512, 384)
        chosen_bytes = _encode(img_384, 20)
        chosen_size = img_384.size

    if len(chosen_bytes) > MAX_PREVIEW_BYTES:
        raise ValueError("Unable to compress preview image within 512 KB budget")

    sha256_hex = hashlib.sha256(chosen_bytes).hexdigest()
    return chosen_bytes, chosen_size[0], chosen_size[1], sha256_hex


def _sanitize_citations(raw_citations: Any) -> list[dict[str, Any]]:
    """Serialize citations strictly matching `chat-storage.ts` allowlist (`title, url, uri, snippet, source, index`)."""
    if not isinstance(raw_citations, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_citations[:20]:
        if not isinstance(item, dict):
            continue
        clean: dict[str, Any] = {}
        if item.get("source"):
            clean["source"] = _scrub_text(item.get("source"), max_len=200).strip()
        if item.get("title"):
            clean["title"] = _scrub_text(item.get("title"), max_len=300).strip()
        raw_snippet = item.get("snippet") if item.get("snippet") is not None else item.get("content")
        if raw_snippet:
            clean["snippet"] = _scrub_text(raw_snippet, max_len=1000).strip()
        raw_url = str(item.get("url") or "").strip()
        if raw_url.startswith(("https://", "http://")):
            clean["url"] = raw_url[:1000]
        raw_uri = str(item.get("uri") or "").strip()
        if raw_uri.startswith(("https://", "http://")):
            clean["uri"] = raw_uri[:1000]
        idx = item.get("index")
        if isinstance(idx, int) and not isinstance(idx, bool):
            clean["index"] = idx
        if clean:
            out.append(clean)
    return out


def _sanitize_attachments(raw_atts: Any) -> list[dict[str, Any]]:
    if not raw_atts:
        return []
    if isinstance(raw_atts, str):
        raw_list = [{"id": raw_atts, "kind": "generated_image"}]
    elif isinstance(raw_atts, dict):
        raw_list = [raw_atts]
    elif isinstance(raw_atts, list):
        raw_list = raw_atts
    else:
        return []

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_list[:16]:
        if isinstance(item, str):
            item = {"id": item, "kind": "generated_image"}
        if not isinstance(item, dict):
            continue
        att_id = str(item.get("id") or "").strip()
        if not ATT_ID_RE.fullmatch(att_id) or att_id in seen:
            continue
        seen.add(att_id)
        kind = str(item.get("kind") or "generated_image").strip()
        if kind not in (
            "upload_image",
            "generated_image",
            "white_model_base",
            "style_anchor",
            "video_poster",
            "document_pdf",
        ):
            kind = "generated_image"
        width = item.get("width")
        height = item.get("height")
        out.append(
            {
                "id": att_id,
                "kind": kind,
                "file_name": _safe_file_name(item.get("file_name"), fallback="preview.webp"),
                "width": int(width) if isinstance(width, int) and width >= 0 else 0,
                "height": int(height) if isinstance(height, int) and height >= 0 else 0,
            }
        )
    return out


def _bound_payload_json(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure serialized UTF-8 JSON stays safely within server 512 KB limit."""
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return payload
    if len(msgs) > MAX_CLOUD_MESSAGES:
        msgs = msgs[-MAX_CLOUD_MESSAGES:]
        payload["messages"] = msgs

    def _size() -> int:
        return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    while len(msgs) > 1 and _size() > MAX_THREAD_JSON_BYTES:
        msgs = msgs[1:]
        payload["messages"] = msgs
    return payload


_COPILOT_USAGE_KEYS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "thought_tokens",
    "output_tokens",
    "total_tokens",
)
_CHARGED_YUAN_RE = re.compile(r"^\d{1,8}(?:\.\d{1,6})?$")


def _sanitize_usage_counters(raw: Any) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    clean: dict[str, int] = {}
    for key in _COPILOT_USAGE_KEYS:
        val = raw.get(key)
        if type(val) is int and 0 <= val <= 2**53 - 1:
            clean[key] = val
    return clean or None


def sanitize_copilot_session_for_cloud(
    project_id: str,
    messages: list[dict[str, Any]],
    *,
    title: str = "",
    model: str = "",
    device_id: str = "",
) -> dict[str, Any]:
    """Build strict schema_version=1 `desktop_copilot` payload with zero OS paths."""
    clean_pid = _safe_project_id(project_id)
    clean_msgs: list[dict[str, Any]] = []
    first_user_text = ""
    inferred_model = _scrub_text(model, max_len=80).strip()

    for idx, msg in enumerate(messages or []):
        if not isinstance(msg, dict):
            continue
        raw_role = str(msg.get("role") or "").strip().lower()
        if raw_role in ("assistant", "model"):
            role = "model"
        elif raw_role == "user":
            role = "user"
        else:
            continue
        text = _scrub_text(msg.get("text") if "text" in msg else msg.get("content", ""), max_len=16000).strip()
        if not text:
            continue
        if role == "user" and not first_user_text:
            first_user_text = text
        if not inferred_model and isinstance(msg.get("model"), str) and msg["model"].strip():
            inferred_model = _scrub_text(msg["model"], max_len=80).strip()
        created_at = str(msg.get("created_at") or "").strip() or _utc_now_iso()
        raw_id = str(msg.get("id") or "").strip()
        if not raw_id:
            seed = f"{clean_pid}:{idx}:{role}:{created_at}:{text[:64]}"
            raw_id = f"m_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:16]}"
        clean_entry: dict[str, Any] = {
            "id": raw_id[:64],
            "role": role,
            "created_at": created_at,
            "text": text,
            "citations": _sanitize_citations(msg.get("citations")),
        }
        thought = _scrub_text(msg.get("thought") or "", max_len=16000).strip()
        if thought:
            clean_entry["thought"] = thought
        clean_usage = _sanitize_usage_counters(msg.get("usage"))
        if clean_usage:
            clean_entry["usage"] = clean_usage
        charged_val = _scrub_text(msg.get("charged_yuan") or "", max_len=24).strip()
        if charged_val and _CHARGED_YUAN_RE.fullmatch(charged_val):
            clean_entry["charged_yuan"] = charged_val
        clean_msgs.append(clean_entry)

    raw_title = title or first_user_text or (f"规划助手 · {clean_pid}" if clean_pid else "规划助手对话")
    clean_title = _scrub_text(raw_title, max_len=60).strip() or "规划助手对话"

    payload: dict[str, Any] = {
        "schema_version": 1,
        "channel": "desktop_copilot",
        "project_id": clean_pid,
        "title": clean_title[:60],
        "model": inferred_model,
        "system_prompt": "",
        "session_meta": {
            "project_name": clean_pid,
        },
        "messages": clean_msgs,
    }
    return _bound_payload_json(payload)


def sanitize_studio_session_for_cloud(
    session: dict[str, Any],
    attachment_map: dict[str, Any] | None = None,
    device_id: str = "",
    *,
    project_id: str = "",
    project_name: str = "",
) -> dict[str, Any]:
    """Build strict schema_version=1 `desktop_studio` payload with allowlisted fields only."""
    att_map = attachment_map if isinstance(attachment_map, dict) else {}
    clean_dev = _scrub_text(device_id, max_len=64).strip()

    turns = session.get("turns") if isinstance(session.get("turns"), list) else []
    inferred_pid = project_id or str(session.get("project_id") or "").strip()
    inferred_model = str(session.get("model") or "").strip()
    for t in reversed(turns):
        if not isinstance(t, dict):
            continue
        if not inferred_pid and t.get("project_id"):
            inferred_pid = str(t.get("project_id")).strip()
        if not inferred_model and t.get("model"):
            inferred_model = str(t.get("model")).strip()

    clean_pid = _safe_project_id(inferred_pid)
    clean_title = _scrub_text(session.get("title") or "桌面画室", max_len=60).strip() or "桌面画室"
    clean_proj_name = _scrub_text(project_name or clean_pid, max_len=80).strip()

    style_anchor_out: dict[str, str] | None = None
    raw_anchor = session.get("style_anchor")
    if isinstance(raw_anchor, dict):
        anchor_tid = _scrub_text(raw_anchor.get("turn_id") or "", max_len=64).strip()
        raw_att = att_map.get("__style_anchor__") or raw_anchor.get("attachment_id") or ""
        if isinstance(raw_att, dict):
            raw_att = raw_att.get("id") or ""
        anchor_att_id = str(raw_att).strip() if ATT_ID_RE.fullmatch(str(raw_att or "").strip()) else ""
        anchor_label = _scrub_text(raw_anchor.get("label") or "", max_len=120).strip()
        if anchor_tid or anchor_att_id or anchor_label:
            style_anchor_out = {
                "turn_id": anchor_tid,
                "attachment_id": anchor_att_id,
                "label": anchor_label,
            }

    messages_out: list[dict[str, Any]] = []
    for idx, turn in enumerate(turns):
        if not isinstance(turn, dict):
            continue
        raw_status = str(turn.get("status") or "").strip().lower()
        if raw_status == "pending":
            continue
        normalized_status = raw_status if raw_status in ("failed", "interrupted") else "succeeded"

        tid = _scrub_text(turn.get("id") or f"turn_{idx}", max_len=64).strip() or f"turn_{idx}"
        created_at = str(turn.get("created_at") or "").strip() or _utc_now_iso()
        kind = "video" if turn.get("kind") == "video" else "image"
        mode = _scrub_text(turn.get("mode") or turn.get("studio_mode") or "generate", max_len=40).strip()
        model_id = _scrub_text(turn.get("model") or inferred_model, max_len=80).strip()
        model_label = _scrub_text(turn.get("model_label") or "", max_len=80).strip()
        image_size = _scrub_text(turn.get("image_size") or turn.get("resolution") or "", max_len=24).strip()
        video_resolution = image_size if kind == "video" else ""
        aspect_ratio = _scrub_text(turn.get("aspect_ratio") or "", max_len=24).strip()
        charged_yuan = _scrub_text(turn.get("charged_yuan") or "", max_len=24).strip()

        raw_layers = turn.get("layer_paths")
        if isinstance(raw_layers, list) and raw_layers:
            layer_count = len(raw_layers)
        else:
            raw_lc = turn.get("layer_count")
            layer_count = int(raw_lc) if isinstance(raw_lc, int) and raw_lc >= 0 else 0

        has_svg = bool(turn.get("svg_path") or turn.get("has_svg"))
        has_local_video = kind == "video" or bool(turn.get("has_local_video"))
        turn_origin_device = _scrub_text(turn.get("origin_device_id") or clean_dev, max_len=64).strip()

        spec_parts = [p for p in (model_label or model_id, image_size, aspect_ratio) if p]
        spec_label = " · ".join(spec_parts)[:100]
        receipt_text = f"实扣 ¥{charged_yuan}" if charged_yuan else ""

        error_text = ""
        if normalized_status in ("failed", "interrupted") and turn.get("notes"):
            error_text = _scrub_text(turn.get("notes"), max_len=400).strip()

        clean_atts = _sanitize_attachments(att_map.get(tid))
        duration_val = turn.get("duration_sec")
        duration_sec = int(duration_val) if (kind == "video" and isinstance(duration_val, int) and duration_val >= 0) else 0

        messages_out.append(
            {
                "id": tid,
                "role": "studio_turn",
                "created_at": created_at,
                "text": _scrub_text(turn.get("prompt") or "", max_len=8000).strip(),
                "thought": "",
                "queries": [],
                "citations": _sanitize_citations(turn.get("citations")),
                "usage": None,
                "charged_yuan": charged_yuan,
                "charged_exact": bool(charged_yuan),
                "error": error_text,
                "attachments": clean_atts,
                "studio_meta": {
                    "studio_mode": mode,
                    "model": model_id,
                    "status": normalized_status,
                    "image_size": image_size,
                    "resolution": video_resolution,
                    "aspect_ratio": aspect_ratio,
                    "duration_sec": duration_sec,
                    "strict_gis_anchor": bool(turn.get("strict_gis_anchor", False)),
                    "layer_count": layer_count,
                    "has_svg": has_svg,
                    "has_local_video": has_local_video,
                    "origin_device_id": turn_origin_device,
                    "spec_label": spec_label,
                    "receipt_text": receipt_text,
                },
            }
        )

    session_meta: dict[str, Any] = {"project_name": clean_proj_name}
    if style_anchor_out is not None:
        session_meta["style_anchor"] = style_anchor_out

    payload: dict[str, Any] = {
        "schema_version": 1,
        "channel": "desktop_studio",
        "project_id": clean_pid,
        "title": clean_title[:60],
        "model": _scrub_text(inferred_model, max_len=80).strip(),
        "system_prompt": "",
        "session_meta": session_meta,
        "messages": messages_out,
    }
    return _bound_payload_json(payload)


def _message_status_rank(msg: dict[str, Any]) -> int:
    raw = msg.get("status")
    if raw is None and isinstance(msg.get("studio_meta"), dict):
        raw = msg["studio_meta"].get("status")
    status = str(raw or "").strip().lower()
    if status == "succeeded":
        return 3
    if status == "interrupted":
        return 2
    if status == "failed":
        return 1
    if status == "pending":
        return 0
    return 1 if msg.get("error") else 3


def _message_priority_key(msg: dict[str, Any]) -> tuple[int, str, int, int, int]:
    atts = msg.get("attachments") if isinstance(msg.get("attachments"), list) else []
    cits = msg.get("citations") if isinstance(msg.get("citations"), list) else []
    text = str(msg.get("text") if "text" in msg else msg.get("content", ""))
    return (
        _message_status_rank(msg),
        str(msg.get("created_at") or ""),
        len(atts),
        len(cits),
        len(text),
    )


def _union_attachments(primary: list[Any], secondary: list[Any]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for src in (primary, secondary):
        for item in src:
            if not isinstance(item, dict):
                continue
            aid = str(item.get("id") or "").strip()
            if aid and aid in seen:
                continue
            if aid:
                seen.add(aid)
            merged.append(dict(item))
    return merged


def merge_messages_by_id(
    local_msgs: list[dict[str, Any]],
    cloud_msgs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deterministic union of messages/turns keyed by immutable `id`."""
    by_id: dict[str, dict[str, Any]] = {}
    for source_list in (cloud_msgs or [], local_msgs or []):
        for item in source_list:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid:
                continue
            existing = by_id.get(mid)
            if existing is None:
                by_id[mid] = dict(item)
                continue
            if _message_priority_key(item) > _message_priority_key(existing):
                winner = dict(item)
                loser = existing
            else:
                winner = dict(existing)
                loser = item
            if _message_status_rank(winner) == _message_status_rank(loser):
                w_atts = winner.get("attachments") if isinstance(winner.get("attachments"), list) else []
                l_atts = loser.get("attachments") if isinstance(loser.get("attachments"), list) else []
                if l_atts:
                    winner["attachments"] = _union_attachments(w_atts, l_atts)
            by_id[mid] = winner

    merged = list(by_id.values())
    merged.sort(key=lambda m: (str(m.get("created_at") or ""), str(m.get("id") or "")))
    return merged


merge_cloud_and_local_messages = merge_messages_by_id


def cloud_messages_to_copilot_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert cloud `desktop_copilot` messages to local `copilot.py` history dicts."""
    out: list[dict[str, Any]] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        raw_role = str(msg.get("role") or "").strip().lower()
        if raw_role in ("model", "assistant"):
            role = "assistant"
        elif raw_role == "user":
            role = "user"
        else:
            continue
        content = str(msg.get("text") if "text" in msg else msg.get("content", "")).strip()
        if not content:
            continue
        entry: dict[str, Any] = {
            "id": str(msg.get("id") or "").strip(),
            "role": role,
            "content": content,
            "created_at": str(msg.get("created_at") or "").strip(),
            "cloud_synced": True,
        }
        raw_cits = msg.get("citations")
        if isinstance(raw_cits, list) and raw_cits:
            restored_cits: list[dict[str, Any]] = []
            for cit in raw_cits:
                if not isinstance(cit, dict):
                    continue
                c_out = dict(cit)
                snippet_or_content = cit.get("content") or cit.get("snippet")
                if snippet_or_content:
                    c_out["content"] = str(snippet_or_content)
                restored_cits.append(c_out)
            if restored_cits:
                entry["citations"] = restored_cits
        thought = str(msg.get("thought") or "").strip()
        if thought:
            entry["thought"] = thought[:16000]
        clean_usage = _sanitize_usage_counters(msg.get("usage"))
        if clean_usage:
            entry["usage"] = clean_usage
        charged_val = str(msg.get("charged_yuan") or "").strip()
        if charged_val and _CHARGED_YUAN_RE.fullmatch(charged_val):
            entry["charged_yuan"] = charged_val
        out.append(entry)
    return out


def remote_thread_to_studio_session(
    thread: dict[str, Any],
    *,
    current_device_id: str = "",
) -> dict[str, Any]:
    """Project a pulled cloud `desktop_studio` thread into a local-compatible studio session."""
    tid = str(thread.get("id") or "").strip()
    local_sid = local_session_id_from_thread_id(tid)
    project_id = str(thread.get("project_id") or "").strip()
    origin_device_id = str(thread.get("origin_device_id") or "").strip()
    session_meta = thread.get("session_meta") if isinstance(thread.get("session_meta"), dict) else {}

    expired_ids = {
        str(a.get("id") or "").strip()
        for a in (thread.get("attachments") or [])
        if isinstance(a, dict) and a.get("expired") is True and a.get("id")
    }

    style_anchor_out: dict[str, Any] | None = None
    raw_anchor = session_meta.get("style_anchor")
    if isinstance(raw_anchor, dict):
        att_id = str(raw_anchor.get("attachment_id") or "").strip()
        valid_anchor_att = ATT_ID_RE.fullmatch(att_id) is not None and att_id not in expired_ids
        anchor_url = f"/api/urban-draw/chat-sync/attachments/{att_id}" if valid_anchor_att else ""
        style_anchor_out = {
            "turn_id": str(raw_anchor.get("turn_id") or ""),
            "image_path": "",
            "image_url": anchor_url,
            "label": str(raw_anchor.get("label") or ""),
            "cloud_synced": True,
            "local_asset_available": False,
        }

    raw_msgs = thread.get("messages") if isinstance(thread.get("messages"), list) else []
    turns_out: list[dict[str, Any]] = []
    for msg in raw_msgs:
        if not isinstance(msg, dict):
            continue
        smeta = msg.get("studio_meta") if isinstance(msg.get("studio_meta"), dict) else {}
        atts = msg.get("attachments") if isinstance(msg.get("attachments"), list) else []
        primary_att_id = ""
        before_att_id = ""
        for att in atts:
            if not isinstance(att, dict):
                continue
            aid = str(att.get("id") or "").strip()
            if not ATT_ID_RE.fullmatch(aid) or aid in expired_ids:
                continue
            kind = str(att.get("kind") or "")
            if kind == "generated_image" and not primary_att_id:
                primary_att_id = aid
            elif kind == "white_model_base" and not before_att_id:
                before_att_id = aid
            elif not primary_att_id and kind in ("upload_image", "video_poster"):
                primary_att_id = aid

        is_video = bool(
            smeta.get("kind") == "video"
            or smeta.get("has_local_video")
            or str(smeta.get("resolution") or "").strip()
        )
        turn_kind = "video" if is_video else "image"
        spec_label = str(smeta.get("spec_label") or "").strip()
        spec_first = spec_label.split(" · ")[0].strip() if spec_label else ""
        model_id = str(smeta.get("model") or thread.get("model") or "").strip()
        model_label = str(smeta.get("model_label") or spec_first or model_id).strip()
        video_res = str(smeta.get("resolution") or smeta.get("image_size") or "").strip()

        turn_obj: dict[str, Any] = {
            "id": str(msg.get("id") or "").strip(),
            "kind": turn_kind,
            "mode": str(smeta.get("studio_mode") or "generate"),
            "project_id": project_id,
            "model": model_id,
            "model_label": model_label,
            "prompt": str(msg.get("text") or ""),
            "image_size": str(smeta.get("image_size") or video_res),
            "aspect_ratio": str(smeta.get("aspect_ratio") or ""),
            "strict_gis_anchor": bool(smeta.get("strict_gis_anchor", False)),
            "layer_count": int(smeta.get("layer_count") or 0),
            "has_svg": bool(smeta.get("has_svg", False)),
            "has_local_video": bool(smeta.get("has_local_video", is_video)),
            "origin_device_id": str(smeta.get("origin_device_id") or origin_device_id),
            "charged_yuan": str(msg.get("charged_yuan") or ""),
            "citations": msg.get("citations") if isinstance(msg.get("citations"), list) else [],
            "created_at": str(msg.get("created_at") or ""),
            "image_url": f"/api/urban-draw/chat-sync/attachments/{primary_att_id}" if primary_att_id else "",
            "image_path": "",
            "cloud_synced": True,
            "local_asset_available": False,
        }
        if is_video:
            turn_obj["resolution"] = video_res
            turn_obj["duration_sec"] = int(smeta.get("duration_sec") or 0)
        if before_att_id:
            turn_obj["source_before_url"] = f"/api/urban-draw/chat-sync/attachments/{before_att_id}"
        status_val = str(smeta.get("status") or "").strip().lower()
        if status_val in ("failed", "interrupted"):
            turn_obj["status"] = status_val
        if msg.get("error"):
            turn_obj["notes"] = str(msg["error"])
        turns_out.append(turn_obj)

    sess: dict[str, Any] = {
        "id": local_sid,
        "cloud_thread_id": tid,
        "title": str(thread.get("title") or "云端画布"),
        "project_id": project_id,
        "origin_device_id": origin_device_id,
        "created_at": str(thread.get("created_at") or thread.get("updated_at") or ""),
        "updated_at": str(thread.get("updated_at") or ""),
        "cloud_synced": True,
        "local_asset_available": False,
        "turns": turns_out,
    }
    if style_anchor_out is not None:
        sess["style_anchor"] = style_anchor_out
    return sess


def _extract_thread_detail(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize server `GET /api/chats/:id` payload, overlaying authoritative D1 `thread` fields."""
    if not isinstance(raw, dict):
        return {}
    nested_thread = raw.get("thread") if isinstance(raw.get("thread"), dict) else {}
    nested_payload = (
        raw.get("data")
        if isinstance(raw.get("data"), dict)
        else (raw.get("payload") if isinstance(raw.get("payload"), dict) else {})
    )

    merged: dict[str, Any] = {}
    # 1. Start with decompressed R2 payload (`data` / `payload`)
    merged.update(nested_payload)
    # 2. Overlay flat top-level fields for legacy/test responses
    for k, v in raw.items():
        if k not in ("thread", "payload", "data", "status", "attachments"):
            merged[k] = v
    # 3. Overlay authoritative D1 `thread` metadata (e.g., PATCH-renamed `title`, `version`, `updated_at`)
    for auth_key in (
        "id",
        "channel",
        "project_id",
        "origin_device_id",
        "title",
        "model",
        "version",
        "created_at",
        "updated_at",
        "expires_at",
    ):
        if auth_key in nested_thread and nested_thread[auth_key] is not None:
            merged[auth_key] = nested_thread[auth_key]
    # 4. Preserve top-level `attachments` metadata list (carrying `expired: bool`)
    if isinstance(raw.get("attachments"), list):
        merged["attachments"] = raw["attachments"]
    elif "attachments" not in merged:
        merged["attachments"] = []
    if not isinstance(merged.get("messages"), list):
        if isinstance(nested_payload.get("messages"), list):
            merged["messages"] = nested_payload["messages"]
        elif isinstance(nested_thread.get("messages"), list):
            merged["messages"] = nested_thread["messages"]
        else:
            merged["messages"] = []
    return merged


class ChatSyncCoordinator:
    """Bounded non-blocking sync engine with 409 merge, WebP preview uploads, and account isolation."""

    def __init__(self) -> None:
        self._queue: queue.Queue[int] = queue.Queue(maxsize=SYNC_QUEUE_MAXSIZE)
        self._jobs_lock = threading.Lock()
        self._seq_counter = 0
        self._pending_jobs: dict[int, dict[str, Any]] = {}
        self._latest_slot: dict[tuple[str, str], tuple[int, str]] = {}
        self._active_count = 0
        self._idle_event = threading.Event()
        self._idle_event.set()
        self._worker_thread: threading.Thread | None = None
        self._last_sync_at: str = ""

    def _ensure_worker_started(self) -> None:
        with self._jobs_lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            t = threading.Thread(
                target=self._worker_loop,
                name="ud_chat_sync_worker",
                daemon=True,
            )
            self._worker_thread = t
            t.start()

    def _worker_loop(self) -> None:
        while True:
            seq = self._queue.get()
            with self._jobs_lock:
                job = self._pending_jobs.pop(seq, None)
                if job is not None:
                    slot_key = (str(job.get("channel") or ""), str(job.get("thread_id") or ""))
                    cur_slot = self._latest_slot.get(slot_key)
                    if cur_slot is not None and cur_slot[0] == seq:
                        self._latest_slot.pop(slot_key, None)
                self._active_count += 1
                self._idle_event.clear()
            try:
                if job is not None:
                    self._execute_job(job)
            except Exception as exc:
                logger.warning("Background cloud chat sync task failed: %s", exc)
            finally:
                self._queue.task_done()
                with self._jobs_lock:
                    self._active_count -= 1
                    if self._active_count == 0 and self._queue.empty() and not self._pending_jobs:
                        self._idle_event.set()

    def _execute_job(self, job: dict[str, Any]) -> None:
        op = job.get("op")
        exp_epoch = job.get("expected_epoch")
        exp_ak = job.get("expected_account_key")
        if op == "push_copilot":
            self.sync_copilot_session_now(
                str(job.get("project_id") or ""),
                job.get("messages") or [],
                title=str(job.get("title") or ""),
                expected_epoch=exp_epoch,
                expected_account_key=exp_ak,
            )
        elif op == "delete_copilot":
            self.delete_thread(
                "desktop_copilot",
                copilot_thread_id(str(job.get("project_id") or "")),
                expected_epoch=exp_epoch,
                expected_account_key=exp_ak,
            )
        elif op == "push_studio":
            self.sync_studio_session_now(
                job.get("session") or {},
                project_id=str(job.get("project_id") or ""),
                expected_epoch=exp_epoch,
                expected_account_key=exp_ak,
            )
        elif op == "delete_studio":
            self.delete_thread(
                "desktop_studio",
                studio_thread_id(str(job.get("session_id") or "")),
                expected_epoch=exp_epoch,
                expected_account_key=exp_ak,
            )

    def _enqueue_job(self, op_kind: str, channel: str, thread_id: str, job: dict[str, Any]) -> bool:
        """Enqueue job preserving exact `delete -> push` ordering while coalescing consecutive same-op updates."""
        self._ensure_worker_started()
        slot_key = (channel, thread_id)
        enriched = {**job, "channel": channel, "thread_id": thread_id}

        with self._jobs_lock:
            existing = self._latest_slot.get(slot_key)
            if existing is not None:
                prev_seq, prev_op = existing
                if prev_seq in self._pending_jobs:
                    if prev_op == op_kind:
                        # Coalesce consecutive identical ops (e.g., push -> push) in place
                        self._pending_jobs[prev_seq] = enriched
                        self._idle_event.clear()
                        return True
                    if op_kind == "delete" and prev_op == "push":
                        # Delete supersedes any unsent pre-delete push
                        self._pending_jobs.pop(prev_seq, None)
                    # Note: if op_kind == "push" and prev_op == "delete", DO NOT coalesce;
                    # append a fresh sequence slot AFTER the delete so DELETE executes before PUT!

            self._seq_counter += 1
            seq = self._seq_counter
            self._pending_jobs[seq] = enriched
            self._latest_slot[slot_key] = (seq, op_kind)
            self._idle_event.clear()

        try:
            self._queue.put_nowait(seq)
            return True
        except queue.Full:
            with self._jobs_lock:
                self._pending_jobs.pop(seq, None)
                cur = self._latest_slot.get(slot_key)
                if cur is not None and cur[0] == seq:
                    self._latest_slot.pop(slot_key, None)
                if self._active_count == 0 and self._queue.empty() and not self._pending_jobs:
                    self._idle_event.set()
            logger.warning("Cloud chat sync queue full (maxsize=%d); skipped %s/%s", SYNC_QUEUE_MAXSIZE, channel, thread_id)
            return False

    def flush_sync_queue(self, timeout: float = 5.0) -> bool:
        """Wait for all queued background sync jobs to complete (primarily for tests)."""
        return self._idle_event.wait(timeout=timeout)

    def pending_count(self) -> int:
        with self._jobs_lock:
            return len(self._pending_jobs) + self._active_count

    def last_sync_at(self) -> str:
        with _STATE_LOCK:
            return self._last_sync_at

    def clear_pending_jobs(self) -> None:
        with self._jobs_lock:
            self._pending_jobs.clear()
            self._latest_slot.clear()
            while True:
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                except queue.Empty:
                    break
            if self._active_count == 0:
                self._idle_event.set()

    def _verify_auth_guard(
        self,
        *,
        write: bool,
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> dict[str, Any] | None:
        ctx = urban_draw.get_chat_sync_auth_context()
        if not ctx.get("enabled") or not ctx.get("authorized"):
            return None
        if write and ctx.get("readonly"):
            return None
        token = str(ctx.get("token") or "").strip()
        account_key = str(ctx.get("account_key") or "").strip()
        if not token.startswith("ud_dev_") or not ACCOUNT_KEY_RE.fullmatch(account_key):
            return None
        if expected_epoch is not None and int(ctx.get("epoch") or -1) != expected_epoch:
            return None
        if expected_account_key is not None and account_key != expected_account_key:
            return None
        return ctx

    def _check_auth(self, *, write: bool) -> dict[str, Any] | None:
        return self._verify_auth_guard(write=write)

    def upload_preview_attachment(
        self,
        thread_id: str,
        src_path: Path,
        *,
        kind: str = "generated_image",
        message_id: str = "",
        file_name: str = "",
        ctx: dict[str, Any] | None = None,
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> dict[str, Any] | None:
        """Encode WebP preview and upload via `POST /api/chats/{tid}/attachments` with per-thread sha256 dedup."""
        if not THREAD_ID_RE.fullmatch(thread_id):
            return None
        guard_epoch = expected_epoch if expected_epoch is not None else (int(ctx["epoch"]) if ctx else None)
        guard_ak = expected_account_key if expected_account_key is not None else (str(ctx["account_key"]) if ctx else None)
        auth = self._verify_auth_guard(write=True, expected_epoch=guard_epoch, expected_account_key=guard_ak)
        if not auth:
            return None

        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])
        try:
            webp_bytes, width, height, sha256_hex = encode_webp_preview(src_path)
        except Exception as exc:
            logger.debug("Skipping preview encoding for %s: %s", src_path.name, exc)
            return None

        safe_name = _safe_file_name(file_name or f"{src_path.stem}.webp", fallback="preview.webp")
        if not safe_name.lower().endswith(".webp"):
            safe_name = f"{Path(safe_name).stem or 'preview'}.webp"

        cache_key = (account_key, thread_id, sha256_hex)
        with _STATE_LOCK:
            cached = _UPLOADED_SHA_CACHE.get(cache_key)
            if cached is not None:
                return {
                    "id": cached["id"],
                    "kind": kind,
                    "file_name": safe_name,
                    "width": cached.get("width", width),
                    "height": cached.get("height", height),
                }

        # Re-verify auth guard immediately before outbound network call
        live_auth = self._verify_auth_guard(write=True, expected_epoch=start_epoch, expected_account_key=account_key)
        if not live_auth:
            return None

        import httpx

        try:
            resp = urban_draw.upstream_chat_request(
                "POST",
                f"/api/chats/{thread_id}/attachments",
                token=live_auth["token"],
                files={"file": (safe_name, webp_bytes, "image/webp")},
                data={
                    "kind": kind,
                    "message_id": str(message_id or "")[:64],
                    "file_name": safe_name,
                    "width": str(width),
                    "height": str(height),
                },
                timeout=UPSTREAM_UPLOAD_TIMEOUT_SEC,
            )
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Preview upload failed for %s: %s", thread_id, exc)
            return None

        if resp.status_code not in (200, 201):
            logger.warning("Preview upload HTTP %s for %s", resp.status_code, thread_id)
            return None

        try:
            data = resp.json()
        except Exception:
            return None
        if not isinstance(data, dict):
            return None

        att_obj = data.get("attachment") if isinstance(data.get("attachment"), dict) else data
        att_id = str(att_obj.get("id") or "").strip()
        if not ATT_ID_RE.fullmatch(att_id):
            return None

        summary = {
            "id": att_id,
            "kind": kind,
            "file_name": safe_name,
            "width": int(att_obj.get("width") or width),
            "height": int(att_obj.get("height") or height),
        }
        if self._verify_auth_guard(write=False, expected_epoch=start_epoch, expected_account_key=account_key):
            with _STATE_LOCK:
                _UPLOADED_SHA_CACHE[cache_key] = dict(summary)
        return summary

    def push_thread_with_conflict_retry(
        self,
        channel: str,
        thread_id: str,
        payload: dict[str, Any],
        *,
        expected_version: int | None = None,
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> dict[str, Any] | None:
        """Push a sanitized thread snapshot via `PUT /api/chats/{tid}`, retrying once on `409`."""
        if channel not in VALID_CHANNELS or not THREAD_ID_RE.fullmatch(thread_id):
            return None
        auth = self._verify_auth_guard(
            write=True,
            expected_epoch=expected_epoch,
            expected_account_key=expected_account_key,
        )
        if not auth:
            return None

        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])

        with _STATE_LOCK:
            ver = expected_version if expected_version is not None else _CLOUD_VERSIONS.get((account_key, thread_id))

        # Send `expected_version: 0` when local version is unknown so an existing cloud thread
        # triggers a lossless `409 VERSION_CONFLICT` pull + union merge instead of silent overwrite.
        committed_payload = dict(payload)
        body = dict(committed_payload)
        body["expected_version"] = int(ver) if ver is not None else 0

        import httpx

        try:
            resp = urban_draw.upstream_chat_request(
                "PUT",
                f"/api/chats/{thread_id}",
                token=str(auth["token"]),
                json_body=body,
                timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
            )
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Cloud thread push failed (%s/%s): %s", channel, thread_id, exc)
            return None

        if resp.status_code == 409:
            conflict_body: dict[str, Any] = {}
            try:
                parsed_409 = resp.json()
                if isinstance(parsed_409, dict):
                    conflict_body = parsed_409
            except Exception:
                pass

            live_auth = self._verify_auth_guard(
                write=True,
                expected_epoch=start_epoch,
                expected_account_key=account_key,
            )
            if not live_auth:
                return None

            try:
                latest_resp = urban_draw.upstream_chat_request(
                    "GET",
                    f"/api/chats/{thread_id}",
                    token=str(live_auth["token"]),
                    timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Cloud 409 refetch failed (%s/%s): %s", channel, thread_id, exc)
                return None

            if latest_resp.status_code != 200:
                return None
            try:
                latest_raw = latest_resp.json()
            except Exception:
                return None
            latest_detail = _extract_thread_detail(latest_raw)
            latest_version = latest_detail.get("version") or conflict_body.get("current_version")
            if not isinstance(latest_version, int) or latest_version < 1:
                return None

            cloud_msgs = latest_detail.get("messages") if isinstance(latest_detail.get("messages"), list) else []
            local_msgs = payload.get("messages") if isinstance(payload.get("messages"), list) else []
            merged_msgs = merge_messages_by_id(local_msgs, cloud_msgs)

            merged_session_meta = dict(payload.get("session_meta") or {})
            latest_session_meta = (
                latest_detail.get("session_meta")
                if isinstance(latest_detail.get("session_meta"), dict)
                else {}
            )
            if not merged_session_meta.get("style_anchor") and latest_session_meta.get("style_anchor"):
                merged_session_meta["style_anchor"] = dict(latest_session_meta["style_anchor"])

            committed_payload = _bound_payload_json(
                {
                    **payload,
                    **({"session_meta": merged_session_meta} if merged_session_meta else {}),
                    "messages": merged_msgs,
                }
            )
            retry_body = dict(committed_payload)
            retry_body["expected_version"] = latest_version

            live_auth_retry = self._verify_auth_guard(
                write=True,
                expected_epoch=start_epoch,
                expected_account_key=account_key,
            )
            if not live_auth_retry:
                return None

            try:
                resp = urban_draw.upstream_chat_request(
                    "PUT",
                    f"/api/chats/{thread_id}",
                    token=str(live_auth_retry["token"]),
                    json_body=retry_body,
                    timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Cloud 409 retry push failed (%s/%s): %s", channel, thread_id, exc)
                return None

        if resp.status_code not in (200, 201):
            logger.warning("Cloud thread push HTTP %s (%s/%s)", resp.status_code, channel, thread_id)
            return None

        try:
            res_data = resp.json()
        except Exception:
            res_data = {"status": "ok"}
        if not isinstance(res_data, dict):
            res_data = {"status": "ok"}

        thread_meta = res_data.get("thread") if isinstance(res_data.get("thread"), dict) else {}
        new_ver = thread_meta.get("version") if thread_meta.get("version") is not None else res_data.get("version")

        if self._verify_auth_guard(write=False, expected_epoch=start_epoch, expected_account_key=account_key):
            with _STATE_LOCK:
                if isinstance(new_ver, int) and new_ver >= 1:
                    _CLOUD_VERSIONS[(account_key, thread_id)] = new_ver
                existing_cache = _REMOTE_CACHE.get(account_key, {}).get(channel, {}).get(thread_id)
                updated_cache = dict(committed_payload)
                updated_cache["id"] = thread_id
                updated_cache["channel"] = channel
                if isinstance(new_ver, int) and new_ver >= 1:
                    updated_cache["version"] = new_ver
                if thread_meta.get("title"):
                    updated_cache["title"] = thread_meta["title"]
                if thread_meta.get("updated_at"):
                    updated_cache["updated_at"] = thread_meta["updated_at"]
                if thread_meta.get("created_at"):
                    updated_cache["created_at"] = thread_meta["created_at"]
                if thread_meta.get("origin_device_id"):
                    updated_cache["origin_device_id"] = thread_meta["origin_device_id"]
                if existing_cache and isinstance(existing_cache.get("attachments"), list):
                    updated_cache.setdefault("attachments", existing_cache["attachments"])
                _REMOTE_CACHE.setdefault(account_key, {}).setdefault(channel, {})[thread_id] = updated_cache
                self._last_sync_at = _utc_now_iso()
        return res_data

    def pull_channel_threads(self, channel: str, project_id: str = "") -> list[dict[str, Any]]:
        """Pull cloud thread list + details for `(channel, project_id)` into `_REMOTE_CACHE[account_key]`."""
        if channel not in VALID_CHANNELS:
            return []
        auth = self._verify_auth_guard(write=False)
        if not auth:
            return []

        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])
        clean_pid = _safe_project_id(project_id)

        params: dict[str, Any] = {"channel": channel, "limit": 50}
        if clean_pid:
            params["project_id"] = clean_pid

        import httpx

        try:
            list_resp = urban_draw.upstream_chat_request(
                "GET",
                "/api/chats",
                token=str(auth["token"]),
                params=params,
                timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
            )
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Cloud thread list pull failed (%s): %s", channel, exc)
            return []

        if list_resp.status_code != 200:
            return []
        try:
            list_json = list_resp.json()
        except Exception:
            return []
        if not isinstance(list_json, dict):
            return []

        raw_threads = list_json.get("threads")
        if not isinstance(raw_threads, list):
            raw_threads = list_json.get("items")
        if not isinstance(raw_threads, list):
            return []

        pulled: list[dict[str, Any]] = []
        for summary in raw_threads[:50]:
            if not isinstance(summary, dict):
                continue
            tid = str(summary.get("id") or "").strip()
            if not THREAD_ID_RE.fullmatch(tid):
                continue
            sum_ver = summary.get("version")

            with _STATE_LOCK:
                existing_cached = _REMOTE_CACHE.get(account_key, {}).get(channel, {}).get(tid)
                existing_ver = _CLOUD_VERSIONS.get((account_key, tid))
                if existing_cached is not None and isinstance(sum_ver, int) and existing_ver == sum_ver:
                    # Overlay authoritative summary title in case a lightweight PATCH renamed it without bumping version
                    if summary.get("title") and existing_cached.get("title") != summary["title"]:
                        existing_cached = {**existing_cached, "title": summary["title"]}
                        _REMOTE_CACHE[account_key][channel][tid] = existing_cached
                    pulled.append(dict(existing_cached))
                    continue

            live_auth = self._verify_auth_guard(
                write=False,
                expected_epoch=start_epoch,
                expected_account_key=account_key,
            )
            if not live_auth:
                return []

            try:
                det_resp = urban_draw.upstream_chat_request(
                    "GET",
                    f"/api/chats/{tid}",
                    token=str(live_auth["token"]),
                    timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Cloud thread detail pull failed (%s/%s): %s", channel, tid, exc)
                continue

            if det_resp.status_code != 200:
                continue
            try:
                det_json = det_resp.json()
            except Exception:
                continue

            detail = _extract_thread_detail(det_json)
            detail.setdefault("id", tid)
            detail.setdefault("channel", channel)
            if summary.get("project_id") and not detail.get("project_id"):
                detail["project_id"] = summary["project_id"]
            if summary.get("origin_device_id") and not detail.get("origin_device_id"):
                detail["origin_device_id"] = summary["origin_device_id"]
            if summary.get("updated_at") and not detail.get("updated_at"):
                detail["updated_at"] = summary["updated_at"]
            if summary.get("created_at") and not detail.get("created_at"):
                detail["created_at"] = summary["created_at"]
            if summary.get("title") and not detail.get("title"):
                detail["title"] = summary["title"]
            ver_val = detail.get("version") if isinstance(detail.get("version"), int) else sum_ver

            if not self._verify_auth_guard(
                write=False,
                expected_epoch=start_epoch,
                expected_account_key=account_key,
            ):
                return []

            with _STATE_LOCK:
                _REMOTE_CACHE.setdefault(account_key, {}).setdefault(channel, {})[tid] = detail
                if isinstance(ver_val, int) and ver_val >= 1:
                    _CLOUD_VERSIONS[(account_key, tid)] = ver_val
            pulled.append(dict(detail))

        if not self._verify_auth_guard(
            write=False,
            expected_epoch=start_epoch,
            expected_account_key=account_key,
        ):
            return []

        with _STATE_LOCK:
            self._last_sync_at = _utc_now_iso()
        return pulled

    def delete_thread(
        self,
        channel: str,
        thread_id: str,
        *,
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> bool:
        """Delete a thread on cloud storage and purge local cache entries for it."""
        if channel not in VALID_CHANNELS or not THREAD_ID_RE.fullmatch(thread_id):
            return False
        auth = self._verify_auth_guard(
            write=True,
            expected_epoch=expected_epoch,
            expected_account_key=expected_account_key,
        )
        if not auth:
            return False
        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])

        import httpx

        try:
            resp = urban_draw.upstream_chat_request(
                "DELETE",
                f"/api/chats/{thread_id}",
                token=str(auth["token"]),
                timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
            )
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Cloud thread delete failed (%s/%s): %s", channel, thread_id, exc)
            return False

        if self._verify_auth_guard(write=False, expected_epoch=start_epoch, expected_account_key=account_key):
            with _STATE_LOCK:
                _REMOTE_CACHE.get(account_key, {}).get(channel, {}).pop(thread_id, None)
                _CLOUD_VERSIONS.pop((account_key, thread_id), None)
                for key in [k for k in _UPLOADED_SHA_CACHE if k[0] == account_key and k[1] == thread_id]:
                    _UPLOADED_SHA_CACHE.pop(key, None)
        return resp.status_code in (200, 204, 404)

    def sync_copilot_session_now(
        self,
        project_id: str,
        messages: list[dict[str, Any]],
        *,
        title: str = "",
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> dict[str, Any] | None:
        auth = self._verify_auth_guard(
            write=True,
            expected_epoch=expected_epoch,
            expected_account_key=expected_account_key,
        )
        if not auth:
            return None
        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])
        tid = copilot_thread_id(project_id)
        payload = sanitize_copilot_session_for_cloud(
            project_id,
            messages,
            title=title,
            device_id=str(auth.get("device_id") or ""),
        )
        with _STATE_LOCK:
            cached = _REMOTE_CACHE.get(account_key, {}).get("desktop_copilot", {}).get(tid)
        if isinstance(cached, dict) and isinstance(cached.get("messages"), list):
            payload["messages"] = merge_messages_by_id(payload.get("messages") or [], cached["messages"])
            payload = _bound_payload_json(payload)
        return self.push_thread_with_conflict_retry(
            "desktop_copilot",
            tid,
            payload,
            expected_epoch=start_epoch,
            expected_account_key=account_key,
        )

    def sync_studio_session_now(
        self,
        session: dict[str, Any],
        *,
        project_id: str = "",
        expected_epoch: int | None = None,
        expected_account_key: str | None = None,
    ) -> dict[str, Any] | None:
        auth = self._verify_auth_guard(
            write=True,
            expected_epoch=expected_epoch,
            expected_account_key=expected_account_key,
        )
        if not auth:
            return None
        account_key = str(auth["account_key"])
        start_epoch = int(auth["epoch"])
        sid = str(session.get("id") or "").strip()
        if not sid:
            return None
        tid = studio_thread_id(sid)

        att_map: dict[str, Any] = {}
        turns = session.get("turns") if isinstance(session.get("turns"), list) else []
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            if str(turn.get("status") or "").strip().lower() == "pending":
                continue
            turn_id = str(turn.get("id") or "").strip()
            if not turn_id:
                continue
            turn_atts: list[dict[str, Any]] = []
            if turn.get("kind") != "video":
                raw_img = str(turn.get("image_path") or "").strip()
                if raw_img:
                    img_p = Path(raw_img)
                    if img_p.is_file():
                        uploaded = self.upload_preview_attachment(
                            tid,
                            img_p,
                            kind="generated_image",
                            message_id=turn_id,
                            expected_epoch=start_epoch,
                            expected_account_key=account_key,
                        )
                        if uploaded:
                            turn_atts.append(uploaded)
                raw_before = str(turn.get("source_before_path") or "").strip()
                if raw_before:
                    before_p = Path(raw_before)
                    if before_p.is_file():
                        uploaded_b = self.upload_preview_attachment(
                            tid,
                            before_p,
                            kind="white_model_base",
                            message_id=turn_id,
                            expected_epoch=start_epoch,
                            expected_account_key=account_key,
                        )
                        if uploaded_b:
                            turn_atts.append(uploaded_b)
            if turn_atts:
                att_map[turn_id] = turn_atts

        raw_anchor = session.get("style_anchor")
        if isinstance(raw_anchor, dict):
            anchor_img = str(raw_anchor.get("image_path") or "").strip()
            if anchor_img:
                anchor_p = Path(anchor_img)
                if anchor_p.is_file():
                    uploaded_a = self.upload_preview_attachment(
                        tid,
                        anchor_p,
                        kind="style_anchor",
                        message_id=str(raw_anchor.get("turn_id") or ""),
                        expected_epoch=start_epoch,
                        expected_account_key=account_key,
                    )
                    if uploaded_a:
                        att_map["__style_anchor__"] = uploaded_a["id"]

        payload = sanitize_studio_session_for_cloud(
            session,
            att_map,
            str(auth.get("device_id") or ""),
            project_id=project_id,
        )
        with _STATE_LOCK:
            cached = _REMOTE_CACHE.get(account_key, {}).get("desktop_studio", {}).get(tid)
        if isinstance(cached, dict):
            if isinstance(cached.get("messages"), list):
                payload["messages"] = merge_messages_by_id(payload.get("messages") or [], cached["messages"])
            cached_meta = cached.get("session_meta") if isinstance(cached.get("session_meta"), dict) else {}
            if not (payload.get("session_meta") or {}).get("style_anchor") and cached_meta.get("style_anchor"):
                payload.setdefault("session_meta", {})["style_anchor"] = dict(cached_meta["style_anchor"])
            payload = _bound_payload_json(payload)

        return self.push_thread_with_conflict_retry(
            "desktop_studio",
            tid,
            payload,
            expected_epoch=start_epoch,
            expected_account_key=account_key,
        )

    def enqueue_copilot_push(
        self,
        project_id: str,
        messages: list[dict[str, Any]],
        *,
        title: str = "",
    ) -> bool:
        auth = self._verify_auth_guard(write=True)
        if not auth:
            return False
        tid = copilot_thread_id(project_id)
        return self._enqueue_job(
            "push",
            "desktop_copilot",
            tid,
            {
                "op": "push_copilot",
                "project_id": project_id,
                "messages": [dict(m) for m in messages if isinstance(m, dict)],
                "title": title,
                "expected_epoch": int(auth["epoch"]),
                "expected_account_key": str(auth["account_key"]),
            },
        )

    def enqueue_copilot_delete(self, project_id: str) -> bool:
        auth = self._verify_auth_guard(write=True)
        if not auth:
            return False
        tid = copilot_thread_id(project_id)
        with _STATE_LOCK:
            _REMOTE_CACHE.get(str(auth["account_key"]), {}).get("desktop_copilot", {}).pop(tid, None)
        return self._enqueue_job(
            "delete",
            "desktop_copilot",
            tid,
            {
                "op": "delete_copilot",
                "project_id": project_id,
                "expected_epoch": int(auth["epoch"]),
                "expected_account_key": str(auth["account_key"]),
            },
        )

    def enqueue_studio_push(self, session: dict[str, Any], *, project_id: str = "") -> bool:
        auth = self._verify_auth_guard(write=True)
        if not auth:
            return False
        sid = str(session.get("id") or "").strip()
        if not sid:
            return False
        tid = studio_thread_id(sid)
        snapshot = json.loads(json.dumps(session, ensure_ascii=False))
        return self._enqueue_job(
            "push",
            "desktop_studio",
            tid,
            {
                "op": "push_studio",
                "session": snapshot,
                "project_id": project_id,
                "expected_epoch": int(auth["epoch"]),
                "expected_account_key": str(auth["account_key"]),
            },
        )

    def has_cached_studio_session(self, session_id: str) -> bool:
        """Return True if `session_id` exists in the active account's cached remote studio sessions."""
        ctx = urban_draw.get_chat_sync_auth_context()
        account_key = str(ctx.get("account_key") or "").strip()
        if not ctx.get("enabled") or not ctx.get("authorized") or not ACCOUNT_KEY_RE.fullmatch(account_key):
            return False
        tid = studio_thread_id(session_id)
        with _STATE_LOCK:
            return tid in _REMOTE_CACHE.get(account_key, {}).get("desktop_studio", {})

    def enqueue_studio_delete(self, session_id: str) -> bool:
        auth = self._verify_auth_guard(write=True)
        if not auth:
            return False
        tid = studio_thread_id(session_id)
        with _STATE_LOCK:
            _REMOTE_CACHE.get(str(auth["account_key"]), {}).get("desktop_studio", {}).pop(tid, None)
        return self._enqueue_job(
            "delete",
            "desktop_studio",
            tid,
            {
                "op": "delete_studio",
                "session_id": session_id,
                "expected_epoch": int(auth["epoch"]),
                "expected_account_key": str(auth["account_key"]),
            },
        )

    def get_cached_copilot_messages(self, project_id: str) -> list[dict[str, Any]]:
        """Return cached remote copilot messages for current active account & project (empty when disconnected)."""
        ctx = urban_draw.get_chat_sync_auth_context()
        account_key = str(ctx.get("account_key") or "").strip()
        if not ctx.get("enabled") or not ctx.get("authorized") or not ACCOUNT_KEY_RE.fullmatch(account_key):
            return []
        clean_pid = _safe_project_id(project_id)
        tid = copilot_thread_id(clean_pid)
        with _STATE_LOCK:
            channel_map = _REMOTE_CACHE.get(account_key, {}).get("desktop_copilot", {})
            thread = channel_map.get(tid)
            if thread is None:
                for candidate in channel_map.values():
                    if str(candidate.get("project_id") or "") == clean_pid:
                        thread = candidate
                        break
            if not isinstance(thread, dict):
                return []
            msgs = thread.get("messages") if isinstance(thread.get("messages"), list) else []
            return cloud_messages_to_copilot_history(msgs)

    def get_cached_studio_sessions(self, project_id: str = "") -> list[dict[str, Any]]:
        """Return cached remote studio sessions for current active account (empty when disconnected)."""
        ctx = urban_draw.get_chat_sync_auth_context()
        account_key = str(ctx.get("account_key") or "").strip()
        if not ctx.get("enabled") or not ctx.get("authorized") or not ACCOUNT_KEY_RE.fullmatch(account_key):
            return []
        current_dev = str(ctx.get("device_id") or "")
        clean_pid = _safe_project_id(project_id)
        with _STATE_LOCK:
            channel_map = _REMOTE_CACHE.get(account_key, {}).get("desktop_studio", {})
            threads = [dict(t) for t in channel_map.values() if isinstance(t, dict)]

        sessions: list[dict[str, Any]] = []
        for thread in threads:
            if clean_pid and str(thread.get("project_id") or "") not in ("", clean_pid):
                continue
            sessions.append(remote_thread_to_studio_session(thread, current_device_id=current_dev))
        sessions.sort(key=lambda s: str(s.get("updated_at") or ""), reverse=True)
        return sessions


_COORDINATOR = ChatSyncCoordinator()


def get_chat_sync_coordinator() -> ChatSyncCoordinator:
    return _COORDINATOR


def clear_remote_cache() -> None:
    """Immediately wipe all per-account remote caches, versions, sha caches, and queued jobs."""
    with _STATE_LOCK:
        _REMOTE_CACHE.clear()
        _CLOUD_VERSIONS.clear()
        _UPLOADED_SHA_CACHE.clear()
        _COORDINATOR._last_sync_at = ""
    _COORDINATOR.clear_pending_jobs()


# Register immediate cache invalidation whenever device session is disconnected, revoked, or switched
urban_draw.register_session_reset_listener(clear_remote_cache)


# ═══════════════════════════════════════════════════════════════════
# HTTP Routes (`/api/urban-draw/chat-sync/*`)
# ═══════════════════════════════════════════════════════════════════


@router.get("/status")
def get_chat_sync_status() -> dict[str, Any]:
    """Return non-sensitive cloud chat sync status and cache metrics."""
    ctx = urban_draw.get_chat_sync_auth_context()
    account_key = str(ctx.get("account_key") or "")
    with _STATE_LOCK:
        acct_cache = _REMOTE_CACHE.get(account_key, {}) if account_key else {}
        copilot_count = len(acct_cache.get("desktop_copilot", {}))
        studio_count = len(acct_cache.get("desktop_studio", {}))
    return {
        "status": "ok",
        "enabled": bool(ctx.get("enabled")),
        "authorized": bool(ctx.get("authorized")),
        "readonly": bool(ctx.get("readonly")),
        "account_key": account_key,
        "device_id": str(ctx.get("device_id") or ""),
        "last_sync_at": _COORDINATOR.last_sync_at(),
        "pending_count": _COORDINATOR.pending_count(),
        "cached_copilot_threads": copilot_count,
        "cached_studio_threads": studio_count,
    }


@router.post("/pull")
def post_chat_sync_pull(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """Manually pull `desktop_copilot` and `desktop_studio` cloud threads for the active account."""
    ctx = _COORDINATOR._verify_auth_guard(write=False)
    if not ctx:
        return {
            "status": "skipped",
            "reason": "unauthorized_or_disabled",
            "account_key": "",
            "copilot_count": 0,
            "studio_count": 0,
        }
    raw_pid = payload.get("project_id") if isinstance(payload, dict) else None
    project_id = _safe_project_id(raw_pid if raw_pid is not None else get_active_project_id())
    copilot_threads = _COORDINATOR.pull_channel_threads("desktop_copilot", project_id)
    studio_threads = _COORDINATOR.pull_channel_threads("desktop_studio", "")
    return {
        "status": "ok",
        "account_key": str(ctx["account_key"]),
        "project_id": project_id,
        "copilot_count": len(copilot_threads),
        "studio_count": len(studio_threads),
        "last_sync_at": _COORDINATOR.last_sync_at(),
    }


@router.get("/attachments/{att_id}")
def get_chat_sync_attachment(att_id: str) -> Response:
    """Stream-proxy a private cloud WebP/PNG/JPEG preview with strict 1 MB cap and `ud_dev_` auth."""
    clean_att = str(att_id or "").strip()
    if not ATT_ID_RE.fullmatch(clean_att):
        raise HTTPException(status_code=400, detail="无效的云端预览附件 ID")

    ctx = urban_draw.get_chat_sync_auth_context()
    token = str(ctx.get("token") or "").strip()
    start_epoch = int(ctx.get("epoch") or 0)
    if not ctx.get("enabled") or not ctx.get("authorized") or not token.startswith("ud_dev_"):
        raise HTTPException(status_code=404, detail="云端预览不可用或未授权")

    import httpx

    try:
        with urban_draw.upstream_chat_stream(
            "GET",
            f"/api/chats/attachments/{clean_att}",
            token=token,
            headers={"Accept": "image/webp,image/png,image/jpeg"},
            timeout=UPSTREAM_SYNC_TIMEOUT_SEC,
        ) as resp:
            cur_ctx = urban_draw.get_chat_sync_auth_context()
            if cur_ctx.get("epoch") != start_epoch or not cur_ctx.get("authorized"):
                raise HTTPException(status_code=404, detail="登录状态已变更")

            if resp.status_code in (401, 403, 404):
                raise HTTPException(status_code=404, detail="云端预览不存在或已过期")
            if 300 <= resp.status_code < 400 or resp.status_code != 200:
                raise HTTPException(status_code=502, detail="云端预览接口返回异常状态")

            raw_ct = str(resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if raw_ct not in ALLOWED_PROXY_IMAGE_MIMES:
                raise HTTPException(status_code=502, detail="云端预览返回了不受支持的媒体类型")

            raw_cl = resp.headers.get("content-length")
            if raw_cl is not None:
                try:
                    declared_len = int(str(raw_cl).strip())
                except ValueError as exc:
                    raise HTTPException(status_code=502, detail="云端预览响应长度无效") from exc
                if declared_len < 0 or declared_len > MAX_PROXY_ATTACHMENT_BYTES:
                    raise HTTPException(status_code=502, detail="云端预览体积超过上限")

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_PROXY_ATTACHMENT_BYTES:
                    raise HTTPException(status_code=502, detail="云端预览体积超过上限")
                chunks.append(chunk)
            body = b"".join(chunks)
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="无法拉取云端预览图") from exc

    cur_ctx_end = urban_draw.get_chat_sync_auth_context()
    if cur_ctx_end.get("epoch") != start_epoch or not cur_ctx_end.get("authorized"):
        raise HTTPException(status_code=404, detail="登录状态已变更")

    if not body or len(body) > MAX_PROXY_ATTACHMENT_BYTES:
        raise HTTPException(status_code=502, detail="云端预览体积异常")

    magic_mime = _sniff_image_magic(body)
    if magic_mime not in ALLOWED_PROXY_IMAGE_MIMES:
        raise HTTPException(status_code=502, detail="云端预览图像格式校验失败")

    return Response(
        content=body,
        media_type=magic_mime,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=300",
        },
    )

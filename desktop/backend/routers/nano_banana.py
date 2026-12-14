"""FastAPI Router for Standalone Nano Banana Studio (NB3 Image + Omni 1.2 Flash Video).

Prefix: `/api/v1/nano-banana` (mounted behind `verify_session_token` in `desktop/backend/main.py`).
Provides:
- Model catalog & official pricing (`GET /catalog`)
- Real-time prompt translation to English (`POST /translate`)
- Persisted multi-session CRUD (`GET/POST /sessions`, `PATCH/DELETE /sessions/{id}`)
- Safe image/mask/video multipart upload (`POST /upload`)
- Active GIS site white-model snapshot (`POST /capture-site-base`)
- Async Nano Banana 3 image generation job (`POST /generate-image`)
- Async Gemini Omni 1.2 Flash video generation job (`POST /generate-video`)
- Stage 10 before/after handoff (`POST /send-to-stage10`)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any
import uuid

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from desktop.backend.job_manager import JobContext, get_job_manager
from desktop.backend.routers.detail_aigc import _build_before_after_payload
from desktop.backend.routers.urban_draw import get_active_urban_draw_device_token
from src.config import ROOT_DIR
from src.config.paths import get_writable_output_dir
from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.gemini_image_engine import (
    GEMINI_IMAGE_MODELS,
    STUDIO_DEFAULT_IMAGE_MODEL,
    SUPPORTED_ASPECT_RATIOS_ORDERED,
    SUPPORTED_BACKGROUNDS,
    SUPPORTED_IMAGE_SIZES,
    SUPPORTED_STUDIO_MODES,
    SUPPORTED_THINKING_LEVELS,
    USD_TO_CNY_REF,
    GeminiImageEngine,
    GeminiImageError,
    estimate_gemini_image_cost,
    get_configured_gemini_api_key,
    get_gemini_model_spec,
    is_gemini_image_configured,
    is_urban_draw_relay,
    normalize_gemini_root_url,
    resolve_gemini_image_model,
)
from src.engines.gemini_video_engine import (
    OMNI_VIDEO_MODEL,
    OMNI_VIDEO_MODEL_SPEC,
    SUPPORTED_VIDEO_ASPECT_RATIOS,
    SUPPORTED_VIDEO_MODES,
    SUPPORTED_VIDEO_RESOLUTIONS,
    GeminiVideoEngine,
    GeminiVideoError,
    estimate_omni_video_cost,
)
from src.engines.prompt_translator import translate_prompt_to_english
from src.workflow.stage_data_bus import save_stage_output
from src.workflow.stage_keys import SK

logger = logging.getLogger("ultimateDESIGN.backend.nano_banana")

router = APIRouter(prefix="/api/v1/nano-banana", tags=["nano-banana"])

_SESSIONS_LOCK = threading.RLock()
_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_SAFE_VIDEO_URI_RE = re.compile(
    r"^(files/[A-Za-z0-9._-]{1,128}|https://generativelanguage\.googleapis\.com/v1beta/files/[A-Za-z0-9._-]{1,128})$"
)
_MAX_PERSISTED_SESSIONS = 100
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_ALLOWED_VIDEO_EXTS = {".mp4"}
_MAX_IMAGE_UPLOAD_BYTES = 30 * 1024 * 1024
_MAX_VIDEO_UPLOAD_BYTES = 25 * 1024 * 1024


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _studio_root() -> Path:
    root = get_writable_output_dir() / "nano_banana"
    (root / "uploads").mkdir(parents=True, exist_ok=True)
    (root / "outputs").mkdir(parents=True, exist_ok=True)
    return root


def _sessions_file() -> Path:
    return _studio_root() / "sessions.json"


def _to_output_url(file_path: Path) -> str:
    out_root = get_writable_output_dir().resolve()
    resolved = file_path.resolve()
    try:
        rel = resolved.relative_to(out_root)
        return "/output/" + rel.as_posix()
    except ValueError:
        return ""


def _resolve_allowed_media_path(raw_path: str | None, *, label: str = "媒体文件") -> Path:
    raw = str(raw_path or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail=f"{label}路径不能为空")

    out_root = get_writable_output_dir().resolve()
    if raw.startswith("/output/"):
        rel_part = raw[len("/output/") :].split("?", 1)[0].lstrip("/")
        candidate = (out_root / rel_part).resolve()
    elif raw.startswith("/static/"):
        rel_part = raw[len("/static/") :].split("?", 1)[0].lstrip("/")
        candidate = (ROOT_DIR / "static" / rel_part).resolve()
    elif raw.startswith("/legacy-assets/"):
        rel_part = raw[len("/legacy-assets/") :].split("?", 1)[0].lstrip("/")
        candidate = (ROOT_DIR / "assets" / rel_part).resolve()
    else:
        candidate = Path(raw).expanduser().resolve()

    allowed_roots = [
        out_root,
        (ROOT_DIR / "static").resolve(),
        (ROOT_DIR / "assets").resolve(),
    ]
    sv_dir = str(get_effective_setting("STREETVIEW_DIR", "") or "").strip()
    if sv_dir:
        try:
            allowed_roots.append(Path(sv_dir).expanduser().resolve())
        except Exception:
            pass

    if not any(candidate == r or r in candidate.parents for r in allowed_roots):
        raise HTTPException(status_code=400, detail=f"{label}路径不在允许目录内")
    if not candidate.exists() or not candidate.is_file():
        raise HTTPException(status_code=400, detail=f"{label}不存在：{candidate.name}")
    return candidate


def _load_sessions_unlocked() -> list[dict[str, Any]]:
    sf = _sessions_file()
    if not sf.exists():
        return []
    try:
        raw = json.loads(sf.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [s for s in raw if isinstance(s, dict) and s.get("id")]
    except Exception as exc:
        logger.warning("Failed to read nano_banana sessions.json: %s", exc)
    return []


def _save_sessions_unlocked(sessions: list[dict[str, Any]]) -> None:
    sf = _sessions_file()
    sf.parent.mkdir(parents=True, exist_ok=True)
    bounded = sessions[:_MAX_PERSISTED_SESSIONS]
    tmp = sf.with_suffix(f".json.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(bounded, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, sf)


def _validate_session_id(session_id: str) -> str:
    clean = (session_id or "").strip()
    if not _SESSION_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="无效的会话 ID")
    return clean


def _ensure_session_and_append_turn(
    session_id: str | None,
    turn: dict[str, Any],
    *,
    default_title: str,
) -> dict[str, Any]:
    now = _utc_now_iso()
    with _SESSIONS_LOCK:
        sessions = _load_sessions_unlocked()
        target: dict[str, Any] | None = None
        if session_id:
            for item in sessions:
                if item.get("id") == session_id:
                    target = item
                    break
        if target is None:
            sid = session_id if (session_id and _SESSION_ID_RE.match(session_id)) else f"nb_{uuid.uuid4().hex[:10]}"
            target = {
                "id": sid,
                "title": default_title[:32] or "新建画布",
                "created_at": now,
                "updated_at": now,
                "turns": [],
            }
            sessions.insert(0, target)
        turns = target.setdefault("turns", [])
        if isinstance(turns, list):
            turns.append(turn)
        if target.get("title") in ("新建画布", "未命名画布", "") and default_title:
            target["title"] = default_title[:32]
        target["updated_at"] = now
        sessions.sort(key=lambda s: str(s.get("updated_at") or ""), reverse=True)
        _save_sessions_unlocked(sessions)
        return target


# ═══════════════════════════════════════════════════════════════════
# Request Schemas
# ═══════════════════════════════════════════════════════════════════


class TranslatePromptRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    media_type: str = Field(default="image")


class CreateSessionRequest(BaseModel):
    title: str = Field(default="新建画布", max_length=60)


class RenameSessionRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=60)


class CaptureSiteBaseRequest(BaseModel):
    view_preset: str = Field(default="birdseye_sw")
    control_mode: str = Field(default="white_model")
    scope: str | None = Field(default=None)
    plot_name: str | None = Field(default=None)
    bbox: list[float] | None = Field(default=None)
    width: int = Field(default=1280, ge=512, le=2048)
    height: int = Field(default=720, ge=512, le=2048)


class GenerateImageRequest(BaseModel):
    session_id: str | None = None
    prompt: str = Field(default="", max_length=8000)
    model: str = Field(default=STUDIO_DEFAULT_IMAGE_MODEL)
    studio_mode: str = Field(default="generate")
    aspect_ratio: str = Field(default="16:9")
    image_size: str = Field(default="1K")
    background: str | None = Field(default=None)
    thinking_level: str | None = Field(default=None)
    enable_search_grounding: bool = Field(default=False)
    layer_count: int = Field(default=4, ge=3, le=6)
    reference_paths: list[str] = Field(default_factory=list)
    mask_path: str | None = None
    previous_interaction_id: str | None = None
    auto_translate_en: bool = Field(default=False)


class GenerateVideoRequest(BaseModel):
    session_id: str | None = None
    prompt: str = Field(..., min_length=1, max_length=8000)
    mode: str = Field(default="text_to_video")
    resolution: str = Field(default="360p")
    aspect_ratio: str = Field(default="16:9")
    duration_sec: int = Field(default=5, ge=3, le=15)
    reference_paths: list[str] = Field(default_factory=list)
    source_video_path: str | None = None
    source_video_uri: str | None = None
    previous_interaction_id: str | None = None
    auto_translate_en: bool = Field(default=True)


class SendToStage10Request(BaseModel):
    image_path: str = Field(..., min_length=1)
    slot: str = Field(default="after")  # "after" | "before"
    plot_name: str | None = None


# ═══════════════════════════════════════════════════════════════════
# Endpoints
# ═══════════════════════════════════════════════════════════════════


def _resolve_studio_gemini_credentials() -> tuple[str, str]:
    """Resolve `(base_url, effective_api_key)` attaching UrbanDraw device token ONLY on relay hosts."""
    base_url = str(
        get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        or DEFAULT_SETTINGS["GEMINI_API_BASE_URL"]
    ).strip()
    if is_urban_draw_relay(base_url):
        dev_token = get_active_urban_draw_device_token(base_url)
        if dev_token:
            return base_url, dev_token
    return base_url, get_configured_gemini_api_key()


@router.get("/catalog")
def get_nano_banana_catalog() -> dict[str, Any]:
    """Return official Nano Banana 3 & Omni 1.2 Flash catalog, pricing, and connection state."""
    base_url, effective_key = _resolve_studio_gemini_credentials()
    root_url = normalize_gemini_root_url(base_url)
    is_relay = is_urban_draw_relay(root_url, effective_key)
    configured_model = resolve_gemini_image_model(
        get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )
    from src.engines.llm_engine import is_llm_configured

    has_llm = is_llm_configured()
    configured = bool(effective_key)

    image_models_payload = []
    for item in GEMINI_IMAGE_MODELS:
        pricing_detail = {
            res: {
                "usd": usd,
                "cny_ref": round(usd * USD_TO_CNY_REF, 2),
                "batch_usd": round(usd * 0.5, 4),
            }
            for res, usd in item["pricing_usd"].items()
        }
        image_models_payload.append(
            {
                **item,
                "resolutions": list(item["resolutions"]),
                "thinking_levels": list(item["thinking_levels"]),
                "capabilities": list(item["capabilities"]),
                "pricing": pricing_detail,
            }
        )

    video_pricing = {
        res: estimate_omni_video_cost(res, 5)
        for res in SUPPORTED_VIDEO_RESOLUTIONS
    }
    from src.engines.white_model_renderer import PRESET_VIEWS

    return {
        "status": "ok",
        "configured": configured,
        "base_url": root_url,
        "gateway_label": "UrbanDraw 中转站" if is_relay else ("Google 官方 API" if "googleapis.com" in root_url else root_url),
        "studio_default_model": STUDIO_DEFAULT_IMAGE_MODEL,
        "configured_default_model": configured_model,
        "usd_to_cny_ref": USD_TO_CNY_REF,
        "translation_available": bool(has_llm or (configured and not is_relay)),
        "aspect_ratios": list(SUPPORTED_ASPECT_RATIOS_ORDERED),
        "image_models": image_models_payload,
        "video_model": {
            **OMNI_VIDEO_MODEL_SPEC,
            "resolutions": list(OMNI_VIDEO_MODEL_SPEC["resolutions"]),
            "aspect_ratios": list(OMNI_VIDEO_MODEL_SPEC["aspect_ratios"]),
            "modes": list(OMNI_VIDEO_MODEL_SPEC["modes"]),
            "sample_5s": video_pricing,
        },
        "site_views": [
            {"id": k, "label": str(getattr(v, "name", k))}
            for k, v in PRESET_VIEWS.items()
        ],
    }


@router.post("/translate")
def post_translate_prompt(req: TranslatePromptRequest) -> dict[str, Any]:
    """Translate a Chinese/CJK prompt into English on demand without blocking on missing keys."""
    media = "video" if req.media_type == "video" else "image"
    return translate_prompt_to_english(req.prompt, media_type=media)


@router.get("/sessions")
def get_sessions() -> dict[str, Any]:
    with _SESSIONS_LOCK:
        sessions = _load_sessions_unlocked()
    return {"status": "ok", "sessions": sessions}


@router.post("/sessions")
def create_session(req: CreateSessionRequest) -> dict[str, Any]:
    now = _utc_now_iso()
    session = {
        "id": f"nb_{uuid.uuid4().hex[:10]}",
        "title": (req.title or "新建画布").strip()[:60] or "新建画布",
        "created_at": now,
        "updated_at": now,
        "turns": [],
    }
    with _SESSIONS_LOCK:
        sessions = _load_sessions_unlocked()
        sessions.insert(0, session)
        _save_sessions_unlocked(sessions)
    return {"status": "ok", "session": session}


@router.patch("/sessions/{session_id}")
def rename_session(session_id: str, req: RenameSessionRequest) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    new_title = req.title.strip()[:60]
    with _SESSIONS_LOCK:
        sessions = _load_sessions_unlocked()
        for item in sessions:
            if item.get("id") == sid:
                item["title"] = new_title
                item["updated_at"] = _utc_now_iso()
                _save_sessions_unlocked(sessions)
                return {"status": "ok", "session": item}
    raise HTTPException(status_code=404, detail="会话不存在")


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    sid = _validate_session_id(session_id)
    with _SESSIONS_LOCK:
        sessions = _load_sessions_unlocked()
        kept = [s for s in sessions if s.get("id") != sid]
        if len(kept) == len(sessions):
            raise HTTPException(status_code=404, detail="会话不存在")
        _save_sessions_unlocked(kept)
    return {"status": "ok", "deleted": sid}


@router.post("/upload")
def upload_studio_media(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload a reference image, binary mask PNG, or source MP4 video safely."""
    raw_name = Path(file.filename or "upload.png").name
    ext = Path(raw_name).suffix.lower()
    if ext not in _ALLOWED_IMAGE_EXTS and ext not in _ALLOWED_VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="仅支持 PNG / JPG / WEBP 图片或 MP4 视频")

    is_video = ext in _ALLOWED_VIDEO_EXTS
    max_bytes = _MAX_VIDEO_UPLOAD_BYTES if is_video else _MAX_IMAGE_UPLOAD_BYTES
    dest_dir = _studio_root() / "uploads"
    dest_path = dest_dir / f"{'vid' if is_video else 'img'}_{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"

    total = 0
    try:
        with open(dest_path, "wb") as out_fh:
            while True:
                chunk = file.file.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件超过大小上限（最大 {max_bytes // (1024 * 1024)} MB）",
                    )
                out_fh.write(chunk)

        if total == 0:
            raise HTTPException(status_code=400, detail="上传文件为空")

        width = 0
        height = 0
        has_alpha = False
        if is_video:
            with open(dest_path, "rb") as vf:
                head = vf.read(32)
            if b"ftyp" not in head:
                raise HTTPException(status_code=400, detail="无效的 MP4 视频文件")
        else:
            try:
                from PIL import Image

                with Image.open(dest_path) as im:
                    im.verify()
                with Image.open(dest_path) as im2:
                    width, height = im2.size
                    has_alpha = im2.mode in ("RGBA", "LA") or "transparency" in im2.info
            except Exception as exc:
                logger.debug("Rejected invalid uploaded image %s: %s", raw_name, exc)
                raise HTTPException(status_code=400, detail="无效或损坏的图像文件") from exc
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise

    return {
        "status": "ok",
        "kind": "video" if is_video else "image",
        "filename": raw_name,
        "path": str(dest_path),
        "url": _to_output_url(dest_path),
        "width": width,
        "height": height,
        "has_alpha": has_alpha,
        "size_bytes": total,
    }


@router.post("/capture-site-base")
def capture_site_base(req: CaptureSiteBaseRequest) -> dict[str, Any]:
    """Render active project's DuckDB GIS 3D white-model / 2D plan / lineart into Nano Banana uploads."""
    from PIL import Image
    from src.core.spatial_engine_v2 import get_spatial_engine_v2
    from src.engines.white_model_renderer import PRESET_VIEWS, render_scene_white_model

    preset = req.view_preset if req.view_preset in PRESET_VIEWS else "birdseye_sw"
    raw_mode = (req.control_mode or "white_model").strip().lower()
    if raw_mode == "canny":
        ctrl_mode = "canny"
    elif raw_mode in ("plan", "plan_white", "2d"):
        ctrl_mode = "plan_white"
    else:
        ctrl_mode = "white_model"
    dest_dir = _studio_root() / "uploads"
    dest_path = dest_dir / f"site_{preset}_{ctrl_mode}_{int(time.time())}.png"

    try:
        engine = get_spatial_engine_v2()
        scene = engine.get_white_model_scene(
            scope=req.scope or ("bbox" if req.bbox else ("plot" if req.plot_name else "all")),
            plot_name=req.plot_name,
            bbox=req.bbox,
        )
        render_scene_white_model(
            scene,
            dest_path,
            mode=ctrl_mode,
            view_preset=preset,
            width=req.width,
            height=req.height,
            draw_selection_outline=False,
        )
        with Image.open(dest_path) as rendered:
            out_w, out_h = rendered.size
    except Exception as exc:
        logger.warning("GIS white-model snapshot failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"基地三维白模渲染失败：{exc}") from exc

    return {
        "status": "ok",
        "kind": "image",
        "filename": dest_path.name,
        "path": str(dest_path),
        "url": _to_output_url(dest_path),
        "width": out_w,
        "height": out_h,
        "has_alpha": False,
        "view_preset": preset,
        "control_mode": ctrl_mode,
    }


@router.post("/generate-image")
def post_generate_image(req: GenerateImageRequest) -> dict[str, Any]:
    """Validate and dispatch an async Nano Banana image generation / editing job."""
    base_url, api_key = _resolve_studio_gemini_credentials()
    if not api_key:
        raise HTTPException(status_code=400, detail="尚未配置 Gemini API Key 或连接 UrbanDraw 账号，请先在右上角设置中配置")

    model_id = resolve_gemini_image_model(req.model or STUDIO_DEFAULT_IMAGE_MODEL)
    spec = get_gemini_model_spec(model_id)
    caps = set(spec.get("capabilities") or ("generate",))
    resolutions = tuple(spec.get("resolutions") or ("1K", "2K"))

    mode = req.studio_mode if req.studio_mode in SUPPORTED_STUDIO_MODES else "generate"
    if mode != "generate" and mode not in caps:
        raise HTTPException(
            status_code=422,
            detail=f"当前模型 {spec['short_label']} 不支持该模式，请切换至 Nano Banana 3",
        )

    img_size = (req.image_size or "1K").upper()
    if img_size not in SUPPORTED_IMAGE_SIZES or img_size not in resolutions:
        raise HTTPException(
            status_code=422,
            detail=f"模型 {spec['short_label']} 仅支持 {', '.join(resolutions)} 分辨率",
        )

    if req.background and req.background not in SUPPORTED_BACKGROUNDS:
        raise HTTPException(status_code=422, detail="无效的背景参数")
    if req.thinking_level and req.thinking_level not in SUPPORTED_THINKING_LEVELS:
        raise HTTPException(status_code=422, detail="无效的推理强度参数")

    ref_files = [_resolve_allowed_media_path(p, label="参考图") for p in req.reference_paths[:14]]
    mask_file = _resolve_allowed_media_path(req.mask_path, label="蒙版图") if req.mask_path else None

    if mode == "upscale":
        if not ref_files:
            raise HTTPException(status_code=422, detail="无损超分需先选择一张原图")
        if img_size == "1K":
            raise HTTPException(status_code=422, detail="超分目标分辨率需为 2K、4K 或 8K")
        if img_size == "8K":
            from PIL import Image

            with Image.open(ref_files[0]) as im:
                patches = math.ceil(im.width / 32) * math.ceil(im.height / 32)
                if patches < 1900:
                    raise HTTPException(
                        status_code=422,
                        detail=f"8K 超分要求原图至少 2K 级别（当前 {im.width}×{im.height}），请先超分至 2K 再升 8K",
                    )
    elif mode == "inpaint":
        if not ref_files or mask_file is None:
            raise HTTPException(status_code=422, detail="局部重绘需要原图与手绘蒙版")
    elif mode != "layer_decompose" and not req.prompt.strip():
        raise HTTPException(status_code=422, detail="请输入画面描述")
    elif mode == "layer_decompose" and not req.prompt.strip() and not ref_files:
        raise HTTPException(status_code=422, detail="拆层模式需要画面描述或参考图")

    if mode == "layer_decompose" and img_size == "8K":
        cur_root = normalize_gemini_root_url(
            get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        )
        if is_urban_draw_relay(cur_root, api_key):
            raise HTTPException(
                status_code=422,
                detail="拆层导出在云端生图站最高支持 4K 分辨率（避免多图层超大图触发网关体积上限）",
            )

    if req.session_id:
        _validate_session_id(req.session_id)

    cost_est = estimate_gemini_image_cost(
        model_id,
        img_size,
        mode=mode,
        expected_layers=req.layer_count if mode == "layer_decompose" else 1,
        search_grounding=req.enable_search_grounding,
    )
    out_dir = _studio_root() / "outputs"
    run_id = f"nb_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    primary_out = out_dir / f"{run_id}.png"

    def _worker(ctx: JobContext) -> dict[str, Any]:
        ctx.check_cancelled()
        ctx.update(progress=10, message=f"准备调用 {spec['short_label']}…")

        raw_prompt = req.prompt.strip()
        sent_prompt = raw_prompt
        was_translated = False
        if req.auto_translate_en and raw_prompt and mode != "upscale":
            ctx.update(progress=18, message="正在实时翻译提示词为英文…")
            tr = translate_prompt_to_english(raw_prompt, media_type="image")
            sent_prompt = tr["english"]
            was_translated = bool(tr["translated"])

        ctx.check_cancelled()
        ctx.update(progress=32, message=f"正在生成 {img_size} 图像…")
        engine = GeminiImageEngine(api_key=api_key, base_url=base_url, model=model_id)
        res = engine.generate(
            sent_prompt,
            reference_images=ref_files if ref_files else None,
            generation_mode="photo_guided" if ref_files else "text_only",
            aspect_ratio=req.aspect_ratio,
            image_size=img_size,
            previous_interaction_id=req.previous_interaction_id if mode != "svg_layering" else None,
            verbatim_prompt=True,
            strict_reference=False,
            studio_mode=mode,
            mask_image=mask_file,
            background=req.background,
            thinking_level=req.thinking_level,
            enable_search_grounding=req.enable_search_grounding,
            layer_count=req.layer_count,
            preserve_alpha=(
                mode in ("transparent", "segment", "layer_decompose")
                or req.background == "transparent"
            ),
        )

        ctx.check_cancelled()
        ctx.begin_commit()
        ctx.update(progress=88, message="正在保存画室成果…")

        res.image.save(primary_out, format="PNG")
        layer_paths: list[str] = []
        layer_urls: list[str] = []
        if res.extra_images:
            layer_paths.append(str(primary_out))
            layer_urls.append(_to_output_url(primary_out))
            for idx, layer_im in enumerate(res.extra_images, start=1):
                lp = out_dir / f"{run_id}_layer{idx}.png"
                layer_im.save(lp, format="PNG")
                layer_paths.append(str(lp))
                layer_urls.append(_to_output_url(lp))

        svg_path_str = ""
        svg_url_str = ""
        if res.svg_content:
            svg_p = out_dir / f"{run_id}.svg"
            svg_p.write_text(res.svg_content, encoding="utf-8")
            svg_path_str = str(svg_p)
            svg_url_str = _to_output_url(svg_p)

        turn = {
            "id": run_id,
            "kind": "image",
            "mode": mode,
            "model": res.model,
            "model_label": spec["short_label"],
            "prompt": raw_prompt,
            "translated_prompt": sent_prompt if was_translated else "",
            "was_translated": was_translated,
            "reference_urls": [_to_output_url(p) for p in ref_files],
            "reference_paths": [str(p) for p in ref_files],
            "image_url": _to_output_url(primary_out),
            "image_path": str(primary_out),
            "width": res.image.width,
            "height": res.image.height,
            "has_alpha": res.has_alpha,
            "aspect_ratio": res.aspect_ratio,
            "image_size": res.image_size,
            "svg_url": svg_url_str,
            "svg_path": svg_path_str,
            "layer_urls": layer_urls,
            "layer_paths": layer_paths,
            "interaction_id": res.interaction_id,
            "latency_ms": res.latency_ms,
            "notes": res.notes,
            "cost_estimate": res.metadata.get("cost_estimate") or cost_est,
            "charged_yuan": res.metadata.get("charged_yuan", ""),
            "balance_yuan": res.metadata.get("balance_yuan", ""),
            "search_suggestions_html": res.search_suggestions_html,
            "citations": res.citations,
            "created_at": _utc_now_iso(),
        }
        title_seed = raw_prompt or (f"{mode} {img_size}")
        session = _ensure_session_and_append_turn(req.session_id, turn, default_title=title_seed)
        ctx.update(progress=100, message="生成完成", output_path=str(primary_out))
        return {"status": "ok", "session_id": session["id"], "turn": turn}

    job = get_job_manager().submit_job(
        name=f"Nano Banana · {mode} ({img_size})",
        category="nano_banana",
        fn=_worker,
    )
    return {
        "status": "accepted",
        "job_id": job.get("job_id") or job.get("id"),
        "cost_estimate": cost_est,
        "output_path": str(primary_out),
    }


@router.post("/generate-video")
def post_generate_video(req: GenerateVideoRequest) -> dict[str, Any]:
    """Validate and dispatch an async Gemini Omni 1.2 Flash video generation job."""
    base_url, api_key = _resolve_studio_gemini_credentials()
    if not api_key:
        raise HTTPException(status_code=400, detail="尚未配置 Gemini API Key 或连接 UrbanDraw 账号，请先在右上角设置中配置")

    mode = req.mode if req.mode in SUPPORTED_VIDEO_MODES else "text_to_video"
    res = (req.resolution or "360p").lower()
    if res not in SUPPORTED_VIDEO_RESOLUTIONS:
        raise HTTPException(status_code=422, detail="视频分辨率仅支持 360p / 720p / 1080p / 4k")
    aspect = req.aspect_ratio if req.aspect_ratio in SUPPORTED_VIDEO_ASPECT_RATIOS else "16:9"
    if mode == "first_last_frame" and req.duration_sec > 10:
        raise HTTPException(status_code=422, detail="首尾帧插值最长支持 10 秒")
    if mode == "extend" and req.duration_sec > 10:
        raise HTTPException(status_code=422, detail="单轮续写最长支持 10 秒")

    ref_files = [_resolve_allowed_media_path(p, label="参考图") for p in req.reference_paths[:6]] if mode != "text_to_video" else []
    src_vid = _resolve_allowed_media_path(req.source_video_path, label="源视频") if (req.source_video_path and mode in ("edit", "extend")) else None
    safe_vid_uri = None
    if req.source_video_uri and mode in ("edit", "extend"):
        raw_uri = req.source_video_uri.strip()
        if not _SAFE_VIDEO_URI_RE.match(raw_uri) or ".." in raw_uri:
            raise HTTPException(status_code=400, detail="非法的云端视频 URI")
        safe_vid_uri = raw_uri

    if mode == "image_to_video" and len(ref_files) < 1:
        raise HTTPException(status_code=422, detail="图生视频需要至少 1 张参考图")
    if mode == "first_last_frame" and len(ref_files) < 2:
        raise HTTPException(status_code=422, detail="首尾帧插值需要提供首帧和尾帧共 2 张图片")
    if mode in ("edit", "extend") and not (req.previous_interaction_id or src_vid or safe_vid_uri):
        raise HTTPException(status_code=422, detail="视频编辑或续写需要选中已有视频或上传 MP4")

    if req.session_id:
        _validate_session_id(req.session_id)

    cost_est = estimate_omni_video_cost(res, req.duration_sec)
    out_dir = _studio_root() / "outputs"
    run_id = f"omni_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    video_out = out_dir / f"{run_id}.mp4"

    def _worker(ctx: JobContext) -> dict[str, Any]:
        ctx.check_cancelled()
        raw_prompt = req.prompt.strip()
        sent_prompt = raw_prompt
        was_translated = False
        if req.auto_translate_en and raw_prompt:
            ctx.update(progress=12, message="正在实时翻译提示词为英文…")
            tr = translate_prompt_to_english(raw_prompt, media_type="video")
            sent_prompt = tr["english"]
            was_translated = bool(tr["translated"])

        ctx.check_cancelled()
        engine = GeminiVideoEngine(api_key=api_key, base_url=base_url, model=OMNI_VIDEO_MODEL)
        result = engine.generate(
            sent_prompt,
            video_out,
            mode=mode,
            resolution=res,
            aspect_ratio=aspect,
            duration_sec=req.duration_sec,
            reference_images=ref_files if ref_files else None,
            source_video_path=src_vid,
            source_video_uri=safe_vid_uri,
            previous_interaction_id=req.previous_interaction_id if mode in ("edit", "extend") else None,
            on_progress=lambda p, msg: ctx.update(progress=p, message=msg),
            check_cancelled=ctx.check_cancelled,
        )

        ctx.check_cancelled()
        ctx.begin_commit()
        turn = {
            "id": run_id,
            "kind": "video",
            "mode": mode,
            "model": result.model,
            "model_label": "Omni 1.2 Flash",
            "prompt": raw_prompt,
            "translated_prompt": sent_prompt if was_translated else "",
            "was_translated": was_translated,
            "reference_urls": [_to_output_url(p) for p in ref_files],
            "reference_paths": [str(p) for p in ref_files],
            "video_url": _to_output_url(video_out),
            "video_path": str(video_out),
            "video_uri": result.video_uri,
            "resolution": result.resolution,
            "aspect_ratio": result.aspect_ratio,
            "duration_sec": result.duration_sec,
            "file_size_bytes": result.file_size_bytes,
            "interaction_id": result.interaction_id,
            "latency_ms": result.latency_ms,
            "notes": result.notes,
            "cost_estimate": result.metadata.get("cost_estimate") or cost_est,
            "charged_yuan": result.metadata.get("charged_yuan", ""),
            "balance_yuan": result.metadata.get("balance_yuan", ""),
            "created_at": _utc_now_iso(),
        }
        session = _ensure_session_and_append_turn(req.session_id, turn, default_title=raw_prompt)
        ctx.update(progress=100, message="视频生成完成", output_path=str(video_out))
        return {"status": "ok", "session_id": session["id"], "turn": turn}

    job = get_job_manager().submit_job(
        name=f"Omni 视频 · {res} {req.duration_sec}s",
        category="nano_banana_video",
        fn=_worker,
    )
    return {
        "status": "accepted",
        "job_id": job.get("job_id") or job.get("id"),
        "cost_estimate": cost_est,
        "output_path": str(video_out),
    }


@router.post("/send-to-stage10")
def post_send_to_stage10(req: SendToStage10Request) -> dict[str, Any]:
    """Push a Nano Banana render into Stage 10 Before/After swipe comparison & Stage 15 gallery."""
    src_path = _resolve_allowed_media_path(req.image_path, label="画室图像")
    aigc_dir = get_writable_output_dir() / "aigc"
    aigc_dir.mkdir(parents=True, exist_ok=True)

    dst_name = f"nb_handoff_{int(time.time())}_{src_path.name}"
    dst_path = aigc_dir / dst_name
    shutil.copy2(src_path, dst_path)
    public_url = f"/output/aigc/{dst_name}"

    slot = "before" if req.slot == "before" else "after"
    overrides = (
        {"before_url": public_url, "before_image_url": public_url}
        if slot == "before"
        else {"after_url": public_url, "after_image_url": public_url}
    )
    payload = _build_before_after_payload(plot_name=req.plot_name, overrides=overrides)
    save_stage_output("10", SK.BEFORE_AFTER, payload)
    return {
        "status": "ok",
        "slot": slot,
        "image_url": public_url,
        "before_after": payload,
    }

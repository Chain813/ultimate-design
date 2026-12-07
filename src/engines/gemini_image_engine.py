"""Google Gemini Native Image Generation Engine (Interactions REST API).

Supports:
- `gemini-nano-banana-2.1` (default balanced workhorse)
- `gemini-3-pro-image` (high-precision architectural detailing & text rendering)

Modes:
- `gis_guided`: Locks road redlines, block footprints, and massing hierarchy using a GIS white-model/depth/canny diagram.
- `photo_guided`: Renovates an uploaded streetview or site photograph while preserving perspective.
- `text_only`: Pure text-to-image urban design concept generation (bilingual Chinese/English).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from io import BytesIO
import logging
import os
from pathlib import Path
import time
from typing import Any
import uuid

from PIL import Image
import requests

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting

logger = logging.getLogger("ultimateDESIGN.engines.gemini_image")

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
DEFAULT_GEMINI_IMAGE_MODEL = "gemini-nano-banana-2.1"
API_REVISION_HEADER = "2026-05-20"

GEMINI_IMAGE_MODELS: tuple[dict[str, str], ...] = (
    {
        "id": "gemini-nano-banana-2.1",
        "label": "标准主力 · Gemini Nano Banana 2.1（推荐，速度快且宽幅无拼缝）",
        "short_label": "Gemini Nano Banana 2.1",
        "tier": "balanced",
    },
    {
        "id": "gemini-3-pro-image",
        "label": "终期精绘 · Gemini 3 Pro Image（复杂立面细节与中文字牌最强，1K/2K 同价）",
        "short_label": "Gemini 3 Pro Image",
        "tier": "pro",
    },
)

SUPPORTED_ASPECT_RATIOS = {"16:9", "4:3", "1:1", "3:4", "9:16"}
SUPPORTED_IMAGE_SIZES = {"1K", "2K"}

_DEPRECATED_MODEL_PREFIXES = (
    "gemini-3.1-flash-lite-image",
    "gemini-3.1-flash-image",
    "gemini-2.5-",
    "gemini-2.0-",
    "gemini-1.5-",
)


class GeminiImageError(RuntimeError):
    """Human-readable error raised when Gemini image generation fails."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str = "gemini_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


@dataclass
class GeminiImageResult:
    """Normalized output from Gemini native image generation."""

    image: Image.Image
    model: str
    interaction_id: str = ""
    generation_mode: str = "gis_guided"
    aspect_ratio: str = "16:9"
    image_size: str = "1K"
    latency_ms: int = 0
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def resolve_gemini_image_model(model: str | None) -> str:
    """Return a supported current Nano Banana model ID, auto-upgrading deprecated names."""
    raw = (model or "").strip()
    if not raw:
        return DEFAULT_GEMINI_IMAGE_MODEL
    lowered = raw.lower()
    if any(lowered == p or lowered.startswith(p) for p in _DEPRECATED_MODEL_PREFIXES):
        return DEFAULT_GEMINI_IMAGE_MODEL
    return raw


def get_gemini_model_short_label(model: str | None) -> str:
    """Return concise UI display label for a Gemini image model."""
    resolved = resolve_gemini_image_model(model)
    for item in GEMINI_IMAGE_MODELS:
        if item["id"] == resolved:
            return item["short_label"]
    return resolved


def normalize_gemini_root_url(base_url: str | None) -> str:
    """Return normalized scheme+host root URL without trailing `/v1beta/interactions`."""
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return DEFAULT_GEMINI_BASE_URL
    for suffix in ("/v1beta/interactions", "/v1/interactions", "/v1beta", "/v1"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)].rstrip("/")
            break
    return raw or DEFAULT_GEMINI_BASE_URL


def normalize_gemini_interactions_url(base_url: str | None) -> str:
    """Normalize a user-provided Gemini Base URL to the official Interactions endpoint."""
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return f"{DEFAULT_GEMINI_BASE_URL}/v1beta/interactions"
    if raw.endswith("/interactions"):
        return raw
    if raw.endswith("/v1") or raw.endswith("/v1beta"):
        return f"{raw}/interactions"
    return f"{raw}/v1beta/interactions"


def get_configured_gemini_api_key() -> str:
    """Read effective Gemini API key from environment or user settings."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and not env_key.startswith("YOUR_"):
        return env_key
    cfg_key = str(get_effective_setting("GEMINI_API_KEY", "") or "").strip()
    if cfg_key and not cfg_key.startswith("YOUR_") and "****" not in cfg_key:
        return cfg_key
    return ""


def is_gemini_image_configured() -> bool:
    """Return True when a non-placeholder Gemini API key is configured."""
    return bool(get_configured_gemini_api_key())


def _encode_reference_image(
    source: Path | str | Image.Image | bytes,
    *,
    max_dim_limit: int = 2048,
    max_bytes_soft: int = 2_400_000,
) -> tuple[str, str]:
    """Load, validate, cap max dimension, and return `(base64_str, mime_type)`."""
    if isinstance(source, Image.Image):
        img = source.copy()
    elif isinstance(source, (bytes, bytearray)):
        img = Image.open(BytesIO(source))
    else:
        p = Path(source)
        if not p.exists():
            raise GeminiImageError(f"参考底图文件不存在：{p}", code="missing_reference")
        with Image.open(p) as opened:
            img = opened.copy()

    img = img.convert("RGB")
    max_dim = max(img.size)
    if max_dim > max_dim_limit:
        scale = float(max_dim_limit) / float(max_dim)
        new_size = (max(64, int(img.width * scale)), max(64, int(img.height * scale)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    buf = BytesIO()
    img.save(buf, format="PNG")
    raw_bytes = buf.getvalue()
    mime_type = "image/png"
    if len(raw_bytes) > max_bytes_soft:
        jpg_buf = BytesIO()
        img.save(jpg_buf, format="JPEG", quality=90, optimize=True)
        raw_bytes = jpg_buf.getvalue()
        mime_type = "image/jpeg"
    return base64.b64encode(raw_bytes).decode("ascii"), mime_type


def _build_urban_planning_prompt(
    prompt: str,
    generation_mode: str,
    has_reference: bool,
    *,
    verbatim_prompt: bool = False,
    strict_reference: bool = True,
    refine_mode: bool = False,
) -> str:
    """Compose image prompt; supports full verbatim passthrough, iterative refine, or optional spatial anchoring."""
    clean_prompt = (prompt or "").strip() or "现代宜居历史街区微更新城市设计效果图，温暖自然光影，建筑摄影写实风格"
    if refine_mode and has_reference:
        return (
            "基于所附第 1 张当前效果图进行局部微调，保持未提及的构图、透视与主体场景一致，仅按以下要求修改：\n"
            f"{clean_prompt}"
        )
    if verbatim_prompt:
        if not has_reference or generation_mode == "text_only" or not strict_reference:
            return clean_prompt
        if generation_mode == "photo_guided":
            return f"保持所附参考图片的主体构图、道路透视与空间尺度，按以下要求进行重绘：\n{clean_prompt}"
        return f"严格保持所附参考底图的建筑位置、道路红线、体量高度比例与透视视角，按以下要求进行渲染：\n{clean_prompt}"

    if not has_reference or generation_mode == "text_only":
        return (
            "Generate a high-resolution, photorealistic urban planning and architectural design visualization "
            "(strictly realistic architectural scale, human-friendly public space, no watermarks or deformed geometry):\n"
            f"{clean_prompt}"
        )
    if generation_mode == "photo_guided":
        return (
            "以所附现状实景照片为基础进行【城市微更新方案改造效果图】生成：请严格保留原照片中的街道透视关系、道路宽度与主体建筑边界，"
            "按照以下城乡规划改造方案对建筑立面材质、首层活力界面、慢行铺装与街道绿化进行写实化更新重绘（严禁透视畸变或违章超高加建）：\n"
            f"{clean_prompt}"
        )
    return (
        "以所附 GIS 空间体块底图（三维白模/深度/线稿）作为刚性空间骨架约束生成【城乡规划写实建筑效果图】：请严格锁定参考底图中的道路红线走向、"
        "街廓边界、建筑基底位置、体量高低层次与镜头鸟瞰/人视透视角度，将其深化渲染为真实材质、丰富景观植栽与自然光影的高品质规划效果图：\n"
        f"{clean_prompt}"
    )


def _extract_image_and_notes(resp_json: dict[str, Any]) -> tuple[bytes | None, str]:
    """Extract base64-decoded image bytes and optional model notes from Interactions API JSON."""
    notes: list[str] = []
    image_b64: str | None = None

    steps = resp_json.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            content = step.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                b_type = block.get("type")
                if b_type == "text" and block.get("text"):
                    notes.append(str(block["text"]).strip())
                elif b_type == "image" and block.get("data"):
                    image_b64 = str(block["data"])

    if not image_b64:
        out_img = resp_json.get("output_image")
        if isinstance(out_img, dict) and out_img.get("data"):
            image_b64 = str(out_img["data"])

    if not image_b64:
        return None, "\n".join(notes).strip()

    # Strip optional data URL prefix if returned by custom gateways
    if "," in image_b64 and image_b64.lstrip().startswith("data:image"):
        image_b64 = image_b64.split(",", 1)[1]

    return base64.b64decode(image_b64), "\n".join(notes).strip()


def _extract_api_error_detail(resp: requests.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if body.get("message"):
                return str(body["message"])
    except Exception:
        pass
    return (resp.text or "").strip()[:240]


class GeminiImageEngine:
    """Client for Google Gemini native image generation via Interactions REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 95.0,
    ) -> None:
        self.api_key = (api_key if api_key is not None else get_configured_gemini_api_key()).strip()
        raw_base = (
            base_url
            if base_url is not None
            else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        )
        self.base_url = str(raw_base or DEFAULT_GEMINI_BASE_URL).strip()
        raw_model = (
            model
            if model is not None
            else get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
        )
        self.model = resolve_gemini_image_model(raw_model)
        self.timeout = timeout

    def generate(
        self,
        prompt: str,
        *,
        reference_image: Path | str | Image.Image | bytes | None = None,
        reference_images: list[Path | str | Image.Image | bytes] | None = None,
        generation_mode: str = "gis_guided",
        aspect_ratio: str = "16:9",
        image_size: str = "1K",
        previous_interaction_id: str | None = None,
        verbatim_prompt: bool = False,
        strict_reference: bool = True,
        refine_mode: bool = False,
    ) -> GeminiImageResult:
        """Generate or edit an image via Gemini Interactions API (supports up to 4 reference images)."""
        if not self.api_key:
            raise GeminiImageError(
                "尚未配置 Google Gemini API Key，请在右上角「系统设置」中填入密钥后重试。",
                code="missing_api_key",
            )

        safe_aspect = aspect_ratio if aspect_ratio in SUPPORTED_ASPECT_RATIOS else "16:9"
        safe_size = image_size.upper() if image_size and image_size.upper() in SUPPORTED_IMAGE_SIZES else "1K"

        all_refs: list[Path | str | Image.Image | bytes] = []
        seen_paths: set[str] = set()
        for item in ([reference_image] if reference_image is not None else []) + list(reference_images or []):
            if item is None:
                continue
            if isinstance(item, (Path, str)):
                norm = str(Path(item))
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
            all_refs.append(item)
            if len(all_refs) >= 4:
                break

        has_ref = bool(all_refs) and (generation_mode != "text_only" or refine_mode)

        final_text = _build_urban_planning_prompt(
            prompt,
            generation_mode,
            has_ref,
            verbatim_prompt=verbatim_prompt,
            strict_reference=strict_reference,
            refine_mode=refine_mode,
        )
        input_blocks: list[dict[str, Any]] = [{"type": "text", "text": final_text}]

        if has_ref:
            per_dim = 2048 if len(all_refs) == 1 else (1536 if len(all_refs) == 2 else 1280)
            per_bytes = 2_400_000 if len(all_refs) == 1 else max(900_000, 4_200_000 // len(all_refs))
            for ref_item in all_refs:
                b64_data, mime_type = _encode_reference_image(
                    ref_item,
                    max_dim_limit=per_dim,
                    max_bytes_soft=per_bytes,
                )
                input_blocks.append(
                    {
                        "type": "image",
                        "mime_type": mime_type,
                        "data": b64_data,
                    }
                )

        payload: dict[str, Any] = {
            "model": self.model,
            "input": input_blocks,
            "response_format": {
                "type": "image",
                "mime_type": "image/png",
                "aspect_ratio": safe_aspect,
                "image_size": safe_size,
            },
        }
        if previous_interaction_id:
            payload["previous_interaction_id"] = previous_interaction_id

        endpoint = normalize_gemini_interactions_url(self.base_url)
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
            "Api-Revision": API_REVISION_HEADER,
            "Idempotency-Key": f"desk_{uuid.uuid4().hex}",
        }

        t0 = time.perf_counter()
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=self.timeout)
        except requests.Timeout as exc:
            raise GeminiImageError(
                "连接 Gemini 生图服务超时，请检查网络代理或自定义网关地址是否可达。",
                code="timeout",
            ) from exc
        except requests.RequestException as exc:
            raise GeminiImageError(
                f"无法连接 Gemini 生图服务（请检查网络/代理或 Base URL 配置）：{exc}",
                code="network_error",
            ) from exc

        latency_ms = int((time.perf_counter() - t0) * 1000)

        if resp.status_code == 402:
            detail = _extract_api_error_detail(resp)
            raise GeminiImageError(
                detail or "生图账户余额不足，请前往中转充值站随充随用后重试。",
                status_code=402,
                code="insufficient_balance",
            )
        if resp.status_code in (401, 403):
            detail = _extract_api_error_detail(resp)
            raise GeminiImageError(
                f"生图密钥无效或权限不足（HTTP {resp.status_code}）：{detail or '请核对密钥配置'}",
                status_code=resp.status_code,
                code="auth_error",
            )
        if resp.status_code == 429:
            detail = _extract_api_error_detail(resp)
            raise GeminiImageError(
                f"Gemini 生图请求过于频繁或免费配额已达上限（HTTP 429）：{detail or '请稍后再试'}",
                status_code=429,
                code="rate_limit",
            )
        if resp.status_code >= 400:
            detail = _extract_api_error_detail(resp)
            raise GeminiImageError(
                f"Gemini 生图接口返回异常（HTTP {resp.status_code}）：{detail or '请求参数或模型不可用'}",
                status_code=resp.status_code,
                code="http_error",
            )

        try:
            resp_json = resp.json()
        except Exception as exc:
            raise GeminiImageError("Gemini 接口返回了非 JSON 响应，请检查自定义 Base URL 是否正确。", code="bad_json") from exc

        img_bytes, notes = _extract_image_and_notes(resp_json)
        if not img_bytes:
            hint = f"（模型说明：{notes[:120]}）" if notes else ""
            raise GeminiImageError(
                f"Gemini 本次响应未包含图像数据，请尝试换用更具体的规划场景描述{hint}。",
                code="empty_image",
            )

        try:
            with Image.open(BytesIO(img_bytes)) as decoded:
                pil_img = decoded.convert("RGB").copy()
        except Exception as exc:
            raise GeminiImageError(f"解析 Gemini 生成图像失败：{exc}", code="decode_error") from exc

        interaction_id = str(resp_json.get("id", "") or "")
        resp_headers = getattr(resp, "headers", None) or {}
        charged_yuan = str(resp_headers.get("X-UD-Charged-Yuan", "") or "").strip()
        balance_yuan = str(resp_headers.get("X-UD-Balance-Yuan", "") or "").strip()
        meta_dict: dict[str, Any] = {
            "provider": "gemini",
            "model": self.model,
            "model_label": get_gemini_model_short_label(self.model),
            "interaction_id": interaction_id,
            "generation_mode": generation_mode if has_ref else "text_only",
            "aspect_ratio": safe_aspect,
            "image_size": safe_size,
            "latency_ms": latency_ms,
        }
        if charged_yuan:
            meta_dict["charged_yuan"] = charged_yuan
        if balance_yuan:
            meta_dict["balance_yuan"] = balance_yuan
        return GeminiImageResult(
            image=pil_img,
            model=self.model,
            interaction_id=interaction_id,
            generation_mode=generation_mode if has_ref else "text_only",
            aspect_ratio=safe_aspect,
            image_size=safe_size,
            latency_ms=latency_ms,
            notes=notes,
            metadata=meta_dict,
        )


def probe_gemini_image_connection(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Lightweight, zero-cost connectivity & API key check against Gemini model metadata endpoint."""
    eff_key = (api_key if api_key is not None else get_configured_gemini_api_key()).strip()
    eff_model = resolve_gemini_image_model(
        model
        if model is not None
        else get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )
    root_url = normalize_gemini_root_url(
        base_url
        if base_url is not None
        else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
    )

    if not eff_key:
        return {
            "status": "unconfigured",
            "ok": False,
            "reachable": False,
            "provider": "gemini",
            "model": eff_model,
            "latency_ms": 0,
            "message": "尚未填写 Gemini API Key（未配置时系统会自动使用离线概念合成或本地 SD）",
        }

    probe_url = f"{root_url}/v1beta/models/{eff_model}"
    headers = {
        "x-goog-api-key": eff_key,
        "Api-Revision": API_REVISION_HEADER,
    }
    t0 = time.perf_counter()
    try:
        resp = requests.get(probe_url, headers=headers, timeout=timeout)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            bal_text = ""
            bal_val = ""
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("balance_yuan") is not None:
                    bal_val = str(body["balance_yuan"])
                    bal_text = f"，当前可用余额 ¥{bal_val}"
            except Exception:
                pass
            return {
                "status": "ok",
                "ok": True,
                "reachable": True,
                "provider": "gemini",
                "model": eff_model,
                "balance_yuan": bal_val,
                "latency_ms": latency_ms,
                "message": f"连接成功！{get_gemini_model_short_label(eff_model)} 已就绪{bal_text}（{latency_ms} ms）",
            }
        if resp.status_code in (401, 403):
            detail = _extract_api_error_detail(resp)
            return {
                "status": "auth_error",
                "ok": False,
                "reachable": True,
                "provider": "gemini",
                "model": eff_model,
                "latency_ms": latency_ms,
                "message": f"API Key 无效或未开通权限（HTTP {resp.status_code}）：{detail or '请检查密钥'}",
            }
        if resp.status_code == 404:
            # Model ID might not have metadata route exposed on custom reverse proxies while /v1beta/interactions works
            return {
                "status": "ok",
                "ok": True,
                "reachable": True,
                "provider": "gemini",
                "model": eff_model,
                "latency_ms": latency_ms,
                "message": f"已连通网关 {root_url}（{latency_ms} ms），可直接进行生图测试",
            }
        detail = _extract_api_error_detail(resp)
        return {
            "status": "error",
            "ok": False,
            "reachable": True,
            "provider": "gemini",
            "model": eff_model,
            "latency_ms": latency_ms,
            "message": f"网关返回 HTTP {resp.status_code}：{detail or '请检查代理配置'}",
        }
    except requests.RequestException as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "status": "unreachable",
            "ok": False,
            "reachable": False,
            "provider": "gemini",
            "model": eff_model,
            "latency_ms": latency_ms,
            "message": f"无法连接 {root_url}（若在国内直连，请开启系统代理或填写自定义反代 Base URL）：{exc}",
        }

"""Google Gemini Native Image Generation Engine (Interactions REST API).

Supports active official December 2026 Nano Banana models:
- `gemini-nano-banana-3` (Flagship default: 1K-8K, hard mask inpaint, upscale, transparent RGBA, layered SVG, layer decomposition, search grounding)
- `gemini-3.1-flash-lite-image` (Nano Banana 2 Lite: fast 1K draft)

Backward-compatible with existing Stage 15 callers (`gis_guided`, `photo_guided`, `text_only`).
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass, field
from io import BytesIO
import logging
import math
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
import uuid

import requests

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting

if TYPE_CHECKING:
    from PIL import Image

logger = logging.getLogger("ultimateDESIGN.engines.gemini_image")

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
URBAN_DRAW_RELAY_HOSTS: frozenset[str] = frozenset(
    {
        "draw.239020.xyz",
        "draw.jiyan.ink",
    }
)
URBAN_DRAW_MICRO_PER_YUAN = 10_000
_MICRO_DIGITS_RE = re.compile(r"[0-9]{1,16}")
_MAX_SAFE_MICRO = 2**53 - 1
DEFAULT_GEMINI_IMAGE_MODEL = "gemini-nano-banana-3"
STUDIO_DEFAULT_IMAGE_MODEL = "gemini-nano-banana-3"
API_REVISION_HEADER = "2026-05-20"
USD_TO_CNY_REF = 7.25

GEMINI_IMAGE_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "gemini-nano-banana-3",
        "label": "Nano Banana 3 · 旗舰全能（1K–8K / 蒙版重绘 / 透明通道 / 超分 / SVG / 拆层）",
        "short_label": "Nano Banana 3",
        "tier": "flagship",
        "resolutions": ("1K", "2K", "4K", "8K"),
        "max_refs": 14,
        "thinking_levels": ("minimal", "medium", "high"),
        "default_thinking": "medium",
        "capabilities": (
            "generate",
            "inpaint",
            "transparent",
            "segment",
            "upscale",
            "svg_layering",
            "layer_decompose",
            "search_grounding",
        ),
        "pricing_usd": {"1K": 0.0336, "2K": 0.0504, "4K": 0.1130, "8K": 0.3402},
        "tokens": {"1K": 1120, "2K": 1680, "4K": 3780, "8K": 11340},
        "supports_search_grounding": True,
    },
    {
        "id": "gemini-3.1-flash-lite-image",
        "label": "Nano Banana 2 Lite · 极速 1K（低延迟快速草图）",
        "short_label": "Nano Banana 2 Lite",
        "tier": "lite",
        "resolutions": ("1K",),
        "max_refs": 14,
        "thinking_levels": ("minimal", "high"),
        "default_thinking": "minimal",
        "capabilities": ("generate",),
        "pricing_usd": {"1K": 0.0336},
        "tokens": {"1K": 1120},
        "supports_search_grounding": False,
    },
)

SUPPORTED_ASPECT_RATIOS_ORDERED: tuple[str, ...] = (
    "16:9",
    "4:3",
    "3:2",
    "5:4",
    "1:1",
    "4:5",
    "2:3",
    "3:4",
    "9:16",
    "21:9",
    "4:1",
    "1:4",
    "8:1",
    "1:8",
)
SUPPORTED_ASPECT_RATIOS = set(SUPPORTED_ASPECT_RATIOS_ORDERED)
SUPPORTED_IMAGE_SIZES = {"1K", "2K", "4K", "8K"}
SUPPORTED_STUDIO_MODES = {
    "generate",
    "inpaint",
    "transparent",
    "segment",
    "upscale",
    "svg_layering",
    "layer_decompose",
}
SUPPORTED_BACKGROUNDS = {"auto", "opaque", "transparent"}
SUPPORTED_THINKING_LEVELS = {"minimal", "medium", "high"}

_DEPRECATED_MODEL_PREFIXES = (
    "gemini-nano-banana-2",
    "gemini-3-pro-image",
    "gemini-3.1-flash-image",
    "gemini-2.5-",
    "gemini-2.0-",
    "gemini-1.5-",
)


class GeminiImageError(RuntimeError):
    """Human-readable error raised when Gemini image generation fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "gemini_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details: dict[str, Any] = dict(details or {})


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
    extra_images: list[Image.Image] = field(default_factory=list)
    svg_content: str = ""
    has_alpha: bool = False
    search_suggestions_html: str = ""
    citations: list[dict[str, str]] = field(default_factory=list)


def resolve_gemini_image_model(model: str | None) -> str:
    """Return a supported current Nano Banana model ID, auto-upgrading deprecated names."""
    raw = (model or "").strip()
    if not raw:
        return DEFAULT_GEMINI_IMAGE_MODEL
    lowered = raw.lower()
    if any(lowered == p or lowered.startswith(p) for p in _DEPRECATED_MODEL_PREFIXES):
        return DEFAULT_GEMINI_IMAGE_MODEL
    return raw


def get_gemini_model_spec(model: str | None) -> dict[str, Any]:
    """Return the structured registry entry for `model`, falling back to Nano Banana 3."""
    resolved = resolve_gemini_image_model(model)
    for item in GEMINI_IMAGE_MODELS:
        if item["id"] == resolved:
            return item
    return GEMINI_IMAGE_MODELS[0]


def get_gemini_model_short_label(model: str | None) -> str:
    """Return concise UI display label for a Gemini image model."""
    resolved = resolve_gemini_image_model(model)
    for item in GEMINI_IMAGE_MODELS:
        if item["id"] == resolved:
            return str(item["short_label"])
    return resolved


def estimate_gemini_image_cost(
    model: str | None,
    image_size: str = "1K",
    *,
    mode: str = "generate",
    expected_layers: int = 1,
    search_grounding: bool = False,
) -> dict[str, Any]:
    """Return official December 2026 standard USD & reference CNY pricing estimate."""
    spec = get_gemini_model_spec(model)
    resolutions = tuple(spec.get("resolutions") or ("1K",))
    norm_size = (image_size or "1K").upper()
    if norm_size not in resolutions:
        norm_size = resolutions[-1] if norm_size in SUPPORTED_IMAGE_SIZES else resolutions[0]

    pricing_map: dict[str, float] = spec.get("pricing_usd") or {"1K": 0.0336}
    tokens_map: dict[str, int] = spec.get("tokens") or {"1K": 1120}

    unit_usd = float(pricing_map.get(norm_size, pricing_map.get("1K", 0.0336)))
    unit_tokens = int(tokens_map.get(norm_size, tokens_map.get("1K", 1120)))
    multiplier = max(1, min(6, int(expected_layers))) if mode == "layer_decompose" else 1
    total_usd = round(unit_usd * multiplier, 4)
    total_cny = round(total_usd * USD_TO_CNY_REF, 2)
    batch_usd = round(total_usd * 0.5, 4)
    batch_cny = round(batch_usd * USD_TO_CNY_REF, 2)

    notes: list[str] = []
    if mode == "layer_decompose":
        notes.append(f"约 {multiplier} 层，按实际返回图层数计费")
    elif mode == "svg_layering":
        notes.append("含 SVG 代码与预览图")
    if search_grounding and spec.get("supports_search_grounding"):
        notes.append("搜索接地月免 5000 次，超出 $14/千次")

    return {
        "model": spec["id"],
        "image_size": norm_size,
        "mode": mode,
        "tokens": unit_tokens * multiplier,
        "usd": total_usd,
        "cny_ref": total_cny,
        "batch_usd": batch_usd,
        "batch_cny_ref": batch_cny,
        "unit_label": f"{norm_size} · 约 ${total_usd:.4f} (¥{total_cny:.2f})",
        "note": "；".join(notes),
    }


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


_DEVICE_TOKEN_PROVIDER: Callable[[str], str] | None = None


def register_urban_draw_device_token_provider(provider: Callable[[str], str] | None) -> None:
    """Register an in-memory provider returning a host-scoped UrbanDraw device token."""
    global _DEVICE_TOKEN_PROVIDER
    _DEVICE_TOKEN_PROVIDER = provider


def is_urban_draw_relay(base_url: str | None = "", api_key: str = "") -> bool:
    """Return True if targeting an UrbanDraw relay host or using a `ud_live_` / `ud_dev_` token."""
    key_clean = str(api_key or "").strip()
    if key_clean.startswith(("ud_live_", "ud_dev_")):
        return True
    raw = str(base_url or "").strip()
    if not raw:
        return False
    normalized = normalize_gemini_root_url(raw)
    try:
        parsed = urlsplit(normalized)
        if not parsed.scheme and not parsed.netloc:
            parsed = urlsplit(f"https://{normalized}")
        if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
            return False
        hostname = (parsed.hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    return hostname in URBAN_DRAW_RELAY_HOSTS


def get_configured_gemini_api_key() -> str:
    """Read effective manual Gemini API key from environment or user settings (never returns device token)."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and not env_key.startswith("YOUR_"):
        return env_key
    cfg_key = str(get_effective_setting("GEMINI_API_KEY", "") or "").strip()
    if cfg_key and not cfg_key.startswith("YOUR_") and "****" not in cfg_key:
        return cfg_key
    return ""


def resolve_gemini_api_key_for_url(base_url: str | None = None) -> str:
    """Resolve effective credential for `base_url`.

    - On UrbanDraw relay hosts: prefers active in-memory UrbanDraw device token (`ud_dev_`)
      when connected, otherwise falls back to manually configured Gemini API key.
    - On non-relay hosts: NEVER attaches the UrbanDraw device token; uses manual key only.
    """
    raw_base = (
        base_url
        if base_url is not None
        else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
    )
    target_base = str(raw_base or DEFAULT_GEMINI_BASE_URL).strip()
    if is_urban_draw_relay(target_base):
        provider = _DEVICE_TOKEN_PROVIDER
        if provider is not None:
            try:
                dev_token = str(provider(target_base) or "").strip()
                if dev_token:
                    return dev_token
            except Exception:
                pass
    return get_configured_gemini_api_key()


def is_gemini_image_configured(base_url: str | None = None) -> bool:
    """Return True when a non-placeholder Gemini key or active UrbanDraw device session is ready."""
    return bool(resolve_gemini_api_key_for_url(base_url))


def _load_pil_image(source: Path | str | Image.Image | bytes) -> Image.Image:
    from PIL import Image

    if isinstance(source, Image.Image):
        return source.copy()
    if isinstance(source, (bytes, bytearray)):
        with Image.open(BytesIO(source)) as opened:
            return opened.copy()
    p = Path(source)
    if not p.exists():
        raise GeminiImageError(f"参考底图文件不存在：{p}", code="missing_reference")
    with Image.open(p) as opened:
        return opened.copy()


def _encode_reference_image_with_size(
    source: Path | str | Image.Image | bytes,
    *,
    max_dim_limit: int = 2048,
    max_bytes_soft: int = 2_400_000,
    preserve_alpha: bool = False,
) -> tuple[str, str, int, int]:
    """Load, validate, optionally resize, and return `(base64_str, mime_type, width, height)`."""
    from PIL import Image

    img = _load_pil_image(source)
    has_alpha = preserve_alpha and (img.mode in ("RGBA", "LA") or "transparency" in img.info)
    img = img.convert("RGBA" if has_alpha else "RGB")

    max_dim = max(img.size)
    if max_dim > max_dim_limit:
        scale = float(max_dim_limit) / float(max_dim)
        new_size = (max(64, int(img.width * scale)), max(64, int(img.height * scale)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    buf = BytesIO()
    img.save(buf, format="PNG")
    raw_bytes = buf.getvalue()
    mime_type = "image/png"
    if not has_alpha and len(raw_bytes) > max_bytes_soft:
        jpg_buf = BytesIO()
        img.convert("RGB").save(jpg_buf, format="JPEG", quality=90, optimize=True)
        raw_bytes = jpg_buf.getvalue()
        mime_type = "image/jpeg"
    return base64.b64encode(raw_bytes).decode("ascii"), mime_type, img.width, img.height


def _encode_reference_image(
    source: Path | str | Image.Image | bytes,
    *,
    max_dim_limit: int = 2048,
    max_bytes_soft: int = 2_400_000,
) -> tuple[str, str]:
    """Load, validate, cap max dimension, and return `(base64_str, mime_type)`."""
    b64_data, mime_type, _, _ = _encode_reference_image_with_size(
        source,
        max_dim_limit=max_dim_limit,
        max_bytes_soft=max_bytes_soft,
        preserve_alpha=False,
    )
    return b64_data, mime_type


def _encode_binary_mask(
    source: Path | str | Image.Image | bytes,
    target_size: tuple[int, int],
) -> tuple[str, str]:
    """Align mask image to `target_size` and binarize to crisp white(255=edit)/black(0=keep) PNG."""
    from PIL import Image

    mask_img = _load_pil_image(source)
    if mask_img.size != target_size:
        mask_img = mask_img.resize(target_size, Image.Resampling.NEAREST)
    if mask_img.mode in ("RGBA", "LA"):
        alpha = mask_img.getchannel("A")
        luma = mask_img.convert("L")
        # Support either white-on-black opaque masks or painted strokes on transparent canvas
        alpha_extrema = alpha.getextrema()
        if alpha_extrema[0] < 250:
            gray = alpha
        else:
            gray = luma
    else:
        gray = mask_img.convert("L")

    binary = gray.point(lambda px: 255 if px >= 128 else 0, mode="L").convert("RGB")
    buf = BytesIO()
    binary.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii"), "image/png"


def _normalize_ref_path_key(item: Any) -> str | None:
    if not isinstance(item, (Path, str)):
        return None
    p = Path(item)
    try:
        if p.exists():
            return str(p.resolve())
    except OSError:
        pass
    return str(p)


def _build_urban_planning_prompt(
    prompt: str,
    generation_mode: str,
    has_reference: bool,
    *,
    verbatim_prompt: bool = False,
    strict_reference: bool = True,
    refine_mode: bool = False,
    style_anchor_index: int | None = None,
) -> str:
    """Compose image prompt; supports full verbatim passthrough, iterative refine, style anchor, or optional spatial anchoring."""
    clean_prompt = (prompt or "").strip() or "现代宜居历史街区微更新城市设计效果图，温暖自然光影，建筑摄影写实风格"
    if refine_mode and has_reference:
        return (
            "基于所附第 1 张当前效果图进行局部微调，保持未提及的构图、透视与主体场景一致，仅按以下要求修改：\n"
            f"{clean_prompt}"
        )
    if has_reference and style_anchor_index == 1:
        return (
            "请严格保持第 1 张参考底图的空间透视、道路红线与建筑体量，同时完全继承第 2 张【方案风格锚点图】的建筑立面材质、色彩体系、光影氛围与植被风格，确保同方案多视角视觉统一：\n"
            f"{clean_prompt}"
        )
    if not has_reference and style_anchor_index == 0:
        return (
            "请完全继承所附【方案风格锚点图】的建筑立面材质、色彩体系、光影氛围与植被风格，按以下视角与内容生成同一方案的新画面：\n"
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


def _strip_data_url(raw_b64: str) -> str:
    if "," in raw_b64 and raw_b64.lstrip().startswith("data:"):
        return raw_b64.split(",", 1)[1]
    return raw_b64


def _looks_like_svg_text(txt: str) -> bool:
    head = txt[:256].lower()
    return "<svg" in head and "</svg>" in txt.lower()


def _looks_like_svg_bytes(raw: bytes) -> bool:
    head = raw.lstrip()[:256].lower()
    return b"<svg" in head and b"</svg>" in raw.lower()


def _extract_outputs_from_response(
    resp_json: dict[str, Any],
) -> tuple[list[bytes], str, str, str, list[dict[str, str]]]:
    """Extract all raster images, optional SVG markup, text notes, and Google Search grounding metadata."""
    notes: list[str] = []
    images: list[bytes] = []
    svg_content = ""
    search_suggestions_html = ""
    citations: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _collect_search_meta(obj: Any) -> None:
        nonlocal search_suggestions_html
        if not isinstance(obj, dict):
            return
        for key in ("rendered_content", "renderedContent", "search_suggestions", "searchSuggestions"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip() and not search_suggestions_html:
                search_suggestions_html = val.strip()
            elif isinstance(val, dict):
                _collect_search_meta(val)
        entry = obj.get("search_entry_point") or obj.get("searchEntryPoint")
        if isinstance(entry, dict):
            _collect_search_meta(entry)
        for list_key in ("results", "grounding_chunks", "groundingChunks", "sources"):
            items = obj.get(list_key)
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    web = item.get("web") if isinstance(item.get("web"), dict) else item
                    url = str(web.get("url") or web.get("uri") or "").strip()
                    title = str(web.get("title") or web.get("domain") or url).strip()
                    if url and url.lower().startswith(("http://", "https://")) and url not in seen_urls:
                        seen_urls.add(url)
                        citations.append({"title": title, "url": url})

    steps = resp_json.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            step_type = step.get("type")
            content = step.get("content")
            if step_type in ("google_search_result", "tool_result"):
                _collect_search_meta(step)
                if isinstance(content, list):
                    for block in content:
                        _collect_search_meta(block)
                continue
            if step_type != "model_output" or not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                b_type = str(block.get("type") or "")
                mime = str(block.get("mime_type") or "").lower()
                if b_type == "text" and block.get("text"):
                    txt = str(block["text"]).strip()
                    if _looks_like_svg_text(txt) and not svg_content:
                        svg_content = txt
                    else:
                        notes.append(txt)
                elif b_type == "google_search_result":
                    _collect_search_meta(block)
                elif b_type == "image" and block.get("data"):
                    raw_b64 = _strip_data_url(str(block["data"]))
                    decoded = base64.b64decode(raw_b64)
                    if mime == "image/svg+xml" or _looks_like_svg_bytes(decoded):
                        if not svg_content:
                            svg_content = decoded.decode("utf-8", errors="replace")
                    else:
                        images.append(decoded)
                elif mime == "image/svg+xml" and block.get("data") and not svg_content:
                    decoded = base64.b64decode(_strip_data_url(str(block["data"])))
                    svg_content = decoded.decode("utf-8", errors="replace")

    if not images:
        out_img = resp_json.get("output_image")
        if isinstance(out_img, dict) and out_img.get("data"):
            raw_b64 = _strip_data_url(str(out_img["data"]))
            decoded = base64.b64decode(raw_b64)
            mime = str(out_img.get("mime_type") or "").lower()
            if mime == "image/svg+xml" or _looks_like_svg_bytes(decoded):
                if not svg_content:
                    svg_content = decoded.decode("utf-8", errors="replace")
            else:
                images.append(decoded)

    _collect_search_meta(resp_json.get("grounding_metadata") or resp_json.get("groundingMetadata"))

    return images, svg_content, "\n".join(notes).strip(), search_suggestions_html, citations


def _extract_image_and_notes(resp_json: dict[str, Any]) -> tuple[bytes | None, str]:
    """Backward-compatible single-image extractor."""
    images, _, notes, _, _ = _extract_outputs_from_response(resp_json)
    return (images[-1] if images else None), notes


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


def _micro_to_yuan_2dp(raw: Any) -> str | None:
    """Convert a non-negative 极研 micro_yuan integer (10,000 = ¥1.00) to a 2dp yuan string."""
    if type(raw) is int:
        val = raw
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not _MICRO_DIGITS_RE.fullmatch(cleaned):
            return None
        val = int(cleaned)
    else:
        return None
    if val < 0 or val > _MAX_SAFE_MICRO:
        return None
    cents = (val + (URBAN_DRAW_MICRO_PER_YUAN // 200)) // (URBAN_DRAW_MICRO_PER_YUAN // 100)
    yuan, rem = divmod(cents, 100)
    return f"{yuan}.{rem:02d}"


def _extract_402_details(
    resp: requests.Response,
    detail_text: str = "",
    *,
    on_relay: bool = False,
) -> dict[str, Any]:
    """Extract structured prehold / balance fields from HTTP 402 responses."""
    info: dict[str, Any] = {}
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error") if isinstance(body.get("error"), dict) else {}
            for src in (body, err):
                for key in (
                    "balance_yuan",
                    "required_yuan",
                    "prehold_yuan",
                    "required_prehold_yuan",
                    "shortfall_yuan",
                    "balance_micro",
                    "required_micro",
                    "prehold_micro",
                ):
                    if src.get(key) is not None and key not in info:
                        info[key] = src[key]
                code_val = src.get("code")
                if code_val and "upstream_code" not in info:
                    info["upstream_code"] = str(code_val)
    except Exception:
        pass
    if "required_prehold_yuan" not in info:
        if info.get("prehold_yuan") is not None:
            info["required_prehold_yuan"] = str(info["prehold_yuan"])
        elif info.get("required_yuan") is not None:
            info["required_prehold_yuan"] = str(info["required_yuan"])
        elif on_relay:
            for micro_key in ("prehold_micro", "required_micro"):
                converted = _micro_to_yuan_2dp(info.get(micro_key))
                if converted is not None:
                    info["required_prehold_yuan"] = converted
                    break
    if "required_prehold_yuan" not in info and detail_text:
        m = re.search(r"(?:预冻结|预扣|本次需|需要|需)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)", detail_text)
        if m:
            info["required_prehold_yuan"] = m.group(1)
    if "balance_yuan" not in info and on_relay:
        converted_bal = _micro_to_yuan_2dp(info.get("balance_micro"))
        if converted_bal is not None:
            info["balance_yuan"] = converted_bal
    if "balance_yuan" not in info and detail_text:
        m = re.search(r"(?:当前余额|当前|余额)\s*[¥￥]\s*([0-9]+(?:\.[0-9]+)?)", detail_text)
        if m:
            info["balance_yuan"] = m.group(1)
    return info


def _decode_pil_output(img_bytes: bytes, *, preserve_alpha: bool) -> tuple[Image.Image, bool]:
    from PIL import Image

    with Image.open(BytesIO(img_bytes)) as decoded:
        has_alpha = decoded.mode in ("RGBA", "LA") or "transparency" in decoded.info
        if preserve_alpha and has_alpha:
            return decoded.convert("RGBA").copy(), True
        if has_alpha:
            return decoded.convert("RGBA").copy(), True
        return decoded.convert("RGB").copy(), False


class GeminiImageEngine:
    """Client for Google Gemini native image generation via Interactions REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 180.0,
    ) -> None:
        raw_base = (
            base_url
            if base_url is not None
            else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
        )
        self.base_url = str(raw_base or DEFAULT_GEMINI_BASE_URL).strip()
        self.api_key = (
            api_key if api_key is not None else resolve_gemini_api_key_for_url(self.base_url)
        ).strip()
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
        style_anchor_image: Path | str | Image.Image | bytes | None = None,
        generation_mode: str = "gis_guided",
        aspect_ratio: str = "16:9",
        image_size: str = "1K",
        previous_interaction_id: str | None = None,
        verbatim_prompt: bool = False,
        strict_reference: bool = True,
        refine_mode: bool = False,
        studio_mode: str = "generate",
        mask_image: Path | str | Image.Image | bytes | None = None,
        background: str | None = None,
        thinking_level: str | None = None,
        enable_search_grounding: bool = False,
        layer_count: int | None = None,
        preserve_alpha: bool = False,
        idempotency_key: str | None = None,
        on_received: Callable[[str, list[bytes], str], None] | None = None,
    ) -> GeminiImageResult:
        """Generate, edit, inpaint, upscale, segment, decompose, or synthesize SVG via Interactions API."""
        if not self.api_key:
            raise GeminiImageError(
                "尚未配置 Google Gemini API Key，请在右上角「系统设置」中填入密钥后重试。",
                code="missing_api_key",
            )

        spec = get_gemini_model_spec(self.model)
        capabilities = set(spec.get("capabilities") or ("generate",))
        supported_res = tuple(spec.get("resolutions") or ("1K", "2K"))
        supported_thinking = set(spec.get("thinking_levels") or ())
        max_refs = int(spec.get("max_refs") or 14)

        norm_studio_mode = studio_mode if studio_mode in SUPPORTED_STUDIO_MODES else "generate"
        if norm_studio_mode != "generate" and norm_studio_mode not in capabilities:
            raise GeminiImageError(
                f"当前模型 {spec['short_label']} 不支持「{norm_studio_mode}」模式，请切换至 Nano Banana 3。",
                status_code=422,
                code="unsupported_capability",
            )

        safe_aspect = aspect_ratio if aspect_ratio in SUPPORTED_ASPECT_RATIOS else "16:9"
        requested_size = (image_size or "1K").upper()
        if requested_size not in SUPPORTED_IMAGE_SIZES:
            requested_size = "1K"
        if requested_size not in supported_res:
            if norm_studio_mode == "upscale":
                raise GeminiImageError(
                    f"模型 {spec['short_label']} 不支持 {requested_size} 分辨率。",
                    status_code=422,
                    code="unsupported_resolution",
                )
            safe_size = supported_res[-1]
        else:
            safe_size = requested_size

        all_refs: list[Path | str | Image.Image | bytes] = []
        seen_paths: set[str] = set()
        for item in ([reference_image] if reference_image is not None else []) + list(reference_images or []):
            if item is None:
                continue
            if isinstance(item, str) and not item.strip():
                continue
            norm = _normalize_ref_path_key(item)
            if norm is not None:
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
            all_refs.append(item)
            if len(all_refs) >= max_refs:
                break

        input_blocks: list[dict[str, Any]] = []
        response_format: dict[str, Any] = {
            "type": "image",
            "mime_type": "image/png",
        }
        generation_config: dict[str, Any] = {}
        payload: dict[str, Any] = {"model": self.model}
        req_timeout = self.timeout
        want_alpha = preserve_alpha
        anchor_used = False
        on_relay = is_urban_draw_relay(self.base_url, self.api_key)
        # 极研 enforces store: false on images, so previous_interaction_id cannot be chained on relay.
        eff_prev_id = "" if on_relay else str(previous_interaction_id or "").strip()

        if norm_studio_mode == "upscale":
            if not all_refs:
                raise GeminiImageError("无损超分必须提供一张待放大的原图。", status_code=422, code="missing_reference")
            if safe_size == "1K":
                safe_size = "2K"
            src_img = _load_pil_image(all_refs[0])
            if safe_size == "8K":
                patches = math.ceil(src_img.width / 32) * math.ceil(src_img.height / 32)
                if patches < 1900:
                    raise GeminiImageError(
                        f"8K 超分要求原图达到 2K 及以上分辨率（当前 {src_img.width}×{src_img.height}），请先超分至 2K 再升 8K。",
                        status_code=422,
                        code="upscale_input_too_small",
                    )
            b64_data, mime_type, _, _ = _encode_reference_image_with_size(
                src_img,
                max_dim_limit=4096,
                max_bytes_soft=8_000_000,
                preserve_alpha=True,
            )
            # Official rule: image-only input (no text), omit aspect_ratio
            input_blocks = [{"type": "image", "mime_type": mime_type, "data": b64_data}]
            response_format["image_size"] = safe_size
            generation_config["image_config"] = {"task": "upscale"}
            req_timeout = max(req_timeout, 300.0)
            want_alpha = True

        elif norm_studio_mode == "inpaint":
            if not all_refs:
                raise GeminiImageError("局部蒙版重绘必须提供原图。", status_code=422, code="missing_reference")
            if mask_image is None:
                raise GeminiImageError("局部蒙版重绘必须提供涂抹蒙版。", status_code=422, code="missing_mask")
            base_b64, base_mime, base_w, base_h = _encode_reference_image_with_size(
                all_refs[0],
                max_dim_limit=2048,
                max_bytes_soft=3_200_000,
                preserve_alpha=False,
            )
            mask_b64, mask_mime = _encode_binary_mask(mask_image, (base_w, base_h))
            input_blocks.append(
                {
                    "type": "image",
                    "mime_type": base_mime,
                    "data": base_b64,
                    "annotations": [{"type": "image_metadata", "reference_type": "base_image"}],
                }
            )
            input_blocks.append(
                {
                    "type": "image",
                    "mime_type": mask_mime,
                    "data": mask_b64,
                    "annotations": [{"type": "image_metadata", "reference_type": "mask"}],
                }
            )
            for extra_ref in all_refs[1:]:
                r_b64, r_mime, _, _ = _encode_reference_image_with_size(
                    extra_ref,
                    max_dim_limit=1280,
                    max_bytes_soft=1_200_000,
                )
                input_blocks.append({"type": "image", "mime_type": r_mime, "data": r_b64})
            clean_text = (prompt or "").strip() or "Edit only the masked region cleanly."
            input_blocks.append({"type": "text", "text": clean_text})
            payload["response_modalities"] = ["text", "image"]
            response_format["aspect_ratio"] = safe_aspect
            response_format["image_size"] = safe_size
            req_timeout = max(req_timeout, 300.0)

        elif norm_studio_mode == "svg_layering":
            clean_text = (prompt or "").strip()
            if not clean_text:
                raise GeminiImageError("矢量 SVG 生成需要输入画面描述。", status_code=422, code="missing_prompt")
            input_blocks.append({"type": "text", "text": clean_text})
            for ref_item in all_refs[:4]:
                r_b64, r_mime, _, _ = _encode_reference_image_with_size(ref_item, max_dim_limit=1536, max_bytes_soft=1_500_000)
                input_blocks.append({"type": "image", "mime_type": r_mime, "data": r_b64})
            # Official rule: single-turn only (no previous_interaction_id) and no tools
            payload["response_modalities"] = ["text", "image"]
            response_format["aspect_ratio"] = safe_aspect
            response_format["image_size"] = safe_size if safe_size in ("1K", "2K") else "1K"
            generation_config["image_config"] = {"task": "svg_layering"}
            req_timeout = max(req_timeout, 300.0)

        elif norm_studio_mode == "layer_decompose":
            clean_text = (prompt or "").strip()
            count = max(3, min(6, int(layer_count or 4)))
            if all_refs and not clean_text:
                clean_text = f"Decompose this image into {count} distinct registered RGBA layers (background layer first, then foreground elements)."
            elif not clean_text:
                raise GeminiImageError("拆层生成需要输入画面描述或参考图。", status_code=422, code="missing_prompt")
            elif str(count) not in clean_text and "layer" not in clean_text.lower() and "层" not in clean_text:
                clean_text = f"{clean_text}\nDecompose output into {count} registered layers (opaque background first, transparent RGBA foreground layers on top)."
            input_blocks.append({"type": "text", "text": clean_text})
            for ref_item in all_refs[:6]:
                r_b64, r_mime, _, _ = _encode_reference_image_with_size(ref_item, max_dim_limit=1536, max_bytes_soft=1_600_000)
                input_blocks.append({"type": "image", "mime_type": r_mime, "data": r_b64})
            # Official rule: background MUST be auto/omitted (never transparent) & thinking_level=high
            response_format["aspect_ratio"] = safe_aspect
            response_format["image_size"] = safe_size
            response_format["background"] = "auto"
            generation_config["thinking_level"] = "high"
            req_timeout = max(req_timeout, 300.0)
            want_alpha = True

        else:
            has_geometry_ref = bool(all_refs) and (
                generation_mode != "text_only" or refine_mode or norm_studio_mode in ("transparent", "segment")
            )
            effective_refs: list[Path | str | Image.Image | bytes] = list(all_refs) if has_geometry_ref else []
            anchor_attached_at: int | None = None
            clean_anchor = (
                None
                if (
                    style_anchor_image is None
                    or (isinstance(style_anchor_image, str) and not style_anchor_image.strip())
                )
                else style_anchor_image
            )
            if norm_studio_mode == "generate" and clean_anchor is not None:
                anchor_key = _normalize_ref_path_key(clean_anchor)
                if has_geometry_ref:
                    base_key = _normalize_ref_path_key(effective_refs[0])
                    is_same_as_base = (
                        (anchor_key is not None and base_key is not None and anchor_key == base_key)
                        or (clean_anchor is effective_refs[0])
                        or (
                            isinstance(clean_anchor, bytes)
                            and isinstance(effective_refs[0], bytes)
                            and clean_anchor == effective_refs[0]
                        )
                    )
                    if not is_same_as_base and max_refs >= 2:
                        remaining_refs: list[Path | str | Image.Image | bytes] = []
                        for extra_ref in effective_refs[1:]:
                            extra_key = _normalize_ref_path_key(extra_ref)
                            if (
                                (anchor_key is not None and extra_key is not None and anchor_key == extra_key)
                                or (extra_ref is clean_anchor)
                                or (
                                    isinstance(clean_anchor, bytes)
                                    and isinstance(extra_ref, bytes)
                                    and clean_anchor == extra_ref
                                )
                            ):
                                continue
                            remaining_refs.append(extra_ref)
                        effective_refs = [effective_refs[0], clean_anchor, *remaining_refs][:max_refs]
                        anchor_attached_at = 1
                        anchor_used = True
                elif max_refs >= 1:
                    effective_refs = [clean_anchor]
                    anchor_attached_at = 0
                    anchor_used = True

            final_text = _build_urban_planning_prompt(
                prompt,
                generation_mode,
                has_geometry_ref,
                verbatim_prompt=verbatim_prompt or norm_studio_mode in ("transparent", "segment"),
                strict_reference=strict_reference,
                refine_mode=refine_mode,
                style_anchor_index=anchor_attached_at,
            )
            input_blocks.append({"type": "text", "text": final_text})

            if effective_refs:
                n_refs = len(effective_refs)
                per_dim = 2048 if n_refs == 1 else (1536 if n_refs <= 2 else (1280 if n_refs <= 5 else 1024))
                per_bytes = 2_400_000 if n_refs == 1 else max(500_000, 5_600_000 // n_refs)
                for ref_item in effective_refs:
                    b64_data, mime_type = _encode_reference_image(
                        ref_item,
                        max_dim_limit=per_dim,
                        max_bytes_soft=per_bytes,
                    )
                    input_blocks.append({"type": "image", "mime_type": mime_type, "data": b64_data})

            response_format["aspect_ratio"] = safe_aspect
            response_format["image_size"] = safe_size

            eff_bg = background if background in SUPPORTED_BACKGROUNDS else None
            if norm_studio_mode in ("transparent", "segment"):
                eff_bg = "transparent"
            if eff_bg and "transparent" in capabilities:
                response_format["background"] = eff_bg
                if eff_bg == "transparent":
                    response_format["mime_type"] = "image/png"
                    want_alpha = True
            if norm_studio_mode in ("transparent", "segment") or eff_bg == "transparent":
                req_timeout = max(req_timeout, 240.0)

        if eff_prev_id and norm_studio_mode not in ("upscale", "svg_layering"):
            payload["previous_interaction_id"] = eff_prev_id

        # Thinking level (when supported and not already locked by layer_decompose)
        if (
            thinking_level in SUPPORTED_THINKING_LEVELS
            and thinking_level in supported_thinking
            and "thinking_level" not in generation_config
            and norm_studio_mode != "upscale"
        ):
            generation_config["thinking_level"] = thinking_level

        # Google Search Grounding (never with svg_layering or upscale)
        if (
            enable_search_grounding
            and spec.get("supports_search_grounding")
            and norm_studio_mode not in ("svg_layering", "upscale")
        ):
            payload["tools"] = [{"type": "google_search", "search_types": ["web_search", "image_search"]}]

        payload["input"] = input_blocks
        payload["response_format"] = response_format
        if generation_config:
            payload["generation_config"] = generation_config

        if safe_size in ("2K", "4K", "8K"):
            req_timeout = max(req_timeout, 240.0)

        endpoint = normalize_gemini_interactions_url(self.base_url)
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
            "Api-Revision": API_REVISION_HEADER,
            "Idempotency-Key": idempotency_key or f"desk_{uuid.uuid4().hex}",
        }

        t0 = time.perf_counter()
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=req_timeout)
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
            fallback_msg = "账户余额不足，请先在极研充值后重试。" if on_relay else "账户余额不足，请充值后重试。"
            raise GeminiImageError(
                detail or fallback_msg,
                status_code=402,
                code="insufficient_balance",
                details=_extract_402_details(resp, detail, on_relay=on_relay),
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
                f"Gemini 生图请求过于频繁或配额已达上限（HTTP 429）：{detail or '请稍后再试'}",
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

        raw_images, svg_content, notes, search_html, citations = _extract_outputs_from_response(resp_json)

        # Checkpoint the actual provider bytes before expensive 4K/8K decoding.
        # Match the primary/layers ordering returned below; never repeat the POST.
        if on_received is not None and raw_images:
            ordered = raw_images if norm_studio_mode == "layer_decompose" else raw_images[-1:] + raw_images[:-1]
            on_received(str(resp_json.get("id") or ""), ordered, svg_content)

        decoded_images: list[Image.Image] = []
        any_alpha = False
        for raw_bytes in raw_images:
            try:
                pil_im, im_alpha = _decode_pil_output(raw_bytes, preserve_alpha=want_alpha)
                decoded_images.append(pil_im)
                any_alpha = any_alpha or im_alpha
            except Exception as exc:
                raise GeminiImageError(f"解析 Gemini 生成图像失败：{exc}", code="decode_error") from exc

        if not decoded_images:
            if svg_content:
                # Edge case: SVG returned without raster preview
                from PIL import Image

                decoded_images.append(Image.new("RGBA", (1024, 576), (245, 245, 247, 255)))
            else:
                hint = f"（模型说明：{notes[:120]}）" if notes else ""
                raise GeminiImageError(
                    f"Gemini 本次响应未包含图像数据，请尝试补充更具体的画面描述{hint}。",
                    code="empty_image",
                )

        if norm_studio_mode == "layer_decompose":
            primary_img = decoded_images[0]
            extra_imgs = decoded_images[1:]
        else:
            primary_img = decoded_images[-1]
            extra_imgs = decoded_images[:-1]

        interaction_id = str(resp_json.get("id", "") or "")
        resp_headers = getattr(resp, "headers", None) or {}
        charged_yuan = str(resp_headers.get("X-UD-Charged-Yuan", "") or "").strip()
        balance_yuan = str(resp_headers.get("X-UD-Balance-Yuan", "") or "").strip()

        eff_gen_mode = norm_studio_mode if norm_studio_mode != "generate" else (
            generation_mode if (bool(all_refs) and (generation_mode != "text_only" or refine_mode)) else "text_only"
        )
        cost_est = estimate_gemini_image_cost(
            self.model,
            safe_size,
            mode=norm_studio_mode,
            expected_layers=len(decoded_images),
            search_grounding=enable_search_grounding,
        )
        meta_dict: dict[str, Any] = {
            "provider": "gemini",
            "model": self.model,
            "model_label": get_gemini_model_short_label(self.model),
            "interaction_id": interaction_id,
            "generation_mode": eff_gen_mode,
            "studio_mode": norm_studio_mode,
            "aspect_ratio": safe_aspect,
            "image_size": safe_size,
            "latency_ms": latency_ms,
            "has_alpha": any_alpha,
            "layer_count": len(decoded_images),
            "has_svg": bool(svg_content),
            "has_style_anchor": bool(anchor_used),
            "cost_estimate": cost_est,
        }
        if charged_yuan:
            meta_dict["charged_yuan"] = charged_yuan
        if balance_yuan:
            meta_dict["balance_yuan"] = balance_yuan

        return GeminiImageResult(
            image=primary_img,
            model=self.model,
            interaction_id=interaction_id,
            generation_mode=eff_gen_mode,
            aspect_ratio=safe_aspect,
            image_size=safe_size,
            latency_ms=latency_ms,
            notes=notes,
            metadata=meta_dict,
            extra_images=extra_imgs,
            svg_content=svg_content,
            has_alpha=any_alpha,
            search_suggestions_html=search_html,
            citations=citations,
        )


def probe_gemini_image_connection(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Lightweight, zero-cost connectivity & API key check against Gemini model metadata endpoint."""
    root_url = normalize_gemini_root_url(
        base_url
        if base_url is not None
        else get_effective_setting("GEMINI_API_BASE_URL", DEFAULT_SETTINGS["GEMINI_API_BASE_URL"])
    )
    eff_key = (api_key if api_key is not None else resolve_gemini_api_key_for_url(root_url)).strip()
    eff_model = resolve_gemini_image_model(
        model
        if model is not None
        else get_effective_setting("GEMINI_IMAGE_MODEL", DEFAULT_SETTINGS["GEMINI_IMAGE_MODEL"])
    )

    if not eff_key:
        return {
            "status": "unconfigured",
            "ok": False,
            "reachable": False,
            "provider": "gemini",
            "model": eff_model,
            "latency_ms": 0,
            "message": "尚未配置云端生图服务（请在「设置」中一键登录极研账号或填写个人 API Key）",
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

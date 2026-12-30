"""Google Gemini Omni 1.2 Flash Video Generation & Editing Engine (Interactions REST API).

Supports official `gemini-omni-1.2-flash` capabilities over pure HTTP REST:
- Text-to-video, image-to-video, first/last frame interpolation (3-10s), subject reference (up to 6 images)
- Multi-turn conversational video editing (`previous_interaction_id` or uploaded MP4 <= 15s)
- Video extension (+3-10s per turn, up to 30s total)
- 360p / 720p / 1080p / 4k (24 fps + native audio), 16:9 & 9:16
- Automatic URI delivery + `/v1beta/files/{id}` polling & streaming download for large/high-res videos
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import time
from typing import Any
import uuid

import requests

from src.config.user_settings import DEFAULT_SETTINGS, get_effective_setting
from src.engines.gemini_image_engine import (
    DEFAULT_GEMINI_BASE_URL,
    USD_TO_CNY_REF,
    _encode_reference_image,
    _extract_402_details,
    _extract_api_error_detail,
    _strip_data_url,
    get_configured_gemini_api_key,
    is_urban_draw_relay,
    normalize_gemini_interactions_url,
    normalize_gemini_root_url,
    resolve_gemini_api_key_for_url,
)

logger = logging.getLogger("ultimateDESIGN.engines.gemini_video")

OMNI_VIDEO_MODEL = "gemini-omni-1.2-flash"
SUPPORTED_VIDEO_RESOLUTIONS: tuple[str, ...] = ("360p", "720p", "1080p", "4k")
SUPPORTED_VIDEO_ASPECT_RATIOS: tuple[str, ...] = ("16:9", "9:16")
SUPPORTED_VIDEO_MODES: tuple[str, ...] = (
    "text_to_video",
    "image_to_video",
    "first_last_frame",
    "reference_to_video",
    "edit",
    "extend",
)

# Official November 2026 token consumption & pricing ($12.00 / 1M output video tokens)
OMNI_VIDEO_TOKENS_PER_SEC: dict[str, int] = {
    "360p": 1931,
    "720p": 5792,
    "1080p": 8688,
    "4k": 17376,
}
OMNI_VIDEO_USD_PER_1M = 12.00

OMNI_VIDEO_MODEL_SPEC: dict[str, Any] = {
    "id": OMNI_VIDEO_MODEL,
    "label": "Gemini Omni 1.2 Flash（360p–4K / 3–15s / 原生音效 / 多轮改视频）",
    "short_label": "Omni 1.2 Flash",
    "resolutions": SUPPORTED_VIDEO_RESOLUTIONS,
    "aspect_ratios": SUPPORTED_VIDEO_ASPECT_RATIOS,
    "modes": SUPPORTED_VIDEO_MODES,
    "max_refs": 6,
    "duration_min": 3,
    "duration_max": 15,
    "interpolation_duration_max": 10,
    "extension_duration_max": 10,
    "pricing_usd_per_sec": {
        res: round(tok * OMNI_VIDEO_USD_PER_1M / 1_000_000.0, 4)
        for res, tok in OMNI_VIDEO_TOKENS_PER_SEC.items()
    },
    "paid_tier_only": True,
}


class GeminiVideoError(RuntimeError):
    """Human-readable error raised when Gemini Omni video generation fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "omni_video_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details: dict[str, Any] = dict(details or {})


@dataclass
class GeminiVideoResult:
    """Normalized output from Gemini Omni 1.2 Flash video generation."""

    video_path: Path
    model: str = OMNI_VIDEO_MODEL
    interaction_id: str = ""
    video_uri: str = ""
    mode: str = "text_to_video"
    resolution: str = "360p"
    aspect_ratio: str = "16:9"
    duration_sec: int = 5
    latency_ms: int = 0
    file_size_bytes: int = 0
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def estimate_omni_video_cost(resolution: str = "360p", duration_sec: int = 5) -> dict[str, Any]:
    """Return official USD & reference CNY estimate for Omni 1.2 Flash video output."""
    res = (resolution or "360p").lower()
    if res not in OMNI_VIDEO_TOKENS_PER_SEC:
        res = "360p"
    dur = max(3, min(15, int(duration_sec or 5)))
    tok_per_s = OMNI_VIDEO_TOKENS_PER_SEC[res]
    total_tokens = tok_per_s * dur
    usd = round(total_tokens * OMNI_VIDEO_USD_PER_1M / 1_000_000.0, 4)
    cny = round(usd * USD_TO_CNY_REF, 2)
    return {
        "model": OMNI_VIDEO_MODEL,
        "resolution": res,
        "duration_sec": dur,
        "tokens": total_tokens,
        "usd_per_sec": round(tok_per_s * OMNI_VIDEO_USD_PER_1M / 1_000_000.0, 4),
        "usd": usd,
        "cny_ref": cny,
        "unit_label": f"{res} · {dur}s · 约 ${usd:.2f} (¥{cny:.2f})",
        "note": "含 24fps 原生音效；仅 Paid Tier",
    }


def _extract_video_payload(resp_json: dict[str, Any]) -> tuple[bytes | None, str, str]:
    """Extract inline MP4 bytes, optional file URI, and text notes from Interactions REST JSON."""
    notes: list[str] = []
    video_b64: str | None = None
    video_uri = ""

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
                b_type = str(block.get("type") or "")
                if b_type == "text" and block.get("text"):
                    notes.append(str(block["text"]).strip())
                elif b_type == "video":
                    if block.get("data"):
                        video_b64 = str(block["data"])
                    if block.get("uri"):
                        video_uri = str(block["uri"]).strip()

    out_vid = resp_json.get("output_video")
    if isinstance(out_vid, dict):
        if not video_b64 and out_vid.get("data"):
            video_b64 = str(out_vid["data"])
        if not video_uri and out_vid.get("uri"):
            video_uri = str(out_vid["uri"]).strip()

    raw_bytes = base64.b64decode(_strip_data_url(video_b64)) if video_b64 else None
    return raw_bytes, video_uri, "\n".join(notes).strip()


_SAFE_FILE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _extract_file_id(file_uri: str) -> str:
    clean = (file_uri or "").strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if "/files/" in clean:
        candidate = clean.split("/files/", 1)[1].split(":", 1)[0]
    elif clean.startswith("files/"):
        candidate = clean.split("files/", 1)[1].split(":", 1)[0]
    else:
        candidate = clean.rsplit("/", 1)[-1]
    if not _SAFE_FILE_ID_RE.match(candidate) or ".." in candidate:
        raise GeminiVideoError(f"非法的视频文件标识：{file_uri[:80]}", status_code=400, code="invalid_file_uri")
    return candidate


class GeminiVideoEngine:
    """REST client for Google Gemini Omni 1.2 Flash video generation and editing."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = OMNI_VIDEO_MODEL,
        timeout: float = 360.0,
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
        self.model = (model or OMNI_VIDEO_MODEL).strip()
        self.timeout = timeout

    def download_uri(
        self,
        file_uri: str,
        output_path: Path,
        *,
        on_progress: Callable[[int, str], None] | None = None,
        check_cancelled: Callable[[], None] | None = None,
        poll_timeout: float = 300.0,
    ) -> int:
        root_url = normalize_gemini_root_url(self.base_url)
        file_id = _extract_file_id(file_uri)
        status_url = f"{root_url}/v1beta/files/{file_id}"
        download_url = f"{root_url}/v1beta/files/{file_id}:download?alt=media"
        headers = {"x-goog-api-key": self.api_key}

        deadline = time.monotonic() + poll_timeout
        while True:
            if check_cancelled:
                check_cancelled()
            resp = requests.get(status_url, headers=headers, timeout=30.0)
            if resp.status_code >= 400:
                detail = _extract_api_error_detail(resp)
                raise GeminiVideoError(
                    f"查询视频文件状态失败（HTTP {resp.status_code}）：{detail}",
                    status_code=resp.status_code,
                    code="uri_poll_error",
                )
            info = resp.json() if resp.content else {}
            state = str(info.get("state") or "").upper()
            if state == "ACTIVE" or not state:
                break
            if state == "FAILED":
                raise GeminiVideoError("服务端视频渲染任务失败。", code="uri_render_failed")
            if time.monotonic() > deadline:
                raise GeminiVideoError("等待服务端生成视频超时。", code="uri_poll_timeout")
            if on_progress:
                on_progress(75, "视频云端封装中…")
            time.sleep(2.5)

        if check_cancelled:
            check_cancelled()
        if on_progress:
            on_progress(86, "正在下载视频文件…")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.with_suffix(".mp4.tmp")
        written = 0
        try:
            with requests.get(download_url, headers=headers, stream=True, timeout=180.0) as dl:
                if dl.status_code >= 400:
                    detail = _extract_api_error_detail(dl)
                    raise GeminiVideoError(
                        f"下载视频文件失败（HTTP {dl.status_code}）：{detail}",
                        status_code=dl.status_code,
                        code="uri_download_error",
                    )
                with open(tmp_path, "wb") as fh:
                    for chunk in dl.iter_content(chunk_size=128 * 1024):
                        if check_cancelled:
                            check_cancelled()
                        if chunk:
                            fh.write(chunk)
                            written += len(chunk)
            tmp_path.replace(output_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        return written

    def generate(
        self,
        prompt: str,
        output_path: Path,
        *,
        mode: str = "text_to_video",
        resolution: str = "360p",
        aspect_ratio: str = "16:9",
        duration_sec: int = 5,
        reference_images: list[Path | str] | None = None,
        source_video_path: Path | str | None = None,
        source_video_uri: str | None = None,
        previous_interaction_id: str | None = None,
        use_uri_delivery: bool | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        check_cancelled: Callable[[], None] | None = None,
        idempotency_key: str | None = None,
        on_file_ready: Callable[[str, str], None] | None = None,
    ) -> GeminiVideoResult:
        """Generate, interpolate, edit, or extend video via `gemini-omni-1.2-flash`."""
        if not self.api_key:
            raise GeminiVideoError(
                "尚未配置 Google Gemini API Key，请在右上角「系统设置」中填入密钥后重试。",
                code="missing_api_key",
            )

        norm_mode = mode if mode in SUPPORTED_VIDEO_MODES else "text_to_video"
        norm_res = (resolution or "360p").lower()
        if norm_res not in SUPPORTED_VIDEO_RESOLUTIONS:
            norm_res = "360p"
        norm_aspect = aspect_ratio if aspect_ratio in SUPPORTED_VIDEO_ASPECT_RATIOS else "16:9"
        dur = int(duration_sec or 5)

        if dur < 3 or dur > 15:
            raise GeminiVideoError("视频时长需在 3 到 15 秒之间。", status_code=422, code="invalid_duration")
        if norm_mode == "first_last_frame" and dur > 10:
            raise GeminiVideoError("首尾帧插值最长支持 10 秒。", status_code=422, code="invalid_duration")
        if norm_mode == "extend" and dur > 10:
            raise GeminiVideoError("单轮视频续写最长支持 10 秒。", status_code=422, code="invalid_duration")

        refs = [p for p in (reference_images or []) if p]
        if len(refs) > 6:
            refs = refs[:6]

        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise GeminiVideoError("请输入视频画面描述。", status_code=422, code="missing_prompt")

        if norm_mode == "image_to_video" and len(refs) < 1:
            raise GeminiVideoError("图生视频模式至少需要 1 张参考图。", status_code=422, code="missing_reference")
        if norm_mode == "first_last_frame" and len(refs) < 2:
            raise GeminiVideoError("首尾帧插值模式需要同时提供首帧与尾帧两张图片。", status_code=422, code="missing_reference")
        if norm_mode in ("edit", "extend") and not (previous_interaction_id or source_video_path or source_video_uri):
            raise GeminiVideoError("视频编辑/续写需要选中已有视频或上传源视频。", status_code=422, code="missing_source_video")

        # Strict mode isolation: prevent cross-mode leakage of reference images or source videos
        if norm_mode == "text_to_video":
            refs = []
        eff_prev_id = previous_interaction_id if norm_mode in ("edit", "extend") else None
        eff_source_uri = source_video_uri if (norm_mode in ("edit", "extend") and not eff_prev_id) else None
        eff_source_path = source_video_path if (norm_mode in ("edit", "extend") and not eff_prev_id) else None

        is_relay = is_urban_draw_relay(self.base_url, self.api_key)

        # Build input blocks following official Omni 1.2 Flash REST schema (no deprecated tags)
        input_payload: Any
        if eff_prev_id and not refs:
            input_payload = clean_prompt
        else:
            blocks: list[dict[str, Any]] = []
            if eff_source_uri:
                _extract_file_id(eff_source_uri)
                blocks.append({"type": "video", "uri": eff_source_uri})
            elif eff_source_path:
                vp = Path(eff_source_path)
                if not vp.exists():
                    raise GeminiVideoError(f"源视频文件不存在：{vp}", status_code=422, code="missing_source_video")
                max_video_bytes = 10 * 1024 * 1024 if is_relay else 25 * 1024 * 1024
                if vp.stat().st_size > max_video_bytes:
                    if is_relay:
                        raise GeminiVideoError(
                            "当前云端生图站单次源视频上限约 10 MB（经编码传输），请压缩 MP4 或直接选用历史视频续写。",
                            status_code=422,
                            code="video_too_large",
                        )
                    raise GeminiVideoError("上传源视频不能超过 25 MB。", status_code=422, code="video_too_large")
                v_b64 = base64.b64encode(vp.read_bytes()).decode("ascii")
                blocks.append({"type": "video", "mime_type": "video/mp4", "data": v_b64})

            if refs:
                selected_refs = refs[:2] if norm_mode == "first_last_frame" else (refs[:1] if norm_mode == "image_to_video" else refs)
                per_dim = 1920 if len(selected_refs) <= 2 else 1280
                per_bytes = 2_000_000 if len(selected_refs) <= 2 else 1_000_000
                for ref_path in selected_refs:
                    b64_img, mime_img = _encode_reference_image(ref_path, max_dim_limit=per_dim, max_bytes_soft=per_bytes)
                    blocks.append({"type": "image", "mime_type": mime_img, "data": b64_img})

            if norm_mode == "first_last_frame":
                text_for_model = (
                    f"Use the first image as the opening frame and smoothly transition to the second image as the ending frame. {clean_prompt}"
                )
            else:
                text_for_model = clean_prompt
            blocks.append({"type": "text", "text": text_for_model})
            input_payload = blocks if len(blocks) > 1 else text_for_model

        want_uri = (
            use_uri_delivery
            if use_uri_delivery is not None
            else (is_relay or norm_res in ("1080p", "4k") or dur > 10)
        )
        response_format: dict[str, Any] = {
            "type": "video",
            "aspect_ratio": norm_aspect,
            "resolution": norm_res,
            "duration": f"{dur}s",
        }
        if want_uri:
            response_format["delivery"] = "uri"

        payload: dict[str, Any] = {
            "model": self.model,
            "input": input_payload,
            "response_format": response_format,
            "store": True,
        }
        if eff_prev_id:
            payload["previous_interaction_id"] = eff_prev_id

        # Official guidance: rely on natural-language role inference; only pass explicit task for edit/extend fallback
        if norm_mode in ("edit", "extend"):
            payload["generation_config"] = {"video_config": {"task": norm_mode}}

        endpoint = normalize_gemini_interactions_url(self.base_url)
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key or f"omni_{uuid.uuid4().hex}",
        }

        if check_cancelled:
            check_cancelled()
        if on_progress:
            on_progress(20, f"正在调用 {self.model} 生成 {norm_res} · {dur}s 视频…")

        t0 = time.perf_counter()
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=self.timeout)
        except requests.Timeout as exc:
            raise GeminiVideoError("视频生成请求超时，请稍后重试或先使用 360p/5s 测试。", code="timeout") from exc
        except requests.RequestException as exc:
            raise GeminiVideoError(f"无法连接视频生成服务：{exc}", code="network_error") from exc

        if resp.status_code == 402:
            detail = _extract_api_error_detail(resp)
            fallback_msg = "账户余额不足，请先在极研充值后重试。" if is_relay else "账户余额不足，请充值后重试。"
            raise GeminiVideoError(
                detail or fallback_msg,
                status_code=402,
                code="insufficient_balance",
                details=_extract_402_details(resp, detail, on_relay=is_relay),
            )
        if resp.status_code in (401, 403):
            detail = _extract_api_error_detail(resp)
            raise GeminiVideoError(f"密钥无效或未开通 Paid Tier（HTTP {resp.status_code}）：{detail}", status_code=resp.status_code, code="auth_error")
        if resp.status_code == 429:
            detail = _extract_api_error_detail(resp)
            raise GeminiVideoError(f"视频生成配额或频率受限（HTTP 429）：{detail}", status_code=429, code="rate_limit")
        if resp.status_code >= 400:
            detail = _extract_api_error_detail(resp)
            raise GeminiVideoError(f"Omni 视频接口返回异常（HTTP {resp.status_code}）：{detail}", status_code=resp.status_code, code="http_error")

        try:
            resp_json = resp.json()
        except Exception as exc:
            raise GeminiVideoError("视频接口返回了非 JSON 响应。", code="bad_json") from exc

        raw_bytes, video_uri, notes = _extract_video_payload(resp_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if raw_bytes:
            tmp_path = output_path.with_suffix(".mp4.tmp")
            tmp_path.write_bytes(raw_bytes)
            tmp_path.replace(output_path)
            file_size = len(raw_bytes)
        elif video_uri:
            # Persist a provider file handle, not a signed URL, before the first GET.
            if on_file_ready is not None:
                on_file_ready(str(resp_json.get("id") or ""), f"files/{_extract_file_id(video_uri)}")
            file_size = self.download_uri(
                video_uri,
                output_path,
                on_progress=on_progress,
                check_cancelled=check_cancelled,
            )
        else:
            hint = f"（{notes[:120]}）" if notes else ""
            raise GeminiVideoError(f"本次响应未包含视频数据{hint}。", code="empty_video")

        latency_ms = int((time.perf_counter() - t0) * 1000)
        interaction_id = str(resp_json.get("id", "") or "")
        resp_headers = getattr(resp, "headers", None) or {}
        charged_yuan = str(resp_headers.get("X-UD-Charged-Yuan", "") or "").strip()
        balance_yuan = str(resp_headers.get("X-UD-Balance-Yuan", "") or "").strip()
        cost_est = estimate_omni_video_cost(norm_res, dur)
        meta: dict[str, Any] = {
            "provider": "gemini",
            "model": self.model,
            "interaction_id": interaction_id,
            "video_uri": video_uri,
            "mode": norm_mode,
            "resolution": norm_res,
            "aspect_ratio": norm_aspect,
            "duration_sec": dur,
            "latency_ms": latency_ms,
            "file_size_bytes": file_size,
            "cost_estimate": cost_est,
        }
        if charged_yuan:
            meta["charged_yuan"] = charged_yuan
        if balance_yuan:
            meta["balance_yuan"] = balance_yuan

        return GeminiVideoResult(
            video_path=output_path,
            model=self.model,
            interaction_id=interaction_id,
            video_uri=video_uri,
            mode=norm_mode,
            resolution=norm_res,
            aspect_ratio=norm_aspect,
            duration_sec=dur,
            latency_ms=latency_ms,
            file_size_bytes=file_size,
            notes=notes,
            metadata=meta,
        )

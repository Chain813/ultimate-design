"""Multimodal AIGC render quality gate powered by Gemini Decision 2 (`gemini-decision-2`)."""

from __future__ import annotations

import base64
import logging
import os
from typing import Any

from src.engines.decision_client import DecisionClient, DecisionClientError

logger = logging.getLogger("ultimateDESIGN.engines.decision_aigc_gate")


def get_aigc_decision_mode() -> str:
    """Return active AIGC quality gate mode: 'off' (default), 'shadow', or 'active'."""
    raw = os.environ.get("UD_DECISION_AIGC_MODE", "off").strip().lower()
    if raw in ("shadow", "active"):
        return raw
    return "off"


def _detect_image_mime(image_bytes: bytes) -> str:
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def evaluate_render_quality(
    prompt: str,
    image_bytes: bytes,
    control_image_bytes: bytes | None = None,
    *,
    client: DecisionClient | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Evaluate generated planning rendering quality & distortion via Decision 2.

    Fails open on transport/gateway errors so rendering workflows never stall.
    """
    eff_mode = (mode or get_aigc_decision_mode()).strip().lower()
    if eff_mode not in ("shadow", "active"):
        return {
            "enabled": False,
            "mode": "off",
            "status": "skipped",
            "passed": True,
            "should_block": False,
        }

    if not image_bytes:
        return {
            "enabled": True,
            "mode": eff_mode,
            "status": "skipped",
            "passed": True,
            "should_block": False,
        }

    render_mime = _detect_image_mime(image_bytes)
    render_b64 = base64.b64encode(image_bytes).decode("ascii")

    input_blocks: list[dict[str, Any]] = [
        {"type": "text", "text": f"城市微更新规划生图提示词：{str(prompt or '').strip()[:1000]}"},
        {"type": "text", "text": "图 1：待验收 AIGC 渲染成图"},
        {"type": "image", "data": render_b64, "mime_type": render_mime},
    ]

    questions: dict[str, dict[str, Any]] = {
        "quality_score": {
            "type": "score",
            "instructions": "综合评估图 1 的建筑透视合理性、材质真实感、街区氛围与画面完整度（0-4 分制）。",
            "criteria": [
                "严重崩坏或无法辨认",
                "明显透视错误或结构瑕疵",
                "基本可用但细节一般",
                "构图稳定且风貌贴合",
                "建筑材质精细且空间比例极佳",
            ],
        },
        "has_distortion": {
            "type": "noul",
            "instructions": "图 1 是否存在明显结构扭曲、畸变建筑构件、伪影水印或混乱文字？",
        },
        "prompt_adherence": {
            "type": "noul",
            "instructions": "图 1 是否忠实遵循了输入提示词的核心设计元素与材质风貌要求？",
        },
    }

    if control_image_bytes:
        ctrl_mime = _detect_image_mime(control_image_bytes)
        ctrl_b64 = base64.b64encode(control_image_bytes).decode("ascii")
        input_blocks.append({"type": "text", "text": "图 2：参考底图 / 空间控制条件图"})
        input_blocks.append({"type": "image", "data": ctrl_b64, "mime_type": ctrl_mime})
        questions["control_adherence"] = {
            "type": "noul",
            "instructions": "图 1 的体块关系、道路透视和天际线轮廓是否与图 2 控制底图保持一致？",
        }

    try:
        dec_client = client or DecisionClient()
        resp = dec_client.decide(input_data=input_blocks, questions=questions)
    except (DecisionClientError, Exception) as exc:
        logger.warning("Decision 2 AIGC gate failed cleanly (fail-open): %s", exc)
        return {
            "enabled": True,
            "mode": eff_mode,
            "status": "error",
            "error": str(exc),
            "passed": True,
            "should_block": False,
        }

    q_score = float(resp.answers["quality_score"]["score"])
    distortion = float(resp.answers["has_distortion"]["noul"])
    adherence = float(resp.answers["prompt_adherence"]["noul"])
    passed = q_score >= 2.0 and distortion < 0.70 and adherence >= 0.45
    should_block = eff_mode == "active" and not passed

    result: dict[str, Any] = {
        "enabled": True,
        "mode": eff_mode,
        "status": "ok",
        "score": q_score,
        "has_distortion": distortion,
        "prompt_adherence": adherence,
        "passed": passed,
        "should_block": should_block,
        "input_tokens": resp.usage.input_tokens,
    }
    if "control_adherence" in resp.answers:
        result["control_adherence"] = float(resp.answers["control_adherence"]["noul"])
    return result


__all__ = [
    "evaluate_render_quality",
    "get_aigc_decision_mode",
]

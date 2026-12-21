"""GB 45438-2025 explicit + implicit AI labeling & CGCS2000 CRS resolution helpers."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import math
import re
from typing import Any

from PIL import Image, PngImagePlugin

GB45438_STANDARD = "GB 45438-2025"
GB45438_EXPLICIT_TEXT = "【GB 45438-2025 显式标识】本成果含人工智能辅助生成/推演内容，仅供城市设计方案比选参考，不构成法定合规审查或工程审批结论。"
GB45438_HUMAN_TEXT = "【人工编绘标识】本成果由人工参数与本地确定性引擎生成，不含生成式人工智能文本或图像合成内容。"
OSM_ODBL_NOTICE = (
    "底图或路网如含 OpenStreetMap 数据，遵循 ODbL 1.0 许可（© OpenStreetMap contributors）；"
    "项目自有矢量与规划资料遵循原项目数据许可，未经授权不得外传。"
)
_CGCS2000_3DEG = set(range(4534, 4555))  # EPSG:4534..4554 (3-degree Gauss-Kruger CM 75E..135E)
_CGCS2000_6DEG = set(range(4513, 4524))  # EPSG:4513..4523 (6-degree Gauss-Kruger CM 75E..135E)
_ALLOWED_CGCS2000_EPSG = {4490} | _CGCS2000_3DEG | _CGCS2000_6DEG


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def build_gb45438_metadata(
    *,
    origin: str = "ai",
    content_type: str = "image",
    content_bytes: bytes | None = None,
    content_text: str | None = None,
    provider: str = "UltimateDESIGN-Harness",
    model_name: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Build canonical GB 45438-2025 explicit + implicit compliance metadata payload."""
    is_ai = origin in ("ai", "ai_edited")
    if content_bytes is not None:
        digest_hex = sha256(content_bytes).hexdigest()
    elif content_text is not None:
        digest_hex = sha256(content_text.encode("utf-8")).hexdigest()
    else:
        digest_hex = sha256(b"").hexdigest()

    return {
        "standard": GB45438_STANDARD,
        "ai_generated": is_ai,
        "origin": origin,
        "content_type": content_type,
        "explicit_label": GB45438_EXPLICIT_TEXT if is_ai else GB45438_HUMAN_TEXT,
        "provider": provider,
        "model": model_name or ("deepseek-chat" if is_ai else "local-deterministic"),
        "project_id": project_id or "",
        "content_sha256": digest_hex,
        "timestamp_utc": _now_iso(),
        "license_notice": OSM_ODBL_NOTICE,
    }


def stamp_png_gb45438(png_bytes: bytes, meta: dict[str, Any]) -> bytes:
    """Embed GB 45438-2025 implicit metadata into PNG tEXt/iTXt chunks cleanly."""
    with Image.open(BytesIO(png_bytes)) as img:
        pnginfo = PngImagePlugin.PngInfo()
        pnginfo.add_text("GB45438_Standard", str(meta.get("standard") or GB45438_STANDARD))
        pnginfo.add_text("GB45438_AIGenerated", "true" if meta.get("ai_generated") else "false")
        pnginfo.add_text("GB45438_Origin", str(meta.get("origin") or "human"))
        pnginfo.add_text("GB45438_Provider", str(meta.get("provider") or "UltimateDESIGN-Harness"))
        pnginfo.add_text("GB45438_Payload", json.dumps(meta, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        out = BytesIO()
        img.save(out, format="PNG", pnginfo=pnginfo)
        return out.getvalue()


def read_png_gb45438_metadata(png_bytes: bytes) -> dict[str, Any] | None:
    """Read back GB 45438-2025 implicit metadata embedded inside a PNG file."""
    with Image.open(BytesIO(png_bytes)) as img:
        info = img.info or {}
        raw = info.get("GB45438_Payload")
        if not raw:
            return None
        return json.loads(str(raw))


def resolve_cgcs2000_crs(
    *,
    crs_mode: str = "cgcs2000_3deg",
    centroid_lon: float = 104.08,
    centroid_lat: float = 30.67,
    explicit_epsg: str | int | None = None,
) -> str:
    """Resolve authoritative CGCS2000 EPSG code (EPSG:4490, 3-degree zone 4534-4554, or 6-degree zone 4513-4523)."""
    if explicit_epsg is not None and str(explicit_epsg).strip():
        raw = str(explicit_epsg).strip().upper()
        m = re.fullmatch(r"(?:EPSG:)?(\d{4,5})", raw)
        if not m:
            raise ValueError(f"非法 CGCS2000 EPSG 编码：{explicit_epsg}")
        code = int(m.group(1))
        if code not in _ALLOWED_CGCS2000_EPSG:
            raise ValueError(f"仅允许 CGCS2000（EPSG:4490 / 3°分带 4534–4554 / 6°分带 4513–4523），不支持 EPSG:{code}")
        return f"EPSG:{code}"

    mode = str(crs_mode or "cgcs2000_3deg").strip().lower()
    if mode in ("4490", "epsg:4490", "cgcs2000_geo", "geographic"):
        return "EPSG:4490"

    if not (73.5 <= centroid_lon <= 136.5 and 0.0 <= centroid_lat <= 55.0):
        raise ValueError(f"中心点 ({centroid_lon}, {centroid_lat}) 超出中国 CGCS2000 高斯-克吕格投影有效分带范围。")

    if mode in ("cgcs2000_3deg", "3deg"):
        # CM 75E (zone 25 -> EPSG:4534) .. CM 135E (zone 45 -> EPSG:4554)
        idx = max(0, min(20, int(math.floor((centroid_lon - 73.5) / 3.0))))
        return f"EPSG:{4534 + idx}"
    if mode in ("cgcs2000_6deg", "6deg"):
        # 6-degree zones 13..23 (CM 75E..135E -> EPSG:4513..4523)
        idx = max(0, min(10, int(math.floor((centroid_lon - 72.0) / 6.0))))
        return f"EPSG:{4513 + idx}"

    raise ValueError(f"未知 CGCS2000 投影模式：{crs_mode}")

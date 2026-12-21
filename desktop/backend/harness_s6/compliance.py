"""GB 45438-2025 explicit + implicit AI labeling & CGCS2000 CRS resolution helpers."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import math
import re
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, PngImagePlugin

GB45438_STANDARD = "GB 45438-2025"
GB45438_XMP_NS = "http://www.tc260.org.cn/ns/AIGC/1.0/"
GB45438_EXPLICIT_SHORT = "AI辅助生成 · GB 45438-2025"
GB45438_HUMAN_SHORT = "人工参数编绘 · 非生成式AI"
GB45438_EXPLICIT_TEXT = "【GB 45438-2025 显式标识】本成果含人工智能辅助生成/推演内容，仅供城市设计方案比选参考，不构成法定合规审查或工程审批结论。"
GB45438_HUMAN_TEXT = "【人工编绘标识】本成果由人工参数与本地确定性引擎生成，不含生成式人工智能文本或图像合成内容。"
OSM_ODBL_NOTICE = (
    "底图或路网如含 OpenStreetMap 数据，遵循 ODbL 1.0 许可（© OpenStreetMap contributors）；"
    "项目自有矢量与规划资料遵循原项目数据许可，未经授权不得外传。"
)

# Authoritative EPSG registry ranges for CGCS2000 Gauss-Kruger projections:
# - 6-degree zone-prefixed (zones 13..23, CM 75E..135E): EPSG:4491..4501
# - 6-degree unprefixed    (CM 75E..135E):               EPSG:4502..4512
# - 3-degree zone-prefixed (zones 25..45, CM 75E..135E): EPSG:4513..4533 (incl. Eastern China 4524..4533)
# - 3-degree unprefixed    (CM 75E..135E):               EPSG:4534..4554
_CGCS2000_6DEG_ZONE = set(range(4491, 4502))
_CGCS2000_6DEG_CM = set(range(4502, 4513))
_CGCS2000_3DEG_ZONE = set(range(4513, 4534))
_CGCS2000_3DEG_CM = set(range(4534, 4555))
_CGCS2000_6DEG = _CGCS2000_6DEG_ZONE | _CGCS2000_6DEG_CM
_CGCS2000_3DEG = _CGCS2000_3DEG_ZONE | _CGCS2000_3DEG_CM
_ALLOWED_CGCS2000_EPSG = {4490} | _CGCS2000_6DEG | _CGCS2000_3DEG


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _slug(val: str | None, fallback: str = "local") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", str(val or "").strip())
    return cleaned[:24] if cleaned else fallback


def build_gb45438_aigc_object(
    *,
    is_ai: bool,
    origin: str = "ai",
    content_type: str = "image",
    digest_hex: str = "",
    provider: str = "UltimateDESIGN-Harness",
    model_name: str = "local-deterministic",
    project_id: str | None = None,
    timestamp_utc: str | None = None,
) -> dict[str, str]:
    """Build standard GB 45438-2025 (TC260) 7-field AIGC implicit metadata JSON object."""
    ts = timestamp_utc or _now_iso()
    short_hash = (digest_hex or sha256(b"").hexdigest())[:16]
    pid_slug = _slug(project_id, "local")
    return {
        "Label": "1" if is_ai else "0",
        "ContentProducer": str(provider or "UltimateDESIGN-Harness"),
        "ProduceID": f"ud-{pid_slug}-{short_hash}",
        "ReservedCode1": f"GB45438-2025;origin={origin};model={model_name}",
        "ContentPropagator": "UltimateDESIGN-Desktop",
        "PropagateID": f"prop-{short_hash}",
        "ReservedCode2": f"sha256={short_hash};type={content_type};ts={ts}",
    }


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

    resolved_model = model_name or ("deepseek-chat" if is_ai else "local-deterministic")
    ts = _now_iso()
    aigc = build_gb45438_aigc_object(
        is_ai=is_ai,
        origin=origin,
        content_type=content_type,
        digest_hex=digest_hex,
        provider=provider,
        model_name=resolved_model,
        project_id=project_id,
        timestamp_utc=ts,
    )

    return {
        "standard": GB45438_STANDARD,
        "aigc_namespace": GB45438_XMP_NS,
        "ai_generated": is_ai,
        "origin": origin,
        "content_type": content_type,
        "explicit_label": GB45438_EXPLICIT_TEXT if is_ai else GB45438_HUMAN_TEXT,
        "explicit_short_label": GB45438_EXPLICIT_SHORT if is_ai else GB45438_HUMAN_SHORT,
        "provider": provider,
        "model": resolved_model,
        "project_id": project_id or "",
        "content_sha256": digest_hex,
        "timestamp_utc": ts,
        "license_notice": OSM_ODBL_NOTICE,
        "AIGC": aigc,
    }


def _extract_aigc(meta: dict[str, Any]) -> dict[str, str]:
    raw = meta.get("AIGC")
    if isinstance(raw, dict) and "Label" in raw and "ContentProducer" in raw and "ProduceID" in raw:
        return {str(k): str(v) for k, v in raw.items()}
    return build_gb45438_aigc_object(
        is_ai=bool(meta.get("ai_generated")),
        origin=str(meta.get("origin") or ("ai" if meta.get("ai_generated") else "human")),
        content_type=str(meta.get("content_type") or "image"),
        digest_hex=str(meta.get("content_sha256") or ""),
        provider=str(meta.get("provider") or "UltimateDESIGN-Harness"),
        model_name=str(meta.get("model") or "local-deterministic"),
        project_id=str(meta.get("project_id") or ""),
        timestamp_utc=str(meta.get("timestamp_utc") or _now_iso()),
    )


def build_gb45438_xmp_packet(meta: dict[str, Any]) -> str:
    """Build spec-compliant XMP packet under TC260 GB 45438-2025 namespace."""
    aigc = _extract_aigc(meta)
    aigc_json = json.dumps(aigc, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    attr_esc = lambda s: xml_escape(str(s), {'"': "&quot;"})
    return (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        f'<rdf:Description rdf:about="" xmlns:aigc="{GB45438_XMP_NS}" '
        f'aigc:Standard="{attr_esc(meta.get("standard") or GB45438_STANDARD)}" '
        f'aigc:Label="{attr_esc(aigc["Label"])}" '
        f'aigc:ContentProducer="{attr_esc(aigc["ContentProducer"])}" '
        f'aigc:ProduceID="{attr_esc(aigc["ProduceID"])}" '
        f'aigc:ReservedCode1="{attr_esc(aigc["ReservedCode1"])}" '
        f'aigc:ContentPropagator="{attr_esc(aigc["ContentPropagator"])}" '
        f'aigc:PropagateID="{attr_esc(aigc["PropagateID"])}" '
        f'aigc:ReservedCode2="{attr_esc(aigc["ReservedCode2"])}">'
        f"<aigc:AIGC>{xml_escape(aigc_json)}</aigc:AIGC>"
        "</rdf:Description>"
        "</rdf:RDF>"
        "</x:xmpmeta>"
        '<?xpacket end="w"?>'
    )


def stamp_png_gb45438(png_bytes: bytes, meta: dict[str, Any]) -> bytes:
    """Embed GB 45438-2025 standard AIGC tEXt chunk, XMP iTXt packet, and companion metadata into PNG."""
    aigc = _extract_aigc(meta)
    full_meta = {**meta, "AIGC": aigc}
    with Image.open(BytesIO(png_bytes)) as img:
        pnginfo = PngImagePlugin.PngInfo()
        # Spec-compliant GB 45438-2025 PNG tEXt key "AIGC"
        pnginfo.add_text("AIGC", json.dumps(aigc, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        # Spec-compliant XMP packet under TC260 namespace
        pnginfo.add_itxt("XML:com.adobe.xmp", build_gb45438_xmp_packet(full_meta))
        # Companion keys for direct inspection & backward compatibility
        pnginfo.add_text("GB45438_Standard", str(full_meta.get("standard") or GB45438_STANDARD))
        pnginfo.add_text("GB45438_AIGenerated", "true" if full_meta.get("ai_generated") else "false")
        pnginfo.add_text("GB45438_Origin", str(full_meta.get("origin") or "human"))
        pnginfo.add_text("GB45438_Provider", str(full_meta.get("provider") or "UltimateDESIGN-Harness"))
        pnginfo.add_text("GB45438_Payload", json.dumps(full_meta, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        out = BytesIO()
        img.save(out, format="PNG", pnginfo=pnginfo)
        return out.getvalue()


def stamp_pdf_gb45438(pdf_bytes: bytes, meta: dict[str, Any], *, title: str = "") -> bytes:
    """Embed GB 45438-2025 XMP packet (tc260.org.cn/ns/AIGC/1.0/) and Info dictionary into PDF."""
    aigc = _extract_aigc(meta)
    aigc_json = json.dumps(aigc, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    xmp = build_gb45438_xmp_packet({**meta, "AIGC": aigc})
    try:
        import fitz

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            doc.set_xml_metadata(xmp)
            existing_meta = dict(doc.metadata or {})
            existing_meta.update({
                "title": str(title or existing_meta.get("title") or "UrbanDesign Board")[:100],
                "subject": json.dumps(
                    {"standard": GB45438_STANDARD, "AIGC": aigc, "ai_generated": bool(meta.get("ai_generated"))},
                    ensure_ascii=True,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "keywords": (
                    f"{GB45438_STANDARD},Label={aigc['Label']},"
                    f"origin={meta.get('origin', 'human')},ai_generated={bool(meta.get('ai_generated'))}"
                ),
                "creator": "UltimateDESIGN-Harness-SP4",
            })
            doc.set_metadata(existing_meta)
            # Also expose /AIGC directly in PDF Info dictionary when xref is available
            try:
                info_kind, info_val = doc.xref_get_key(-1, "Info")
                if info_kind == "xref":
                    info_xref = int(info_val.split()[0])
                    escaped = aigc_json.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                    doc.xref_set_key(info_xref, "AIGC", f"({escaped})")
            except Exception:
                pass
            return doc.tobytes()
        finally:
            doc.close()
    except Exception:
        return pdf_bytes


def read_png_gb45438_metadata(png_bytes: bytes) -> dict[str, Any] | None:
    """Read back GB 45438-2025 implicit metadata embedded inside a PNG file.

    Returns a unified dict containing both canonical GB 45438-2025 `AIGC` fields
    (`Label`, `ContentProducer`, `ProduceID`, `ReservedCode1`, `ContentPropagator`,
    `PropagateID`, `ReservedCode2` — both at top-level and under `"AIGC"`) AND
    `standard` / `ai_generated` / provenance fields.
    """
    with Image.open(BytesIO(png_bytes)) as img:
        info = img.info or {}
        raw_aigc = info.get("AIGC")
        raw_payload = info.get("GB45438_Payload")
        if not raw_aigc and not raw_payload:
            return None

        payload: dict[str, Any] = {}
        if raw_payload:
            try:
                parsed = json.loads(str(raw_payload))
                if isinstance(parsed, dict):
                    payload.update(parsed)
            except Exception:
                pass

        aigc: dict[str, Any] = {}
        if raw_aigc:
            try:
                parsed_aigc = json.loads(str(raw_aigc))
                if isinstance(parsed_aigc, dict):
                    aigc.update(parsed_aigc)
            except Exception:
                pass
        elif isinstance(payload.get("AIGC"), dict):
            aigc.update(payload["AIGC"])

        unified: dict[str, Any] = dict(payload)
        if aigc:
            unified["AIGC"] = aigc
            for key in (
                "Label",
                "ContentProducer",
                "ProduceID",
                "ReservedCode1",
                "ContentPropagator",
                "PropagateID",
                "ReservedCode2",
            ):
                if key in aigc:
                    unified[key] = aigc[key]
        unified.setdefault("standard", str(info.get("GB45438_Standard") or GB45438_STANDARD))
        if "ai_generated" not in unified:
            if "Label" in aigc:
                unified["ai_generated"] = str(aigc["Label"]) == "1"
            else:
                unified["ai_generated"] = str(info.get("GB45438_AIGenerated", "")).lower() == "true"
        unified["xmp_present"] = bool(info.get("XML:com.adobe.xmp") or info.get("xmp"))
        return unified


def resolve_cgcs2000_crs(
    *,
    crs_mode: str = "cgcs2000_3deg",
    centroid_lon: float = 104.08,
    centroid_lat: float = 30.67,
    explicit_epsg: str | int | None = None,
) -> str:
    """Resolve authoritative CGCS2000 EPSG code.

    - `cgcs2000_geo`:  EPSG:4490 (CGCS2000 Geographic 2D)
    - `cgcs2000_3deg`: EPSG:4534..4554 (3-degree Gauss-Kruger CM 75E..135E, unprefixed)
    - `cgcs2000_6deg`: EPSG:4491..4501 (6-degree Gauss-Kruger zones 13..23, CM 75E..135E, zone-prefixed)
    - `explicit_epsg`: Allows EPSG:4490, 6-deg 4491..4512, and 3-deg 4513..4554 (incl. Eastern China 4524..4533).
    """
    if explicit_epsg is not None and str(explicit_epsg).strip():
        raw = str(explicit_epsg).strip().upper()
        m = re.fullmatch(r"(?:EPSG:)?(\d{4,5})", raw)
        if not m:
            raise ValueError(f"非法 CGCS2000 EPSG 编码：{explicit_epsg}")
        code = int(m.group(1))
        if code not in _ALLOWED_CGCS2000_EPSG:
            raise ValueError(
                f"仅允许 CGCS2000（EPSG:4490 / 6°分带 4491–4512 / 3°分带 4513–4554），不支持 EPSG:{code}"
            )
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
        # 6-degree zones 13..23 (CM 75E..135E -> EPSG:4491..4501, zone-prefixed)
        idx = max(0, min(10, int(math.floor((centroid_lon - 72.0) / 6.0))))
        return f"EPSG:{4491 + idx}"

    raise ValueError(f"未知 CGCS2000 投影模式：{crs_mode}")
